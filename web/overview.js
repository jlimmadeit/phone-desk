'use strict';
function phoneOverview(open) {
  const cards=new Map();
  // Cards are rebuilt on reconnect and whenever the grid closes. Expansion and
  // focus are kept here instead, by device id, so they outlive the card.
  const expanded=new Set();
  let serial=0, pendingFocus=null;
  function card(initial) {
    const root=document.createElement('article');
    root.className='phone-card';
    root.innerHTML=`<div class="card-title"><strong></strong><small></small></div>
      <button class="mini-screen"><canvas hidden></canvas><img hidden alt=""><span></span></button>
      <section class="account-list">
        <h2 class="accounts-heading"><button type="button" class="accounts-toggle" aria-expanded="false">
          <span class="accounts-title"></span>
          <span class="accounts-platforms"></span>
          <span class="accounts-tracking"></span>
        </button></h2>
        <div class="accounts-panel" hidden>
          <ul class="accounts-rows" role="list"></ul>
          <p class="accounts-empty">Saved accounts and their reel counts appear here.</p>
        </div>
        <button type="button" class="accounts-manage"></button>
      </section>
      <button class="open-phone">Open phone →</button>`;
    const find=selector=>root.querySelector(selector);
    const canvas=find('canvas'), img=find('img'), status=find('small'), placeholder=find('.mini-screen span');
    const controls={screen:find('.mini-screen'),toggle:find('.accounts-toggle'),
      manage:find('.accounts-manage'),open:find('.open-phone')};
    const panel=find('.accounts-panel');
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
    function openFrom(control) {
      pendingFocus={id:phone.id,control,returning:true};
      open(phone);
    }
    controls.screen.onclick=()=>openFrom('screen');
    controls.open.onclick=()=>openFrom('open');
    controls.manage.onclick=()=>{
      openFrom('manage');
      // The card is gone now, so continue in the device's account controls.
      const picker=$('account-picker');
      (picker.hidden?$('account-handle'):picker).focus();
    };
    panel.id='phone-accounts-'+(++serial);
    controls.toggle.setAttribute('aria-controls',panel.id);
    function expand(isOpen) {
      controls.toggle.setAttribute('aria-expanded',String(isOpen));
      panel.hidden=!isOpen;
    }
    controls.toggle.onclick=()=>{
      const isOpen=!expanded.has(phone.id);
      if(isOpen) expanded.add(phone.id);
      else expanded.delete(phone.id);
      expand(isOpen);
    };
    expand(expanded.has(initial.id));
    function trackingState(p,a) {
      if(p.session && p.tracking===a.id) return 'Tracking';
      if(!a.selected) return 'Not selected';
      return p.session?'Paused':'Selected';
    }
    // Only these display fields are read from an account. Anything else the
    // server may attach to it later stays out of the page.
    function renderAccountList(p) {
      const platforms=new Map();
      for(const a of p.accounts) platforms.set(a.platform,(platforms.get(a.platform)||0)+1);
      const tracked=p.session && p.accounts.find(a=>a.id===p.tracking);
      find('.accounts-title').textContent='Accounts ('+p.accounts.length+')';
      find('.accounts-platforms').textContent=
        [...platforms].map(([name,count])=>count>1?name+' ×'+count:name).join(' · ') || 'No accounts saved';
      find('.accounts-tracking').textContent=tracked?'Tracking '+tracked.platform:'';
      find('.accounts-tracking').hidden=!tracked;
      find('.accounts-empty').hidden=p.accounts.length>0;
      find('.accounts-rows').hidden=!p.accounts.length;
      find('.accounts-rows').replaceChildren(...p.accounts.map(a=>{
        const row=document.createElement('li'), state=trackingState(p,a);
        const part=(name,text)=>{
          const span=document.createElement('span');
          span.className=name;
          span.textContent=text;
          return span;
        };
        row.className='accounts-row';
        row.append(
          part('accounts-handle','@'+a.handle),
          part('accounts-state'+(state==='Tracking'?' is-tracking':''),state),
          part('accounts-platform',a.platform),
          part('accounts-counts',a.today.toLocaleString()+' today · '+a.total.toLocaleString()+' all time')
        );
        return row;
      }));
    }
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
      const next=JSON.stringify([p.name,p.tracking,
        p.accounts.map(a=>[a.id,a.platform,a.handle,a.selected,a.today,a.total])]);
      if(next===key) return;
      key=next;
      const label=p.name+' '+p.id.slice(-4);
      root.setAttribute('aria-label',label);
      find('strong').textContent=p.name+' · '+p.id.slice(-4);
      controls.open.hidden=!online;
      controls.screen.disabled=!online;
      controls.screen.setAttribute('aria-label','Open '+label);
      // An offline phone has no device view to open.
      controls.manage.disabled=!online;
      controls.manage.textContent=online?'Manage accounts':'Connect to manage accounts';
      controls.manage.setAttribute('aria-label',controls.manage.textContent+' on '+label);
      renderAccountList(p);
    }
    update(initial);
    if(initial.session && initial.transport==='jpeg') jpeg();
    return {id:initial.id,root,controls,update,stop(){
      stopped=true;
      clearTimeout(timer);
      stream?.stop();
      img.onload=null;
      if(url) URL.revokeObjectURL(url);
      root.remove();
    }};
  }
  function focusedControl() {
    const active=document.activeElement;
    for(const c of cards.values()) {
      const control=Object.keys(c.controls).find(name=>c.controls[name]===active);
      if(control) return {id:c.id,control};
    }
    return null;
  }
  function restoreFocus(held,phones) {
    const p=held && phones.find(item=>item.id===held.id);
    if(!p) return;
    // Never take focus from something the user has since moved to. The button
    // that reopens the grid is the exception: return to where they left it.
    const active=document.activeElement;
    if(active && active!==document.body && !(held.returning && active===$('all-phones'))) return;
    const {controls}=cards.get(p.session||p.id);
    const target=controls[held.control];
    (target.hidden || target.disabled?controls.toggle:target).focus({preventScroll:!held.returning});
  }
  return function render(phones) {
    // Removing or moving a card drops its focus, so note it before any changes.
    const held=pendingFocus||focusedControl();
    pendingFocus=phones.length?null:held;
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
    restoreFocus(held,phones);
    $('fleet-total').textContent=phones.filter(p=>p.session).length+' connected · '+
      today.toLocaleString()+' reels today · '+total.toLocaleString()+' all time';
    $('no-phones').hidden=phones.length>0;
  };
}
