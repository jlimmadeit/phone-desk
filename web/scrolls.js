'use strict';
// Compare overlapping strips instead of treating scene cuts as scrolling.
// A page moving up should match across most of its width, including the edges.
function upwardShift(a,b) {
  const width=24, height=100;
  let best=Infinity, shift=0;
  for(let dy=3;dy<=64;dy++) {
    let error=0, still=0, matched=0;
    const rows=height-16-dy;
    for(let y=8;y<height-8-dy;y+=2) {
      let line=0;
      for(let i=y*width;i<(y+1)*width;i++) {
        line+=Math.abs(a[i+dy*width]-b[i]);
        still+=Math.abs(a[i]-b[i]);
      }
      error+=line;
      if(line<width*20) matched++;
    }
    const n=Math.ceil(rows/2);
    const mean=error/(n*width);
    if(mean<best && mean<18 && still>n*width*18 && error<still*.47 && matched>=n*.7) {
      best=mean;
      shift=dy;
    }
  }
  return shift;
}

function scrollDetector() {
  const canvas=document.createElement('canvas');
  canvas.width=24;
  canvas.height=100;
  const ctx=canvas.getContext('2d',{willReadFrequently:true});
  let previous, key, last=0, distance=0, lastMove=0, blockedUntil=0;
  return (phone,source)=>{
    if(!phone?.tracking || phone.demo || !phone.live) { previous=null; return; }
    const now=performance.now();
    const identity=phone.session+'/'+phone.tracking;
    if(identity!==key || now-last>450) {
      previous=null;
      key=identity;
      distance=blockedUntil=0;
    } else if(now-last<60 || now<blockedUntil) return;
    last=now;
    // Only a tiny grayscale sample is retained locally between frames.
    let pixels;
    try {
      ctx.drawImage(source,0,0,24,100);
      pixels=ctx.getImageData(0,0,24,100).data;
    } catch {
      // A failed motion sample must never interrupt video decoding.
      previous=null;
      distance=0;
      return;
    }
    const sample=new Uint8Array(2400);
    for(let i=0;i<sample.length;i++) {
      const j=4*i;
      sample[i]=(pixels[j]+2*pixels[j+1]+pixels[j+2])>>2;
    }
    const dy=previous?upwardShift(previous,sample):0;
    previous=sample;
    if(now-lastMove>240) distance=0;
    if(!dy) return;
    lastMove=now;
    distance+=dy;
    if(distance<30) return;
    distance=0;
    blockedUntil=now+750;
    previous=null;
    send(phone,'accounts',{action:'scroll',account:phone.tracking})
      .catch(error=>issue('Could not record scroll. '+error.message));
  };
}
