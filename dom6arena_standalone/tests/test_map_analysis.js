"use strict";

const {test}=require("node:test");
const assert=require("node:assert/strict");
const geo=require("../dom6arena/desktop_web/map-analysis");
const rules=require("../dom6arena/desktop_web/independent_rules");
const book=require("../dom6arena/desktop_web/independent.json");

function world() {
  const data={planes:[{first:1,last:5},{first:6,last:8}],provinces:{},
    geography:{tiles:{},edges:[[1,2,9],[2,3,0],[3,4,0],[4,5,2],[1,5,4|8],[6,7,0]],
      gates:[[3,6,"map"]],warnings:[],walls:3,partial:true}};
  [256,0,128,16,4,4096,4096+2052,4096+4].forEach((m,i)=>{
    const n=i+1;
    data.geography.tiles[n]=[String(m),n===1?5000:null];
    data.provinces[n]={owner:n===5?0:67,terrain_bits:String(m),field:{cold:n<3?-2:2}};
  });
  data.provinces[1].capital={nation:67};
  data.provinces[5].capital={nation:77};
  data.provinces[3].throne={level:2};
  data.provinces[3].fort={owner:77};
  data.provinces[7].hidden=true;
  data.provinces[7].capital={nation:97};
  data.provinces[7].throne={level:3};
  data.provinces[8].terrain_bits="0x100000000";
  return geo.read(data);
}

test("Partial maps count flooded caves once, and exclude hidden capitals, thrones and owners",()=>{
  const w=world(), c=geo.counts(w), cave=geo.counts(w,p=>p.first===6);
  assert.equal(w.partial,true);
  assert.deepEqual([c.total,c.water,c.deep,c.cave,c.explored,c.forts,c.thrones],[8,3,1,3,6,1,1]);
  assert.deepEqual([cave.total,cave.water,cave.explored],[3,2,1]);
  assert.equal(c.owners.get(null),2);
  assert.equal(c.owners.get(0),1);
  assert.deepEqual(w.capitals,[1,5]);
  assert.deepEqual(w.thrones,[3]);
  assert.deepEqual(geo.terrain(8),["平原","淡水"]);
});

test("Pass and river assumptions use both endpoints, never open an impassable edge",()=>{
  const w=world();
  const walk=season=>geo.walk(geo.graph(w,season),1);
  assert.deepEqual(walk("open").route(5),[1,2,3,4,5]);
  assert.deepEqual(walk("winter").route(3),[]);
  assert.deepEqual(walk("summer").route(5),[]);
  assert.deepEqual(walk("observed").route(7),[1,2,3,6,7]);
  w.lands.get(4).cold=null;
  assert.deepEqual(walk("observed").route(5),[]);
  w.lands.get(2).cold=1;
  assert.deepEqual(walk("observed").route(2),[]);
  assert.deepEqual(walk("closed").route(1),[1]);
  assert.deepEqual(geo.walk(geo.graph(w,"open","surface"),1).route(6),[]);
  assert.deepEqual([...geo.graph(w,"open","water").keys()],[5,7,8]);
  assert.equal(geo.walk(geo.graph(w,"open","land"),1).dist.get(6),3);
  assert.deepEqual(geo.walk(geo.graph(w),80).route(1),[]);
});

test("Cuts, bridges and disjoint paths distinguish a loop from a shared bottleneck",()=>{
  const g=new Map([[1,[2,3]],[2,[1,4]],[3,[1,4]],[4,[2,3,5]],[5,[4]],[6,[]]]);
  const {parts,critical,bridges}=geo.cuts(g);
  assert.equal(parts,2);
  assert.deepEqual([...critical],[4]);
  assert.deepEqual(bridges,[[4,5]]);
  assert.equal(geo.exits(g,1,new Set([5])),1);
  assert.equal(geo.exits(g,1,new Set([4])),2);
  assert.equal(geo.exits(g,1,new Set([2,3])),2);
  assert.equal(geo.exits(g,6,new Set([5])),0);
  assert.equal(geo.exits(g,6,new Set()),0);
});

test("Long linear maps avoid recursive stack limits",()=>{
  const n=12000;
  const chain=new Map(Array.from({length:n},(_,i)=>[i,[i-1,i+1].filter(x=>x>=0 && x<n)]));
  assert.equal(geo.cuts(chain).critical.size,n-2);
});

test("Nearest-capital shares conserve reachable area and split equidistant thrones",()=>{
  const w=world(), g=geo.graph(w);
  const estimates=geo.estimates(w,{3:{throne:{level:2}}},2,5,rules,book);
  assert.equal(estimates.get(1).people,5000);
  assert.equal(estimates.get(1).guards,0);
  assert.ok(estimates.get(3).guards>0);
  assert.equal(geo.estimates(w,{},2,0,rules,book).get(3).guards,0);
  const {rows,fields}=geo.balance(w,g,estimates);
  assert.deepEqual(fields.get(3).who,[1,5]);
  assert.deepEqual(fields.get(8).who,[]);
  for (const row of rows) {
    assert.equal(row.area,3.5);
    assert.equal(row.thrones,.5);
    assert.equal(row.early,2.5);
    assert.equal(row.routes,1);
    assert.equal(row.cave,3);
    assert.ok(Number.isFinite(row.guards));
  }
  w.capitals=[];
  assert.equal(geo.balance(w,g).rows.length,0);
});

test("Opening guard pools preserve Nexus, coastal and mixed terrain independently of later observations",()=>{
  const tiles={},provinces={},seen=[];
  const flags=[rules.NEXUS,2**37+128,128+32,4096+128,256+16,8388608];
  flags.forEach((mask,i)=>{
    tiles[i+1]=["0x"+mask.toString(16),9800];
    provinces[i+1]={terrain_bits:"0"};
  });
  const w=geo.read({planes:[{first:1,last:flags.length}],provinces,geography:{tiles,edges:[],gates:[],warnings:[]}});
  const capture={...rules,calculate(data,ctx){seen.push([ctx.terrain,ctx.coast]);return rules.calculate(data,ctx);}};
  const values=geo.estimates(w,provinces,3,0,capture,book);
  assert.deepEqual(seen,[[rules.NEXUS,false],[128,true],[128,false],[4096,false],[256,false],[0,false]]);
  assert.equal(geo.counts(w).terrain.get("枢纽"),1);
  assert.ok(values.get(1).guards>0);
  assert.equal(values.get(2).guards,0);
});

test("CSV uses quoted UTF-8, formula protection, embedded quotes and line breaks",()=>{
  assert.equal(geo.csv(["首都","T"],[['\t=cmd("A")',-1],["a,\nb",null]]),
    '\uFEFF"首都","T"\r\n"\'\t=cmd(""A"")","-1"\r\n"a,\nb",""');
});
