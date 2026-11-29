/** Optional real-browser smoke check. Requires Node 22+ and local Google Chrome. */
import {spawn} from 'node:child_process';
import {mkdtemp,readFile,writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import assert from 'node:assert/strict';

const urlIndex=process.argv.indexOf('--url');
const base=process.env.ROBOT_URL || (urlIndex>=0?process.argv[urlIndex+1]:'http://localhost:8000');
const hardwareView=process.argv.includes('--hardware-view');
const launchUrl=new URL(base);
if(hardwareView)launchUrl.searchParams.set('view','hardware');
const profile=await mkdtemp(join(tmpdir(),'companion-ui-'));
const chrome=process.env.CHROME_BIN || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
const child=spawn(chrome,['--headless','--disable-gpu','--no-first-run','--no-default-browser-check','--disable-background-networking',`--user-data-dir=${profile}`,'--remote-debugging-port=0',launchUrl.href],{stdio:['ignore','ignore','pipe']});
let chromeLog='', launchError=null;
child.stderr.on('data',chunk=>{chromeLog=(chromeLog+chunk.toString()).slice(-4000);});
child.on('error',error=>{launchError=error;});
const delay=ms=>new Promise(resolve=>setTimeout(resolve,ms));
let socket, id=0, originalVolume=null; const pending=new Map(), errors=[];
function cdp(method,params={}){
  const requestId=++id;
  return new Promise((resolve,reject)=>{
    const timer=setTimeout(()=>{pending.delete(requestId);reject(new Error(`CDP timeout: ${method}`));},5000);
    pending.set(requestId,{resolve,reject,timer});socket.send(JSON.stringify({id:requestId,method,params}));
  });
}
async function evaluate(expression){
  const result=await cdp('Runtime.evaluate',{expression,awaitPromise:true,returnByValue:true});
  if(result.exceptionDetails)throw new Error(JSON.stringify(result.exceptionDetails));
  return result.result.value;
}
async function api(path,data){
  return evaluate(`(async()=>{const s=await(await fetch('/api/state')).json();const r=await fetch(${JSON.stringify(path)},{method:'POST',headers:{'Content-Type':'application/json','X-Control-Token':s.token},body:JSON.stringify(${JSON.stringify(data)})});if(!r.ok)throw new Error(await r.text());return r.json();})()`);
}
async function until(expression,label,timeout=6000){
  const end=Date.now()+timeout;
  while(Date.now()<end){if(await evaluate(expression))return;await delay(80);}
  throw new Error(`Timed out: ${label}`);
}
async function view(name){await evaluate(`document.querySelector('.view-tabs [data-view=${name}]').click()`);await delay(120);}
async function shot(name){await evaluate("window.scrollTo({top:0,behavior:'instant'});document.getElementById('notice').hidden=true");await delay(100);await writeFile(join(profile,name),Buffer.from((await cdp('Page.captureScreenshot',{captureBeyondViewport:true})).data,'base64'));}
async function point(selector){await evaluate(`document.querySelector(${JSON.stringify(selector)}).scrollIntoView({block:'center',behavior:'instant'})`);await delay(100);return evaluate(`(()=>{const r=document.querySelector(${JSON.stringify(selector)}).getBoundingClientRect();return{x:r.x+r.width/2,y:r.y+r.height/2}})()`);}
try{
  let port;
  for(let attempt=0;attempt<300;attempt++){
    if(launchError)throw launchError;
    if(child.exitCode!==null)throw new Error(`Chrome exited: ${chromeLog}`);
    try{port=Number((await readFile(join(profile,'DevToolsActivePort'),'utf8')).split('\n')[0]);break;}catch{await delay(100);}
  }
  assert.ok(port,`Chrome debugging port is available: ${chromeLog}`);
  const pages=await(await fetch(`http://127.0.0.1:${port}/json/list`)).json();
  const page=pages.find(p=>p.type==='page');assert.ok(page);
  socket=new WebSocket(page.webSocketDebuggerUrl);
  await new Promise((resolve,reject)=>{socket.addEventListener('open',resolve,{once:true});socket.addEventListener('error',reject,{once:true});});
  socket.addEventListener('message',event=>{
    const data=JSON.parse(event.data);
    if(data.method==='Runtime.exceptionThrown')errors.push(data.params.exceptionDetails.text);
    const item=pending.get(data.id);if(!item)return;pending.delete(data.id);clearTimeout(item.timer);
    if(data.error)item.reject(new Error(JSON.stringify(data.error)));else item.resolve(data.result);
  });
  await cdp('Runtime.enable');
  await cdp('Page.addScriptToEvaluateOnNewDocument',{source:"Object.defineProperty(crypto,'randomUUID',{value:undefined,configurable:true});"});
  await cdp('Emulation.setDeviceMetricsOverride',{width:1440,height:1100,deviceScaleFactor:1,mobile:false});
  await cdp('Page.reload');
  let pairingSubmitted=false;
  for(let i=0;i<60;i++){
    if(await evaluate("document.getElementById('pair-dialog')?.open")){
      if(!pairingSubmitted){assert.ok(process.env.ROBOT_PAIR_CODE,'Set ROBOT_PAIR_CODE for phone pairing');await evaluate(`document.getElementById('pair-code').value=${JSON.stringify(process.env.ROBOT_PAIR_CODE)};document.getElementById('pair-form').requestSubmit()`);pairingSubmitted=true;}
    }
    if(await evaluate("document.getElementById('connection')?.textContent==='Connected'"))break;
    await delay(100);
  }
  await until("Boolean(state)",'App connects');
  const initial=await evaluate("fetch('/api/state').then(r=>r.json())");
  assert.equal(initial.mode,'simulation','Browser checks must never drive physical hardware');
  assert.ok(!['focus','break'].includes(initial.state),'Leave the simulated controller idle');
  originalVolume=initial.audio.volume;
  await evaluate('document.fonts.ready.then(()=>true)');
  assert.ok(await evaluate("document.fonts.check('16px Pixelify')"),'Pixel heading font loads locally');
  assert.equal(await evaluate("document.querySelectorAll('canvas,video,img').length"),0,'No LED animation or camera preview in the web app');
  await view('shop');
  assert.equal(await evaluate("document.querySelectorAll('.avatar-card').length"),12,'Every inspected cat is listed');
  assert.equal(await evaluate("document.querySelector('[data-avatar=mochi] .avatar-price').textContent"),'Free','Default cat is free');
  if(initial.rewards.balance<25)assert.ok(await evaluate("Array.from(document.querySelectorAll('[data-avatar-action=buy]')).every(b=>b.disabled)"),'Unfunded purchases are disabled');
  for(const avatar of initial.rewards.avatars){
    assert.equal((await fetch(new URL(avatar.preview,base))).status,200,`${avatar.name} original preview loads`);
  }
  // Earn currency through real task completions; no test-only XP endpoint exists.
  let wallet=initial.rewards;
  while(wallet.balance<25){
    let next=await api('/api/tasks',{title:`Shop QA ${Date.now()}`});
    const task=next.tasks[0];
    next=await api('/api/tasks',{action:'toggle',id:task.id});
    assert.equal(next.rewards.balance,wallet.balance+10,'First task completion earns ten XP');
    await api('/api/tasks',{action:'toggle',id:task.id});
    next=await api('/api/tasks',{action:'toggle',id:task.id});
    assert.equal(next.rewards.balance,wallet.balance+10,'Re-toggling does not farm XP');
    await api('/api/tasks',{action:'delete',id:task.id});wallet=next.rewards;
  }
  await until(`state.rewards.balance===${wallet.balance}`,'XP balance updates');
  const newCat=wallet.avatars.find(a=>!a.owned);
  assert.ok(newCat,'Use a QA database with an unowned cat');
  await evaluate(`document.querySelector('[data-avatar="${newCat.id}"] [data-avatar-action=buy]').click()`);
  await until(`state.rewards.avatars.find(a=>a.id==='${newCat.id}').owned`,'Cat purchased');
  assert.equal(await evaluate('state.rewards.balance'),wallet.balance-25,'Purchase deducts exactly 25 XP');
  await evaluate(`document.querySelector('[data-avatar="${newCat.id}"] [data-avatar-action=equip]').click()`);
  await until(`state.rewards.equipped==='${newCat.id}'`,'Owned avatar equipped');
  assert.equal(await evaluate("document.getElementById('companion-name').textContent"),newCat.name,'Desk companion follows equipment');
  await shot('shop-desktop.png');
  await cdp('Page.reload');await until(`state?.rewards.equipped==='${newCat.id}'`,'Equipment survives page reload');
  await api('/api/avatars',{action:'equip',avatar:initial.rewards.equipped});
  await view('settings');
  const phoneBefore=initial.phone_coach;
  if(phoneBefore.allow_approach)await api('/api/phone-coach',{action:'approach'});
  if(!phoneBefore.enabled){
    await evaluate("document.getElementById('phone-toggle').click()");
    await until("state.phone_coach.enabled",'Phone reminders enabled');
  }
  await evaluate("document.getElementById('phone-approach').click()");
  await until("state.phone_coach.allow_approach",'Approach opt-in works');
  await evaluate("document.getElementById('phone-approach').click()");
  await until("!state.phone_coach.allow_approach",'Approach disabled independently');
  await api('/api/robot',{action:'target_center'});
  await api('/api/robot',{action:'reset'});
  await api('/api/settings',{focus_seconds:60,break_seconds:5,focus_repeats:1,focus_goal_seconds:0});
  await api('/api/timer',{action:'start'});
  await api('/api/robot',{action:'phone'});
  await until(`state.phone_coach.nudges>${phoneBefore.nudges}`,'Sustained phone reminder',phoneBefore.grace_seconds*1000+10000);
  assert.equal((await evaluate("fetch('/api/state').then(r=>r.json())")).robot.left,0,'Reminder-only mode stays parked');
  await api('/api/timer',{action:'pause'});
  await until("state.phone_coach.status==='paused'",'Pause suspends phone coaching');
  await evaluate("document.getElementById('phone-snooze').click()");
  await until("state.phone_coach.snooze_seconds>290",'Snooze works');
  await api('/api/timer',{action:'reset'});
  await api('/api/robot',{action:'phone'});
  await api('/api/phone-coach',{action:'toggle'});
  await until("!state.phone_coach.enabled",'Phone reminders disabled');
  if(phoneBefore.enabled)await api('/api/phone-coach',{action:'toggle'});
  if(phoneBefore.allow_approach)await api('/api/phone-coach',{action:'approach'});
  await api('/api/settings',{focus_seconds:initial.focus_seconds,break_seconds:initial.break_seconds,focus_repeats:initial.focus_repeats,focus_goal_seconds:initial.focus_goal_seconds});
  await view('desk');
  // Add, edit, select and complete tasks through the real UI.
  const unique=`UI check ${Date.now()}`;
  await evaluate(`document.getElementById('task-title').value=${JSON.stringify(unique)};document.getElementById('task-project').value='CSCE 462';document.getElementById('task-form').requestSubmit()`);
  await until(`state.tasks.some(t=>t.title===${JSON.stringify(unique)})`,'Task added');
  const taskId=await evaluate(`state.tasks.find(t=>t.title===${JSON.stringify(unique)}).id`);
  await evaluate(`document.querySelector('[aria-label='+CSS.escape(${JSON.stringify(`Edit ${unique}`)})+']').click()`);
  await until("document.getElementById('edit-task-dialog').open",'Task editor opens');
  const edited='Review cliff sensor wiring';
  await evaluate(`document.getElementById('edit-task-title').value=${JSON.stringify(edited)};document.getElementById('edit-task-form').requestSubmit()`);
  await until(`state.tasks.some(t=>t.id===${taskId}&&t.title===${JSON.stringify(edited)})`,'Task edit saved');
  await evaluate(`document.querySelector('[aria-label='+CSS.escape(${JSON.stringify(`Focus on ${edited}`)})+']').click()`);
  await until(`state.active_task===${taskId}`,'Selected focus task');
  for(const title of ['Write lab report','Prepare demo slides']){
    await evaluate(`document.getElementById('task-title').value=${JSON.stringify(title)};document.getElementById('task-project').value='CSCE 462';document.getElementById('task-form').requestSubmit()`);
    await until(`state.tasks.some(t=>t.title===${JSON.stringify(title)})`,'Additional task added');
  }
  await evaluate("document.querySelector('[aria-label=\"Complete Write lab report\"]').click()");
  await until("state.tasks.some(t=>t.title==='Write lab report'&&t.done)",'Task completion saved');
  assert.equal(await evaluate("document.getElementById('drive-speed')"),null,'No user-adjustable wheel speed');
  await evaluate("document.getElementById('timer-settings-open').click();document.getElementById('study-plan-mode').value='goal';document.getElementById('study-goal-hours').value=5;document.getElementById('study-plan-mode').dispatchEvent(new Event('change'))");
  assert.ok(await evaluate("document.getElementById('study-plan-summary').textContent.includes('10 cycles')"),'Five-hour goal previews ten complete cycles');
  await shot('timer-settings-desktop.png');
  await evaluate("document.getElementById('settings-form').requestSubmit()");
  await until('state.focus_goal_seconds===18000&&state.focus_repeats===10','Time goal saved');
  await evaluate("document.getElementById('timer-settings-open').click();document.getElementById('study-plan-mode').value='cycles';document.getElementById('focus-repeats').value=2;document.getElementById('study-plan-mode').dispatchEvent(new Event('change'));document.getElementById('settings-form').requestSubmit()");
  await until('state.focus_goal_seconds===0&&state.focus_repeats===2','Cycle-count mode saved');
  await evaluate("document.getElementById('timer-settings-open').click()");
  await evaluate("document.getElementById('focus-duration').value=1;document.getElementById('focus-unit').value='60';document.getElementById('break-duration').value=2;document.getElementById('break-unit').value='60';document.getElementById('settings-form').requestSubmit()");
  await until('state.focus_seconds===60&&state.break_seconds===120','Typed durations in minutes saved');
  await evaluate("document.getElementById('timer-settings-open').click()");
  await evaluate("document.getElementById('focus-duration').value=10;document.getElementById('focus-unit').value='1';document.getElementById('break-duration').value=5;document.getElementById('break-unit').value='1';document.getElementById('settings-form').requestSubmit()");
  await until('state.focus_seconds===10&&state.break_seconds===5','Typed durations in seconds saved');
  await evaluate("document.getElementById('timer-main').click()");await until("state.state==='focus'",'Focus starts');
  await evaluate("document.getElementById('timer-main').click()");await until('state.paused','Focus pauses');
  const pausedRemaining=await evaluate('state.remaining');await delay(900);assert.equal(await evaluate('state.remaining'),pausedRemaining);
  await evaluate("document.getElementById('timer-main').click()");await until('!state.paused','Focus resumes');
  await shot('desk-desktop.png');
  await evaluate("document.getElementById('timer-reset').click()");await until("state.state==='idle'",'Focus resets');
  // Speaker controls stay in Settings; display lifecycle is managed by the controller API.
  await view('settings');
  await evaluate("document.getElementById('robot-volume').value=12;document.getElementById('robot-volume').dispatchEvent(new Event('input'));document.getElementById('robot-volume').dispatchEvent(new Event('change'))");
  await until('state.audio.volume===.12','Volume saved');
  if(initial.audio.available){await evaluate("document.getElementById('test-robot-sound').click()");await until("document.getElementById('notice').textContent.includes('Test beep sent')",'Beep command');}
  await evaluate("document.getElementById('mute-robot').click()");await until('state.audio.volume===0','Mute');
  await api('/api/audio',{action:'volume',volume:originalVolume});
  await api('/api/display',{action:'settings',mirror:!initial.display.mirror});await until(`state.display.mirror===${!initial.display.mirror}`,'Mirror API setting');
  await api('/api/display',{action:'settings',mirror:initial.display.mirror});await delay(800);
  await api('/api/display',{action:'open'});await until('state.display.enabled','Separate display opens through API');
  assert.equal(await evaluate("document.querySelectorAll('canvas,video,img').length"),0);
  await view('desk');
  await evaluate("document.getElementById('timer-settings-open').click()");
  await evaluate("document.getElementById('focus-duration').value=2;document.getElementById('break-duration').value=2;document.getElementById('settings-form').requestSubmit()");
  await until('state.focus_seconds===2&&state.break_seconds===2','Two-second simulation lengths');
  const sessionsBefore=await evaluate('state.today.sessions');
  await evaluate("document.getElementById('timer-main').click()");
  await until("state.state==='focus'",'Short focus starts');
  await until(`state.state==='celebration'&&state.today.sessions===${sessionsBefore+1}`,'Focus finishes and celebrates');
  await until("state.break_pending",'Celebration waits for first break');
  await api('/api/robot',{action:'acknowledge'});
  await until("state.focus_pending",'Break waits for second focus');
  await api('/api/robot',{action:'acknowledge'});
  await until("state.state==='focus'&&state.cycle===2",'Second focus starts after acknowledgement');
  assert.ok(await evaluate("document.getElementById('study-progress').textContent.includes('Cycle 2 of 2')"),'Cycle progress shown');
  await until(`state.state==='celebration'&&state.today.sessions===${sessionsBefore+2}`,'Second focus recorded exactly once');
  await until("state.break_pending&&state.cycle===2",'Second break waits for acknowledgement');
  await api('/api/robot',{action:'acknowledge'});
  await until("state.state==='idle'",'Two-cycle plan finishes',12000);
  assert.equal(await evaluate('state.today.sessions'),sessionsBefore+2,'Plan records exactly two focus sessions');
  assert.ok(await evaluate('state.display.animation'),'Real LED sprite is rendered during timer cycle');
  await evaluate("document.getElementById('timer-reset').click()");await until("state.state==='idle'",'Short test resets');
  await api('/api/settings',{focus_seconds:initial.focus_seconds,break_seconds:initial.break_seconds,focus_repeats:initial.focus_repeats,focus_goal_seconds:initial.focus_goal_seconds||0});
  await view('settings');
  await api('/api/display',{action:'close'});await until('!state.display.enabled&&!state.display.requested','Display closes through API');
  assert.equal((await evaluate("fetch('/api/state').then(r=>r.json())")).audio.available,initial.audio.available,'Closing LED does not close speaker');
  await evaluate("document.getElementById('coach-toggle').click()");await until(`state.attention.enabled===${!initial.attention.enabled}`,'Reminder preference');
  await evaluate("document.getElementById('coach-toggle').click()");await until(`state.attention.enabled===${initial.attention.enabled}`,'Reminder preference restored');
  await shot('settings-desktop.png');
  // Hold/release and keyboard drive retain the existing safety controller.
  await view('robot');
  await evaluate("document.querySelector('[data-robot=reset]').click()");await until("!document.querySelector('[data-drive=up]').disabled",'Safety reset');
  const p=await point('[data-drive=up]');
  await cdp('Input.dispatchMouseEvent',{type:'mousePressed',x:p.x,y:p.y,button:'left',clickCount:1});await delay(400);
  let telemetry=await evaluate("fetch('/api/state').then(r=>r.json())");assert.ok(telemetry.robot.left>0&&telemetry.robot.right>0,'Pointer hold drives forward');
  await cdp('Input.dispatchMouseEvent',{type:'mouseReleased',x:2,y:2,button:'left',clickCount:1});await delay(200);
  assert.equal((await evaluate("fetch('/api/state').then(r=>r.json())")).robot.left,0,'Release outside stops');
  for(const [key,code]of [['ArrowLeft',37],['ArrowDown',40],['ArrowRight',39]]){
    await evaluate('document.activeElement?.blur()');
    await cdp('Input.dispatchKeyEvent',{type:'keyDown',key,code:key,windowsVirtualKeyCode:code});await delay(300);
    telemetry=await evaluate("fetch('/api/state').then(r=>r.json())");
    assert.ok(key==='ArrowLeft'?telemetry.robot.left<0&&telemetry.robot.right>0:key==='ArrowRight'?telemetry.robot.left>0&&telemetry.robot.right<0:telemetry.robot.left<0&&telemetry.robot.right<0,`${key} drives the correct direction`);
    await cdp('Input.dispatchKeyEvent',{type:'keyUp',key,code:key,windowsVirtualKeyCode:code});await delay(150);
  }
  await api('/api/robot',{action:'person'});await until("document.getElementById('camera-target').textContent.includes('No person detected')",'Person absence status');
  await api('/api/robot',{action:'person'});await until("document.getElementById('camera-target').textContent==='Person detected'",'Person presence status');
  await api('/api/robot',{action:'edge'});await until('state.robot.inhibited','Cliff locks movement');
  await api('/api/robot',{action:'edge'});await delay(800);assert.ok((await evaluate("fetch('/api/state').then(r=>r.json())")).robot.inhibited,'Clearing cliff stays latched');
  await evaluate("document.querySelector('[data-robot=reset]').click()");await until('!state.robot.inhibited','Manual reset after clearing');
  await shot('robot-desktop.png');
  // The partner's follow fix must survive Shop navigation and equipment changes.
  await api('/api/robot',{action:'follow'});
  await until('state.robot.follow','Follow enabled for navigation check');
  await view('shop');await delay(250);
  assert.ok((await evaluate("fetch('/api/state').then(r=>r.json())")).robot.follow,'Opening Shop preserves Follow');
  const afterEquip=await api('/api/avatars',{action:'equip',avatar:initial.rewards.equipped});
  assert.ok(afterEquip.robot.follow,'Equipping a cat preserves Follow');
  await view('settings');await delay(250);
  assert.ok((await evaluate("fetch('/api/state').then(r=>r.json())")).robot.follow,'Changing tabs preserves Follow');
  await api('/api/robot',{action:'follow'});
  // Every view fits small screens; the Stop button stays reachable.
  for(const width of [320,390,768]){
    await cdp('Emulation.setDeviceMetricsOverride',{width,height:844,deviceScaleFactor:1,mobile:true});
    for(const name of ['desk','robot','settings','shop']){
      await view(name);
      assert.equal(await evaluate('document.documentElement.scrollWidth<=innerWidth'),true,`${name} fits ${width}px`);
      assert.ok(await evaluate("(()=>{const r=document.querySelector('.header-stop').getBoundingClientRect();return r.top>=0&&r.bottom<=innerHeight&&r.height>=36})()"),'Stop remains visible');
    }
  }
  await cdp('Emulation.setDeviceMetricsOverride',{width:390,height:844,deviceScaleFactor:1,mobile:true});
  await cdp('Emulation.setTouchEmulationEnabled',{enabled:true});await view('robot');
  const touchPoint=await point('[data-drive=up]');
  const touch={...touchPoint,id:1,radiusX:8,radiusY:8,force:.5};
  await cdp('Input.dispatchTouchEvent',{type:'touchStart',touchPoints:[touch]});await delay(350);
  assert.ok((await evaluate("fetch('/api/state').then(r=>r.json())")).robot.left>0,'Touch hold drives');
  await cdp('Input.dispatchTouchEvent',{type:'touchEnd',touchPoints:[]});await delay(200);
  assert.equal((await evaluate("fetch('/api/state').then(r=>r.json())")).robot.left,0,'Touch release stops');
  await cdp('Input.dispatchTouchEvent',{type:'touchStart',touchPoints:[touch]});await delay(250);
  await view('desk');await delay(200);
  assert.equal((await evaluate("fetch('/api/state').then(r=>r.json())")).robot.left,0,'Changing views stops driving');
  await cdp('Input.dispatchTouchEvent',{type:'touchEnd',touchPoints:[]});
  await evaluate('document.activeElement?.blur()');
  await cdp('Input.dispatchKeyEvent',{type:'keyDown',key:'ArrowUp',code:'ArrowUp',windowsVirtualKeyCode:38});await delay(200);
  assert.equal((await evaluate("fetch('/api/state').then(r=>r.json())")).robot.left,0,'Desk arrow keys cannot drive hidden robot controls');
  await cdp('Input.dispatchKeyEvent',{type:'keyUp',key:'ArrowUp',code:'ArrowUp',windowsVirtualKeyCode:38});
  await shot('desk-mobile.png');await view('robot');await shot('robot-mobile.png');await view('settings');await shot('settings-mobile.png');await view('shop');await shot('shop-mobile.png');
  assert.deepEqual(errors,[],'No browser runtime errors');
  assert.equal(await evaluate("performance.getEntriesByType('resource').some(r=>r.name.includes('/api/camera'))"),false,'No camera images requested');
  console.log('Browser checks passed: XP task rewards/anti-farming, avatar purchase/equip/previews/reload, optional phone reminder, approach toggle, pause/snooze/off, task add/edit/select/complete, typed minute/second lengths, short focus/break completion, pause/resume/reset, volume/mute/beep, separate LED open/close, mirror preferences, pointer/keyboard/touch drive, cliff latch/reset, navigation stop, no camera stream or physical-display preview, 320/390/768px layouts, zero JS errors.');
  console.log(`Screenshots: ${profile}`);
}catch(error){
  if(socket?.readyState===WebSocket.OPEN){try{await shot('failure.png');console.error('Diagnostics:',await evaluate("({notice:document.getElementById('notice').textContent,connection:document.getElementById('connection').textContent,view:document.body.dataset.view,viewport:[innerWidth,innerHeight]})"));console.error('Screenshot:',join(profile,'failure.png'));}catch{}}
  throw error;
}finally{
  if(socket?.readyState===WebSocket.OPEN){
    if(originalVolume!==null){try{await api('/api/audio',{action:'volume',volume:originalVolume});}catch{}}
    try{await api('/api/robot',{action:'stop'});}catch{}
    socket.close();
  }
  child.kill('SIGTERM');
}
