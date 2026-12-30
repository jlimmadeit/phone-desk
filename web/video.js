'use strict';
// Opt in with ?diagnostics=1, then call phoneDeskDiagnostics.snapshot() in the
// console. Totals cover every preview since page load and stay in memory.
// Never record phone ids, sessions, URLs, timestamps or pixels here.
const videoDiagnostics=new URL(location.href).searchParams.get('diagnostics')==='1'
  ? createVideoDiagnostics() : null;
if(videoDiagnostics) window.phoneDeskDiagnostics=Object.freeze({snapshot:videoDiagnostics.snapshot});

function createVideoDiagnostics() {
  const round=n=>Math.round(n*100)/100;
  // Fixed buckets keep memory constant however long the page stays open.
  function distribution(limits) {
    const buckets=Array(limits.length+1).fill(0);
    let count=0,total=0,max=0;
    return {
      add(value) {
        const i=limits.findIndex(limit=>value<=limit);
        buckets[i<0?limits.length:i]++;
        count++; total+=value; max=Math.max(max,value);
      },
      snapshot:()=>({count,mean:count?round(total/count):0,max:round(max),
        buckets:Object.fromEntries(buckets.map((n,i)=>
          [i<limits.length?'<='+limits[i]:'>'+limits.at(-1),n]))})
    };
  }
  function tally() {
    const counts=new Map();
    return {
      add(key) {
        if(!counts.has(key) && counts.size>=24) key='other';
        counts.set(key,(counts.get(key)||0)+1);
      },
      snapshot:()=>Object.fromEntries(counts)
    };
  }
  const gapLimits=[17,34,50,100,250,500,1000];
  const gaps={motion:distribution(gapLimits),idle:distribution(gapLimits),
    interrupted:distribution(gapLimits)};
  const drawTime=distribution([1,2,4,8,16,33]);
  const queueDepth=distribution([0,1,2,4,8,16,30]);
  const decoded=tally(), crops=tally(), css=tally(), devicePixels=tally();
  const totals={streams:0,framesDrawn:0,idleReports:0,damageRejects:0,refreshes:0,
    unexpectedEnds:0,reconnects:0};
  const pauses={stream:0,damage:0};
  // Canvases whose last stream ended without stop() being requested.
  const lost=new WeakSet();

  function stream(canvas) {
    let previous, gap='motion', nextLayout=0;
    totals.streams++;
    if(lost.delete(canvas)) totals.reconnects++;
    return {
      queue(depth) { queueDepth.add(depth); },
      picture(width,height,cropWidth,cropHeight) {
        decoded.add(width+'x'+height);
        crops.add(cropWidth===width && cropHeight===height ? 'none' : cropWidth+'x'+cropHeight);
      },
      drawTime(ms) { drawTime.add(ms); },
      drawn(now) {
        totals.framesDrawn++;
        if(previous!==undefined) gaps[gap].add(now-previous);
        previous=now;
        gap='motion';
        // Reading layout can force a reflow, so sample it once per second.
        if(now<nextLayout) return;
        nextLayout=now+1000;
        const {width,height}=canvas.getBoundingClientRect(), dpr=window.devicePixelRatio||1;
        if(!width || !height) return;
        css.add(Math.round(width)+'x'+Math.round(height)+'@'+round(dpr));
        devicePixels.add(Math.round(width*dpr)+'x'+Math.round(height*dpr));
      },
      // An idle report means the phone had no newer picture to send. A gap
      // that also contains a pause is counted as interrupted.
      idle() {
        totals.idleReports++;
        if(gap==='motion') gap='idle';
      },
      pause(reason) { pauses[reason]++; gap='interrupted'; },
      reject() { totals.damageRejects++; },
      refresh() { totals.refreshes++; },
      ended() { totals.unexpectedEnds++; lost.add(canvas); }
    };
  }
  return {stream,snapshot:()=>({
    version:1,...totals,pauses:{...pauses},
    decodedSizes:decoded.snapshot(),crops:crops.snapshot(),
    display:{cssAtDpr:css.snapshot(),devicePixels:devicePixels.snapshot()},
    gapsMs:{motion:gaps.motion.snapshot(),idle:gaps.idle.snapshot(),
      interrupted:gaps.interrupted.snapshot()},
    // Main-thread time, including damage checks but not later GPU work.
    drawMs:drawTime.snapshot(),
    // Decoder backlog just before each access unit is submitted.
    queueDepth:queueDepth.snapshot()
  })};
}

// CoreDevice can put a lower-resolution picture in the top left of the
// original buffer. Check the raw frame because the next one may be full size.
function pictureBounds(pixels, width, height, sourceWidth, sourceHeight) {
  const gray=i=>Math.abs(pixels[i]-128)<=6 && Math.abs(pixels[i+1]-128)<=6 &&
    Math.abs(pixels[i+2]-128)<=6;
  if(!gray(pixels.length-4)) return null;
  function boundary(length, cross, step, stride) {
    for(let n=length-1;n>=0;n--) {
      let content=0;
      for(let j=0;j<cross;j+=3) {
        if(!gray(4*(n*step+j*stride)) && ++content>=cross/15) return n+1;
      }
    }
    return 0;
  }
  const right=boundary(width,height,1,width);
  if(right<width*.2 || right>width*.92) return null;
  const bottom=boundary(height,width,width,1);
  if(bottom<height*.2 || bottom>height*.92) return null;
  // Snap the sampled boundary to the encoder's block grid.
  return [Math.round(right*sourceWidth/width/8)*8, Math.round(bottom*sourceHeight/height/8)*8];
}

// A damaged reference can produce a normal decoder callback with sharp
// seams along both axes of the 16-pixel coding grid. Compare each seam
// with its two neighbors so busy images alone don't count as corruption.
function blockEdges(pixels,width,height) {
  function edge(i,step) {
    const j=i-step;
    return Math.abs(pixels[i]-pixels[j])>42 || Math.abs(pixels[i+1]-pixels[j+1])>42 ||
      Math.abs(pixels[i+2]-pixels[j+2])>42;
  }
  const stride=width*4;
  let vertical=0,horizontal=0,count=0;
  for(let y=4;y<height-4;y+=4) for(let x=4;x<width-4;x+=4) {
    // Quarter-size probe. Stagger one sample per side of each block.
    const offset=((x+y)>>2)&3, i=y*stride+x*4;
    const a=i+offset*stride, b=i+offset*4;
    vertical+=2*edge(a,4)-edge(a-4,4)-edge(a+4,4);
    horizontal+=2*edge(b,stride)-edge(b-stride,stride)-edge(b+stride,stride);
    count++;
  }
  if(!count) return 0;
  return Math.min(vertical,horizontal,(vertical+horizontal)/3)/(2*count);
}

function frameRenderer(canvas,stats) {
  const output=canvas.getContext('2d');
  const probe=document.createElement('canvas');
  const sample=probe.getContext('2d',{willReadFrequently:true});
  let baseline=0;
  return (frame,key=false)=>{
    const {displayWidth:w,displayHeight:h}=frame;
    const aligned=w%4===0 && h%4===0 && w*h<=8388608;
    const width=aligned?w/4:192, height=aligned?h/4:384;
    if(probe.width!==width || probe.height!==height) {
      probe.width=width;
      probe.height=height;
      sample.imageSmoothingEnabled=false;
      baseline=0;
    }
    let bounds;
    try {
      sample.drawImage(frame,0,0,width,height);
      const {data}=sample.getImageData(0,0,width,height);
      bounds=pictureBounds(data,width,height,w,h);
      if(aligned) {
        const score=blockEdges(data,width,height);
        // A clean intra picture can itself contain a regular grid.
        if(key) baseline=Math.max(0,score);
        else if(score>baseline+.022) return false;
        else baseline=Math.max(0,Math.min(baseline,score));
      }
    } catch {
      // A readback failure must not interrupt video or reuse an old crop.
    }
    if(canvas.width!==w || canvas.height!==h) {
      canvas.width=w;
      canvas.height=h;
    }
    const [sw,sh]=bounds || [w,h];
    // Keep the canvas footprint and normalized touch coordinates unchanged.
    output.drawImage(frame,0,0,sw,sh,0,0,w,h);
    stats?.picture(w,h,sw,sh);
    return true;
  };
}

// The first byte is the pymobiledevice3 access-unit type. A configuration
// message precedes every key frame, including after a device rotation.
function openVideo(path, canvas, onFrame, onEnd, onPause=()=>{}) {
  const url = new URL(path, location.href);
  url.protocol = 'ws:';
  const socket = new WebSocket(url);
  socket.binaryType = 'arraybuffer';
  const stats = videoDiagnostics?.stream(canvas);
  const draw = frameRenderer(canvas,stats);
  let decoder, config, settings, stopped=false, paused=false, timestamp=0;
  let keyTime=-1, drawnTime=-1, damaged=0, nextRequest=0;
  // The server tries to repair a silent stream for six seconds. Give it
  // time to resume on this socket before treating the browser as stuck.
  const expired=()=>finish(false);
  let deadline = setTimeout(expired, 10000);

  function stop() {
    stopped=true;
    clearTimeout(deadline);
    if (decoder && decoder.state!=='closed') decoder.close();
    socket.close();
  }
  function finish(unsupported) {
    if (stopped) return;
    stop();
    stats?.ended();
    onEnd(unsupported);
  }
  function newDecoder() {
    drawnTime=-1;
    if (decoder && decoder.state!=='closed') decoder.close();
    const current = new VideoDecoder({
      output(frame) {
        if (current!==decoder || stopped || paused) return frame.close();
        render(frame);
      },
      error() { if (current===decoder) finish(true); }
    });
    decoder=current;
    decoder.configure(settings);
  }
  function confirmPicture(idle) {
    onFrame(idle);
    clearTimeout(deadline);
    deadline=setTimeout(expired,10000);
  }
  function render(frame) {
    try {
      if (stopped) return;
      const started=stats ? performance.now() : 0;
      const drawn=draw(frame,frame.timestamp===keyTime);
      const finished=stats ? performance.now() : 0;
      stats?.drawTime(finished-started);
      if(!drawn) {
        stats?.reject();
        if(++damaged===1) {
          stats?.pause('damage');
          onPause();
        }
        const now=performance.now();
        if(damaged>=2 && now>=nextRequest && socket.readyState===1) {
          socket.send('refresh');
          stats?.refresh();
          nextRequest=now+3000;
        }
        return;
      }
      damaged=0;
      drawnTime=frame.timestamp;
      confirmPicture(false);
      // The callback above may have just made the canvas visible.
      stats?.drawn(finished);
    } finally { frame.close(); }
  }
  socket.onclose=()=>finish(false);
  socket.onmessage=({data})=>{
    if (stopped) return;
    try {
      if (typeof data==='string') {
        if (config===data) return;
        const {codec,description,idle,paused:hold}=JSON.parse(data);
        if (hold===true) {
          if (!paused) stats?.pause('stream');
          paused=true;
          onPause();
          return;
        }
        if (idle===true) {
          // A sender report covers only the last delivered picture. Never
          // enable input on a missing, damaged or still-decoding frame.
          if (!paused && !damaged && drawnTime===timestamp) {
            stats?.idle();
            confirmPicture(true);
          }
          return;
        }
        config=data;
        settings={codec,description:Uint8Array.from(atob(description),ch=>ch.charCodeAt(0)),
                  optimizeForLatency:true};
        newDecoder();
        return;
      }
      if (stats && decoder) stats.queue(decoder.decodeQueueSize);
      if (!decoder || decoder.decodeQueueSize>30) return finish(false);
      const bytes=new Uint8Array(data);
      if (paused && bytes[0]===1) return;
      timestamp=Math.max(timestamp+1,Math.round(performance.now()*1000));
      if (bytes[0]!==1) {
        keyTime=timestamp;
        if (bytes[0]===2 || damaged || paused) newDecoder();
        paused=false;
      }
      decoder.decode(new EncodedVideoChunk({
        type:bytes[0]===1?'delta':'key',timestamp,data:bytes.subarray(1)
      }));
    } catch { finish(true); }
  };
  return {stop};
}
