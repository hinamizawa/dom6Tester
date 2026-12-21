"use strict";
const test=require("node:test"), assert=require("node:assert/strict");
global.CombatMetrics=require("../dom6arena/desktop_web/combat-metrics.js");
const M=require("../dom6arena/desktop_web/metrics.js");
test("damage grouping, friendly fire, accuracy, scripts and a slave overload",()=>{
  const participants=[{uid:1,nation:14,name:"Iris",type:"Mage"},{uid:2,nation:14,name:"Bob",type:"Mage"},{uid:3,nation:12,name:"Joe",type:"Scout"}];
  const events=[{i:0,a:1,b:-1,cast:true,name:"Bolt",kind:"spell",aim:[3,2],impacts:[[3,2],[3,3]],resists:[{result:"fail"},{result:"reduce"}]},
    {a:1,b:2,hp:6,kind:"spell",name:"Bolt"},{a:1,b:3,hp:4,kind:"spell",name:"Bolt"}];
  const magic={scripts:[{uid:1,orders:[{spell:14,name:"Bolt",hit:0}]}],summons:[],attempts:[],backlash:[],
    drains:[{i:0,master:1,name:"Bolt",shares:[{uid:2,gain:7,after:203,method:"order"}]}]};
  const s=M.index({events,magic,reused:[],truncated:false},participants,false);
  const [g]=CombatMetrics.efficiency(s,"spell","");
  assert.deepEqual([g.friendly,g.enemy,g.average,g.off,g.passed,g.reduced,g.done],[6,4,4,1,1,1,1]);
  assert.equal(M.damage(s,"victimType",s.data.events).length,2);
  const [edge]=CombatMetrics.network(s).edges;
  assert.deepEqual([edge.peak,edge.received,edge.hot,edge.estimated],[203,7,1,1]);
});
test("absence requires known evidence, unique seeds and both sides' losses",()=>{
  const rows=[1,2,3].map(i=>({game:"x"+i,seed:i,winner:i===1?14:12,player:14,enemy:12,
    sides:{14:{lost_units:i},12:{lost_units:2*i}}}));
  const trials=rows.map((r,i)=>({game:r.game,seed:r.seed,index:0,casts_known:i!==2,casts:i?[]:[{name:"Bolt"}]}));
  const a=M.conditional([...rows,rows[0]],new Set([{trials}]),"cast","bolt");
  assert.deepEqual(a.map(r=>[r[1],r[2],r[3],r[7]]),[[1,"100.0%",1,2],[1,"0.0%",2,4],[1,"0.0%",3,6]]);
  assert.equal(M.happened({state:"unmatched"},"dead",""),null);
});
test("third-party wins, post-host control and unknown historical control stay separate",()=>{
  const row={player:14, enemy:12, seed:3, winner:3, sides:{}, province_owner:14, control:"defender"};
  const names={14:"A",12:"B"};
  assert.equal(M.winnerName(row,names),"第三方 · 特殊怪物 #3");
  assert.equal(M.landLabel(row,names),"防守方守住 · A");
  assert.equal(M.winnerName({...row,winner:0},names),"第三方 · 独立军 #0");
  assert.equal(M.landLabel({winner:12},names),"归属未知");
  const counts=M.outcomes([row,{...row,winner:12,control:"attacker",province_owner:12},
    {player:14,enemy:12,winner:14}]);
  assert.deepEqual(counts,{player:1,enemy:1,third:1,control:{attacker:1,defender:1,third_party:0,unknown:1}});
  assert.match(M.controlText(counts.control,3),/占领 1\/2 .*守住 1\/2 .*未知 1 场/);
  assert.equal(M.controlText(undefined,3),"战后省份归属未知");
  assert.equal(M.conditional([row,row],new Set(),"dead","")[2][1],1);
});
test("filtered TSV escapes formula cells and tab and newline injection",()=>{
  assert.equal(M.tsv(["单位","伤害"],[["=cmd\tX\n",3]]),"单位\t伤害\r\n'=cmd X \t3");
});
