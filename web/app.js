'use strict';
const $ = id => document.getElementById(id);
const renderAccounts=typeof accountPanel==='function'?accountPanel():null;
let userPicked=false, allPhones=false, focused=false, latest;
const detectScroll=typeof scrollDetector==='function'?scrollDetector():null;
const overview=typeof phoneOverview==='function'?phoneOverview(choosePhone):null;
function showOverview(enabled) {
  if(enabled===allPhones) return;
  if(focused) focusView(false);
  allPhones=enabled;
  $('all-phones').setAttribute('aria-pressed',String(enabled));
  $('overview').hidden=!enabled;
  $('single').hidden=$('accounts').hidden=enabled;
  deviceKey=null;
  pausePreview();
  issue();
  if(enabled) {
    stream?.stop();
    stream=null;
    if(latest) overview([...latest.phones.filter(p=>!p.demo),...latest.offline]);
  } else overview([]);
}
function choosePhone(p) {
  userPicked=true;
  showOverview(false);
  pick(p);
}
if(overview) $('all-phones').onclick=()=>showOverview(!allPhones);
$('preview').onload=()=>{
  const screen=$('preview');
  fitScreen(screen,screen.naturalWidth,screen.naturalHeight);
  if(!allPhones && phone?.transport==='jpeg') detectScroll?.(phone,screen);
};
// Give the element the picture's own ratio so CSS can scale it to the stage
// without letterboxing inside the touch bounds.
function fitScreen(screen,width,height) {
  if(!(width>0 && height>0)) return;
  const ratio=String(width/height);
  if(screen.style.getPropertyValue('--ratio')!==ratio) screen.style.setProperty('--ratio',ratio);
}
function focusView(enabled) {
  cancelResized();
  focused=enabled;
  if(enabled) drawer(false);
  $('single').classList.toggle('focused',enabled);
  // The covered page must not take keyboard focus or be read aloud.
  $('topbar').inert=$('sidebar').inert=enabled;
  $('focus-view').textContent=enabled?'Exit focus (Esc)':'Focus view';
}
$('focus-view').onclick=()=>focusView(!focused);
document.addEventListener('keydown',e=>{
  if(!focused || e.key!=='Escape' || e.defaultPrevented) return;
  e.preventDefault();
  focusView(false);
  $('focus-view').focus();
});
let stream, retryVideoAt=0, online=false, inputNumber=0;
let phone, selection, session, gesture, imageURL, frameTime = 0, historyKey, deviceKey;
const api = (p, op) => '/api/'+encodeURIComponent(p.id)+'/'+op+'?session='+encodeURIComponent(p.session);
function issue(message='') { $(allPhones?'overview-error':'error').textContent=message; }
async function send(p, op, data={}) {
  const r=await fetch(api(p,op),{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});
  if (!r.ok) throw new Error((await r.json().catch(()=>({}))).error || 'Request failed');
}
function ready() {
  return !allPhones && online && phone?.live && frameTime>0 && performance.now()-frameTime<=1800;
}
function pausePreview(resync=false) {
  // A missing video frame can be repaired before the pointer comes up.
  // Only a short tap on the same open stream can span that interruption.
  if(!resync && phone?.demo) inputNumber++;
  if(gesture) {
    if(resync) gesture.interrupted=true;
    else cancelInput('Input not sent · Video interrupted');
  }
  frameTime=0;
  $('home').disabled=true;
  if(!$('display').hidden || !$('preview').hidden) $('live').textContent='Paused · Reconnecting…';
}
function receivedFrame() {
  $('unavailable').hidden=true;
  if(!online || !phone.live) return pausePreview();
  if(!frameTime) {
    $('home').disabled=false;
    $('live').textContent=phone.demo?'Sandbox':phone.transport==='hevc'?'● Live · CoreDevice':'● Live';
  }
  frameTime=performance.now();
}
function pick(p) {
  if(p.id===selection && p.session===session) return;
  stream?.stop(); stream=null;
  $('display').hidden=true; $('preview').hidden=true; $('unavailable').hidden=false;
  $('unavailable').textContent=p.error || 'Connecting…';
  $('live').textContent='';
  pausePreview();
  inputNumber++;
  retryVideoAt=0; selection=p.id; session=p.session; phone=p; historyKey=null; deviceKey=null; issue();
  renderAccounts?.(p);
  $('name').textContent=p.name; $('hint').textContent='Tap or drag on the phone';
}
function history(p) {
  const key=JSON.stringify(p.history);
  if (key===historyKey) return;
  historyKey=key;
  $('history').replaceChildren(...p.history.map(entry=>{
    const row=document.createElement('p'), by=document.createElement('b');
    by.textContent=entry.role+'  '; row.append(by,document.createTextNode(entry.text)); return row;
  }));
  $('history').scrollTop=$('history').scrollHeight;
}
async function state() {
  try {
    const result=await (await fetch('/api/phones',{cache:'no-store',signal:AbortSignal.timeout(3000)})).json();
    latest=result;
    if(!online) issue();
    online=true;
    const p=(userPicked && result.phones.find(x=>x.id===selection)) || result.phones.find(x=>!x.demo) || result.phones[0];
    if(p.id!==selection || p.session!==session) pick(p);
    phone=p;
    const hevc=p.transport==='hevc';
    if(!p.live || (frameTime && !ready())) pausePreview();
    if(p.touchBlocker) $('hint').textContent=p.touchBlocker;
    const key=JSON.stringify([selection,...result.phones.map(x=>[x.id,x.session,x.live,x.touch,x.tracking])]);
    if(key!==deviceKey) {
      deviceKey=key;
      $('devices').replaceChildren(...result.phones.map(item=>{
        const b=document.createElement('button'), s=document.createElement('small');
        b.className='device'; b.setAttribute('aria-pressed',String(!allPhones && item.id===selection)); b.textContent=item.name;
        s.textContent=item.demo?'Simulator':(item.live?'Video live':'Awaiting video')+' · Click '+item.touch;
        b.append(s);
        if(item.tracking) {
          const label=document.createElement('span');
          label.className='tracking-label';
          label.textContent='● Tracking @'+item.accounts.find(a=>a.id===item.tracking).handle;
          b.append(label);
        }
        b.onclick=()=>choosePhone(item); return b;
      }));
    }
    $('info').textContent=result.info || 'USB discovery is active.';
    if(allPhones) {
      overview([...result.phones.filter(item=>!item.demo),...result.offline]);
      return;
    }
    if(!$('unavailable').hidden) $('live').textContent=p.demo?'Sandbox':p.live?'Connecting video…':'USB connected';
    $('status').textContent=p.status+(p.remaining===null?'':' · '+Math.floor(p.remaining/60)+':'+String(p.remaining%60).padStart(2,'0'));
    $('stop').disabled=!['Working','Playback paused','Reconnecting screen'].includes(p.status);
    $('ask').textContent=p.demo?'Ask agent':'Codex browser control';
    document.querySelector('#drawer form').hidden=!p.demo;
    $('examples').hidden=!p.demo;
    $('stop').hidden=!p.demo;
    $('privacy').textContent=p.demo?'Sandbox commands run locally.':'Give your instruction in the active Codex chat. Codex can watch this preview and click it using browser control.';
    if(!$('unavailable').hidden) $('unavailable').textContent=p.error || 'Connecting…';
    if(p.live && hevc && !stream && performance.now()>=retryVideoAt) {
      $('unavailable').textContent='Starting iPhone video…';
      stream=openVideo(api(p,'video'), $('display'), idle=>{
        if(retryVideoAt) { retryVideoAt=0; issue(); }
        const screen=$('display');
        fitScreen(screen,screen.width,screen.height);
        screen.hidden=false;
        receivedFrame();
        if(!idle) detectScroll?.(phone,$('display'));
      }, unsupported=>{
        stream=null;
        pausePreview();
        if(unsupported) {
          retryVideoAt=performance.now()+3000;
          issue('Retrying live video. If this persists, use a browser with HEVC support.');
        }
      }, ()=>pausePreview(true));
    }
    renderAccounts?.(p);
    history(p);
  } catch(e) { online=false; pausePreview(); issue('Local server unavailable.'); }
  finally {setTimeout(state,550);}
}
async function frames() {
  const p=phone;
  try {
    if(!allPhones && p?.live && p.transport!=='hevc') {
      const r=await fetch(api(p,'frame'),{cache:'no-store',signal:AbortSignal.timeout(2500)});
      if(!r.ok) throw new Error();
      const url=URL.createObjectURL(await r.blob());
      if(!allPhones && p.session===session) {
        $('preview').src=url; $('preview').hidden=false; receivedFrame();
        if(imageURL) URL.revokeObjectURL(imageURL); imageURL=url;
      } else URL.revokeObjectURL(url);
    }
  } catch { if(session===p?.session) pausePreview(); }
  setTimeout(frames,p?.demo?250:110);
}
function point(e,screen) {
  const b=screen.getBoundingClientRect();
  return [(e.clientX-b.left)/b.width,(e.clientY-b.top)/b.height];
}
function cancelInput(message) {
  gesture=null;
  $('hint').textContent=message;
}
function pointerDown(e) {
  if(!e.isPrimary || e.button!==0 || (gesture && gesture.id!==e.pointerId)) return;
  e.preventDefault();
  const number=++inputNumber;
  if(phone?.touchBlocker) return cancelInput(phone.touchBlocker);
  if(!ready()) return cancelInput('Input not sent · Waiting for live video');
  const screen=e.currentTarget;
  const {width,height}=screen;
  const g={phone,number,screen,width,height,bounds:screen.getBoundingClientRect(),points:point(e,screen),time:performance.now(),id:e.pointerId};
  screen.setPointerCapture(e.pointerId);
  gesture=g;
  // Only the sandbox can be running an agent. The touch endpoint itself
  // takes manual control, so physical phones need just one request.
  if(phone.demo) g.takeover=send(phone,'takeover').then(()=>true,err=>{
    if(number===inputNumber) issue(err.message);
    return false;
  });
};
async function pointerUp(e) {
  const g=gesture;
  if(!g || e.pointerId!==g.id) return;
  gesture=null;
  if(!ready()) return cancelInput('Input not sent · Waiting for live video');
  const bounds=g.screen.getBoundingClientRect();
  if(g.screen.hidden || g.width!==g.screen.width || g.height!==g.screen.height ||
      ['left','top','width','height'].some(side=>Math.abs(bounds[side]-g.bounds[side])>.5))
    return cancelInput('Input not sent · Screen resized');
  const end=point(e,g.screen);
  if(end.some(x=>!Number.isFinite(x)||x<0||x>1)) return cancelInput('Input not sent · Outside screen');
  const distance=Math.hypot(end[0]-g.points[0],end[1]-g.points[1]);
  if(g.interrupted && (distance>=.018 || performance.now()-g.time>250))
    return cancelInput('Input not sent · Video interrupted');
  const data=distance<.018 ? {action:'tap',points:g.points} : {
    action:'drag',points:g.points.concat(end),duration:Math.min(2,Math.max(.08,(performance.now()-g.time)/1000))
  };
  if(g.takeover && !(await g.takeover)) return;
  if(g.number!==inputNumber || session!==g.phone.session || !ready()) return;
  const label=data.action==='tap'?'Tap':'Drag';
  const started=performance.now();
  issue(); $('hint').textContent='Sending '+label.toLowerCase()+'…';
  try {
    await send(g.phone,'touch',data);
    if(g.number===inputNumber) $('hint').textContent=label+' sent · '+Math.round(performance.now()-started)+' ms';
  } catch(err) {
    if(g.number===inputNumber) { $('hint').textContent=label+' failed'; issue(err.message); }
  }
};
function pointerCancel(e) {
  if(gesture?.id===e.pointerId) cancelInput('Input not sent · Browser cancelled the press');
}
for(const screen of [$('preview'),$('display')]) {
  screen.onpointerdown=pointerDown;
  screen.ondragstart=e=>e.preventDefault();
}
// Losing capture only changes where the browser routes events. Wait for
// the matching release or cancellation, even if it lands on another node.
document.addEventListener('pointerup',pointerUp,true);
document.addEventListener('pointercancel',pointerCancel,true);
document.addEventListener('pointerdown',e=>{
  // Discard a missed release before this pointer starts a new press.
  if(gesture?.id===e.pointerId) gesture=null;
},true);
window.addEventListener('blur',()=>{
  if(gesture) cancelInput('Input not sent · Window lost focus');
});
// A size change moves the phone under the pointer, even if the layout
// returns to its original bounds before the release.
function cancelResized() {
  if(gesture) cancelInput('Input not sent · Screen resized');
}
window.addEventListener('resize',cancelResized);
if(typeof ResizeObserver==='function') {
  const observer=new ResizeObserver(cancelResized);
  for(const screen of [$('preview'),$('display')]) observer.observe(screen);
}
function drawer(open) {
  $('drawer').hidden=!open; $('ask').setAttribute('aria-expanded',String(open)); if(open) $('msg').focus();
}
$('ask').onclick=()=>drawer($('drawer').hidden); $('close').onclick=()=>drawer(false);
$('home').onclick=async ()=>{
  if(!ready()) return;
  const p=phone;
  try { issue(); await send(p,'touch',{action:'home',points:[]}); }
  catch(err){if(session===p.session) issue(err.message);}
};
$('stop').onclick=()=>send(phone,'stop').catch(err=>issue(err.message));
for(const prompt of ['Scroll Shorts for 5 minutes','Watch the first video for 2.5 minutes then click out']) {
  const b=document.createElement('button'); b.textContent=prompt; b.onclick=()=>{$('msg').value=prompt;$('msg').focus();}; $('examples').append(b);
}
document.querySelector('#drawer form').onsubmit=async e=>{
  e.preventDefault(); const msg=$('msg'), p=phone; issue();
  try { await send(p,'chat',{message:msg.value}); if(p.session===session) msg.value=''; } catch(err){issue(err.message);}
};
// A normal tab switch keeps the live socket. A frozen page, however,
// must rejoin on a new key frame instead of consuming queued pictures.
document.addEventListener('freeze',()=>{
  if(allPhones) overview([]);
  if(!stream) return;
  stream.stop();
  stream=null;
  pausePreview();
});
state(); frames();
