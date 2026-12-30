"use strict";

const {test}=require("node:test");
const assert=require("node:assert/strict");
const R=require("../dom6arena/desktop_web/independent_rules.js");
const S=require("../dom6arena/desktop_web/independent_scout.js");
const book=require("../dom6arena/desktop_web/independent.json");
const {compose,rank,preset,equip}=require("../dom6arena/desktop_web/lab-independents.js");
const {identify}=require("../dom6arena/desktop_web/arena-design.js");
const basic=require("../examples/basic.json");

function choose(id,options={},mode="mean") {
  const opts={...R.defaults,...options};
  const c=rank(book,opts).list.find(c=>c.base.row.id===id);
  assert.ok(c,id);
  return [c,preset(c,opts,mode)];
}

function check(source,index,c,draft) {
  const result=compose(source,index,c,draft);
  const {plan}=result,side=plan.sides[index],stats=S.counts(draft);
  assert.deepEqual(plan.sides[1-index],source.sides[1-index]);
  assert.equal(side.nation,source.sides[index].nation);
  assert.equal(plan.independent,["player","enemy"][index]);
  assert.deepEqual(side.research,Array(7).fill(8));
  assert.equal(side.leaders.length,stats.leaders);
  const types=new Map(),keys=new Set();
  const add=(id,n)=>types.set(id,(types.get(id)||0)+n);
  for(const army of plan.sides)for(const l of army.leaders)for(const u of [l,...l.squads]) {
    assert.match(u.key,/^[\w.:-]{1,96}$/);
    assert.ok(!keys.has(u.key));
    keys.add(u.key);
  }
  for(const l of side.leaders) {
    assert.equal(l.paths,null);
    assert.deepEqual(l.script,Array(5).fill(65535));
    assert.equal(l.gear.length,23);
    assert.deepEqual(l.gems,Array(9).fill(0));
    assert.ok(l.squads.length<=5);
    add(l.id,1);
    for(const t of l.squads) {
      assert.ok(t.count>=1&&t.count<=250);
      assert.ok(t.pos.every(p=>Math.abs(p)<=15));
      if(t.order===4)assert.deepEqual(t.pos,l.pos);
      add(t.id,t.count);
    }
  }
  assert.deepEqual(types,new Map([...stats.types].filter(([,n])=>n)));
  return result;
}

test("a draft replaces only the requested army and keeps its national proxy",()=>{
  const source=identify(structuredClone(basic));
  Object.assign(source,{independent:"enemy",fort:1,dominion:-2,mods:["test.dm"]});
  Object.assign(source.sides[0],{divine:8,blesses:[70],pretenderPaths:Array(10).fill(2)});
  const before=structuredClone(source);
  const {plan,warnings}=check(source,0,...choose("G025.06",{terrain:0}));
  for(const key of ["divine","blesses","pretenderPaths"])assert.ok(!(key in plan.sides[0]));
  assert.equal(plan.fort,1);
  assert.equal(plan.dominion,-2);
  assert.deepEqual(plan.mods,source.mods);
  assert.match([...warnings].join(" "),/另一方恢复/);
  assert.deepEqual(source,before);
  plan.sides[1].leaders[0].id=99;
  assert.deepEqual(source,before);
});

test("every default opening on each terrain keeps the scout model's exact per-type counts",()=>{
  const source=identify(structuredClone(basic));
  for(const terrain of R.lands.keys()) {
    const opts={...R.defaults,terrain},list=rank(book,opts).list;
    assert.ok(list.length);
    for(const c of list)check(source,1,c,preset(c,opts,"mean"));
  }
  assert.deepEqual(rank(book,{...R.defaults,strength:0}).list,[]);
});

test("mixed squads keep every troop and guard in low, mean, high and edited drafts",()=>{
  const source=identify(structuredClone(basic));
  for(const mode of ["low","mean","high"]) {
    const [c,draft]=choose("G037.04",{terrain:32},mode);
    const {warnings}=check(source,1,c,draft);
    assert.match([...warnings].join(" "),/同型将领/);
    const guard=draft.groups[0].troops[0];
    guard.count=2;
    check(source,0,c,draft);
    guard.count=6;
    assert.throws(()=>compose(source,0,c,draft),/护卫/);
    guard.count=NaN;
    assert.throws(()=>compose(source,0,c,draft),/非负整数/);
  }
});

test("throne and sea candidates use distinct extra rows and warn on a land battlefield",()=>{
  const opts={...R.defaults,terrain:4,vp:2};
  const c=rank(book,opts).list.find(c=>S.rows(c).length===2);
  assert.ok(c);
  const {warnings}=check(identify(structuredClone(basic)),0,c,preset(c,opts,"mean"));
  assert.match([...warnings].join(" "),/水陆/);
});

test("oversized counts split or explain why the plan is not representable",()=>{
  const source=identify(structuredClone(basic));
  const [c,draft]=choose("G025.06",{terrain:0});
  draft.groups[0].troops[1].count=260;
  check(source,0,c,draft);
  draft.groups[0].troops[1].count=1000;
  assert.throws(()=>compose(source,0,c,draft),/1,000/);
});

test("fixed items consult the mod-aware body and reject blocked or unavailable items",async()=>{
  const source=identify(structuredClone(basic));
  source.mods=["test.dm"];
  const work=compose(source,1,...choose("G025.06",{terrain:0}));
  await equip(work,book,async(op,args)=>{
    assert.deepEqual(args.mods,source.mods);
    if(op==="catalog")return {items:[[260,"","armor"],[196,"","helm"],[60,"","2-h wpn"],[179,"","shield"]]};
    assert.equal(args.id,471);
    return {slots:[{index:0,types:["2-h wpn","shield"]},{index:12,types:["helm"]},{index:15,types:["armor"]}],blocked:[196]};
  });
  const lead=work.plan.sides[1].leaders.find(l=>l.id===471);
  assert.equal(lead.gear[15],260);
  assert.equal(lead.gear[12],0);
  assert.equal(lead.gear[0],179);
  assert.match([...work.warnings].join(" "),/Crown of Command/);
  assert.match([...work.warnings].join(" "),/Herald Lance/);
});
