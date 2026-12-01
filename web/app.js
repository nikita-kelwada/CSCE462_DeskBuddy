'use strict';
let timerSettingsDirty=false;
const $ = id => document.getElementById(id);
let state=null,receivedAt=0,busy=false,selectedMode='focus',connected=false,currentView='desk';
let rewardSignature='';
let taskSignature='',historySignature='',eventSignature='',lastEventId=null,audioContext=null,noticeTimer;
let lofiUrl='',lofiFetchPending=false,lofiRetryAfter=0,lofiEnabled=localStorage.getItem('deskbuddy-lofi-enabled')!=='false';
function startLofiFromGesture(){
  if(!lofiEnabled)return;
  const audio=$('lofi-audio');
  if(!audio.src){$('lofi-status').textContent='Lo-fi is loading. Music will start when the stream is ready.';refreshLofi(true);return;}
  audio.muted=false;audio.volume=.18;
  audio.play().then(()=>$('lofi-start').hidden=true).catch(error=>{
    $('lofi-status').textContent=error.name==='NotAllowedError'?'Your browser blocked auto-play. Tap “Start music” here to hear lo-fi.':'Could not start the lo-fi stream. Tap to retry.';
    $('lofi-start').hidden=false;
  });
}
function syncLofi(){
  const audio=$('lofi-audio'),focused=state?.state==='focus'&&!state.paused,shouldPlay=lofiEnabled&&focused;
  if(!shouldPlay){audio.pause();$('lofi-start').hidden=true;return;}
  audio.muted=false;audio.volume=.18;
  if(!audio.src&&lofiUrl)audio.src=lofiUrl;
  audio.play().then(()=>$('lofi-start').hidden=true).catch(error=>{
    $('lofi-status').textContent=error.name==='NotAllowedError'?'Your browser blocked auto-play. Tap “Start music” here to hear lo-fi.':'Could not start the lo-fi stream. Tap to retry.';
    $('lofi-start').hidden=false;
  });
}
async function refreshLofi(force=false){
  if(lofiFetchPending||(!force&&Date.now()<lofiRetryAfter))return;
  lofiFetchPending=true;lofiRetryAfter=Date.now()+15000;
  try{
    const response=await timedFetch('/api/lofi-stream');
    if(response.status===401){$('lofi-status').textContent='Pair DeskBuddy to enable lo-fi during focus.';return;}
    if(!response.ok)throw new Error();
    const result=await response.json();lofiUrl=result.url;
    if(!$('lofi-audio').src||$('lofi-audio').paused)$('lofi-audio').src=lofiUrl;
    $('lofi-status').textContent=lofiEnabled?'Lo-fi is ready. Music plays during focus and pauses during breaks.':'Lo-fi is off.';
    if(state?.state==='focus'&&!state.paused)syncLofi();
  }catch{$('lofi-status').textContent='Lo-fi stream is unavailable right now. Retrying shortly.';}
  finally{lofiFetchPending=false;}
}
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
  syncLofi();
  if(!lofiUrl)refreshLofi();
  const hardware=next.mode==='hardware',liveCamera=next.camera_mode==='live',r=next.robot;
  $('ack-button').hidden=!next.alert&&!next.focus_pending;
  const ackLabel=next.focus_pending?`Start focus round ${next.cycle+1}`:next.break_running?'Acknowledge break':'Start break';
  if($('ack-button').textContent!==ackLabel)$('ack-button').textContent=ackLabel;
  $('mode-tag').textContent=hardware?'HARDWARE':'SIMULATION';$('robot-mode').textContent=hardware?'HARDWARE':'SIMULATION';
  $('mode').textContent=hardware?'Raspberry Pi hardware':liveCamera?'Live detection · simulated wheels':'Simulation';
  $('simulation-controls').hidden=hardware;
  for(const b of document.querySelectorAll('[data-robot="phone"],[data-robot="face"],[data-robot="person"],[data-robot="camera_fault"],[data-robot^="target_"]'))b.hidden=liveCamera;
  $('range').textContent=r.range_valid&&r.distance!=null?`${r.distance.toFixed(2)} m`:'Unavailable';
  $('left-wheel').textContent=`${Math.round(r.left*100)}%`;$('right-wheel').textContent=`${Math.round(r.right*100)}%`;
  if(document.activeElement!==$('wheel-speed')){const level=r.wheel_speed_level??1;$('wheel-speed').value=level;$('wheel-speed-value').textContent=`Level ${level} · ${Math.round((r.wheel_speed_limit??0.52)*100)}%`;$('wheel-speed').setAttribute('aria-valuetext',`Level ${level}, ${Math.round((r.wheel_speed_limit??0.52)*100)} percent wheel power`);}
  $('safety-title').textContent=next.error?'Controller stopped':r.inhibited?'Movement locked':'Controls enabled';
  $('safety-reason').textContent=next.error||r.reason||'Safety sensors healthy.';
  $('safety-status').classList.toggle('ready',!r.inhibited&&!next.error);
  $('moving-tag').hidden=!r.moving;
  $('follow-button').textContent=r.follow?'● Follow person: ON':'Follow person: OFF';$('follow-button').setAttribute('aria-pressed',String(r.follow));
  $('camera-target').textContent=!r.camera_valid?'Detection unavailable':r.person?'Person detected':'No person detected';
  $('hardware-note').textContent=hardware?'Real motor outputs. Sensor faults lock all movement.':'Simulated wheels and sensors. No physical outputs.';
  for(const b of document.querySelectorAll('[data-drive]'))b.disabled=!connected||r.inhibited||!!next.error||b.dataset.drive==='down'&&!r.reverse_allowed;
  $('face-me').disabled=r.inhibited||!!next.error;
  if(driving&&(r.inhibited||next.drive_epoch!==driveLeaseEpoch))endDrive();
  renderSensors('cliff-sensors',r.edges,'edge');
  const rewards=JSON.stringify(next.rewards);if(rewards!==rewardSignature){rewardSignature=rewards;renderRewards();}
  $('focus-total').textContent=Math.round(next.today.seconds/60);$('session-total').textContent=next.today.sessions;$('task-total').textContent=next.today.completed_tasks;
  const selected=next.tasks.find(t=>t.id===next.active_task);
  $('working-task').textContent=selected?selected.title:'Open focus';
  const signature=JSON.stringify([next.tasks,next.active_task]);if(signature!==taskSignature){taskSignature=signature;renderTasks();}
  const history=JSON.stringify(next.sessions);if(history!==historySignature){historySignature=history;renderHistory();}
  if(!$('settings-form').contains(document.activeElement)){
    if(!timerSettingsDirty){
      for(const kind of ['focus','break']){
        const seconds=next[`${kind}_seconds`],unit=seconds%60===0?60:1;
        $(`${kind}-unit`).value=String(unit);$(`${kind}-duration`).max=7200/unit;$(`${kind}-duration`).value=seconds/unit;
      }
      $('focus-repeats').value=next.focus_repeats||1;
      $('study-plan-mode').value=next.focus_goal_seconds?'goal':'cycles';
      $('study-goal-hours').value=(next.focus_goal_seconds||18000)/3600;
    }
  }
  updateStudyPreview();
  const audio=next.audio;
  if(document.activeElement!==$('robot-volume'))$('robot-volume').value=Math.round(audio.volume*100);
  $('robot-volume-value').textContent=`${Math.round(audio.volume*100)}%`;
  $('test-robot-sound').disabled=!audio.available;
  $('robot-audio-status').textContent=audio.available?'Speaker ready':'Speaker unavailable. Check the robot audio output.';
  const phone=next.phone_coach;
  $('phone-status').textContent=phone.status.replaceAll('_',' ').toUpperCase();
  $('phone-message').textContent=phone.message;
  if(phone.response_seconds>0)$('phone-message').textContent+=` Response time: ${Math.ceil(phone.response_seconds)}s.`;
  else if(phone.quiet_seconds>0)$('phone-message').textContent+=` Reminders quiet for ${Math.ceil(phone.quiet_seconds)}s; detection stays active.`;
  else if(phone.followup_remaining>0)$('phone-message').textContent+=` Follow-up in ${Math.ceil(phone.followup_remaining)}s if detection continues.`;
  if(liveCamera&&r.phone_detection){
    const detection=r.phone_detection;
    const scores=detection.available?` ${detection.model||'Phone detector'}. People: ${detection.people}; phones: ${detection.phones}; best phone score: ${Math.round(detection.peak_score*100)}% (threshold ${Math.round(detection.threshold*100)}%).${detection.closeup?' Close-up scan used.':''}`:'';
    $('phone-message').textContent+=` ${detection.message}${scores}`;
  }
  $('phone-observed').textContent=`${Math.floor(Math.min(phone.observed_seconds,phone.grace_seconds))}s / ${phone.grace_seconds}s`;
  $('phone-nudges').textContent=phone.nudges;$('phone-motion').textContent=phone.motion;
  $('phone-toggle').textContent=phone.enabled?'Disable phone reminders':'Enable phone reminders';
  $('phone-toggle').setAttribute('aria-pressed',String(phone.enabled));
  $('phone-approach').textContent=phone.allow_approach?'Disable':'Enable';
  $('phone-approach').setAttribute('aria-pressed',String(phone.allow_approach));
  $('phone-snooze').disabled=!phone.enabled;
  const attention=next.attention;
  const attentionStatus=!attention.enabled?'off':next.state!=='focus'?'standby':next.paused?'paused':attention.snooze_seconds>0?'snoozed':attention.status==='off'?'standby':attention.status;
  const titles={standby:'Focus session inactive',visible:'Face in view',not_visible:'Face out of view',away:'Person out of view',unknown:'Detection unavailable',paused:'Focus paused',snoozed:'Reminders snoozed',off:'Reminders disabled'};
  $('attention-status').textContent=attentionStatus.replaceAll('_',' ').toUpperCase();$('attention-title').textContent=titles[attentionStatus]||'Checking presence';
  $('attention-message').textContent=attentionStatus===attention.status?attention.message:attentionStatus==='standby'?'Reminders are available during focus sessions.':titles[attentionStatus];$('attention-missing').textContent=`${Math.floor(attention.missing_seconds)}s`;
  if(attention.suppressed_by_phone){$('attention-status').textContent='SUSPENDED';$('attention-title').textContent='Phone-use reminders enabled';$('attention-message').textContent='Face visibility reminders resume when phone-use reminders are disabled.';}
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
function avatarPreview(avatar){
  const preview=element('span','','avatar-preview');
  preview.setAttribute('role','img');preview.setAttribute('aria-label',`${avatar.name} cat idle animation`);
  preview.style.backgroundImage=`url("${avatar.preview}")`;
  preview.style.setProperty('--sprite-width',`${avatar.frames*64}px`);
  preview.style.setProperty('--sprite-end',`${-avatar.frames*64}px`);
  preview.style.setProperty('--sprite-frames',avatar.frames);
  preview.style.setProperty('--sprite-duration',`${avatar.frames/8}s`);
  return preview;
}
function renderRewards(){
  const rewards=state.rewards, equipped=rewards.avatars.find(a=>a.equipped);
  $('companion-xp').textContent=$('shop-xp').textContent=`${rewards.balance} XP`;
  $('companion-name').textContent=equipped.name;
  $('companion-preview').replaceChildren(avatarPreview(equipped));
  const grid=$('avatar-grid');grid.replaceChildren();
  for(const avatar of rewards.avatars){
    const card=element('article','',`panel avatar-card${avatar.equipped?' equipped':''}`);
    card.dataset.avatar=avatar.id;
    card.append(avatarPreview(avatar),element('h2',avatar.name),element('p',avatar.owned?(avatar.price?'Owned':'Free'):'25 XP','avatar-price'));
    if(avatar.equipped){
      card.append(element('span','Equipped','count-pill equipped-label'));
    }else{
      const button=element('button',avatar.owned?'Equip':'Buy · 25 XP','small-button');
      button.type='button';button.dataset.avatarAction=avatar.owned?'equip':'buy';
      button.disabled=!avatar.owned&&rewards.balance<avatar.price;
      button.setAttribute('aria-label',`${avatar.owned?'Equip':'Buy'} ${avatar.name}`);
      button.addEventListener('click',()=>command('avatars',{action:avatar.owned?'equip':'buy',avatar:avatar.id}));
      card.append(button);
      if(!avatar.owned&&button.disabled)card.append(element('small',`${avatar.price-rewards.balance} more XP needed`,'avatar-needed'));
    }
    grid.append(card);
  }
}
$('open-shop').addEventListener('click',()=>setView('shop'));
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
// Compact duration labels for the read-only timer summary.
const minutesText=seconds=>{seconds=Math.round(seconds);const m=Math.floor(seconds/60),s=seconds%60;return m&&s?`${m} min ${s} s`:m?`${m} min`:`${s} s`;};
function durationText(seconds){
  if(seconds<60)return `${Math.ceil(seconds)}s`;
  const minutes=Math.ceil(seconds/60),hours=Math.floor(minutes/60),rest=minutes%60;
  return hours?`${hours}h${rest?` ${rest}m`:''}`:`${minutes} min`;
}
function settingsValues(){
  return Object.fromEntries(['focus','break'].map(kind=>[`${kind}_seconds`,Number($(`${kind}-duration`).value)*Number($(`${kind}-unit`).value)]));
}
function updateStudyPreview(){
  const goal=$('study-plan-mode').value==='goal',values=settingsValues(),length=values.focus_seconds+values.break_seconds;
  $('study-goal-field').hidden=!goal;$('study-goal-hours').disabled=!goal;$('focus-repeats').readOnly=goal;
  if(goal&&length>0)$('focus-repeats').value=Math.ceil(Number($('study-goal-hours').value)*3600/length);
  const cycles=Number($('focus-repeats').value);
  const text=Number.isInteger(cycles)&&cycles>=1&&cycles<=100&&length>0
    ?`${cycles} ${cycles===1?'cycle':'cycles'} · ${durationText(cycles*length)} of focus + breaks${goal?' (whole cycles to cover your goal)':''}`
    :'Choose valid lengths and a plan of 1–100 cycles.';
  if($('study-plan-summary').textContent!==text)$('study-plan-summary').textContent=text;
}
function openTimerSettings(){
  updateStudyPreview();$('timer-settings-dialog').showModal();
}
function roundsText(){return state.cycles>1?` ${state.cycle} of ${state.cycles}`:'';}
function updateTimer(){
  if(!state)return;
  const timing=['focus','break'].includes(state.state),celebrating=state.state==='celebration'&&state.cycle>0;
  const active=timing||celebrating,mode=timing?state.state:selectedMode;
  const total=timing?state.timer_seconds:mode==='focus'?state.focus_seconds:state.break_seconds;
  const waiting=(state.break_pending&&!state.break_running)||state.focus_pending;
  const remaining=celebrating?0:timing?state.remaining-(state.paused||waiting?0:(performance.now()-receivedAt)/1000):total;
  $('countdown').textContent=clock(remaining);$('timer-progress').style.width=`${timing&&total?Math.min(100,Math.max(0,1-remaining/total)*100):0}%`;
  $('timer-state').textContent=celebrating?'CELEBRATING':state.paused?'PAUSED':timing?mode.toUpperCase():'READY';
  $('timer-caption').textContent=state.break_pending?(state.break_running?'Break is counting down. Tap once to acknowledge it and send the robot back.':'Focus done! Tap the robot once (or press Start break) to start your break.'):state.focus_pending?`Break over. Tap the robot once (or press Start focus round ${state.cycle+1}) to lock back in.`:celebrating?'A little celebration before the next step.':state.paused?'Session paused.':timing?mode==='focus'?`Focus${state.cycles>1?' round':' session'}${roundsText()} active.`:`Break${roundsText()} active.`
    :`Focus ${minutesText(state.focus_seconds)} · Break ${minutesText(state.break_seconds)}`;
  const button=$('timer-main'),icon=element('span','',`pixel-icon ${timing&&!state.paused?'icon-pause':'icon-play'}`);icon.setAttribute('aria-hidden','true');
  const label=celebrating?'Celebrating…':state.break_pending?(state.break_running?'Acknowledge break':'Start break'):state.focus_pending?`Start round ${state.cycle+1}`
    :timing?state.paused?'Resume':'Pause':mode==='focus'?'Start focus':'Start break';
  button.disabled=celebrating;
  if(button.dataset.label!==label){button.replaceChildren(icon,document.createTextNode(label));button.dataset.label=label;}
  $('focus-tab').classList.toggle('selected',mode==='focus');$('break-tab').classList.toggle('selected',mode==='break');
  const cycles=active?state.cycles:state.focus_repeats,focus=active?state.cycle_focus_seconds:state.focus_seconds,rest=active?state.cycle_break_seconds:state.break_seconds;
  const progress=active?`Cycle ${state.cycle} of ${cycles} · ${durationText(cycles*(focus+rest))} planned`:`${cycles} ${cycles===1?'cycle':'cycles'} · ${durationText(cycles*(focus+rest))} of focus + breaks`;
  if($('study-progress').textContent!==progress)$('study-progress').textContent=progress;
}
$('timer-main').addEventListener('click',()=>{if(!state)return;
  if(state.focus_pending||state.state==='focus'&&state.paused||!['focus','break'].includes(state.state)&&selectedMode==='focus')startLofiFromGesture();
  if(state.break_pending||state.focus_pending)return command('robot',{action:'acknowledge'});   // same as a tap
  const active=['focus','break'].includes(state.state);command('timer',{action:active?state.paused?'resume':'pause':selectedMode==='focus'?'start':'break'});});
$('timer-settings-open').addEventListener('click',openTimerSettings);
$('timer-settings-close').addEventListener('click',()=>$('timer-settings-dialog').close());
$('timer-reset').addEventListener('click',()=>command('timer',{action:'reset'}));
for(const mode of ['focus','break'])$(`${mode}-tab`).addEventListener('click',()=>{if(state&&(['focus','break'].includes(state.state)||state.state==='celebration'))return message('Reset the current session before switching.');selectedMode=mode;updateTimer();});
$('task-form').addEventListener('submit',async e=>{e.preventDefault();if(await command('tasks',{title:$('task-title').value,project:$('task-project').value}))$('task-title').value='';});
$('edit-task-form').addEventListener('submit',async e=>{e.preventDefault();if(await command('tasks',{action:'edit',id:Number($('edit-task-id').value),title:$('edit-task-title').value,project:$('edit-task-project').value}))$('edit-task-dialog').close();});
for(const id of ['edit-task-close','edit-task-cancel'])$(id).addEventListener('click',()=>$('edit-task-dialog').close());
$('settings-form').addEventListener('input',()=>{timerSettingsDirty=true;updateStudyPreview();});
$('study-plan-mode').addEventListener('change',()=>{timerSettingsDirty=true;updateStudyPreview();});
for(const kind of ['focus','break'])$(`${kind}-unit`).addEventListener('change',()=>{
  timerSettingsDirty=true;$(`${kind}-duration`).max=7200/Number($(`${kind}-unit`).value);updateStudyPreview();
});
$('settings-form').addEventListener('submit',async e=>{
  e.preventDefault();updateStudyPreview();
  const values=settingsValues(),repeats=Number($('focus-repeats').value);
  if(!Number.isInteger(repeats)||repeats<1||repeats>100)return message('Choose a plan of 1–100 cycles.',true);
  values.focus_repeats=repeats;
  values.focus_goal_seconds=$('study-plan-mode').value==='goal'?Number($('study-goal-hours').value)*3600:0;
  if(await command('settings',values)){
    timerSettingsDirty=false;accept(state);$('timer-settings-dialog').close();
    message(`Saved: ${repeats} ${repeats===1?'cycle':'cycles'} of focus + break. Changes apply to your next plan.`);
  }
});
for(const b of document.querySelectorAll('[data-robot]'))b.addEventListener('click',async()=>{const ok=await command('robot',{action:b.dataset.robot});if(ok&&b.dataset.robot==='reset')b.blur();});
$('face-me').addEventListener('click',()=>command('autonomy',{action:'face'}));$('park-robot').addEventListener('click',()=>command('autonomy',{action:'park'}));
$('autonomy-toggle').addEventListener('click',()=>command('autonomy',{action:'toggle'}));
$('coach-toggle').addEventListener('click',()=>command('coach',{action:'toggle'}));$('coach-snooze').addEventListener('click',()=>command('coach',{action:'snooze'}));$('water-toggle').addEventListener('click',()=>command('coach',{action:'water'}));
$('robot-volume').addEventListener('input',()=>$('robot-volume-value').textContent=`${$('robot-volume').value}%`);
$('robot-volume').addEventListener('change',()=>command('audio',{action:'volume',volume:Number($('robot-volume').value)/100}));
$('mute-robot').addEventListener('click',()=>command('audio',{action:'volume',volume:0}));
$('test-robot-sound').addEventListener('click',async()=>{if(await command('audio',{action:'test'}))message('Test beep sent to the robot speaker.');});
function chime(){
  if(!$('browser-sound').checked||!audioContext)return;const now=audioContext.currentTime;
  for(const [offset,frequency]of [[0,659],[.15,880]]){const oscillator=audioContext.createOscillator(),gain=audioContext.createGain();oscillator.frequency.value=frequency;gain.gain.setValueAtTime(0,now+offset);gain.gain.linearRampToValueAtTime(.08,now+offset+.02);gain.gain.exponentialRampToValueAtTime(.001,now+offset+.14);oscillator.connect(gain);gain.connect(audioContext.destination);oscillator.start(now+offset);oscillator.stop(now+offset+.15);}
}
$('browser-sound').addEventListener('change',()=>{if($('browser-sound').checked){const Audio=window.AudioContext||window.webkitAudioContext;if(Audio){audioContext||=new Audio();audioContext.resume();chime();}}});
$('lofi-enabled').checked=lofiEnabled;
$('lofi-enabled').addEventListener('change',()=>{
  lofiEnabled=$('lofi-enabled').checked;localStorage.setItem('deskbuddy-lofi-enabled',String(lofiEnabled));
  if(!lofiEnabled)$('lofi-start').hidden=true;
  $('lofi-status').textContent=lofiEnabled?'On by default. Music pauses during breaks.':'Lo-fi is off.';
  if(lofiEnabled&&!lofiUrl)refreshLofi(true);syncLofi();
});
$('lofi-start').addEventListener('click',startLofiFromGesture);
$('lofi-audio').volume=.18;
$('lofi-audio').addEventListener('waiting',()=>{if(lofiEnabled&&state?.state==='focus'&&!state.paused)$('lofi-status').textContent='Buffering Lilo-Fi…';});
$('lofi-audio').addEventListener('playing',()=>{$('lofi-status').textContent='Lilo-Fi is playing during focus.';$('lofi-start').hidden=true;});
$('lofi-audio').addEventListener('stalled',()=>{if(lofiEnabled)$('lofi-status').textContent='Lilo-Fi stream stalled. Trying to reconnect…';});
$('lofi-audio').addEventListener('error',()=>{if(lofiEnabled){lofiUrl='';refreshLofi(true);}});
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
  if(event.target.closest('input,textarea,select,summary,[contenteditable="true"]') || event.ctrlKey || event.metaKey || event.altKey) return;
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
$('wheel-speed').addEventListener('input',()=>{
  const level=Number($('wheel-speed').value),power=50+2*level;
  $('wheel-speed-value').textContent=`Level ${level} · ${power}%`;
  $('wheel-speed').setAttribute('aria-valuetext',`Level ${level}, ${power} percent wheel power`);
});
$('wheel-speed').addEventListener('change',async()=>{
  const saved=await command('movement',{wheel_speed_level:Number($('wheel-speed').value)});
  if(!saved&&state){const level=state.robot.wheel_speed_level??1,power=Math.round((state.robot.wheel_speed_limit??0.52)*100);$('wheel-speed').value=level;$('wheel-speed-value').textContent=`Level ${level} · ${power}%`;}
});
window.addEventListener('offline',()=>connectionStatus(false,'Disconnected'));
window.addEventListener('resize',endDrive);

function setView(view){
  if(!['desk','robot','settings','shop'].includes(view))return;
  endDrive();   // stops hand-driving if a drive button was held; switching tabs changes nothing else
  currentView=view;document.body.dataset.view=view;
  for(const name of ['desk','robot','settings','shop'])$(`${name}-view`).hidden=name!==view;
  for(const b of document.querySelectorAll('.view-tabs [data-view]'))b.setAttribute('aria-pressed',String(b.dataset.view===view));
  window.scrollTo({top:0,behavior:'instant'});
}
for(const b of document.querySelectorAll('.view-tabs [data-view]'))b.addEventListener('click',()=>setView(b.dataset.view));
$('pair-dialog').addEventListener('cancel',e=>e.preventDefault());
$('pair-form').addEventListener('submit',async e=>{
  e.preventDefault();lofiGesture=true;const b=e.submitter;b.disabled=true;$('pair-error').textContent='';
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

$('phone-toggle').addEventListener('click',()=>command('phone-coach',{action:'toggle'}));
$('phone-approach').addEventListener('click',()=>command('phone-coach',{action:'approach'}));
$('phone-snooze').addEventListener('click',()=>command('phone-coach',{action:'snooze'}));
