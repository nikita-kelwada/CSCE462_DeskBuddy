'use strict';
const $ = id => document.getElementById(id);
const feed = $('camera-feed');
let lastEvents = '';

feed.addEventListener('load', () => { $('camera-status').textContent = 'Live camera connected.'; });
feed.addEventListener('error', () => {
  $('camera-status').textContent = 'Waiting for a camera frame. If prompted, pair with DeskBuddy first.';
});

function refreshFrame(){ feed.src = `/api/camera.jpg?t=${Date.now()}`; }

function renderEvents(events){
  const signature = JSON.stringify(events);
  if(signature === lastEvents) return;
  lastEvents = signature;
  const list = $('camera-log');
  list.replaceChildren();
  if(!events.length){
    const empty = document.createElement('li');
    empty.textContent = 'No person or phone events yet.';
    list.append(empty);
    return;
  }
  for(const event of [...events].reverse()){
    const row = document.createElement('li'), time = document.createElement('time');
    time.dateTime = new Date(event.at * 1000).toISOString();
    time.textContent = new Date(event.at * 1000).toLocaleTimeString();
    row.append(time, document.createTextNode(event.message));
    list.append(row);
  }
}

async function refreshStatus(){
  try{
    const response = await fetch(`/api/state?t=${Date.now()}`, {cache:'no-store'});
    if(response.status === 401){
      $('camera-status').textContent = 'Pair with DeskBuddy from the main dashboard, then reopen this page.';
      return;
    }
    if(!response.ok) throw new Error('Dashboard is unavailable.');
    const data = await response.json(), robot = data.robot;
    $('person-state').textContent = !robot.camera_valid ? 'Camera detection unavailable.' : robot.person ? 'Person detected.' : 'No person detected.';
    const phone = robot.phone_detection;
    $('phone-state').textContent = phone ? phone.message : 'Phone detector status unavailable.';
    renderEvents(robot.camera_events || []);
  }catch(error){ $('camera-status').textContent = error.message || 'Reconnecting to DeskBuddy…'; }
}

refreshFrame(); refreshStatus();
setInterval(refreshFrame, 600);
setInterval(refreshStatus, 1000);
