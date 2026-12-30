const test = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');

function browser({search='',clock=performance}={}) {
  const result = {types:[], sent:[], paused:0, ended:[], drawn:0, closed:0, decoders:[], layouts:0};
  const context = {
    URL, atob, performance:clock, setTimeout, clearTimeout, window:{devicePixelRatio:2},
    document:{createElement:()=>({getContext:()=>({
      drawImage(){},getImageData:()=>({data:result.pixels})
    })})},
    location:{href:'http://127.0.0.1:8766/'+search},
    WebSocket:class {
      constructor(url) { result.url=url.href; result.socket=this; }
      readyState=1;
      send(msg) { result.sent.push(msg); }
      close() { result.disconnected=true; }
    },
    VideoDecoder:class {
      constructor({output,error}) { this.output=output; this.error=error; this.decodeQueueSize=0; result.decoders.push(this); }
      configure(settings) { result.codec=settings.codec; }
      decode(chunk) {
        result.types.push(chunk.type);
        this.output({timestamp:chunk.timestamp,displayWidth:result.width||64,displayHeight:result.height||96,close(){result.closed++;}});
      }
      reset() { result.reset=true; }
      close() { this.state='closed'; }
    },
    EncodedVideoChunk:class { constructor(chunk) { Object.assign(this,chunk); } }
  };
  vm.runInNewContext(fs.readFileSync(require.resolve('../web/video.js'),'utf8'),context);
  result.canvas={
    getContext:()=>({drawImage(frame,...args){result.drawn++;result.rect=args;result.onDraw?.();}}),
    getBoundingClientRect(){result.layouts++;return {width:360,height:720};}
  };
  result.pixels=new Uint8ClampedArray(192*384*4);
  result.open=()=>{
    result.player=context.openVideo('/api/phone/video?session=test',result.canvas,
      idle=>{if(idle) result.confirmed=true;},reason=>result.ended.push(reason),()=>result.paused++);
  };
  result.open();
  result.message=data=>result.socket.onmessage({data});
  result.configure=()=>result.message(JSON.stringify({codec:'hev1.1.6.L30.90',description:'AQ=='}));
  result.context=context;
  return result;
}

test('gray padding is removed on the current frame only, preserving the touch area',()=>{
  const b=browser();
  b.width=1296; b.height=2816;
  // Supply the same padded source dimensions as CoreDevice. The probe
  // samples a quarter of each dimension, including on rotation.
  function draw(w,h) {
    b.pixels=new Uint8ClampedArray(b.width*b.height/4);
    b.pixels.fill(128);
    for(let y=0;y<h/4;y++) b.pixels.fill(0,y*b.width,y*b.width+w);
    b.message(Uint8Array.of(0,5).buffer);
    return b.rect;
  }
  try {
    b.configure();
    const full=[0,0,1296,2816,0,0,1296,2816];
    assert.deepEqual(draw(1296,2816),full);
    assert.deepEqual(draw(720,1280),[0,0,720,1280,0,0,1296,2816]);
    assert.deepEqual(draw(1296,2816),full);
    assert.deepEqual(draw(1296,1280),full);
    assert.deepEqual(draw(720,2816),full);
    assert.deepEqual(draw(0,0),full);
    b.width=2816; b.height=1296;
    assert.deepEqual(draw(2816,1296),[0,0,2816,1296,0,0,2816,1296]);
  } finally { b.player.stop(); }
});

test('a mosaic with consecutive timestamps is held until a clean picture on the same socket',()=>{
  const b=browser();
  b.width=1296; b.height=2816;
  const w=b.width/4, h=b.height/4;
  b.pixels=new Uint8ClampedArray(w*h*4);
  const send=type=>b.message(Uint8Array.of(type,5).buffer);
  try {
    b.configure(); send(0);
    for(let y=0;y<h;y++) for(let x=0;x<w;x++) {
      // Normal page dividers, then displaced blocks in the middle of the screen.
      b.pixels[(y*w+x)*4]=y%24===0 ? 255 : 0;
    }
    send(1);
    assert.equal(b.drawn,2);
    for(let y=120;y<408;y++) for(let x=40;x<280;x++) {
      b.pixels[(y*w+x)*4]=((x>>2)*79+(y>>2)*113)&255;
    }
    for(let i=0;i<8;i++) send(1);
    assert.equal(b.drawn,2);
    assert.deepEqual(b.sent,['refresh']);
    assert.equal(b.paused,1);
    b.pixels.fill(0);
    send(0); send(1);
    assert.equal(b.drawn,4);
    assert.equal(b.closed,12);
    assert.deepEqual(b.ended,[]);
    assert.ok(!b.disconnected);
  } finally { b.player.stop(); }
});

test('a grid already present in a key frame does not trigger refreshes',()=>{
  const b=browser();
  b.width=768; b.height=1536;
  for(let i=0;i<192*384;i++) b.pixels[4*i]=((i%192>>2)^(Math.floor(i/192)>>2))&1?255:0;
  try {
    b.configure();
    for(const type of [0,1,1,1]) b.message(Uint8Array.of(type,5).buffer);
    assert.equal(b.drawn,4);
    assert.deepEqual(b.sent,[]);
  } finally { b.player.stop(); }
});

test('video draws key, delta and reset frames and ignores stale callbacks',()=>{
  const b=browser();
  try {
    assert.equal(b.url,'ws://127.0.0.1:8766/api/phone/video?session=test');
    b.configure();
    for(const type of [0,1,2]) b.message(Uint8Array.of(type,5).buffer);
    assert.deepEqual(b.types,['key','delta','key']);
    assert.equal(b.canvas.height,96);
    assert.equal(b.closed,3);
    assert.equal(b.decoders.length,2);
    assert.equal(b.decoders[0].state,'closed');
    b.decoders[0].output({displayWidth:64,displayHeight:96,close(){b.closed++;}});
    b.decoders[0].error();
    assert.equal(b.drawn,3);
    assert.deepEqual(b.ended,[]);
  } finally { b.player.stop(); }
  b.socket.onclose();
  b.message(Uint8Array.of(1,5).buffer);
  assert.equal(b.drawn,3);
  assert.deepEqual(b.ended,[]);
});

test('a resolution break blocks late output and idle confirmations until the reset key',()=>{
  const b=browser();
  try {
    b.configure();
    b.message(Uint8Array.of(0,5).buffer);
    b.message(JSON.stringify({paused:true}));
    assert.equal(b.paused,1);
    b.decoders[0].output({displayWidth:64,displayHeight:96,close(){b.closed++;}});
    b.message(JSON.stringify({idle:true}));
    assert.ok(!b.confirmed);
    assert.equal(b.drawn,1);
    assert.deepEqual(b.ended,[]);
    b.configure();
    b.message(Uint8Array.of(2,5).buffer);
    assert.equal(b.drawn,2);
    assert.equal(b.decoders.length,2);
  } finally { b.player.stop(); }
});

test('an idle report only confirms the latest successfully drawn picture',()=>{
  const b=browser();
  try {
    const report=()=>b.message(JSON.stringify({idle:true}));
    b.configure();
    report();
    assert.ok(!b.confirmed);
    b.message(Uint8Array.of(0,5).buffer);
    report();
    assert.ok(b.confirmed);
    assert.equal(b.drawn,1);
    b.confirmed=false;
    b.decoders[0].decode=()=>{};
    b.message(Uint8Array.of(1,5).buffer);
    report();
    assert.ok(!b.confirmed);
    assert.equal(b.decoders.length,1);
    assert.deepEqual(b.ended,[]);
  } finally { b.player.stop(); }
});

test('absent WebCodecs reports decoder failure and closes the socket',()=>{
  const b=browser();
  delete b.context.VideoDecoder;
  b.configure();
  assert.deepEqual(b.ended,[true]);
  assert.ok(b.disconnected);
});

// A clock that only moves when told to. Reads are counted.
function manualClock() {
  return {time:1000,reads:0,now(){this.reads++;return this.time;}};
}
function diagnosed() {
  const clock=manualClock();
  const b=browser({search:'?diagnostics=1',clock});
  b.clock=clock;
  b.send=type=>b.message(Uint8Array.of(type,5).buffer);
  // Cross-realm objects have different prototypes, so compare plain copies.
  b.snapshot=()=>JSON.parse(JSON.stringify(b.context.window.phoneDeskDiagnostics.snapshot()));
  return b;
}

test('diagnostics are absent and take no measurements unless requested',()=>{
  for(const search of ['','?diagnostics=0','?diagnostics']) {
    const clock=manualClock(), b=browser({search,clock});
    try {
      b.configure();
      for(const type of [0,1]) b.message(Uint8Array.of(type,5).buffer);
      assert.equal('phoneDeskDiagnostics' in b.context.window,false);
      assert.equal(b.drawn,2);
      assert.equal(b.layouts,0);
      // One read per access unit supplies its decoder timestamp.
      assert.equal(clock.reads,2);
    } finally { b.player.stop(); }
  }
});

test('diagnostics separate motion, idle and interrupted gaps',()=>{
  const b=diagnosed();
  try {
    b.configure(); b.send(0);
    b.clock.time+=16; b.send(1);
    b.clock.time+=40; b.send(1);
    b.clock.time+=1000; b.message(JSON.stringify({idle:true}));
    b.clock.time+=1000; b.send(1);
    b.message(JSON.stringify({paused:true}));
    b.message(JSON.stringify({paused:true}));
    b.clock.time+=300; b.send(2);
    const s=b.snapshot();
    assert.equal(s.framesDrawn,5);
    assert.equal(s.idleReports,1);
    assert.deepEqual(s.pauses,{stream:1,damage:0});
    const {motion,idle,interrupted}=s.gapsMs;
    assert.deepEqual([motion.count,motion.mean,motion.max],[2,28,40]);
    assert.equal(motion.buckets['<=17'],1);
    assert.equal(motion.buckets['<=50'],1);
    assert.deepEqual([idle.count,idle.max,idle.buckets['>1000']],[1,2000,1]);
    assert.deepEqual([interrupted.count,interrupted.max],[1,300]);
  } finally { b.player.stop(); }
});

test('diagnostics report sizes, crop, draw time and queue depth with throttled layout reads',()=>{
  const b=diagnosed();
  b.width=1296; b.height=2816;
  b.pixels=new Uint8ClampedArray(b.width*b.height/4);
  b.onDraw=()=>{b.clock.time+=3;};
  try {
    b.configure(); b.send(0);
    b.pixels.fill(128);
    for(let y=0;y<320;y++) b.pixels.fill(0,y*b.width,y*b.width+720);
    b.decoders[0].decodeQueueSize=3;
    b.send(0);
    let s=b.snapshot();
    assert.deepEqual(s.decodedSizes,{'1296x2816':2});
    assert.deepEqual(s.crops,{none:1,'720x1280':1});
    assert.deepEqual(s.display,{cssAtDpr:{'360x720@2':1},devicePixels:{'720x1440':1}});
    assert.deepEqual([s.drawMs.count,s.drawMs.mean,s.drawMs.max],[2,3,3]);
    assert.deepEqual([s.queueDepth.count,s.queueDepth.max],[2,3]);
    assert.equal(b.layouts,1);
    b.clock.time+=1000; b.send(0);
    assert.equal(b.layouts,2);
    // Changing a returned snapshot cannot affect the collected totals.
    b.context.window.phoneDeskDiagnostics.snapshot().pauses.stream=99;
    assert.equal(b.snapshot().pauses.stream,0);
  } finally { b.player.stop(); }
});

test('diagnostics count damage, refreshes and reconnects without identifiers',()=>{
  const b=diagnosed();
  b.width=768; b.height=1536;
  try {
    b.configure(); b.send(0);
    for(let i=0;i<192*384;i++) b.pixels[4*i]=((i%192>>2)^(Math.floor(i/192)>>2))&1?255:0;
    for(let i=0;i<3;i++) b.send(1);
    assert.deepEqual(b.sent,['refresh']);
    b.socket.onclose();
    b.open();
    b.player.stop();
    // A requested stop is not a lost connection.
    b.open();
    const s=b.snapshot();
    assert.equal(s.damageRejects,3);
    assert.equal(s.refreshes,1);
    assert.deepEqual(s.pauses,{stream:0,damage:1});
    assert.deepEqual([s.streams,s.unexpectedEnds,s.reconnects],[3,1,1]);
    assert.equal(s.framesDrawn,1);
    assert.doesNotMatch(JSON.stringify(s),/session|phone|api|127\.0\.0\.1|hev1/i);
  } finally { b.player.stop(); }
});

test('diagnostics keep the number of distinct sizes bounded',()=>{
  const b=diagnosed();
  try {
    b.configure();
    for(let i=1;i<=100;i++) { b.width=i*8; b.send(0); }
    const sizes=b.snapshot().decodedSizes;
    assert.equal(Object.keys(sizes).length,25);
    assert.equal(sizes.other,76);
  } finally { b.player.stop(); }
});

async function desk() {
  const elements={}, timers={}, streams=[];
  const listeners={};
  const element=()=>({hidden:true, setAttribute(){}, append(){}, replaceChildren(...items){this.items=items;}});
  const d={now:100,streams,elements,requests:[],phones:[
    {id:'usb',session:'one',name:'Phone',transport:'hevc',live:true,history:[],remaining:null},
    {id:'other',session:'two',name:'Other',transport:'hevc',live:true,history:[],remaining:null}
  ]};
  d.fire=(type,event={})=>listeners[type]?.(event);
  const listen=(type,fn)=>{listeners[type]=fn;};
  const context={
    AbortSignal, Event, performance:{now:()=>d.now},
    window:{addEventListener:listen},
    document:{getElementById:id=>elements[id]??=element(),createElement:element,querySelector:element,
      addEventListener:listen},
    setTimeout(fn){timers[fn.name]=fn;},
    async fetch(url,options) {
      if(url!=='/api/phones') {
        d.requests.push(url);
        return d.respond ? d.respond(url,JSON.parse(options.body)) : {ok:true};
      }
      if(d.offline) throw Error();
      return {json:async()=>({phones:d.phones.map(p=>({...p}))})};
    },
    openVideo(path,canvas,frame,end,pause) {
      const stream={path,frame,end,pause,stop(){this.stopped=true;}};
      streams.push(stream);
      return stream;
    }
  };
  vm.runInNewContext(fs.readFileSync(require.resolve('../web/app.js'),'utf8'),context);
  await new Promise(resolve=>setImmediate(resolve));
  d.poll=()=>timers.state();
  streams[0].frame();
  return d;
}

test('a frozen page discards its socket and requires new video before resuming',async()=>{
  const d=await desk();
  d.fire('freeze');
  assert.ok(d.streams[0].stopped);
  assert.equal(d.elements.home.disabled,true);
  await d.poll();
  assert.equal(d.streams.length,2);
  assert.equal(d.elements.home.disabled,true);
  d.streams[1].frame();
  assert.equal(d.elements.home.disabled,false);
});

function pointer(d) {
  const screen=d.elements.display;
  screen.getBoundingClientRect=()=>({left:0,top:0,width:360,height:720});
  screen.setPointerCapture=()=>{};
  return {currentTarget:screen,clientX:90,clientY:540,isPrimary:true,pointerId:1,button:0,
    preventDefault(){this.defaultPrevented=true;}};
}

test('capture loss before a real release still sends one tap',async()=>{
  const d=await desk(), e=pointer(d), screen=e.currentTarget;
  screen.onpointerdown(e);
  screen.onlostpointercapture?.(e);
  assert.deepEqual(d.requests,[]);
  await d.fire('pointerup',e);
  assert.deepEqual(d.requests,['/api/usb/touch?session=one']);
});

test('a release routed through the page uses the original phone coordinates once',async()=>{
  const d=await desk(), e=pointer(d), screen=e.currentTarget;
  let sent;
  d.respond=(url,data)=>{sent=data;return {ok:true};};
  screen.onpointerdown(e);
  screen.onlostpointercapture?.(e);
  await d.fire('pointerup',{...e,currentTarget:{},clientY:180});
  assert.deepEqual(sent?.points,[.25,.75,.25,.25]);
  await d.fire('pointerup',e);
  assert.equal(d.requests.length,1);
});

test('the preview prevents native drags and abandons a press on cancellation or blur',async()=>{
  for(const type of ['pointercancel','blur']) {
    const d=await desk(), e=pointer(d), screen=e.currentTarget;
    screen.onpointerdown(e);
    assert.equal(e.defaultPrevented,true);
    const drag={preventDefault(){this.prevented=true;}};
    screen.ondragstart(drag);
    assert.equal(drag.prevented,true);
    d.fire(type,e);
    await d.fire('pointerup',e);
    assert.deepEqual(d.requests,[]);
    screen.onpointerdown(e);
    await d.fire('pointerup',e);
    assert.equal(d.requests.length,1);
  }
});

test('a tap between moving frames reaches the phone once across a brief video resync',async()=>{
  const d=await desk(), e=pointer(d);
  const stream=d.streams[0], screen=e.currentTarget;
  screen.onpointerdown(e);
  d.now+=16;
  stream.pause();
  await d.poll();
  d.now+=30;
  stream.frame(false);
  await d.fire('pointerup',e);
  assert.match(d.elements.live.textContent,/Live/);
  assert.equal(d.requests.filter(url=>url.includes('/touch?')).length,1);
});

test('real phone taps send normalized points immediately without a takeover round trip',async()=>{
  const d=await desk(), e=pointer(d), screen=e.currentTarget;
  let sent;
  d.respond=(url,data)=>{sent=data;return {ok:true};};
  screen.onpointerdown(e);
  await d.fire('pointerup',{...e,pointerId:2});
  d.fire('pointercancel',{...e,pointerId:2});
  const done=d.fire('pointerup',e);
  assert.deepEqual(d.requests,['/api/usb/touch?session=one']);
  assert.deepEqual(sent,{action:'tap',points:[.25,.75]});
  d.streams[0].pause();
  await done;
  assert.match(d.elements.hint.textContent,/Tap sent/);
});

test('never replay input after a stall, changed screen, cancellation or release during a pause',async()=>{
  for(const reason of ['paused','stalled','rotated','reconnected','cancelled','stale','drag']) {
    const d=await desk(), e=pointer(d), screen=e.currentTarget, stream=d.streams[0];
    screen.onpointerdown(e);
    stream.pause();
    if(reason==='stalled') d.now+=500;
    if(reason==='rotated') screen.width=720;
    if(reason==='cancelled') d.fire('pointercancel',e);
    if(reason==='drag') e.clientY-=100;
    if(reason==='reconnected') {
      stream.end(false);
      await d.poll();
    }
    if(reason!=='paused') d.streams.at(-1).frame(false);
    if(reason==='stale') d.now+=2000;
    await d.fire('pointerup',e);
    d.streams.at(-1).frame(false);
    assert.deepEqual(d.requests,[],reason);
    assert.match(d.elements.hint.textContent,/not sent|cancelled/i,reason);
  }
});

test('an earlier success cannot hide a newer busy-phone rejection',async()=>{
  const d=await desk(), e=pointer(d), screen=e.currentTarget;
  let finish;
  d.respond=()=>new Promise(resolve=>{finish=resolve;});
  screen.onpointerdown(e);
  const first=d.fire('pointerup',e);
  d.respond=()=>({ok:false,json:async()=>({error:'A gesture is finishing. Try again.'})});
  screen.onpointerdown(e);
  await d.fire('pointerup',e);
  finish({ok:true});
  await first;
  assert.match(d.elements.hint.textContent,/Tap failed/);
  assert.match(d.elements.error.textContent,/gesture is finishing/);
  assert.equal(d.requests.length,2);
});

test('fresh drags retain timing and a press never transfers to another phone',async()=>{
  const d=await desk(), e=pointer(d), screen=e.currentTarget;
  let sent;
  d.respond=(url,data)=>{sent=data;return {ok:true};};
  screen.onpointerdown(e);
  d.now+=200;
  await d.fire('pointerup',{...e,clientY:180});
  assert.deepEqual(sent,{action:'drag',points:[.25,.75,.25,.25],duration:.2});
  screen.onpointerdown(e);
  d.elements.devices.items[1].onclick();
  await d.poll();
  d.streams.at(-1).frame();
  await d.fire('pointerup',e);
  assert.deepEqual(d.requests,['/api/usb/touch?session=one']);
});

test('a tap starting on a paused preview is rejected visibly and never queued',async()=>{
  const d=await desk(), e=pointer(d);
  d.streams[0].pause();
  e.currentTarget.onpointerdown(e);
  d.streams[0].frame();
  await d.fire('pointerup',e);
  assert.match(d.elements.hint.textContent,/not sent/);
  assert.deepEqual(d.requests,[]);
});

test('short status and network gaps preserve live video and block stale controls',async()=>{
  const d=await desk();
  const {display,home,unavailable,live,devices}=d.elements;
  devices.items[0].onclick();
  d.phones[0].live=false;
  await d.poll();
  assert.equal(display.hidden,false);
  assert.equal(unavailable.hidden,true);
  assert.match(live.textContent,/Paused/);
  assert.equal(home.disabled,true);
  assert.ok(!d.streams[0].stopped);
  d.phones[0].live=true;
  await d.poll();
  assert.equal(home.disabled,true);
  d.streams[0].frame();
  assert.equal(home.disabled,false);
  d.offline=true;
  await d.poll();
  assert.equal(display.hidden,false);
  assert.equal(home.disabled,true);
  d.offline=false;
  await d.poll();
  d.streams[0].frame();
  assert.equal(d.streams.length,1);
  assert.equal(home.disabled,false);
  d.now+=2500;
  await d.poll();
  assert.match(live.textContent,/Paused/);
  assert.equal(home.disabled,true);
  assert.equal(display.hidden,false);
  assert.deepEqual(d.requests,[]);
});

test('socket retries keep the last frame until video resumes or selection changes',async()=>{
  const d=await desk();
  const {display,home,unavailable,live,devices}=d.elements;
  d.streams[0].end(false);
  assert.equal(display.hidden,false);
  assert.equal(unavailable.hidden,true);
  assert.match(live.textContent,/Paused/);
  await d.poll();
  assert.equal(home.disabled,true);
  assert.equal(display.hidden,false);
  d.streams[1].frame();
  assert.match(live.textContent,/Live/);
  assert.equal(home.disabled,false);
  devices.items[1].onclick();
  assert.equal(display.hidden,true);
  assert.equal(home.disabled,true);
  assert.ok(d.streams[1].stopped);
  assert.deepEqual(d.requests,[]);
});
