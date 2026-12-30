"use strict";
const {test}=require("node:test");
const assert=require("node:assert/strict");
const board=require("../dom6arena/desktop_web/deployment-board.js");
const Custom=require("../dom6arena/desktop_web/custom.js");
const guide=require("../dom6arena/desktop_web/guide-filters.js");

function army() {
  return [
    {id:1,commander:true,x:12,y:1,stance:5},
    {id:2,leader:1,x:12,y:1,stance:4},
    {id:3,leader:1,x:8,y:-5,stance:1},
    {id:4,commander:true,x:2,y:5,stance:1},
    {id:5,leader:4,x:-8,y:-1,stance:4,formation:2},
  ];
}
const coords=rows=>rows.map(g=>[g.x,g.y]);

test("a guard uses its captain's anchor and group dragging clamps the entire block",()=>{
  const rows=army();
  board.shift(rows,new Set([2,3]),9,-14);
  assert.deepEqual(coords(rows),[[15,-9],[15,-9],[11,-15],[2,5],[-8,-1]]);
  board.shift(rows,new Set([1,2]),-1,2);
  assert.deepEqual(coords(rows).slice(0,2),[[14,-7],[14,-7]]);
});

test("spacing counts shared anchors once, failed arrangements do not mutate any rows",()=>{
  const rows=army(), all=new Set(rows.map(g=>g.id));
  assert.throws(()=>board.arrange(rows,all,"lineY",16));
  assert.deepEqual(rows,army());
  board.arrange(rows,all,"lineY",15);
  assert.deepEqual(coords(rows),[[12,-15],[12,-15],[12,0],[12,15],[12,15]]);
  board.arrange(rows,all,"stack");
  assert.ok(rows.every(g=>g.x===12 && g.y===-15));
});

test("bulk command edits copy independent scripts and gems, leaving other recorded groups untouched",()=>{
  const rows=army(), selected=new Set([1,3,4]);
  const orders=[-3,-1,-1,2,3], gems=Array(9).fill(3);
  board.bulk(rows,selected,{commander:13,squad:6,target:9,formation:3,orders,gems,conservative:true});
  rows[0].orders[0]=99;
  rows[0].gems[0]=9;
  assert.deepEqual(rows[3].orders,orders);
  assert.deepEqual(rows[3].gems,gems);
  assert.equal(rows[3].target,0);
  assert.equal(rows[3].conservative,true);
  assert.equal(rows[2].formation,3);
  assert.equal(rows[2].target,9);
  assert.equal(rows[2].orders,undefined);
  assert.deepEqual(rows[4],army()[4]);
  board.bulk(rows,new Set([3]),{squad:4});
  assert.deepEqual(rows[2],{id:3,leader:1,x:12,y:1,stance:4,target:0,formation:0});
});

test("revert just one visible source while keeping the edits of filtered people",()=>{
  const hidden={record:"older",slot:0,changes:{x:2}};
  const picks=[{layouts:[hidden]},{}], original={x:0,y:-1,stance:1,target:0};
  const marker={x:0,y:-1,kind:"commander",units:{A:1},province:7,name:"Alice",pick:0,
    layout:{...original,record:"one",original}};
  const rows=board.fromMarks([marker,{...marker,pick:1},{...marker,layout:null},{...marker,x:16}]);
  assert.equal(rows.length,2);
  assert.notEqual(rows[0].id,rows[1].id);
  board.shift(rows,new Set([rows[0].id]),-2,1);
  board.update(picks,rows);
  assert.deepEqual(picks,[{layouts:[hidden,{record:"one",slot:-1,changes:{x:-2,y:0}}]},{}]);
  board.update(picks,board.fromMarks([marker]));
  assert.deepEqual(picks,[{layouts:[hidden]},{}]);
});

test("custom roster allocates explicit slots before automatic squads",()=>{
  const groups=[{id:1,commander:true},{id:2,leader:1},{id:3,leader:1,slot:1},{id:4,leader:1,slot:0}];
  const units=groups.map(g=>({custom_group:g.id,commander:g.commander?"A":null,key:"c"+g.id+".0"}));
  const links=Custom.assignments(groups,units,[]);
  assert.deepEqual([2,3,4].map(g=>links.get(g).slot),[3,2,1]);
  assert.equal(units[1].custom_group,2);
});

test("army imports receive fresh individual identities and preserve leader links and pinned slots",()=>{
  const groups=[{id:1,commander:true},{id:2,leader:1,slot:0},{id:3,leader:1,slot:4}];
  const copy=Custom.importScenario(groups,groups);
  assert.equal(new Set([...groups,...copy].map(g=>g.id)).size,6);
  assert.equal(copy[1].leader,copy[0].id);
  assert.equal(copy[2].leader,copy[0].id);
  assert.equal(copy[1].slot,0);
  assert.equal(copy[2].slot,4);
  assert.equal(groups[1].leader,1);
});

test("country, role and recruitment site must concern the same national recruit",()=>{
  const row={recruit:["EA A · 首都限定指挥官 · Alpha","MA B · 后续解锁士兵 · Beta","LA C · 城堡士兵"]};
  const [nation,role,site]=guide.facets("unit",[row]);
  const match=place=>guide.matches("unit",row,[r=>nation.match(r,"EA A"),r=>role.match(r,"首都限定指挥官"),
    r=>site.match(r,place)]);
  assert.ok(match("Alpha"));
  assert.ok(!match("Beta"));
  assert.ok(Custom.matches([],row,"MA B","士兵","","","后续解锁","beta"));
  assert.ok(!Custom.matches([],row,"EA A","指挥官","","","首都限定","beta"));
  assert.ok(Custom.matches([],row,"LA C","士兵","","","常规"));
  assert.ok(!Custom.matches([],row,"MA B","士兵","","","常规"));
});
