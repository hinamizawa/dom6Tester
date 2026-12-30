"use strict";
const {test}=require("node:test");
const assert=require("node:assert/strict");
const vm=require("node:vm");
const fs=require("node:fs");
const display=require("../dom6arena/desktop_web/world.js");
const marches=require("../dom6arena/desktop_web/marches.js");

test("ascension compares only current scores, ranks ties and keeps claims separate",()=>{
  const country=(id,t,v)=>({id,scores:[[t,...Array(8).fill(null),v]]});
  const data={turn:5,countries:{1:country(1,4,7),2:country(2,5,3),3:country(3,5,3),4:country(4,5,0)},
    thrones:[{claimant:1,province:33,owner:2},{claimant:0,province:34}]};
  const rows=display.ranking(data);
  assert.deepEqual(rows.map(r=>[r.nation,r.rank,r.points]),[[2,1,3],[3,1,3],[4,3,0],[1,undefined,null]]);
  assert.deepEqual(rows.map(r=>r.claims.length),[0,0,0,1]);
});

test("artifact status retains raw special values and distinguishes unseen from zero",()=>{
  assert.deepEqual([undefined,0,-98,1,125,126].map(display.state),
    ["unknown","zero","yearning","positive","cap","positive"]);
  assert.match(display.count(-98),/-98.*Yearning/);
  assert.match(display.count(125),/125/);
  assert.notEqual(display.count(0),display.count(null));
});

test("map groups only current positions, respecting role switches, caster nation and employment",()=>{
  const p={nation:3,province:8,uid:0};
  const data={countries:{3:{god:p}},heroes:[p,{...p,province:6,dead:true},{uid:7}],
    globals:[{nation:3,spell:123,origin:2,caster:p},{nation:8,origin:4,caster:p},{nation:3,origin:1}],
    mercenaries:[{employer:0,captain:p},{employer:7,captain:p},{employer:3,captain:p}]};
  const pins=display.markers(data,new Set([2,3,6,7]));
  assert.deepEqual([...pins.keys()],[8]);
  assert.deepEqual(pins.get(8).map(e=>e.page),[2,3,6,7]);
  assert.deepEqual(display.markers(data,new Set([7])).get(8).map(e=>e.extra),["#123"]);
  assert.equal(display.markers(data,new Set()).size,0);
});

test("only explicit access enables pins, reopening a profile and switching observers clears them",async()=>{
  class Node {
    constructor(tag,text){this.tag=tag;this.children=[];this.textContent=text||"";this.value="";this.style={};this.classList={add(){}};}
    append(...nodes){this.children.push(...nodes);}
    replaceChildren(...nodes){this.children=nodes;}
    before(node){this.banner=node;}
    setAttribute(){}
    addEventListener(){}
    scrollIntoView(){}
    focus(){}
    showModal(){this.open=true;}
    close(){this.open=false;this.onclose();}
    child(){const c=new Node("row");this.append(c);return c;}
    createTHead(){return this.child();}
    createTBody(){const c=this.child();c.rows=c.children;return c;}
    insertRow(){return this.child();}
    insertCell(){return this.child();}
    querySelector(tag){return this.children.find(n=>n.tag===tag);}
    find(tag,text){if(this.tag===tag && (!text||this.textContent===text))return this;
      for(const n of this.children){const found=n?.find?.(tag,text);if(found)return found;}}
  }
  const viewport=new Node("main"),open=new Node("button"),body=new Node("body");
  const hero={nation:3,province:8,uid:1,type:1,name:"Z",hero:[],injuries:[],orders:[],xy:[],equipment:[]};
  const payload={observer:3,turn:6,countries:{3:{id:3,scores:[],replayGold:[]}},names:{},units:{},
    warnings:[],history:{rows:[{countries:{}}],skipped:[]},lastSeen:[],globals:[],heroes:[hero],mercenaries:[]};
  let reads=0;
  const ctx={Node,FieldGuide:{link:()=>new Node("a")},element:(tag,text)=>new Node(tag,text),id:key=>key==="viewport"?viewport:open,
    document:{body,addEventListener(){},createTextNode:s=>s,createElementNS:(_,tag)=>new Node(tag)},
    info:{id:1,turn:6,nation:3,nations:{},provinces:{8:{}}},plane:{},options(s,v,placeholder){s.value=placeholder?"":"0";},
    render(){},api:async()=>{reads++;return payload;}};
  vm.runInNewContext(fs.readFileSync(require.resolve("../dom6arena/desktop_web/world.js"),"utf8"),ctx);
  const enter=async()=>{
    await body.find("button","仅本次查看").onclick();
    assert.equal(ctx.WorldIntel.at(8),null);
    await body.find("button","按国家在地图标记人物").onclick();
    assert.equal(ctx.WorldIntel.at(8)[0].p,hero);
  };
  open.onclick();
  assert.equal(reads,0);
  await enter();
  const links=new Node("div");
  ctx.WorldIntel.links(links,8);
  await links.find("button").onclick();
  assert.equal(ctx.WorldIntel.at(8),null);
  assert.ok(body.find("details").open);
  await body.find("button","按国家在地图标记人物").onclick();
  assert.equal(viewport.banner.hidden,false);
  ctx.info.turn++;
  ctx.WorldIntel.view(ctx.info);
  assert.ok(viewport.banner.hidden);
  assert.equal(ctx.WorldIntel.at(8),null);
  assert.equal(body.find("details"),undefined);
  open.onclick();
  let finish;
  ctx.api=()=>new Promise(resolve=>{finish=resolve;});
  const pending=body.find("button","仅本次查看").onclick();
  ctx.WorldIntel.view({...ctx.info,nation:4});
  finish(payload);
  await pending;
  assert.equal(body.find("button","按国家在地图标记人物"),undefined);
  assert.equal(ctx.WorldIntel.at(8),null);
});

test("route chooser uses the selected arrow, links types, jumps across planes and forgets stale orders",()=>{
  const element=(tag,text)=>({tag,text,children:[],append(...args){this.children.push(...args);},
    replaceChildren(...args){this.children=args;},setAttribute(){},showModal(){this.open=true;},close(){this.open=false;}});
  let jump,guide;
  const body=element("body");
  Object.assign(globalThis,{element,document:{body},locateProvince:p=>{jump=p;},
    FieldGuide:{open:(kind,id)=>{guide=[kind,id];}},options:(picker,values)=>{picker.values=values;}});
  const leader={uid:5,type:6,count:7,groups:[{slot:1,types:[[9,6]]}]};
  const route={origin:1,destination:300,code:1,leaders:[leader],count:7};
  let routes=[route,{...route,code:2}];
  const widget=marches.chooser({current:()=>routes,label:String,person:c=>String(c.uid),unit:String,
    action:(name,fn)=>({...element("button",name),click:fn})});
  widget.refresh();
  assert.equal(widget.button.hidden,false);
  widget.show(routes[1]);
  const [box]=body.children, [,picker,,detail]=box.children;
  assert.equal(picker.value,"1");
  assert.match(picker.values[1][1],/潜行/);
  const [actions,,details]=detail.children;
  details.children[2].children[0].click();
  assert.deepEqual(guide,["unit",9]);
  actions.children[1].click();
  assert.equal(jump,300);
  widget.show(routes[0]);
  const stale=detail.children[0].children[0];
  routes=null;
  widget.refresh();
  stale.click();
  assert.equal(jump,300);
  assert.equal(box.open,false);
  assert.equal(detail.children.length,0);
  assert.equal(widget.button.hidden,true);
});
