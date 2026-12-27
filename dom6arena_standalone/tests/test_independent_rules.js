// Adapted from TerwalEast/dom6tester 7c7ebab (25 Dec 2026). See GUIDE-SOURCES.md.
"use strict";

const {test}=require("node:test");
const assert=require("node:assert/strict");
const rules=require("../dom6arena/desktop_web/independent_rules.js");
const scout=require("../dom6arena/desktop_web/independent_scout.js");
const data=require("../dom6arena/desktop_web/independent.json");
const row=id=>data.rows.find(r=>r.id===id);
const mass=entries=>rules.exact(rules.sum(entries.map(e=>e.p)));

test("the all-conditions index resolves every formation, its unit, item and site links and routes",()=>{
  const entries=data.rows.map(r=>rules.indexEntry(data,r));
  for (const entry of entries) {
    assert.ok(rules.indexRoutes(data,entry).length,entry.row.id);
    assert.ok(entry.matches(entry.row.id));
  }
  assert.ok(entries.some(entry=>entry.matches("Vine Man")&&entry.matches("#361")));
  for (const kind of ["unit","item","site"]) {
    const entry=entries.find(e=>e.links.some(link=>link.kind===kind));
    const link=entry.links.find(link=>link.kind===kind);
    assert.ok(entry.matches("#"+link.id));
    assert.ok(entry.matches(link.name));
  }
});

test("candidate drafts follow conditions and warn only for excluded synthetic entries",()=>{
  const candidate={base:{row:{id:"G00"}},extra:{row:{id:"none"}}};
  const key=scout.draftKey(candidate,{strength:5});
  assert.equal(key,scout.draftKey(candidate,{strength:"5"}));
  assert.notEqual(key,scout.draftKey(candidate,{strength:8}));
  assert.notEqual(key,scout.draftKey({...candidate,extra:{row:{id:"E01"}}},{strength:5}));
  const units=[{uid:null,key:"a"},{uid:0,key:"b"},{uid:null,key:"c"}];
  assert.deepEqual(scout.droppedExclusions({excluded:["a","b"],units}),[units[0]]);
});

test("conditioning on a population type keeps distinct armies and the terrain odds",()=>{
  const m=rules.calculate(data,{era:2,terrain:128,poptype:37,strength:5,population:8000});
  assert.equal(rules.exact(m.mass),"61/750");
  assert.equal(m.base.length,7);
  assert.equal(mass(m.base),"1");
  const druids=m.base.find(e=>e.row.id==="G037.02");
  assert.equal(rules.exact(druids.raw),"3/175");
  assert.equal(rules.exact(druids.p),"90/427");
  const army=rules.roster([druids.row],5);
  assert.equal(army.commanders,2);
  assert.equal(army.troops.get(361),50);
  assert.equal(data.units[361],"Vine Man");
  assert.equal(rules.roster([row("G037.03")],5).commanders,3);
  assert.equal(rules.calculate(data,{terrain:2052,poptype:37}).base.length,0);
});

test("the complete formations include no reinforcement and all independent guard pools",()=>{
  const a=rules.calculate(data,{coast:true,vp:1,trait:"evil"});
  assert.equal(a.ctx.s,8);
  assert.equal(rules.exact(a.ctx.extraWeights.none),"1/2");
  assert.equal(rules.exact(a.ctx.extraWeights.evil),"9/20");
  assert.equal(mass(rules.entries(a,"pairs")),"1");
  const b=rules.calculate(data,{terrain:6148,vp:3,trait:"wild",coast:true});
  assert.equal(b.ctx.coast,false);
  assert.deepEqual([...new Set(b.extra.map(e=>e.row.pool))],["sea"]);
  assert.equal(mass(b.extra),"1");
  assert.deepEqual(rules.mages(10).map(x=>x.count),[6]);
  assert.equal(rules.roster([row("A.10")],5).commanders,3.5);
});

test("residents are in tens, zero strength and the Nexus have separate rules",()=>{
  const strength=population=>rules.conditions(data,{population}).s;
  assert.deepEqual([1499,1500,3499,3500,10009,10010,15010,20010].map(strength),[3,4,4,5,5,6,7,8]);
  const empty=rules.calculate(data,{strength:0,vp:3});
  assert.equal(empty.ctx.s,0);
  assert.equal(empty.base[0].row.groups.length,0);
  assert.equal(mass(empty.extra),"1");
  assert.equal(rules.squads(row("H.01").groups[0],0).filter(x=>x.skipped).length,0);
  const nexus=rules.calculate(data,{terrain:rules.NEXUS,strength:0,vp:3});
  assert.equal(nexus.ctx.vp,0);
  assert.equal(nexus.base[0].row.id,"G000.01");
});

test("names, locations and items use their own catalogue keys",()=>{
  const trolls=row("G061.02");
  assert.equal(data.sites[trolls.site],"Troll Pit");
  assert.equal(trolls.groups[0].name,"Skallhögg");
  assert.equal(data.items[trolls.groups[0].gear[0][0]],"Elf Bane");
  assert.equal(rules.roster([trolls],5).troops.has(522),false);
  assert.equal(rules.count("1d4",5,true).mean,2.6875);
  assert.equal(rules.count("10",5,true).mean,5);
  assert.equal(rules.count("floor(S/4)d8",3).mean,0);
});

test("scout counts constrain the range while a name alone can match another ID",()=>{
  const report={total:70,confirmed:[18,33],units:[
    {id:18,name:"Militia",count:40},{id:33,name:"Archer",count:22},
    {id:38,name:"Heavy Infantry",count:8,estimated:true}
  ]};
  const p={field:{poptype:28},terrain_bits:"0x80",population:12000,scout_report:report,
    independent:{era:2,strength:5,original:"0x0",initial:11930,vp:0}};
  const opts=scout.options(data,p);
  assert.equal(opts.terrain,128);
  assert.equal(opts.population,11930);
  const {list,seen}=scout.rank(data,p);
  assert.equal(scout.key(list[0]),"G028.02/none");
  assert.deepEqual(list[0].matches.get(seen[2]),[39]);
  assert.equal(scout.range(scout.totals(list[0])),"56–97");
  assert.equal(scout.range(scout.estimate(list[0])),"77–97");
  const {types,leaders}=scout.counts(scout.draft(list[0],opts,report));
  assert.deepEqual([types.get(18),types.get(33),types.has(38),types.get(39),leaders],[40,22,false,12,3]);
  report.units[2].estimated=false;
  report.confirmed=[18,38];
  assert.equal(scout.rank(data,p).list[0].missing[0].id,38);
  assert.equal(scout.isScout({...p,owner:61}),false);
  assert.equal(scout.isScout({...p,hidden:true}),false);
});

test("dynamic woodland retains its population and both reported troop IDs on a bare map",()=>{
  const p={terrain:"forest",terrain_bits:"0x4000000000000080",field:{poptype:37},population:11420,
    independent:{original:"0x0",era:2,strength:4,vp:0},
    scout_report:{total:120,confirmed:[125,361],units:[
      {id:125,name:"Woodsman Blowpipe",count:57},{id:361,name:"Vine Man",count:34}
    ]}};
  const {opts,result,relaxed}=scout.suggest(data,p);
  assert.deepEqual([opts.terrain,opts.poptype,relaxed],[128,37,false]);
  const matches=result.list.filter(c=>!c.missing.length);
  assert.deepEqual(matches.map(c=>c.base.row.id).sort(),["G037.02","G037.03","G037.04"]);
  const {types}=scout.counts(scout.draft(result.list[0],opts,p.scout_report));
  assert.deepEqual([types.get(125),types.get(361)],[57,34]);
  assert.equal(scout.options(data,{...p,terrain_bits:null,terrain:"forest+freshwater"}).terrain,128);

  // A genuine later change to plains should still allow a woodland garrison.
  const cleared={...p,terrain_bits:"0x0",terrain:"plains",independent:{...p.independent,original:"0x80"}};
  assert.equal(scout.options(data,cleared).terrain,0);
  const fallback=scout.suggest(data,cleared);
  assert.deepEqual([fallback.opts.terrain,fallback.opts.poptype,fallback.relaxed],[128,37,false]);
});

test("repeated mindless troops are shared across their leaders, without double counting",()=>{
  const report={total:50,confirmed:[361,125],units:[
    {id:361,name:"Vine Man",count:31},{id:125,name:"Woodsman Blowpipe",count:17}
  ]};
  const p={scout_report:report,field:{poptype:37},terrain_bits:"0x80"};
  const c=scout.rank(data,p).list.find(c=>c.base.row.id==="G037.02");
  const plan=scout.draft(c,scout.options(data,p),report);
  assert.equal(scout.estimate(c).low,50);
  assert.equal(scout.estimate(c).high,50);
  assert.deepEqual(plan.groups.map(g=>g.id),[105,105]);
  assert.deepEqual(plan.groups.map(g=>g.troops[1].count),[16,15]);
  plan.groups[0].troops[1].count=3;
  assert.equal(scout.counts(plan).total,37);
  for (const g of plan.groups) g.count=0;
  assert.match(scout.validate(plan),/指挥官/);
  plan.groups[1].keepTroops=true;
  assert.equal(scout.validate(plan),"");
  assert.equal(scout.counts(plan).leaders,0);
  assert.equal(scout.counts(plan).troops,plan.groups[1].troops.reduce((a,t)=>a+t.count,0));
});

test("all catalogue roles and 270 drafts have labels, including ordinary forest soldiers",()=>{
  assert.equal(data.rows.length,270);
  for (const row of data.rows) {
    for (const g of row.groups) for (const [role] of g.troops || []) assert.ok(rules.roles[role]);
    const base = Number.isInteger(row.pool);
    const c = {base:{row:base ? row : {id:"off",groups:[]}},
      extra:{row:base ? {id:"none",groups:[]} : row},s:5,matches:new Map()};
    const draft = scout.draft(c,rules.defaults,{});
    assert.equal(scout.validate(draft),"",row.id);
    for (const group of draft.groups) {
      assert.ok(data.units[group.id]);
      for (const troop of group.troops) assert.ok(data.units[troop.id]);
    }
  }
  assert.equal(rules.roles.t,"士兵");
});
