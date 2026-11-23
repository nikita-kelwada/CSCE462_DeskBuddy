'use strict';
const $ = id => document.getElementById(id);
let state = null, receivedAt = 0, busy = false, selectedMode = 'focus', taskSignature = '', historySignature = '';
let noticeTimer;
let connected = false;
let eventSignature = '', lastEventId = null, audioContext = null;
async function timedFetch(url, options={}, milliseconds=5000) {
  const controller = new AbortController();
  const timer = setTimeout(()=>controller.abort(), milliseconds);
  try { return await fetch(url,{...options,signal:controller.signal}); }
  finally { clearTimeout(timer); }
}
function connectionStatus(online, label) {
  connected = online;
  document.body.classList.toggle('is-offline', !online);
  $('mobile-connection').textContent = label;
  if(online && !driving) $('drive-status').textContent='RELEASE TO STOP';
  if (!online) {
    endDrive();
    document.querySelectorAll('[data-drive]').forEach(button=>button.disabled=true);
    $('drive-status').textContent='OFFLINE';
  }
}
$('date').textContent = new Date().toLocaleDateString(undefined, {weekday:'short',month:'short',day:'numeric'});
function message(text) {
  $('notice').textContent = text;
  $('notice').hidden = false;
  clearTimeout(noticeTimer);
  noticeTimer = setTimeout(() => $('notice').hidden = true, 7000);
}
function clock(seconds) {
  const n = Math.max(0, Math.ceil(seconds));
  return `${String(Math.floor(n/60)).padStart(2,'0')}:${String(n%60).padStart(2,'0')}`;
}
async function command(endpoint, data) {
  const emergency = endpoint === 'robot' && data.action === 'stop';
  if (!state || (busy && !emergency)) return;
  if (!connected && !emergency) return message('Reconnect to your companion before using controls.');
  busy = true;
  try {
    const response = await timedFetch(`/api/${endpoint}`, {method:'POST',headers:{'Content-Type':'application/json','X-Control-Token':state.token},body:JSON.stringify(data)});
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || 'Command failed.');
    accept(result);
    return true;
  } catch (error) { message(error.message); }
  finally { busy = false; }
}
function accept(next) {
  state = next;
  connectionStatus(!next.error, next.error ? 'Robot stopped' : next.mode==='simulation'?'Simulation connected':'Robot connected');
  receivedAt = performance.now();
  $('connection').textContent = next.error ? 'Controller stopped' : 'Companion connected';
  $('connection-dot').style.background = next.error ? '#c98253' : '#8ca477';
  const hardware = next.mode === 'hardware';
  const liveCamera = next.camera_mode === 'live';
  const hardwareTest = hardware || new URLSearchParams(location.search).get('view') === 'hardware';
  document.body.classList.toggle('hardware-test', hardwareTest);
  if(hardwareTest){
    document.querySelector('.intro h1').textContent='Robot hardware controls';
    document.querySelector('.intro p').textContent='Movement, person detection and speaker controls.';
    document.querySelector('.intro .eyebrow').textContent='RASPBERRY PI · HARDWARE TEST';
    document.querySelector('#robot h2').textContent='Movement, sensors & speaker';
  }
  const audio = next.audio;
  if(document.activeElement !== $('robot-volume')) $('robot-volume').value=Math.round(audio.volume*100);
  $('robot-volume-value').textContent=`${Math.round(audio.volume*100)}%`;
  $('test-robot-sound').disabled=!audio.available;
  $('robot-audio-status').textContent=audio.available ? 'Robot audio ready' : 'Audio unavailable: start with --sound and check the Pi output';
  $('mode').textContent = hardware ? 'Raspberry Pi · hardware' : 'Local simulation · no hardware';
  $('mode-tag').textContent = hardware ? '● HARDWARE WORKSPACE' : '● LOCAL SIMULATION';
  $('robot-mode').textContent = next.mode.toUpperCase();
  $('simulation-controls').hidden = hardware;
  $('camera-label').textContent = liveCamera ? 'LIVE CAMERA' : 'SIMULATED VIEW';
  for(const button of document.querySelectorAll('[data-robot="face"],[data-robot="person"],[data-robot="camera_fault"]')) button.hidden=liveCamera;
  $('focus-total').textContent = Math.round(next.today.seconds/60);
  $('session-total').textContent = next.today.sessions;
  $('task-total').textContent = next.today.completed_tasks;
  const r = next.robot;
  updateRobot(next);
  $('range').textContent = r.range_valid && r.distance != null ? `${r.distance.toFixed(2)} m` : 'Unavailable';
  $('left-wheel').textContent = `${Math.round(r.left*100)}%`;
  $('right-wheel').textContent = `${Math.round(r.right*100)}%`;
  $('safety-title').textContent = next.error ? 'Controller stopped' : r.inhibited ? 'Movement inhibited' : 'Safety monitor healthy';
  $('safety-reason').textContent = next.error || r.reason || 'Sensors healthy · motor commands enabled';
  $('safety-status').classList.toggle('ready', !r.inhibited);
  $('follow-button').textContent = r.follow ? 'Disable following' : 'Enable following';
  $('camera-target').textContent = !r.camera_valid ? '● Camera unavailable' : r.person ? '● Person detected' : '○ No person detected';
  const task = next.tasks.find(t=>t.id === next.active_task);
  $('working-task').textContent = task ? `${task.title} · ${task.project}` : 'Open focus · your robot will keep you company';
  const signature = JSON.stringify([next.tasks, next.active_task]);
  if (signature !== taskSignature) { renderTasks(); taskSignature = signature; }
  const hs = JSON.stringify(next.sessions);
  if (hs !== historySignature) { renderHistory(); historySignature = hs; }
  if (!$('settings-form').contains(document.activeElement)) {
    $('focus-minutes').value = +(next.focus_seconds/60).toFixed(3);
    $('break-minutes').value = +(next.break_seconds/60).toFixed(3);
  }
  drawCamera(); updateTimer();
}
function empty(title, copy) {
  const div = document.createElement('div'); div.className = 'empty';
  const strong = document.createElement('strong'); strong.textContent = title;
  div.append(strong, document.createTextNode(copy)); return div;
}
function renderTasks() {
  const list = $('task-list'); list.replaceChildren();
  $('task-count').textContent = `${state.tasks.filter(t=>!t.done).length} to do`;
  if (!state.tasks.length) list.append(empty('A fresh page, a clear mind.', 'Add your first task and give this session a purpose.'));
  for (const task of state.tasks) {
    const row = document.createElement('div'); row.className = `task-row${task.done?' done':''}${state.active_task===task.id?' selected':''}`;
    const check = document.createElement('input'); check.type = 'checkbox'; check.className = 'task-check'; check.checked = !!task.done; check.setAttribute('aria-label',`Complete ${task.title}`);
    check.addEventListener('change',()=>command('tasks',{action:'toggle',id:task.id}));
    const text = document.createElement('div'); text.className = 'task-text';
    const title = document.createElement('strong'); title.textContent = task.title;
    const project = document.createElement('small'); project.textContent = task.project;
    text.append(title, project);
    const select = document.createElement('button'); select.className = 'task-select'; select.textContent = state.active_task===task.id ? 'Focusing' : 'Focus';
    select.addEventListener('click',()=>command('tasks',{action:'select',id:task.id}));
    const remove = document.createElement('button'); remove.className = 'task-delete'; remove.textContent = '×'; remove.setAttribute('aria-label',`Delete ${task.title}`);
    remove.addEventListener('click',()=>command('tasks',{action:'delete',id:task.id}));
    row.append(check,text,select,remove); list.append(row);
  }
}
function renderHistory() {
  const list = $('history-list'); list.replaceChildren();
  if (!state.sessions.length) list.append(empty('Your progress will grow here.', 'Complete a focus session to start your story.'));
  for (const session of state.sessions) {
    const row = document.createElement('div'); row.className = 'history-row';
    const icon = document.createElement('span'); icon.textContent = '✓'; icon.className = 'tiny-spark';
    const title = document.createElement('strong'); title.textContent = session.task_title;
    const date = document.createElement('small'); date.textContent = new Date(session.finished_at).toLocaleString(undefined,{month:'short',day:'numeric',hour:'numeric',minute:'2-digit'});
    const duration = document.createElement('span'); duration.className = 'history-time'; duration.textContent = `${+(session.seconds/60).toFixed(1)} min focus`;
    row.append(icon,title,date,duration); list.append(row);
  }
}
function updateTimer() {
  if (!state) return;
  const active = ['focus','break'].includes(state.state);
  const mode = active ? state.state : selectedMode;
  const duration = active ? state.timer_seconds : mode === 'focus' ? state.focus_seconds : state.break_seconds;
  const seconds = active ? state.remaining - (state.paused ? 0 : (performance.now()-receivedAt)/1000) : duration;
  $('countdown').textContent = clock(seconds);
  $('timer-ring').style.setProperty('--progress',`${active ? Math.min(360,Math.max(0,1-seconds/duration)*360) : 0}deg`);
  $('timer-state').textContent = state.paused ? 'TAKING A PAUSE' : active ? mode === 'focus' ? 'YOUR ROBOT IS KEEPING TIME' : 'TIME TO STRETCH' : 'READY WHEN YOU ARE';
  $('timer-caption').textContent = state.paused ? 'We’ll pick up where you left off.' : mode === 'focus' ? 'I’ll keep time. You do your thing.' : 'Stretch, breathe, look away.';
  $('timer-main').textContent = active ? state.paused ? '▶   Resume session' : 'Ⅱ   Pause session' : mode === 'focus' ? '▶   Start focus' : '▶   Start break';
  $('focus-tab').classList.toggle('selected',mode==='focus');
  $('break-tab').classList.toggle('selected',mode==='break');
}
function drawCamera() {}
$('timer-main').addEventListener('click',()=>{
  if (!state) return;
  const active = ['focus','break'].includes(state.state);
  command('timer',{action:active ? state.paused ? 'resume' : 'pause' : selectedMode==='focus' ? 'start' : 'break'});
});
$('timer-reset').addEventListener('click',()=>command('timer',{action:'reset'}));
for (const mode of ['focus','break']) $(`${mode}-tab`).addEventListener('click',()=>{
  if (state && ['focus','break'].includes(state.state)) return message('Reset the current session before switching modes.');
  selectedMode=mode; updateTimer();
});
$('task-form').addEventListener('submit',async e=>{
  e.preventDefault();
  if(await command('tasks',{title:$('task-title').value,project:$('task-project').value})) $('task-title').value='';
});
$('settings-form').addEventListener('submit',async e=>{
  e.preventDefault();
  if(await command('settings',{focus_seconds:Number($('focus-minutes').value)*60,break_seconds:Number($('break-minutes').value)*60})) message('Durations saved for your next session.');
});
for(const button of document.querySelectorAll('[data-robot]')) button.addEventListener('click',()=>command('robot',{action:button.dataset.robot}));
for(const link of document.querySelectorAll('.nav-link')) link.addEventListener('click',()=>{document.querySelector('.nav-link.active')?.classList.remove('active');link.classList.add('active');});
async function poll() {
  try {
    const response = await timedFetch('/api/state',{},3500);
    if(response.status===401){
      connectionStatus(false,'Pair your phone');
      $('connection').textContent='Pairing required';
      if(!$('pair-dialog').open){$('pair-dialog').showModal();$('pair-code').focus();}
      setTimeout(poll,2000);return;
    }
    if(!response.ok) throw new Error('Connection failed');
    if(!busy) accept(await response.json());
  } catch {
    connectionStatus(false,'Disconnected');
    $('connection').textContent='Companion disconnected';
    $('connection-dot').style.background='#c98253';
    $('safety-title').textContent='Connection lost';
    $('safety-reason').textContent='Controls unavailable. Reconnecting…';
    $('timer-main').disabled=true;
    setTimeout(poll,2000); return;
  }
  $('timer-main').disabled=false;
  setTimeout(poll,700);
}
setInterval(updateTimer,250);
poll();

function renderSensors(id, values, label) {
  const list = $(id); list.replaceChildren();
  if (!Object.keys(values).length) {
    const empty = document.createElement('span'); empty.className='sensor-empty';empty.textContent='Not configured';list.append(empty);return;
  }
  for (const [name, value] of Object.entries(values)) {
    const chip = document.createElement('span'); chip.className=`sensor-chip${value!==false?' fault':''}`;
    chip.textContent=`${name.replaceAll('_',' ')} · ${value===false?'clear':value===true?label:'invalid'}`;
    list.append(chip);
  }
}
function updateRobot(next) {
  const a = next.attention, r = next.robot;
  const titles = {standby:'Here when you need me.',visible:'Your face is in view.',not_visible:'Lost sight of your face.',away:'Stepped away?',unknown:'I can’t see reliably.',paused:'Taking a pause with you.',snoozed:'A little quiet time.',off:'Check-ins are off.'};
  $('attention-status').textContent=a.status.replaceAll('_',' ').toUpperCase();
  $('attention-title').textContent=titles[a.status] || 'Checking in…';
  $('attention-message').textContent=a.message;
  $('attention-missing').textContent=`${Math.floor(a.missing_seconds)}s`;
  $('nudge-count').textContent=a.nudges;
  $('attention-grace').textContent=`${a.grace_seconds}s`;
  $('attention-orb').classList.toggle('missing',['not_visible','away','unknown'].includes(a.status));
  $('coach-toggle').textContent=a.enabled?'Turn check-ins off':'Turn check-ins on';
  $('water-toggle').textContent=next.water_enabled?'Enabled · turn off':'Enable';
  $('autonomy-toggle').textContent=next.autonomy.enabled?'Auto facing on · turn off':'Enable auto facing';
  $('autonomy-reason').textContent=next.autonomy.reason;
  $('face-me').disabled=r.inhibited || !!next.error;
  $('session-summary').textContent=`${next.today.sessions} sessions today`;
  $('companion-state').textContent=`ROBOT · ${next.state.toUpperCase()}`;
  $('bot-face').classList.toggle('resting',next.state==='sleeping');
  $('bot-face').classList.toggle('alert',a.missing_seconds>=a.grace_seconds || r.inhibited && !!next.error);
  const speech = {sleeping:'Resting my eyes. Wake me when you’re ready.',greeting:'Hello! Let’s get settled at your desk.',idle:'Ready to roll, or ready to focus. You choose.',focus:'I’ve got the timer. Let’s take this one session at a time.',break:'Break time! Stretch your shoulders and rest your eyes.',celebration:'You did it! A little celebration for your progress.'};
  const recent = next.events[0];
  $('robot-speech').textContent=recent && Date.now()/1000-recent.at<18 ? recent.message : speech[next.state];
  $('robot-rest').dataset.robot=next.state==='sleeping'?'wake':'sleep';
  $('robot-rest').textContent=next.state==='sleeping'?'Wake up':'Rest mode';
  $('hardware-note').textContent=next.mode==='simulation' ? `${next.camera_mode==='live'?'Live camera; simulated wheels and sensors.':'Simulated robot. No physical outputs are connected.'} Automatic cues use bounded turns, never desk roaming.` : 'Hardware connected. IR, cliff sensors, range checks, and the safety latch stay active while driving.';
  $('drive-speed').max=Math.round(r.drive_limit*100);
  $('drive-speed').min=Math.min(5,Math.round(r.drive_limit*100));
  if(Number($('drive-speed').value)>r.drive_limit*100) $('drive-speed').value=Math.floor(r.drive_limit*100);
  $('speed-value').textContent=`${$('drive-speed').value}%`;
  for(const button of document.querySelectorAll('[data-drive]')) button.disabled=!connected || r.inhibited || !!next.error || button.dataset.drive==='down' && !r.reverse_allowed;
  if(r.inhibited && driving) endDrive();
  if(driving && next.drive_epoch!==driveLeaseEpoch) endDrive();
  renderSensors('cliff-sensors',r.edges,'edge');renderSensors('ir-sensors',r.ir,'obstacle');
  const sig=JSON.stringify(next.events);
  if(sig!==eventSignature){
    $('event-list').replaceChildren();
    if(!next.events.length) $('event-list').append(empty('Your companion is ready.', 'Greetings, check-ins, and break reminders will appear here.'));
    for(const event of next.events.slice(0,12)){
      const row=document.createElement('div');row.className='event-row';
      const icon=document.createElement('span');icon.textContent={attention:'◉',safety:'!',reaction:'✳',focus:'◷',wellbeing:'◇',companion:'⌘'}[event.kind]||'·';
      const message=document.createElement('p');message.textContent=event.message;
      const stamp=document.createElement('small');stamp.textContent=new Date(event.at*1000).toLocaleTimeString(undefined,{hour:'2-digit',minute:'2-digit'});
      row.append(icon,message,stamp);$('event-list').append(row);
    }
    eventSignature=sig;
  }
  if(lastEventId!==null && recent && recent.id>lastEventId && ['attention','wellbeing','companion'].includes(recent.kind)) chime();
  lastEventId=recent?.id || 0;
}
$('coach-toggle').addEventListener('click',()=>command('coach',{action:'toggle'}));
$('coach-snooze').addEventListener('click',()=>command('coach',{action:'snooze'}));
$('water-toggle').addEventListener('click',()=>command('coach',{action:'water'}));
$('autonomy-toggle').addEventListener('click',()=>command('autonomy',{action:'toggle'}));
$('face-me').addEventListener('click',()=>command('autonomy',{action:'face'}));
$('park-robot').addEventListener('click',()=>command('autonomy',{action:'park'}));
$('robot-volume').addEventListener('input',()=>{
  $('robot-volume-value').textContent=`${$('robot-volume').value}%`;
});
$('robot-volume').addEventListener('change',()=>command('audio',{action:'volume',volume:Number($('robot-volume').value)/100}));
$('test-robot-sound').addEventListener('click',async()=>{
  if(await command('audio',{action:'test'})) message('Test beep sent to the robot speaker.');
});
function chime(){
  if(!$('browser-sound').checked || !audioContext) return;
  const now=audioContext.currentTime;
  for(const [offset,frequency] of [[0,659],[.15,880]]){
    const oscillator=audioContext.createOscillator(),gain=audioContext.createGain();
    oscillator.frequency.value=frequency;gain.gain.setValueAtTime(0,now+offset);gain.gain.linearRampToValueAtTime(.08,now+offset+.02);gain.gain.exponentialRampToValueAtTime(.001,now+offset+.14);
    oscillator.connect(gain);gain.connect(audioContext.destination);oscillator.start(now+offset);oscillator.stop(now+offset+.15);
  }
}
$('browser-sound').addEventListener('change',()=>{
  if($('browser-sound').checked){const Audio=window.AudioContext || window.webkitAudioContext;if(Audio){audioContext ||= new Audio();audioContext.resume();chime();}}
});

// Renewable manual leases. Every stop has a newer sequence than its renewals.
// randomUUID is unavailable on ordinary HTTP Wi-Fi origins in mobile browsers.
const driveClient=typeof crypto.randomUUID==='function' ? crypto.randomUUID() : Array.from(crypto.getRandomValues(new Uint32Array(4)),n=>n.toString(16).padStart(8,'0')).join('');
let driveSequence=0, driving=null, driveInterval=null, keyboardDrive=null, driveLeaseEpoch=null;
async function sendDrive(direction){
  if(!state) return;
  const sequence=++driveSequence;
  try{
    const response=await timedFetch('/api/drive',{method:'POST',keepalive:direction==='stop',headers:{'Content-Type':'application/json','X-Control-Token':state.token},body:JSON.stringify({client:driveClient,sequence,direction,epoch:driveLeaseEpoch || state.drive_epoch,speed:Number($('drive-speed').value)/100})},1800);
    const next=await response.json();
    if(!response.ok) throw new Error(next.error || 'Drive command failed.');
    if(sequence===driveSequence) accept(next);
  }catch(error){
    if(sequence===driveSequence && driving){endDrive();message(error.message);}
  }
}
function beginDrive(direction,button){
  if(!connected || !state || state.robot.inhibited || driving===direction) return;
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
$('drive-speed').addEventListener('input',()=>{$('speed-value').textContent=`${$('drive-speed').value}%`;});
const driveKeys={ArrowUp:'up',ArrowDown:'down',ArrowLeft:'left',ArrowRight:'right'};
document.addEventListener('keydown',event=>{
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

for(const button of document.querySelectorAll('.mobile-nav [data-mobile-view]')){
  button.addEventListener('click',()=>{
    endDrive();
    document.body.dataset.mobileView=button.dataset.mobileView;
    document.querySelectorAll('.mobile-nav button').forEach(tab=>tab.setAttribute('aria-pressed',String(tab===button)));
    window.scrollTo({top:0,behavior:'auto'});
  });
}
$('pair-dialog').addEventListener('cancel',event=>event.preventDefault());
$('pair-form').addEventListener('submit',async event=>{
  event.preventDefault();
  const button=$('pair-form').querySelector('button');button.disabled=true;$('pair-error').textContent='';
  try{
    const response=await timedFetch('/api/pair',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({code:$('pair-code').value.trim()})});
    const result=await response.json();if(!response.ok)throw new Error(result.error);
    $('pair-code').value='';$('pair-dialog').close();
    const stateResponse=await timedFetch('/api/state');if(!stateResponse.ok)throw new Error('Pairing expired. Try again.');
    accept(await stateResponse.json());
  }catch(error){$('pair-error').textContent=error.message || 'Could not connect. Check Wi-Fi and retry.';}
  finally{button.disabled=false;}
});
document.querySelectorAll('[data-drive]').forEach(button=>button.disabled=true);
