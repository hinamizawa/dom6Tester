"use strict";
const test=require("node:test"), assert=require("node:assert/strict");
global.Strategy=require("../dom6arena/desktop_web/strategy.js");
const C=require("../dom6arena/desktop_web/order-comparison.js");

function snapshot() {
  const captain={name:"Othar",source:0,uid:0,kind:1,commander:true,province:237,position:[-11,-11],
    slots:[{id:11},{marker:65535},{id:4},{id:5},{marker:0}],stance:3,order:{code:1,destination:226},
    conservative:false,items:[0,0],gems:[3,0,1],paths:[1],hp:9,xp:15,conditions:[],
    squads:[{slot:2,count:1,position:[-4,1],orders:[2,1]}]};
  const soldier={name:"Archer",source:0,uid:1,kind:4,commander:false,province:237,leader:0,slot:2};
  const army={units:[captain,soldier],estimates:[],nation:79,digest:"T11"};
  return {sources:["T11"],player:army,enemy:{units:[],estimates:[]}};
}
test("five orders, actual assigned slot, squad and commander movements",()=>{
  const a=snapshot(), b=snapshot(), [leader,body]=b.player.units;
  leader.slots[4]={id:1};
  leader.position=[0,0];
  leader.squads[0].orders[0]=6;
  leader.order.destination=28;
  leader.conservative=true;
  delete body.leader;
  const [captain,squad,soldier]=C.compareUnits(a,b,"player");
  assert.deepEqual(captain.fields.filter(f=>f.changed).map(f=>f.label),
    ["位置","战略命令","脚本 5","保守使用宝石"]);
  assert.equal(captain.fields.filter(f=>f.label.startsWith("脚本")).length,5);
  assert.deepEqual(captain.from,[-11,-11]);
  assert.deepEqual(captain.to,[0,0]);
  assert.equal(squad.fields.find(f=>f.changed).label,"小队战术代码");
  assert.ok(squad.fields.some(f=>f.label==="成员编号" && f.changed));
  assert.equal(soldier.fields.find(f=>f.changed).old,"#0");
  assert.equal(soldier.fields.find(f=>f.changed).next,"—");
  assert.deepEqual(C.compareUnits(a,b,"enemy"),[]);
});
test("filing order cannot transfer one commander's identity to another turn",()=>{
  const a=snapshot(), b=snapshot();
  b.sources.unshift("T12");
  for(const u of b.player.units) u.source=1;
  assert.ok(C.compareUnits(a,b,"player").every(r=>r.status==="same"));
  b.player.units[0].source=0;
  assert.deepEqual(C.compareUnits(a,b,"player").map(r=>r.status),
    ["removed","removed","same","added","added"]);
  b.player.units.push({...b.player.units[0]});
  assert.throws(()=>C.compareUnits(a,b,"player"),/重复/);
});
test("coverage excludes absent, uncertain and unresolved observations from known fates",()=>{
  const trials=["dead","retreated","unknown","lost","alive","held","unmatched"].map(state=>({state}));
  trials[2].death={line:11};
  assert.deepEqual(C.summary({trials},8),{dead:1,retreated:1,alive:1,held:1,unmatched:1,
    uncertain:2,evidence:1,known:3,missing:1});
});
