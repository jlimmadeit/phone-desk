'use strict';
function phoneOverview(open) {
  const cards=new Map();
  function card(initial) {
    const root=document.createElement('article');
    root.className='phone-card';
    root.innerHTML=`<div class="card-title"><strong></strong><small></small></div>
      <button class="mini-screen"><canvas hidden></canvas><img hidden alt=""><span></span></button>
      <div class="account-list"></div><button class="open-phone">Open phone →</button>`;
    const find=selector=>root.querySelector(selector);
    const canvas=find('canvas'), img=find('img'), status=find('small'), placeholder=find('.mini-screen span');
    const detect=scrollDetector();
    let phone=initial, stream, url, timer, stopped=false, retry=0, key;
    const show=source=>{
      if(stopped || !phone.live) return;
      placeholder.hidden=true;
      source.hidden=false;
      status.textContent='● Live';
      detect(phone,source);
    };
    img.onload=()=>show(img);
    async function jpeg() {
      try {
        if(phone.live) {
          const r=await fetch(api(phone,'frame'),{cache:'no-store',signal:AbortSignal.timeout(2500)});
          if(!r.ok) throw Error();
          const blob=await r.blob();
          if(stopped) return;
          if(url) URL.revokeObjectURL(url);
          img.src=url=URL.createObjectURL(blob);
        }
      } catch {status.textContent='Reconnecting';}
      if(!stopped) timer=setTimeout(jpeg,100);
    }
    find('.mini-screen').onclick=find('.open-phone').onclick=()=>open(phone);
    function update(p) {
      phone=p;
      const online=!!p.session;
      if(!p.live || !placeholder.hidden) {
        placeholder.textContent=online?'Waiting for video…':'Disconnected';
        status.textContent=online?'Connecting':'Offline';
      }
      if(p.live && p.transport==='hevc' && !stream && performance.now()>=retry) {
        stream=openVideo(api(p,'video'),canvas,idle=>{
          if(idle) status.textContent='● Live';
          else show(canvas);
        },()=>{stream=null;retry=performance.now()+1500;status.textContent='Reconnecting';},
        ()=>{status.textContent='Paused';});
      }
      const next=JSON.stringify([p.name,p.accounts,p.tracking]);
      if(next===key) return;
      key=next;
      find('strong').textContent=p.name+' · '+p.id.slice(-4);
      find('.open-phone').hidden=!online;
      find('.mini-screen').disabled=!online;
      find('.mini-screen').setAttribute('aria-label','Open '+p.name+' '+p.id.slice(-4));
      const list=find('.account-list');
      list.replaceChildren();
      if(!p.accounts.length) list.textContent='No accounts saved';
      for(const a of p.accounts) {
        const row=document.createElement('div'), label=document.createElement('b'), counts=document.createElement('small');
        label.textContent=(p.tracking===a.id?'● ':'')+a.platform+' · @'+a.handle;
        counts.textContent=a.today.toLocaleString()+' today · '+a.total.toLocaleString()+' all time';
        row.append(label,counts);
        list.append(row);
      }
    }
    update(initial);
    if(initial.session && initial.transport==='jpeg') jpeg();
    return {root,update,stop(){
      stopped=true;
      clearTimeout(timer);
      stream?.stop();
      img.onload=null;
      if(url) URL.revokeObjectURL(url);
      root.remove();
    }};
  }
  return function render(phones) {
    const ids=new Set(phones.map(p=>p.session||p.id));
    for(const [id,c] of cards) if(!ids.has(id)) { c.stop(); cards.delete(id); }
    for(const p of phones) {
      const id=p.session||p.id;
      if(cards.has(id)) cards.get(id).update(p);
      else cards.set(id,card(p));
    }
    const grid=$('phone-grid');
    let today=0,total=0;
    phones.forEach((p,i)=>{
      const root=cards.get(p.session||p.id).root;
      if(grid.children[i]!==root) grid.insertBefore(root,grid.children[i]||null);
      for(const a of p.accounts) {today+=a.today; total+=a.total;}
    });
    $('fleet-total').textContent=phones.filter(p=>p.session).length+' connected · '+
      today.toLocaleString()+' reels today · '+total.toLocaleString()+' all time';
    $('no-phones').hidden=phones.length>0;
  };
}
