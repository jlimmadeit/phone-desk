'use strict';
function accountPanel() {
  const el=id=>document.getElementById(id);
  const form=el('account-add'), amount=el('reel-amount');
  let current, selected, key, busy=false;
  function message(text='') { el('account-error').textContent=text; }

  async function submit(action, fields={}) {
    if(busy || !current) return;
    const p=current;
    busy=true;
    message();
    el('account-controls').disabled=true;
    try {
      const response=await fetch(api(p,'accounts'),{
        method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({action,account:selected?.id,...fields})
      });
      const result=await response.json();
      if(p.session!==current.session) return;
      if(!response.ok) throw Error(result.error || 'Unable to save.');
      if(action==='history') {
        const list=el('reel-days');
        list.replaceChildren();
        if(!result.days.length) list.textContent='No reels recorded yet.';
        for(const {day,count} of result.days) {
          const row=document.createElement('li');
          row.textContent=day+' · '+count.toLocaleString();
          list.append(row);
        }
        return;
      }
      if(action==='add') { form.reset(); form.hidden=true; }
      if(action==='adjust') amount.value='1';
      render({...p,...result});
    } catch(error) {
      if(p.session===current.session) message(error.message);
    } finally {
      busy=false;
      el('account-controls').disabled=false;
    }
  }

  function render(p) {
    const changed=p.session!==current?.session;
    current=p;
    const next=JSON.stringify([p.session,p.accounts,p.tracking]);
    if(key===next) return;
    key=next;
    const before=selected;
    selected=p.accounts.find(a=>a.selected);
    if(changed || before?.id!==selected?.id) {
      message();
      form.reset();
      form.hidden=!!selected;
      el('reel-history').open=false;
      amount.value='1';
    }
    el('account-device').textContent=p.demo?'Sandbox only':p.name;
    const picker=el('account-picker');
    picker.replaceChildren(...p.accounts.map(a=>{
      const option=document.createElement('option');
      option.value=a.id;
      option.textContent=a.platform+' · @'+a.handle;
      option.selected=a.selected;
      return option;
    }));
    picker.hidden=!selected;
    el('account-new').hidden=!selected;
    el('account-stats').hidden=!selected;
    if(!selected) return;
    el('reel-today').textContent=selected.today.toLocaleString();
    el('reel-total').textContent=selected.total.toLocaleString();
    const tracking=p.tracking===selected.id;
    el('reel-track').textContent=tracking?'Pause tracking':'Resume tracking';
    el('reel-track').setAttribute('aria-pressed',String(tracking));
    el('reel-subtract').disabled=!selected.today;
    if(el('reel-history').open) {
      if(busy) el('reel-history').open=false;
      else submit('history');
    }
  }
  el('account-new').onclick=()=>{
    form.hidden=!form.hidden;
    message();
    if(!form.hidden) el('account-handle').focus();
  };
  form.onsubmit=e=>{
    e.preventDefault();
    submit('add',{platform:el('account-platform').value,handle:el('account-handle').value});
  };
  el('account-picker').onchange=e=>{
    const account=Number(e.target.value);
    e.target.value=selected.id;
    submit('select',{account});
  };
  el('reel-track').onclick=()=>submit('track',{account:current.tracking?null:selected.id});
  for(const sign of [-1,1]) {
    el(sign===1?'reel-add':'reel-subtract').onclick=()=>{
      if(amount.reportValidity()) submit('adjust',{delta:sign*amount.valueAsNumber});
    };
  }
  el('reel-history').ontoggle=e=>{
    if(e.target.open) {
      el('reel-days').textContent='Loading…';
      submit('history');
    }
  };
  return render;
}
