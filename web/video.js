'use strict';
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

function frameRenderer(canvas) {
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
  const draw = frameRenderer(canvas);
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
      if(!draw(frame,frame.timestamp===keyTime)) {
        if(++damaged===1) onPause();
        const now=performance.now();
        if(damaged>=2 && now>=nextRequest && socket.readyState===1) {
          socket.send('refresh');
          nextRequest=now+3000;
        }
        return;
      }
      damaged=0;
      drawnTime=frame.timestamp;
      confirmPicture(false);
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
          paused=true;
          onPause();
          return;
        }
        if (idle===true) {
          // A sender report covers only the last delivered picture. Never
          // enable input on a missing, damaged or still-decoding frame.
          if (!paused && !damaged && drawnTime===timestamp) confirmPicture(true);
          return;
        }
        config=data;
        settings={codec,description:Uint8Array.from(atob(description),ch=>ch.charCodeAt(0)),
                  optimizeForLatency:true};
        newDecoder();
        return;
      }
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
