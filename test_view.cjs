// Offline LuCI view smoke test. No router credentials or network access.
const fs = require('node:fs'), assert = require('node:assert/strict');
class Element {
  constructor(tag) { this.tag = tag; this.children = []; this.attrs = {}; this.events = {}; this.style={}; }
  set textContent(v) { this.children=[]; this.text=v; }
  get textContent() { return (this.text || '')+this.children.map(x=>x.textContent).join(''); }
  setAttribute(k,v){ this.attrs[k]=v; }
  getAttribute(k){ return this.attrs[k]; }
  addEventListener(k,cb){ this.events[k]=cb; }
  appendChild(x){this.children.push(x);}
  all(){return [this,...this.children.flatMap(x=>x.all())];}
  querySelectorAll(){return this.all().filter(x=>x.attrs['data-ns-action']);}
}
const doc={createElement:t=>new Element(t),createElementNS:(_,t)=>new Element(t)};
const win={setTimeout(){},clearTimeout(){},confirm(){return false;}};
const stub={declare(){return ()=>{throw new Error('Unexpected RPC')}}};
const view=Function('document','window','rpc','view',fs.readFileSync('view.js','utf8'))(doc,win,stub,{extend:v=>v});
const state={nodes:{jp:'JP Reality',hk:'HK Reality',us:'US Vless',v6:'HK V6'},names:{},routes:{PROXY_IP:'hk',PROXY_DOMAIN:'hk'},tiers:[['jp','hk'],[],['us']],current:'hk',map:{jp:'a',hk:'b',us:'c'},cron:'每 4 小时',updated:Date.now()/1000,servers:['a','b','c'].map((id,i)=>({id,name:'srv'+id,active:true,held:i===0,ok:i!==0,used:38,limit:100,pct:38,reset:22})),job:{ok:true,action:'probe',output:'204:0.180000',ts:1}};
const root=view.render(state);
function buttons(t){return root.all().filter(x=>x.tag==='button' && x.textContent===t);}
function click(t,i=0){const b=buttons(t)[i];assert(b&&!b.disabled,t);b.events.click();}
assert(root.textContent.includes('180 ms'));
assert.deepEqual(buttons('切换').map(x=>x.disabled),[true,true,false]);
click('切换',2);click('线路编排');click('下移');assert(root.textContent.includes('有未保存的更改'));
click('撤销修改');assert(!root.textContent.includes('有未保存的更改'));
click('钉钉通知');click('运行日志');click('运行概览');
assert.equal(state.tiers[0][0],'jp');
const first=view.render({first:true,paused:true,monitor:{url:'',ua:'NodeSwitch/2'},routes:{PROXY_DOMAIN:'hk',PROXY_IP:'hk'}});
assert(first.textContent.includes('App 访问口令'));
assert(first.all().find(x=>x.textContent==='监控设置'&&x.className.includes('ns-tab')).attrs['aria-pressed']==='true');
assert.equal(first.all().filter(x=>x.type==='checkbox').length,4);
assert(first.all().some(x=>x.type==='url' && x.value===''));
assert(first.all().some(x=>x.type==='checkbox'));
assert(first.all().some(x=>x.type==='number' && x.min==='1' && x.max==='1440'));
assert(first.textContent.includes('启用定时自动检查'));
console.log('PASS: first install, five tabs, schedule control, hold, current, reorder, timing');
