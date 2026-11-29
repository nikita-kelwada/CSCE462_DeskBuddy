'use strict';
let timerSettingsDirty=false;
const $ = id => document.getElementById(id);
let state=null,receivedAt=0,busy=false,selectedMode='focus',connected=false,currentView='desk';
let taskSignature='',historySignature='',eventSignature='',lastEventId=null,audioContext=null,noticeTimer;
async function timedFetch(url,options={},milliseconds=5000){
  const controller=new AbortController(),timer=setTimeout(()=>controller.abort(),milliseconds);
  try{return await fetch(url,{...options,signal:controller.signal});}finally{clearTimeout(timer);}
}
function message(text,isError=false){
  $('notice').textContent=text;$('notice').hidden=false;$('notice').classList.toggle('error',isError);
  clearTimeout(noticeTimer);noticeTimer=setTimeout(()=>$('notice').hidden=true,6000);
}
function connectionStatus(online,label){
  connected=online;document.body.classList.toggle('is-offline',!online);
  $('connection').textContent=label;$('connection-dot').style.background=online?'#9baf7d':'#bd8065';
  if(!online){endDrive();for(const b of document.querySelectorAll('[data-drive]'))b.disabled=true;$('drive-status').textContent='OFFLINE';}
}
async function command(endpoint,data){
  const emergency=endpoint==='robot'&&data.action==='stop';
  if(!state)return;
  if(busy&&!emergency){message('Wait for the current change to finish.');return false;}
  if(!connected&&!emergency){message('Reconnect before using controls.',true);return false;}
  busy=true;
  try{
    const response=await timedFetch(`/api/${endpoint}`,{method:'POST',headers:{'Content-Type':'application/json','X-Control-Token':state.token},body:JSON.stringify(data)});
    const result=await response.json();
    if(!response.ok)throw new Error(result.error||'Change could not be saved.');
    accept(result);return true;
  }catch(error){message(error.name==='AbortError'?'Connection timed out. Try again.':error.message,true);return false;}
  finally{busy=false;}
}
$('date').textContent=new Date().toLocaleDateString(undefined,{weekday:'short',month:'short',day:'numeric'});
function clock(seconds){const n=Math.max(0,Math.ceil(seconds));return `${String(Math.floor(n/60)).padStart(2,'0')}:${String(n%60).padStart(2,'0')}`;}
function accept(next){
  state=next;receivedAt=performance.now();connectionStatus(!next.error,next.error?'Controller stopped':'Connected');
  const hardware=next.mode==='hardware',liveCamera=next.camera_mode==='live',r=next.robot;
  $('ack-button').hidden=!next.alert;
  $('mode-tag').textContent=hardware?'HARDWARE':'SIMULATION';$('robot-mode').textContent=hardware?'HARDWARE':'SIMULATION';
  $('mode').textContent=hardware?'Raspberry Pi hardware':liveCamera?'Live detection · simulated wheels':'Simulation';
  $('simulation-controls').hidden=hardware;
  for(const b of document.querySelectorAll('[data-robot="face"],[data-robot="person"],[data-robot="camera_fault"],[data-robot^="target_"]'))b.hidden=liveCamera;
  $('range').textContent=r.range_valid&&r.distance!=null?`${r.distance.toFixed(2)} m`:'Unavailable';
  $('left-wheel').textContent=`${Math.round(r.left*100)}%`;$('right-wheel').textContent=`${Math.round(r.right*100)}%`;
  $('safety-title').textContent=next.error?'Controller stopped':r.inhibited?'Movement locked':'Controls enabled';
  $('safety-reason').textContent=next.error||r.reason||'Safety sensors healthy.';
  $('safety-status').classList.toggle('ready',!r.inhibited&&!next.error);
  $('moving-tag').hidden=!r.moving;
  $('follow-button').textContent=r.follow?'Stop following':'Follow person';$('follow-button').setAttribute('aria-pressed',String(r.follow));
  $('camera-target').textContent=!r.camera_valid?'Detection unavailable':r.person?'Person detected':'No person detected';
  $('hardware-note').textContent=hardware?'Real motor outputs. Sensor faults lock all movement.':'Simulated wheels and sensors. No physical outputs.';
  for(const b of document.querySelectorAll('[data-drive]'))b.disabled=!connected||r.inhibited||!!next.error||b.dataset.drive==='down'&&!r.reverse_allowed;
  $('face-me').disabled=r.inhibited||!!next.error;
  if(driving&&(r.inhibited||next.drive_epoch!==driveLeaseEpoch))endDrive();
  renderSensors('cliff-sensors',r.edges,'edge');
  $('focus-total').textContent=Math.round(next.today.seconds/60);$('session-total').textContent=next.today.sessions;$('task-total').textContent=next.today.completed_tasks;
  const selected=next.tasks.find(t=>t.id===next.active_task);
  $('working-task').textContent=selected?selected.title:'Open focus';
  const signature=JSON.stringify([next.tasks,next.active_task]);if(signature!==taskSignature){taskSignature=signature;renderTasks();}
  const history=JSON.stringify(next.sessions);if(history!==historySignature){historySignature=history;renderHistory();}
  if(!$('settings-form').contains(document.activeElement)){
    if(!timerSettingsDirty)for(const kind of ['focus','break']){
      const seconds=next[`${kind}_seconds`],unit=seconds%60===0?60:1;
      $(`${kind}-unit`).value=String(unit);$(`${kind}-duration`).max=7200/unit;$(`${kind}-duration`).value=seconds/unit;
    }
  }
  const audio=next.audio;
  if(document.activeElement!==$('robot-volume'))$('robot-volume').value=Math.round(audio.volume*100);
  $('robot-volume-value').textContent=`${Math.round(audio.volume*100)}%`;
  $('test-robot-sound').disabled=!audio.available;
  $('robot-audio-status').textContent=audio.available?'Speaker ready':'Speaker unavailable. Check the robot audio output.';
  const display=next.display||{enabled:false,requested:false,mirror:false,rotate_180:false};
  const pending=display.enabled!==display.requested;
  $('display-status').textContent=pending?'OPENING…':display.enabled?'OPEN':'CLOSED';
  $('display-toggle').textContent=pending?'Updating…':display.enabled?'Close LED screen':'Open LED screen';$('display-toggle').disabled=pending;
  $('desk-display-open').textContent=display.enabled?'Close LED screen':'Open LED screen';$('desk-display-open').disabled=pending;
  $('desk-display-status').textContent=display.enabled?'LED screen open':'LED screen closed';$('desk-display-dot').style.background=display.enabled?'#9baf7d':'#c4b69d';
  $('display-error').hidden=!display.error;$('display-error').textContent=display.error||'';
  if(document.activeElement!==$('display-mirror'))$('display-mirror').checked=display.mirror;
  if(document.activeElement!==$('display-rotate'))$('display-rotate').checked=display.rotate_180;
  $('cat-animation').textContent=display.animation?display.animation.replaceAll('_',' '):display.enabled?'Starting…':'Screen closed';
  $('companion-state').textContent=next.state.charAt(0).toUpperCase()+next.state.slice(1);
  $('robot-rest').dataset.robot=next.state==='sleeping'?'wake':'sleep';$('robot-rest').textContent=next.state==='sleeping'?'Wake':'Sleep';
  const attention=next.attention;
  const attentionStatus=!attention.enabled?'off':next.state!=='focus'?'standby':next.paused?'paused':attention.snooze_seconds>0?'snoozed':attention.status==='off'?'standby':attention.status;
  const titles={standby:'Focus session inactive',visible:'Face in view',not_visible:'Face out of view',away:'Person out of view',unknown:'Detection unavailable',paused:'Focus paused',snoozed:'Reminders snoozed',off:'Reminders disabled'};
  $('attention-status').textContent=attentionStatus.replaceAll('_',' ').toUpperCase();$('attention-title').textContent=titles[attentionStatus]||'Checking presence';
  $('attention-message').textContent=attentionStatus===attention.status?attention.message:attentionStatus==='standby'?'Reminders are available during focus sessions.':titles[attentionStatus];$('attention-missing').textContent=`${Math.floor(attention.missing_seconds)}s`;
  $('nudge-count').textContent=attention.nudges;$('attention-grace').textContent=`${attention.grace_seconds}s`;
  $('coach-toggle').textContent=attention.enabled?'Disable reminders':'Enable reminders';$('water-toggle').textContent=next.water_enabled?'Disable':'Enable';
  $('autonomy-toggle').textContent=next.autonomy.enabled?'Disable auto facing':'Enable auto facing';$('autonomy-toggle').setAttribute('aria-pressed',String(next.autonomy.enabled));
  $('autonomy-reason').textContent=next.autonomy.reason;
  const events=JSON.stringify(next.events);if(events!==eventSignature){eventSignature=events;renderEvents();}
  const recent=next.events[0];if(lastEventId!==null&&recent&&recent.id>lastEventId&&['attention','wellbeing','companion'].includes(recent.kind))chime();
  if(recent)lastEventId=recent.id;
  updateTimer();
}
function element(tag,text,className){const e=document.createElement(tag);e.textContent=text;if(className)e.className=className;return e;}
function empty(title,copy){const e=element('div','','empty');e.append(element('strong',title),document.createTextNode(copy));return e;}
function renderTasks(){
  const list=$('task-list');list.replaceChildren();const done=state.tasks.filter(t=>t.done).length,total=state.tasks.length;
  $('task-count').textContent=`${total-done} left`;$('task-progress-text').textContent=`${done} of ${total} complete`;
  const percent=total?Math.round(done/total*100):0;$('task-progress-percent').textContent=`${percent}%`;$('task-progress-fill').style.width=`${percent}%`;
  if(!total)list.append(empty('No tasks yet.','Add a task to get started.'));
  for(const task of state.tasks){
    const row=element('div','',`task-row${task.done?' done':''}${state.active_task===task.id?' selected':''}`);
    const check=document.createElement('input');check.type='checkbox';check.className='task-check';check.checked=!!task.done;check.setAttribute('aria-label',`Complete ${task.title}`);
    check.addEventListener('change',async()=>{if(!await command('tasks',{action:'toggle',id:task.id})){taskSignature='';renderTasks();}});
    const text=element('div','','task-text');text.append(element('strong',task.title),element('small',task.project));
    const focus=element('button',state.active_task===task.id?'Selected':'Focus','task-select');focus.type='button';focus.disabled=!!task.done;focus.setAttribute('aria-label',`Focus on ${task.title}`);focus.addEventListener('click',()=>command('tasks',{action:'select',id:task.id}));
    const edit=element('button','Edit','task-edit');edit.type='button';edit.setAttribute('aria-label',`Edit ${task.title}`);edit.addEventListener('click',()=>openTaskEditor(task));
    const remove=element('button','×','task-delete');remove.type='button';remove.setAttribute('aria-label',`Delete ${task.title}`);remove.addEventListener('click',()=>command('tasks',{action:'delete',id:task.id}));
    row.append(check,text,focus,edit,remove);list.append(row);
  }
}
function openTaskEditor(task){$('edit-task-id').value=task.id;$('edit-task-title').value=task.title;$('edit-task-project').value=task.project;$('edit-task-dialog').showModal();$('edit-task-title').focus();}
function renderHistory(){
  const list=$('history-list');list.replaceChildren();
  if(!state.sessions.length){list.append(empty('No sessions yet.','Completed focus sessions are saved here.'));return;}
  for(const session of state.sessions.slice(0,8)){
    const row=element('div','','history-row');row.append(element('span','✓','tiny-spark'),element('strong',session.task_title),element('small',new Date(session.finished_at).toLocaleString(undefined,{month:'short',day:'numeric',hour:'numeric',minute:'2-digit'})),element('span',`${+(session.seconds/60).toFixed(1)} min`,'history-time'));list.append(row);
  }
}
function renderEvents(){
  const list=$('event-list');list.replaceChildren();
  if(!state.events.length){list.append(empty('No activity yet.','Robot actions and safety events appear here.'));return;}
  for(const event of state.events.slice(0,8)){
    const row=element('div','','event-row');row.append(element('span',event.kind==='safety'?'!':'·'),element('p',event.message),element('small',new Date(event.at*1000).toLocaleTimeString(undefined,{hour:'numeric',minute:'2-digit'})));list.append(row);
  }
}
function renderSensors(id,values,label){
  const list=$(id);list.replaceChildren();if(!Object.keys(values).length){list.append(element('span','Not configured','sensor-empty'));return;}
  for(const [name,value]of Object.entries(values))list.append(element('span',`${name.replaceAll('_',' ')} · ${value===false?'clear':value===true?label:'invalid'}`,`sensor-chip${value!==false?' fault':''}`));
}
// Preset durations per tab (minutes). The presets, Custom button and custom form follow the selected tab.
const PRESETS={focus:[25,45,60],break:[5,10,15]};
const durationKey=mode=>mode==='focus'?'focus_seconds':'break_seconds';
const modeName=mode=>mode==='focus'?'Focus':'Break';
const minutesText=seconds=>`${+(seconds/60).toFixed(1)} min`;
function timerMode(){return state&&['focus','break'].includes(state.state)?state.state:selectedMode;}
// Break follows focus: focus preset N -> break preset N; a custom focus -> a custom break (focus / 5,
// like 25 -> 5) that stays marked Custom until the break is changed on the Break tab.
let breakCustom=false;try{breakCustom=localStorage.getItem('break-custom')==='1';}catch(e){}
function setBreakCustom(value){breakCustom=value;try{localStorage.setItem('break-custom',value?'1':'0');}catch(e){}}
function setDuration(mode,seconds,custom=false){
  const body={focus_seconds:state.focus_seconds,break_seconds:state.break_seconds};body[durationKey(mode)]=seconds;
  let linked=custom;
  if(mode==='focus'){
    const index=PRESETS.focus.indexOf(seconds/60);linked=index<0;
    body.break_seconds=linked?Math.max(1,Math.round(seconds/300))*60:PRESETS.break[index]*60;
  }
  return command('settings',body).then(ok=>{if(ok){setBreakCustom(linked);updateTimer();}return ok;});
}
function closeCustom(){$('custom-focus-form').hidden=true;$('custom-focus-button').setAttribute('aria-expanded','false');}
function updateTimer(){
  if(!state)return;const active=['focus','break'].includes(state.state),mode=active?state.state:selectedMode;
  const total=active?state.timer_seconds:mode==='focus'?state.focus_seconds:state.break_seconds;
  const remaining=active?state.remaining-(state.paused?0:(performance.now()-receivedAt)/1000):total;
  $('countdown').textContent=clock(remaining);$('timer-progress').style.width=`${active&&total?Math.min(100,Math.max(0,1-remaining/total)*100):0}%`;
  $('timer-state').textContent=state.paused?'PAUSED':active?mode.toUpperCase():'READY';
  $('timer-caption').textContent=state.paused?'Session paused.':active?mode==='focus'?'Focus session active.':'Break session active.':`Focus ${minutesText(state.focus_seconds)} · Break ${minutesText(state.break_seconds)}`;
  const button=$('timer-main'),icon=element('span','',`pixel-icon ${active&&!state.paused?'icon-pause':'icon-play'}`);icon.setAttribute('aria-hidden','true');
  const label=active?state.paused?'Resume':'Pause':mode==='focus'?'Start focus':'Start break';
  if(button.dataset.label!==label){button.replaceChildren(icon,document.createTextNode(label));button.dataset.label=label;}
  const current=state[durationKey(mode)],presets=PRESETS[mode];
  $('timer-presets').setAttribute('aria-label',`${modeName(mode)} duration`);
  for(const preset of document.querySelectorAll('[data-preset]')){
    const minutes=presets[Number(preset.dataset.preset)],text=`${minutes} min`;
    preset.dataset.minutes=minutes;if(preset.textContent!==text)preset.textContent=text;
    preset.disabled=active;preset.setAttribute('aria-pressed',String(!(mode==='break'&&breakCustom)&&minutes*60===current));
  }
  const custom=(mode==='break'&&breakCustom)||!presets.some(m=>m*60===current),customButton=$('custom-focus-button');
  customButton.disabled=active;customButton.setAttribute('aria-pressed',String(custom));
  const customLabel=custom?`Custom · ${minutesText(current)}`:'Custom';
  if(customButton.textContent!==customLabel)customButton.textContent=customLabel;
  $('custom-focus-label').textContent=`${modeName(mode)} minutes`;
  if(active&&!$('custom-focus-form').hidden)closeCustom();
  $('focus-tab').classList.toggle('selected',mode==='focus');$('break-tab').classList.toggle('selected',mode==='break');
}
$('timer-main').addEventListener('click',()=>{if(!state)return;const active=['focus','break'].includes(state.state);command('timer',{action:active?state.paused?'resume':'pause':selectedMode==='focus'?'start':'break'});});
for(const b of document.querySelectorAll('[data-preset]'))b.addEventListener('click',()=>{if(state)setDuration(timerMode(),Number(b.dataset.minutes)*60);});
$('custom-focus-button').addEventListener('click',()=>{const form=$('custom-focus-form'),open=form.hidden;form.hidden=!open;$('custom-focus-button').setAttribute('aria-expanded',String(open));if(open){if(state)$('custom-focus-minutes').value=Math.round(state[durationKey(timerMode())]/60);$('custom-focus-minutes').focus();}});
$('custom-focus-form').addEventListener('submit',async e=>{e.preventDefault();if(!state)return;const mode=timerMode(),minutes=Math.round(Number($('custom-focus-minutes').value));if(!Number.isFinite(minutes)||minutes<1||minutes>120)return message('Choose 1 to 120 minutes.',true);if(await setDuration(mode,minutes*60,true)){closeCustom();message(mode==='focus'?`Focus set to ${minutes} min, break ${minutesText(state.break_seconds)}. Press Start focus.`:`Break set to ${minutes} min.`);}});
$('timer-reset').addEventListener('click',()=>command('timer',{action:'reset'}));
for(const mode of ['focus','break'])$(`${mode}-tab`).addEventListener('click',()=>{if(state&&['focus','break'].includes(state.state))return message('Reset the current session before switching.');if(selectedMode!==mode)closeCustom();selectedMode=mode;updateTimer();});
$('task-form').addEventListener('submit',async e=>{e.preventDefault();if(await command('tasks',{title:$('task-title').value,project:$('task-project').value}))$('task-title').value='';});
$('edit-task-form').addEventListener('submit',async e=>{e.preventDefault();if(await command('tasks',{action:'edit',id:Number($('edit-task-id').value),title:$('edit-task-title').value,project:$('edit-task-project').value}))$('edit-task-dialog').close();});
for(const id of ['edit-task-close','edit-task-cancel'])$(id).addEventListener('click',()=>$('edit-task-dialog').close());
$('settings-form').addEventListener('input',()=>{timerSettingsDirty=true;});
for(const kind of ['focus','break'])$(`${kind}-unit`).addEventListener('change',()=>{
  timerSettingsDirty=true;$(`${kind}-duration`).max=7200/Number($(`${kind}-unit`).value);
});
$('settings-form').addEventListener('submit',async e=>{
  e.preventDefault();
  const values=Object.fromEntries(['focus','break'].map(kind=>[`${kind}_seconds`,Number($(`${kind}-duration`).value)*Number($(`${kind}-unit`).value)]));
  if(await command('settings',values)){timerSettingsDirty=false;setBreakCustom(false);accept(state);message('Lengths saved for the next session.');}
});
for(const b of document.querySelectorAll('[data-robot]'))b.addEventListener('click',async()=>{const ok=await command('robot',{action:b.dataset.robot});if(ok&&b.dataset.robot==='reset')b.blur();});
$('face-me').addEventListener('click',()=>command('autonomy',{action:'face'}));$('park-robot').addEventListener('click',()=>command('autonomy',{action:'park'}));
$('autonomy-toggle').addEventListener('click',()=>command('autonomy',{action:'toggle'}));
$('coach-toggle').addEventListener('click',()=>command('coach',{action:'toggle'}));$('coach-snooze').addEventListener('click',()=>command('coach',{action:'snooze'}));$('water-toggle').addEventListener('click',()=>command('coach',{action:'water'}));
$('robot-volume').addEventListener('input',()=>$('robot-volume-value').textContent=`${$('robot-volume').value}%`);
$('robot-volume').addEventListener('change',()=>command('audio',{action:'volume',volume:Number($('robot-volume').value)/100}));
$('mute-robot').addEventListener('click',()=>command('audio',{action:'volume',volume:0}));
$('test-robot-sound').addEventListener('click',async()=>{if(await command('audio',{action:'test'}))message('Test beep sent to the robot speaker.');});
for(const id of ['display-toggle','desk-display-open'])$(id).addEventListener('click',()=>command('display',{action:state?.display?.requested?'close':'open'}));
$('display-mirror').addEventListener('change',()=>command('display',{action:'settings',mirror:$('display-mirror').checked}));$('display-rotate').addEventListener('change',()=>command('display',{action:'settings',rotate_180:$('display-rotate').checked}));
function chime(){
  if(!$('browser-sound').checked||!audioContext)return;const now=audioContext.currentTime;
  for(const [offset,frequency]of [[0,659],[.15,880]]){const oscillator=audioContext.createOscillator(),gain=audioContext.createGain();oscillator.frequency.value=frequency;gain.gain.setValueAtTime(0,now+offset);gain.gain.linearRampToValueAtTime(.08,now+offset+.02);gain.gain.exponentialRampToValueAtTime(.001,now+offset+.14);oscillator.connect(gain);gain.connect(audioContext.destination);oscillator.start(now+offset);oscillator.stop(now+offset+.15);}
}
$('browser-sound').addEventListener('change',()=>{if($('browser-sound').checked){const Audio=window.AudioContext||window.webkitAudioContext;if(Audio){audioContext||=new Audio();audioContext.resume();chime();}}});
// Renewable manual leases. Every stop has a newer sequence than its renewals.
// randomUUID is unavailable on ordinary HTTP Wi-Fi origins in mobile browsers.
const driveClient=typeof crypto.randomUUID==='function' ? crypto.randomUUID() : Array.from(crypto.getRandomValues(new Uint32Array(4)),n=>n.toString(16).padStart(8,'0')).join('');
let driveSequence=0, driving=null, driveInterval=null, keyboardDrive=null, driveLeaseEpoch=null;
async function sendDrive(direction){
  if(!state) return;
  const sequence=++driveSequence;
  try{
    const response=await timedFetch('/api/drive',{method:'POST',keepalive:direction==='stop',headers:{'Content-Type':'application/json','X-Control-Token':state.token},body:JSON.stringify({client:driveClient,sequence,direction,epoch:driveLeaseEpoch || state.drive_epoch})},1800);
    const next=await response.json();
    if(!response.ok) throw new Error(next.error || 'Drive command failed.');
    if(sequence===driveSequence) accept(next);
  }catch(error){
    if(sequence===driveSequence && driving){endDrive();message(error.message);}
  }
}
function beginDrive(direction,button){
  if(currentView!=='robot' || !connected || !state || state.robot.inhibited || driving===direction) return;
  if(driving) endDrive();
  driving=direction;
  driveLeaseEpoch=state.drive_epoch;
  document.querySelectorAll('[data-drive]').forEach(b=>b.classList.toggle('held',b===button));
  $('drive-status').textContent='MANUAL DRIVING';
  sendDrive(direction);
  driveInterval=setInterval(()=>{if(driving) sendDrive(driving);},100);
}
function endDrive(){
  if(!driving) return;
  driving=null;keyboardDrive=null;clearInterval(driveInterval);
  document.querySelectorAll('[data-drive]').forEach(b=>b.classList.remove('held'));
  $('drive-status').textContent='RELEASE TO STOP';
  sendDrive('stop');
}
for(const button of document.querySelectorAll('[data-drive]')){
  button.addEventListener('pointerdown',event=>{if(event.button!==0 || !event.isPrimary)return;event.preventDefault();button.setPointerCapture(event.pointerId);beginDrive(button.dataset.drive,button);});
  button.addEventListener('lostpointercapture',endDrive);
  button.addEventListener('contextmenu',event=>event.preventDefault());
}
document.addEventListener('pointerup',()=>{if(!keyboardDrive) endDrive();});
document.addEventListener('pointercancel',endDrive);
$('drive-stop').addEventListener('click',()=>{if(driving) endDrive();else sendDrive('stop');});
const driveKeys={ArrowUp:'up',ArrowDown:'down',ArrowLeft:'left',ArrowRight:'right'};
document.addEventListener('keydown',event=>{
  if(currentView!=='robot')return;
  if(event.target.closest('input,textarea,select,button,summary') || event.ctrlKey || event.metaKey || event.altKey) return;
  if(event.code==='Space'){event.preventDefault();endDrive();command('robot',{action:'stop'});return;}
  const direction=driveKeys[event.key];if(!direction)return;
  event.preventDefault();if(event.repeat)return;
  if(direction==='down' && !state?.robot.reverse_allowed) return message('Reverse requires verified rear sensor coverage.');
  beginDrive(direction,document.querySelector(`[data-drive="${direction}"]`));keyboardDrive=event.key;
});
document.addEventListener('keyup',event=>{if(event.key===keyboardDrive)endDrive();});
window.addEventListener('blur',endDrive);
document.addEventListener('visibilitychange',()=>{if(document.hidden)endDrive();});
window.addEventListener('pagehide',endDrive);
window.addEventListener('offline',()=>connectionStatus(false,'Disconnected'));
window.addEventListener('resize',endDrive);

function setView(view){
  if(!['desk','robot','settings'].includes(view))return;
  endDrive();if(currentView==='robot'&&view!=='robot'&&state)sendDrive('stop');
  currentView=view;document.body.dataset.view=view;
  for(const name of ['desk','robot','settings'])$(`${name}-view`).hidden=name!==view;
  for(const b of document.querySelectorAll('.view-tabs [data-view]'))b.setAttribute('aria-pressed',String(b.dataset.view===view));
  window.scrollTo({top:0,behavior:'instant'});
}
for(const b of document.querySelectorAll('.view-tabs [data-view]'))b.addEventListener('click',()=>setView(b.dataset.view));
$('pair-dialog').addEventListener('cancel',e=>e.preventDefault());
$('pair-form').addEventListener('submit',async e=>{
  e.preventDefault();const b=e.submitter;b.disabled=true;$('pair-error').textContent='';
  try{const response=await timedFetch('/api/pair',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({code:$('pair-code').value.trim()})});const result=await response.json();if(!response.ok)throw new Error(result.error);$('pair-code').value='';$('pair-dialog').close();const s=await timedFetch('/api/state');if(!s.ok)throw new Error('Pairing expired. Try again.');accept(await s.json());}catch(error){$('pair-error').textContent=error.message;}finally{b.disabled=false;}
});
async function poll(){
  try{const response=await timedFetch('/api/state',{},3500);if(response.status===401){connectionStatus(false,'Pairing required');if(!$('pair-dialog').open)$('pair-dialog').showModal();}else{if(!response.ok)throw new Error();if(!busy)accept(await response.json());}}
  catch{connectionStatus(false,'Disconnected');$('safety-title').textContent='Connection lost';$('safety-reason').textContent='Controls unavailable. Reconnecting…';}
  finally{setTimeout(poll,700);}
}
for(const b of document.querySelectorAll('[data-drive]'))b.disabled=true;
setView(new URLSearchParams(location.search).get('view')==='hardware'?'robot':'desk');
setInterval(updateTimer,250);poll();
