const test=require('node:test');
const assert=require('node:assert/strict');
const vm=require('node:vm');
const fs=require('node:fs');

// A minimal DOM: just enough for the card template, focus and simple selectors.
function dom() {
  class Element {
    constructor(tag) {
      Object.assign(this,{tag,className:'',children:[],parent:null,attrs:{},text:'',hidden:false,disabled:false});
    }
    get textContent() { return this.text+this.children.map(c=>c.textContent).join(' '); }
    set textContent(value) { this.replaceChildren(); this.text=String(value); }
    set innerHTML(html) {
      let node=this;
      for(const [,close,tag,attrs,text] of html.matchAll(/<(\/?)(\w+)([^>]*)>|([^<]+)/g)) {
        if(text!==undefined) { if(text.trim()) node.text+=text.trim(); continue; }
        if(close) { assert.equal(node.tag,tag); node=node.parent; continue; }
        const child=new Element(tag);
        for(const [,name,value] of attrs.matchAll(/([\w-]+)(?:="([^"]*)")?/g)) {
          if(name==='class') child.className=value;
          else if(name==='hidden') child.hidden=true;
          else child.setAttribute(name,value??'');
        }
        node.append(child);
        if(tag!=='img') node=child;
      }
      assert.equal(node,this);
    }
    setAttribute(name,value) { this.attrs[name]=String(value); }
    getAttribute(name) { return this.attrs[name]??null; }
    contains(node) { for(;node;node=node.parent) if(node===this) return true; return false; }
    all() { return this.children.flatMap(c=>[c,...c.all()]); }
    matches(part) {
      return part[0]==='.'?this.className.split(' ').includes(part.slice(1)):this.tag===part;
    }
    querySelectorAll(selector) {
      return selector.split(' ').reduce((roots,part)=>
        [...new Set(roots.flatMap(r=>r.all().filter(e=>e.matches(part))))],[this]);
    }
    querySelector(selector) { return this.querySelectorAll(selector)[0]||null; }
    remove() {
      if(this.contains(document.activeElement)) document.activeElement=document.body;
      if(this.parent) this.parent.children.splice(this.parent.children.indexOf(this),1);
      this.parent=null;
    }
    insertBefore(node,before) {
      node.remove();
      this.children.splice(before?this.children.indexOf(before):this.children.length,0,node);
      node.parent=this;
    }
    append(...nodes) { for(const n of nodes) this.insertBefore(n,null); }
    replaceChildren(...nodes) { for(const c of [...this.children]) c.remove(); this.text=''; this.append(...nodes); }
    focus() {
      for(let n=this;n;n=n.parent) if(n.hidden || n.disabled) return;
      if(document.body.contains(this)) document.activeElement=this;
    }
    click() { if(!this.disabled) { this.focus(); this.onclick(); } }
  }
  const document={createElement:tag=>new Element(tag)};
  document.body=document.activeElement=new Element('body');
  return document;
}

function setup() {
  const document=dom(), nodes={}, opened=[];
  for(const id of ['all-phones','account-picker','account-handle','phone-grid','fleet-total','no-phones']) {
    nodes[id]=document.createElement('div');
    document.body.append(nodes[id]);
  }
  const env={document,$:id=>nodes[id],scrollDetector:()=>()=>{},performance:{now:()=>0},clearTimeout(){}};
  vm.runInNewContext(fs.readFileSync(require.resolve('../web/overview.js'),'utf8'),env);
  // Like app.js, opening a phone closes the grid.
  const render=env.phoneOverview(p=>{ opened.push(p.id); render([]); });
  const card=i=>{
    const root=nodes['phone-grid'].children[i];
    const find=name=>root.querySelector('.'+name);
    return {root,find,toggle:find('accounts-toggle'),panel:find('accounts-panel'),manage:find('accounts-manage')};
  };
  return {document,nodes,opened,render,card};
}
const account=(id,fields={})=>({id,platform:'Instagram',handle:'synthetic_'+id,selected:false,today:0,total:0,...fields});
const phone=(id,fields={})=>({id,name:'Test phone',session:id+'-s1',live:false,transport:'hevc',tracking:null,accounts:[],...fields});
const isOpen=c=>{
  assert.equal(c.toggle.getAttribute('aria-expanded'),String(!c.panel.hidden));
  return !c.panel.hidden;
};

test('cards summarize platforms and expand independently',()=>{
  const {render,card}=setup();
  render([
    phone('A',{accounts:[account(1),account(2),account(3,{platform:'TikTok'})]}),
    phone('B')
  ]);
  const a=card(0), b=card(1);
  assert.equal(a.find('accounts-title').textContent,'Accounts (3)');
  assert.equal(a.find('accounts-platforms').textContent,'Instagram ×2 · TikTok');
  assert.equal(b.find('accounts-title').textContent,'Accounts (0)');
  assert.equal(b.find('accounts-platforms').textContent,'No accounts saved');
  assert.equal(b.find('accounts-empty').hidden,false);
  assert.ok(!isOpen(a) && !isOpen(b));
  a.toggle.click();
  assert.ok(isOpen(a) && !isOpen(b));
  b.toggle.click();
  assert.ok(isOpen(a) && isOpen(b));
  a.toggle.click();
  assert.ok(!isOpen(a) && isOpen(b));
  assert.equal(a.toggle.getAttribute('aria-controls'),a.panel.id);
  assert.notEqual(a.panel.id,b.panel.id);
});

test('rows show the handle, tracking state and counts',()=>{
  const {render,card}=setup();
  const accounts=[account(1,{selected:true,today:3,total:12}),account(2)];
  const states=()=>card(0).root.querySelectorAll('.accounts-state').map(e=>e.textContent).join();
  render([phone('A',{accounts,tracking:1})]);
  assert.equal(card(0).find('accounts-handle').textContent,'@synthetic_1');
  assert.equal(card(0).find('accounts-counts').textContent,'3 today · 12 all time');
  assert.equal(card(0).find('accounts-tracking').textContent,'Tracking Instagram');
  assert.equal(states(),'Tracking,Not selected');
  render([phone('A',{accounts})]);
  assert.equal(states(),'Paused,Not selected');
  assert.equal(card(0).find('accounts-tracking').hidden,true);
  render([phone('A',{accounts,session:undefined})]);
  assert.equal(states(),'Selected,Not selected');
});

test('polling keeps the same focused toggle and its expansion',()=>{
  const {render,card,document}=setup();
  render([phone('A',{accounts:[account(1)]})]);
  const {toggle}=card(0);
  toggle.click();
  render([phone('A',{accounts:[account(1,{today:1,total:1}),account(2)]})]);
  assert.equal(card(0).toggle,toggle);
  assert.equal(document.activeElement,toggle);
  assert.ok(isOpen(card(0)));
  assert.equal(card(0).find('accounts-title').textContent,'Accounts (2)');
});

test('reconnecting and reordering keep focus and expansion with the device',()=>{
  const {render,card,document}=setup();
  render([phone('A'),phone('B')]);
  card(0).toggle.click();
  render([phone('B'),phone('A',{session:'A-s2'})]);
  assert.ok(!isOpen(card(0)) && isOpen(card(1)));
  assert.equal(document.activeElement,card(1).toggle);
  card(1).manage.focus();
  render([phone('B'),phone('A',{session:undefined})]);
  assert.ok(isOpen(card(1)));
  assert.equal(document.activeElement,card(1).toggle,'a disabled control falls back to the toggle');
});

test('Manage accounts opens the device and returning restores the card',()=>{
  const {render,card,document,nodes,opened}=setup();
  const phones=[phone('A'),phone('B',{accounts:[account(1)]})];
  render(phones);
  card(1).toggle.click();
  card(1).manage.click();
  assert.equal(opened.join(),'B');
  assert.equal(nodes['phone-grid'].children.length,0);
  assert.equal(document.activeElement,nodes['account-picker']);
  nodes['all-phones'].focus();
  render(phones);
  assert.ok(!isOpen(card(0)) && isOpen(card(1)));
  assert.equal(document.activeElement,card(1).manage);
  nodes['all-phones'].focus();
  render(phones);
  assert.equal(document.activeElement,nodes['all-phones'],'focus is only returned once');
});

test('with no saved accounts, Manage accounts focuses the handle field',()=>{
  const {render,card,document,nodes}=setup();
  nodes['account-picker'].hidden=true;
  render([phone('A')]);
  card(0).manage.click();
  assert.equal(document.activeElement,nodes['account-handle']);
});

test('an offline phone shows accounts but cannot be managed',()=>{
  const {render,card,opened}=setup();
  render([phone('A',{session:undefined,accounts:[account(1)]})]);
  const c=card(0);
  c.toggle.click();
  assert.ok(isOpen(c));
  assert.equal(c.manage.disabled,true);
  c.manage.click();
  assert.equal(opened.length,0);
});

test('unexpected account fields are never rendered and labels are plain text',()=>{
  const {render,card}=setup();
  const secret='synthetic-secret-value', markup='<img src=x>';
  render([phone('A',{accounts:[account(1,{handle:markup,password:secret,token:secret,email:secret})]})]);
  const c=card(0);
  c.toggle.click();
  assert.equal(c.find('accounts-handle').textContent,'@'+markup);
  assert.equal(c.find('accounts-handle').children.length,0);
  for(const e of [c.root,...c.root.all()])
    assert.ok(!(e.textContent+JSON.stringify(e.attrs)).includes(secret));
});
