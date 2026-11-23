/** Optional real-browser smoke check. Requires Node 22+ and local Google Chrome. */
import {spawn} from 'node:child_process';
import {mkdtemp,readFile,writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import assert from 'node:assert/strict';

const base=process.env.ROBOT_URL || 'http://localhost:8000';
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
try{
  let port;
  for(let attempt=0;attempt<300;attempt++){
    if(launchError)throw launchError;
    if(child.exitCode!==null)throw new Error(`Chrome exited (${child.exitCode}): ${chromeLog}`);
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
  let ready=false;
  let pairingSubmitted=false;
  for(let attempt=0;attempt<50;attempt++){
    const needsPairing=await evaluate("Boolean(document.getElementById('pair-dialog')?.open)");
    if(needsPairing && !pairingSubmitted){
      assert.ok(process.env.ROBOT_PAIR_CODE,'Set ROBOT_PAIR_CODE to test phone pairing');
      await evaluate(`document.getElementById('pair-code').value=${JSON.stringify(process.env.ROBOT_PAIR_CODE)};document.getElementById('pair-form').requestSubmit()`);
      pairingSubmitted=true;
    }
    ready=await evaluate("document.getElementById('connection')?.textContent==='Companion connected'");
    if(ready)break;await delay(100);
  }
  assert.ok(ready,'Dashboard connects without JavaScript errors');
  const initial=await evaluate("fetch('/api/state').then(r=>r.json())");
  assert.equal(initial.mode,'simulation','UI checks require simulation');
  originalVolume=initial.audio.volume;
  assert.ok(!['focus','break'].includes(initial.state),'Leave the robot idle before this check');
  await evaluate("document.querySelector('[data-robot=reset]').click()");
  for(let attempt=0;attempt<30;attempt++){
    if(await evaluate("!document.querySelector('[data-drive=up]').disabled"))break;
    await delay(100);
  }
  assert.ok(await evaluate("!document.querySelector('[data-drive=up]').disabled"),'Reset enables driving controls');
  // Mouse press on the actual hold button, then release outside it.
  const point=await evaluate("(()=>{const b=document.querySelector('[data-drive=up]');b.scrollIntoView({block:'center',behavior:'instant'});const r=b.getBoundingClientRect();return{x:r.x+r.width/2,y:r.y+r.height/2}})()");
  await cdp('Input.dispatchMouseEvent',{type:'mousePressed',x:point.x,y:point.y,button:'left',clickCount:1});
  await delay(450);
  let telemetry=await evaluate("fetch('/api/state').then(r=>r.json())");
  assert.ok(telemetry.robot.left>0 && telemetry.robot.right>0,`Holding moves wheels: ${JSON.stringify(telemetry.robot)}`);
  await cdp('Input.dispatchMouseEvent',{type:'mouseReleased',x:20,y:20,button:'left',clickCount:1});
  await delay(200);
  telemetry=await evaluate("fetch('/api/state').then(r=>r.json())");
  assert.equal(telemetry.robot.left,0,'Release outside button stops wheels');
  assert.equal(telemetry.robot.manual_active,false);
  await evaluate('document.activeElement?.blur()');
  await cdp('Input.dispatchKeyEvent',{type:'keyDown',key:'ArrowLeft',code:'ArrowLeft',windowsVirtualKeyCode:37});
  await delay(250);
  telemetry=await evaluate("fetch('/api/state').then(r=>r.json())");
  assert.ok(telemetry.robot.left<0 && telemetry.robot.right>0,'Arrow keys drive');
  await cdp('Input.dispatchKeyEvent',{type:'keyUp',key:'ArrowLeft',code:'ArrowLeft',windowsVirtualKeyCode:37});
  await delay(200);
  assert.equal((await evaluate("fetch('/api/state').then(r=>r.json())")).robot.left,0);
  if(hardwareView){
    assert.ok(await evaluate("document.body.classList.contains('hardware-test')"));
    assert.equal(await evaluate("document.querySelector('.robot-greeting').getBoundingClientRect().height"),0,'Character hidden');
    // Exercise reverse and right through real keyboard events.
    for(const [key,code,test] of [['ArrowDown',40,'reverse'],['ArrowRight',39,'right']]){
      await cdp('Input.dispatchKeyEvent',{type:'keyDown',key,code:key,windowsVirtualKeyCode:code});
      await delay(350);
      telemetry=await evaluate("fetch('/api/state').then(r=>r.json())");
      assert.ok(test==='reverse'?telemetry.robot.left<0&&telemetry.robot.right<0:telemetry.robot.left>0&&telemetry.robot.right<0,`${test} changes wheel outputs`);
      await cdp('Input.dispatchKeyEvent',{type:'keyUp',key,code:key,windowsVirtualKeyCode:code});
      await delay(200);
      assert.equal((await evaluate("fetch('/api/state').then(r=>r.json())")).robot.left,0);
    }
    // Release the range control to persist robot volume, then exercise the beep button.
    await evaluate("document.getElementById('robot-volume').value=12;document.getElementById('robot-volume').dispatchEvent(new Event('input'));document.getElementById('robot-volume').dispatchEvent(new Event('change'))");
    await delay(300);
    assert.equal((await evaluate("fetch('/api/state').then(r=>r.json())")).audio.volume,.12);
    assert.equal(await evaluate("document.getElementById('robot-volume-value').textContent"),'12%');
    if(initial.audio.available){
      await evaluate("document.getElementById('test-robot-sound').click()");await delay(300);
      assert.ok(await evaluate("document.getElementById('notice').textContent.includes('Test beep sent')"),'Robot beep button succeeds');
    }else{
      assert.ok(await evaluate("document.getElementById('test-robot-sound').disabled"),'Unavailable speaker is reported');
    }
    await api('/api/audio',{action:'volume',volume:0});
    assert.equal((await evaluate("fetch('/api/state').then(r=>r.json())")).audio.volume,0,'Mute works');
    await api('/api/audio',{action:'volume',volume:originalVolume});
    // Simulated camera detection must reach the visible badge.
    await api('/api/robot',{action:'person'});await delay(800);
    assert.ok(await evaluate("document.getElementById('camera-target').textContent.includes('No person detected')"));
    await api('/api/robot',{action:'person'});await delay(800);
    assert.ok(await evaluate("document.getElementById('camera-target').textContent.includes('Person detected')"));
    // Real pointer hold, then inject an edge while wheels are moving.
    const p=await evaluate("(()=>{const b=document.querySelector('[data-drive=up]');b.scrollIntoView({block:'center',behavior:'instant'});const r=b.getBoundingClientRect();return{x:r.x+r.width/2,y:r.y+r.height/2}})()");
    await cdp('Input.dispatchMouseEvent',{type:'mousePressed',x:p.x,y:p.y,button:'left',clickCount:1});await delay(300);
    assert.ok((await evaluate("fetch('/api/state').then(r=>r.json())")).robot.left>0);
    await api('/api/robot',{action:'edge'});await delay(200);
    telemetry=await evaluate("fetch('/api/state').then(r=>r.json())");
    assert.ok(telemetry.robot.inhibited);assert.equal(telemetry.robot.left,0);assert.equal(telemetry.robot.right,0);
    await cdp('Input.dispatchMouseEvent',{type:'mouseReleased',x:p.x,y:p.y,button:'left',clickCount:1});
    await api('/api/robot',{action:'edge'});await delay(800);
    assert.ok((await evaluate("fetch('/api/state').then(r=>r.json())")).robot.inhibited,'Clearing an edge alone cannot resume driving');
    assert.ok(await evaluate("document.querySelector('[data-drive=up]').disabled"));
    await api('/api/robot',{action:'reset'});await delay(300);
    assert.ok(!(await evaluate("fetch('/api/state').then(r=>r.json())")).robot.inhibited);
    await writeFile(join(profile,'hardware-desktop.png'),Buffer.from((await cdp('Page.captureScreenshot',{captureBeyondViewport:true})).data,'base64'));
    // The simplified layout must expose driving directly on phones, with no hidden tab prerequisite.
    for(const width of [320,390,768]){
      await cdp('Emulation.setDeviceMetricsOverride',{width,height:844,deviceScaleFactor:1,mobile:true});await delay(150);
      assert.equal(await evaluate('document.documentElement.scrollWidth<=innerWidth'),true,`Hardware controls fit ${width}px`);
      assert.ok(await evaluate("document.querySelector('[data-drive=up]').getBoundingClientRect().height>=44"));
      assert.ok(await evaluate("document.getElementById('robot-volume').getBoundingClientRect().height>0"));
    }
    await cdp('Emulation.setDeviceMetricsOverride',{width:390,height:844,deviceScaleFactor:1,mobile:true});
    await cdp('Emulation.setTouchEmulationEnabled',{enabled:true});
    await delay(300);
    await evaluate("window.touchTrace=[];for(const type of ['pointerdown','pointerup','pointercancel','lostpointercapture'])document.addEventListener(type,e=>window.touchTrace.push({type,target:e.target.dataset?.drive,button:e.button,primary:e.isPrimary,x:e.clientX,y:e.clientY}));");
    const t=await evaluate("(()=>{const b=document.querySelector('[data-drive=up]');b.scrollIntoView({block:'center',behavior:'instant'});const r=b.getBoundingClientRect();return{x:r.x+r.width/2,y:r.y+r.height/2,id:1,radiusX:8,radiusY:8,force:.5}})()");
    await cdp('Input.dispatchTouchEvent',{type:'touchStart',touchPoints:[t]});await delay(350);
    const touchState=await evaluate("fetch('/api/state').then(r=>r.json())");
    assert.ok(touchState.robot.left>0,`Touch hold drives: ${JSON.stringify({robot:touchState.robot,ui:await evaluate("({trace:window.touchTrace,driving,disabled:document.querySelector('[data-drive=up]').disabled,held:document.querySelectorAll('.held').length,epochMatches:state.drive_epoch===driveLeaseEpoch})")})}`);
    await cdp('Input.dispatchTouchEvent',{type:'touchEnd',touchPoints:[]});await delay(250);
    assert.equal((await evaluate("fetch('/api/state').then(r=>r.json())")).robot.left,0,'Touch release stops');
    await writeFile(join(profile,'hardware-mobile.png'),Buffer.from((await cdp('Page.captureScreenshot',{captureBeyondViewport:true})).data,'base64'));
    assert.deepEqual(errors,[],'No browser runtime errors');
    console.log('Hardware-panel browser checks passed: forward/reverse/turn/release, volume/mute/beep availability, person indicator, edge stop/latch/reset, mobile touch drive and 320/390/768px layouts.');
    console.log(`Screenshots: ${profile}`);
  }else{
  // Exercise the real coach controls and start/reset timer, preserving preferences.
  await evaluate("document.getElementById('coach-toggle').click()");await delay(250);
  assert.equal((await evaluate("fetch('/api/state').then(r=>r.json())")).attention.enabled,!initial.attention.enabled);
  await evaluate("document.getElementById('coach-toggle').click()");await delay(250);
  await evaluate("document.getElementById('timer-main').click()");await delay(350);
  assert.equal((await evaluate("fetch('/api/state').then(r=>r.json())")).state,'focus');
  await evaluate("document.getElementById('timer-reset').click()");await delay(250);
  await api('/api/robot',{action:'stop'});
  await delay(800);
  assert.deepEqual(errors,[],'No browser runtime exceptions');
  assert.equal(await evaluate('document.documentElement.scrollWidth<=innerWidth'),true);
  await writeFile(join(profile,'desktop.png'),Buffer.from((await cdp('Page.captureScreenshot',{captureBeyondViewport:true})).data,'base64'));
  await cdp('Emulation.setDeviceMetricsOverride',{width:390,height:844,deviceScaleFactor:1,mobile:true});
  await cdp('Emulation.setTouchEmulationEnabled',{enabled:true});
  await delay(300);
  assert.equal(await evaluate('document.documentElement.scrollWidth<=innerWidth'),true,'Mobile layout fits the viewport');
  await writeFile(join(profile,'mobile.png'),Buffer.from((await cdp('Page.captureScreenshot',{captureBeyondViewport:true})).data,'base64'));
  await api('/api/robot',{action:'reset'});await delay(800);
  await evaluate("document.querySelector('.mobile-nav [data-mobile-view=drive]').click()");
  const touchPoint=await evaluate("(()=>{const b=document.querySelector('[data-drive=up]');b.scrollIntoView({block:'center',behavior:'instant'});const r=b.getBoundingClientRect();return{x:r.x+r.width/2,y:r.y+r.height/2,width:r.width,height:r.height};})()");
  assert.ok(touchPoint.width>=44 && touchPoint.height>=44,'Drive buttons have large touch targets');
  const touch={x:touchPoint.x,y:touchPoint.y,id:1,radiusX:8,radiusY:8,force:.5};
  await cdp('Input.dispatchTouchEvent',{type:'touchStart',touchPoints:[touch]});await delay(350);
  assert.ok((await evaluate("fetch('/api/state').then(r=>r.json())")).robot.left>0,'Touch and hold drives');
  await cdp('Input.dispatchTouchEvent',{type:'touchEnd',touchPoints:[]});await delay(250);
  assert.equal((await evaluate("fetch('/api/state').then(r=>r.json())")).robot.left,0,'Touch release stops');
  await cdp('Input.dispatchTouchEvent',{type:'touchStart',touchPoints:[touch]});await delay(200);
  await cdp('Input.dispatchTouchEvent',{type:'touchCancel',touchPoints:[]});await delay(250);
  assert.equal((await evaluate("fetch('/api/state').then(r=>r.json())")).robot.left,0,'Cancelled touch stops');
  await cdp('Input.dispatchTouchEvent',{type:'touchStart',touchPoints:[touch]});await delay(200);
  await evaluate("document.querySelector('.mobile-nav [data-mobile-view=focus]').click()");await delay(250);
  assert.equal((await evaluate("fetch('/api/state').then(r=>r.json())")).robot.left,0,'Changing mobile tabs stops driving');
  await cdp('Input.dispatchTouchEvent',{type:'touchEnd',touchPoints:[]});
  assert.ok(await evaluate("document.getElementById('timer-main').getBoundingClientRect().height>=44"));
  for(const width of [320,390,768]){
    await cdp('Emulation.setDeviceMetricsOverride',{width,height:844,deviceScaleFactor:1,mobile:true});
    for(const view of ['robot','drive','focus','more']){
      await evaluate(`document.querySelector('.mobile-nav [data-mobile-view=${view}]').click()`);
      assert.equal(await evaluate('document.documentElement.scrollWidth<=innerWidth'),true,`${view} fits ${width}px`);
      assert.ok(await evaluate("(()=>{const r=document.querySelector('.mobile-stop').getBoundingClientRect();return r.height>=44 && r.top>=0 && r.bottom<=innerHeight})()"),'Stop stays in view');
    }
  }
  await cdp('Emulation.setDeviceMetricsOverride',{width:390,height:844,deviceScaleFactor:1,mobile:true});
  await evaluate("document.querySelector('.mobile-nav [data-mobile-view=drive]').click()");
  await delay(250);
  await writeFile(join(profile,'mobile-drive.png'),Buffer.from((await cdp('Page.captureScreenshot',{captureBeyondViewport:true})).data,'base64'));
  assert.deepEqual(errors,[],'No runtime errors after touch driving and mobile navigation');
  console.log('Browser checks passed: pairing when required, HTTP-compatible client ID, desktop/keyboard drive, mobile touch/release/cancel/tab stop, timer, 320/390/768px layouts, visible Stop, zero JS errors.');
  console.log(`Screenshots: ${profile}`);
  }
}catch(error){
  if(socket?.readyState===WebSocket.OPEN){
    try{
      await writeFile(join(profile,'failure.png'),Buffer.from((await cdp('Page.captureScreenshot',{captureBeyondViewport:true})).data,'base64'));
      console.error('Browser diagnostics:',await evaluate("JSON.stringify({notice:document.getElementById('notice')?.textContent,connection:document.getElementById('connection')?.textContent,driveStatus:document.getElementById('drive-status')?.textContent,viewport:[innerWidth,innerHeight],held:document.querySelectorAll('.held').length})"));
      console.error('Screenshot:',join(profile,'failure.png'));
    }catch{}
  }
  throw error;
}finally{
  if(socket?.readyState===WebSocket.OPEN){
    // Leave the robot stopped even when a browser assertion fails.
    if(originalVolume!==null){try{await api('/api/audio',{action:'volume',volume:originalVolume});}catch{}}
    try{await api('/api/robot',{action:'stop'});}catch{}
    socket.close();
  }
  child.kill('SIGTERM');
}
