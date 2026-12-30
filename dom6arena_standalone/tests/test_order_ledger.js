"use strict";

const {test} = require("node:test");
const assert = require("node:assert/strict");
globalThis.Strategy = require("../dom6arena/desktop_web/strategy.js");
const Ledger = require("../dom6arena/desktop_web/order-ledger.js");
const Marches = require("../dom6arena/desktop_web/marches.js");

const com=(uid,code,destination,count=1)=>({uid,code,destination,province:4,count,groups:[],orders:[],gems:{}});
const snapshot=()=>({leaders:[com(0,1,7,2),com(1,1,7,3),com(2,2,7),com(3,46,7,4),
  com(4,0),com(5,1)],lands:{4:{owner:1,holder:2,fort:1,pd:4,recruits:[]}},unattached:{4:[[17,3]]}});
test("reconciliation cancels transfers, keeps unexplained amounts and propagates unknowns",()=>{
  const opening=snapshot();
  opening.treasury={gold:40,gems:{F:10,B:20},items:[[17,2]]};
  opening.leaders[0].gems={F:3};
  opening.leaders[0].items=[[1,15]];
  const current=structuredClone(opening);
  current.treasury={gold:34,gems:{F:8,B:12},items:[]};
  current.leaders[0].gems={F:1};
  current.leaders[0].items=[];
  current.leaders[1].gems={F:4};
  current.leaders[1].items=[[2,15],[4,17]];
  current.leaders[2].costs={B:4};
  current.leaders[3].amounts=[3];
  current.gifts=[{kind:"gold",value:6},{kind:"B",value:3},{kind:"item",value:17}];
  const report={opening,current,nation:1};
  const rows=Ledger.movements(report);
  const entry=key=>rows.byPath.find(row=>row.key===key);
  assert.equal(entry("gold").residual,0);
  assert.equal(entry("F").carried,2);
  assert.equal(entry("F").residual,0);
  assert.equal(entry("B").residual,-1);
  assert.equal(entry("B").orders[0].uid,2);
  assert.equal(entry("W").residual,null);
  assert.deepEqual(rows.items.map(r=>r.residual),[0,0]);
  assert.deepEqual(rows.unresolved.map(c=>c.uid),[3]);
  current.gifts=null;
  assert.ok(Ledger.movements(report).byPath.every(r=>r.residual===null));
  assert.equal(Ledger.movements({opening}),null);
});
test("routes retain order types, missing destinations and loose units separate",()=>{
  const opening=snapshot(),current=snapshot();
  const m=Ledger.overview({opening,current,nation:1});
  assert.deepEqual(m.routes.map(r=>[r.code,r.count]),[[1,5],[46,4],[2,1]]);
  assert.equal(m.place(4).heads,15);
  assert.equal(Ledger.sum(m.place(7).incoming),10);
  assert.equal(m.place(4).staying[0].order,"围城");
  assert.equal(m.place(4).unknown.length,1);
  assert.equal(Ledger.overview({opening,nation:1}).routes.length,0);
  const held=Ledger.overview({opening,current:{...current,lands:{}},nation:2}).place(4);
  assert.equal(held.besieged,true);
  assert.equal(held.empty,false);
  assert.equal(held.recruits,undefined);
});

test("ledger compares identities, not counts, and recalls only distinct reads",()=>{
  const a=snapshot();
  a.leaders[0].groups=[{slot:2,members:[20],types:[[1,1]]}];
  const b=structuredClone(a);
  b.leaders[0].groups[0].members=[21];
  b.lands[4].pd=6;
  assert.deepEqual(Ledger.compare(a,b).map(c=>c.field),["小队成员","省防"]);
  assert.deepEqual(Ledger.goldChanges({opening:a,current:b,nation:1}),{recruit:0,defence:11});
  const first=Ledger.remember(null,{version:"a",current:a});
  const next=Ledger.remember(first,{version:"b",current:b});
  assert.equal(Ledger.remember(next,{version:"b",current:b}),next);
  assert.equal(Ledger.remember(next,{current:null}),next);
  assert.equal(next.previous,a);
  assert.equal(next.previousVersion,"a");
});

test("siege handoff separates inside breakout, outside relief and stealth",()=>{
  const s={incoming:[com(0,1,7,5),com(1,46,7,3),com(2,2,7,21)],
    local:[com(3,32,null,11),com(4,0,null,7)],besieged:true};
  const modes=Ledger.battleGroups(s,true);
  assert.equal(Ledger.sum(modes.combined),19);
  assert.deepEqual(modes.breakout.map(c=>c.uid),[3]);
  assert.deepEqual(modes.relief.map(c=>c.uid),[0,1]);
  assert.equal(Ledger.sum(Ledger.battleGroups(s,false).field),8);
  const attack=Ledger.battleGroups({...s,besieged:false,local:[com(8,31,null,17),com(9,0)]},true);
  assert.deepEqual(attack.storm.map(c=>c.uid),[8]);
  assert.equal(attack.combined,undefined);
});

test("extra queue count changes require two observed recruitment rows",()=>{
  const a=snapshot(), b=snapshot();
  b.lands[4].extra=[1,8];
  assert.deepEqual(Ledger.compare(a,b).map(({p,field,old,value})=>[p,field,old,value]),
    [[4,"额外队列记录数",[0,0],[1,8]]]);
  a.lands[4].recruits=null;
  assert.deepEqual(Ledger.compare(a,b),[]);
});

const route=(origin,destination,code=1,count=1)=>({origin,destination,code,count});
const map={width:400,height:200,first:4,anchors:[[40,45,[]],[360,45,[]],[80,140,["wall"]]],wrap:[true,false]};
const camera={x:0,y:0,scale:1};
test("short wrapped routes continue at both edges without joining through the centre",()=>{
  const data=Marches.layout(map,camera,{},400,200,[route(4,5),route(4,6)]);
  assert.equal(data.paths.length,2);
  assert.ok(data.paths.every(p=>p.x>p.ex&&Math.abs(p.x-p.ex)<80));
  const moved=Marches.layout(map,{...camera,x:4100},{repeatX:true},400,200,[route(4,5)]);
  assert.ok(moved.paths.some(p=>p.x>100&&p.ex<100));
  const straight=Marches.layout({...map,wrap:[false,false]},camera,{},400,200,[route(4,5)]);
  assert.ok(straight.paths[0].ex-straight.paths[0].x>280);
});

test("opposite routes are offset and off-plane routes label the remote endpoint",()=>{
  const rows=[route(4,5,1,69),route(5,4,46),route(4,8,2),route(9,5)];
  const {paths}=Marches.layout({...map,wrap:[]},camera,{},400,200,rows);
  assert.notEqual(paths[0].y,paths[1].y);
  assert.ok(paths[0].stroke>paths[1].stroke);
  assert.equal(paths[2].tag.n,8);
  assert.equal(paths[3].tag.n,9);
});
