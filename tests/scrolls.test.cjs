const test=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');

function detector(){
  let now=1000, pixels;
  const calls=[];
  const ctx={drawImage(){},getImageData(){return {data:pixels};}};
  const env={document:{createElement:()=>({getContext:()=>ctx})},performance:{now:()=>now},
    async send(p,op,data){ calls.push([p.session,op,data.account]); }};
  vm.runInNewContext(fs.readFileSync(require.resolve('../web/scrolls.js'),'utf8'),env);
  const detect=env.scrollDetector();
  const p={live:true,tracking:7,session:'A'};
  function frame(offset,seed=1) {
    pixels=new Uint8Array(24*100*4);
    for(let i=0;i<2400;i++) {
      const val=Math.floor(128+100*Math.sin((i+offset*24)**2*.0013*seed));
      pixels.fill(val,4*i,4*i+4);
    }
    now+=100;
    detect(p,{});
  }
  return {calls,frame,p};
}
test('an upward page transition produces one report, including with multiple intermediate frames',()=>{
  const {frame,calls}=detector();
  for(const offset of [0,8,19,35,52,80,99,100]) frame(offset);
  assert.deepEqual(calls,[['A','accounts',7]]);
});
test('ignore cuts, downward movement, minor shifts, paused feeds and account switches',()=>{
  const {frame,calls,p}=detector();
  frame(0);frame(0);frame(0,2);frame(-35,2);frame(-30,2);
  p.tracking=8;
  frame(10,2);
  p.tracking=null;
  frame(50,2);
  p.tracking=8;
  frame(90,2);
  assert.deepEqual(calls,[]);
});
