"use strict";

const assert = require("node:assert/strict");
const {prepare, targets, selectionNotes} = require("../dom6arena/desktop_web/retest.js");
const own = province => ({kind:"own", phase:"before", nation:79, province, copy:"own"});
const leader = (uid, destination) => ({key:"u"+uid, uid, commander:"Leader "+uid,
  order:{code:1, destination}, equipment:{items:[7,2]}});
const troop = (uid, id) => ({key:"u"+uid, uid, commander:"", leader:"u"+id});
const recipe = {
  warnings: [], sources:[{id:"archive"},{id:"archive"},{id:"older"}],
  settings: {
    world_options:{source:"enemy",thrones:true,excluded_sites:[1382]}, _battle_effects:{globals:[{spell:1234}]},
    mode:"auto", engine:"never restore.exe", order_snapshot:{}, count:150,
    library:"private", attacker:"player", terrain:"plains", pd:0, journal:true,
    conditions:{order:-2, poptype:27}, dominion:3, retention:"reports_only",
    player:{nation:79, picks:[
      {...own(12), file_index:2, excluded:["u12"]},
      {...own(37), excluded:["u1","u2"], _source:"ignore", rosterHash:"old", adjustments:[
        {key:"u3",uid:3,original:[1,2],items:[4,5]}
      ]}
    ], research:{blood:3}, inherit:{hero:false}},
    enemy:{nation:50, source_nation:0, picks:[
      {kind:"scout",nation:0,phase:"before",province:28,file_index:0,formation:{base:33}}
    ], assumptions:{gems:"three"}, research:{blood:8}}
  },
  live:{id:"current",turn:10,orders_hash:"new",groups:[
    {province:37,pick:own(37),rosterHash:"fresh",
      units:[leader(1,28),troop(2,1),leader(3,226),troop(4,3)]},
    {province:237,pick:own(237),rosterHash:"new province",
      units:[leader(5,28),troop(6,5),{...leader(7),order:{code:31}},{...leader(8),order:{code:32}}]}
  ]}
};
const before = structuredClone(recipe);
const formations = structuredClone(recipe);
formations.settings.orders_hash = "previous";
const layouts = [{record:"original",slot:1,changes:{x:-7,formation:4}}];
formations.settings.player.picks[0].layouts = layouts;
formations.settings.player.picks[1].layouts = layouts;
formations.settings.enemy.picks[0] = {...own(28),nation:50,file_index:1,layouts};
for (const direction of ["","to/28"]) {
  const trial = prepare(formations, direction);
  const request = trial.body.request;
  for (const pick of [...request.player.picks,...request.enemy.picks]) {
    if (pick.province === 237) {
      assert.equal(pick.layouts,undefined);
      continue;
    }
    assert.deepEqual(pick.layouts,layouts);
    assert.notEqual(pick.layouts,layouts);
  }
  assert.match(trial.warnings.join(" "),/布阵/);
}
const redirected = prepare(formations, "31/237");
assert.equal(redirected.body.request.player.picks.some(p=>p.province===37),false);
assert.match(redirected.warnings.join(" "),/省 37.*布阵/);
assert.equal(prepare(formations).body.request.retest_orders_hash,"new");
const {body, warnings} = prepare(recipe);
assert.deepEqual(recipe,before);
assert.equal(body.id,"current");
assert.equal(body.enemy_id,"archive");
const {request:r} = body;
assert.deepEqual(r.world_options,recipe.settings.world_options);
assert.equal(r._battle_effects,undefined);
assert.equal(r.order_snapshot,undefined);
assert.equal(r.library,undefined);
assert.equal(r.engine,undefined);
assert.equal(r.player.picks[1]._source,undefined);
assert.equal(r.player.picks[1].rosterHash,"fresh");
assert.deepEqual(r.player.picks[1].adjustments[0].items,[7,5]);
assert.equal(warnings.length,1);
assert.equal(r.retest_orders_hash,"new");
assert.deepEqual(r.player.picks.map(p=>p.sourceId),["older","current"]);
assert.deepEqual(r.player.picks.map(p=>p.excluded),[["u12"],["u1","u2"]]);
assert.equal(r.enemy.picks[0].sourceId,"archive");
assert.equal(r.enemy.picks[0].formation.base,33);
assert.equal(r.enemy.nation,0);
assert.equal(r.enemy.assumptions.gems,"three");
assert.deepEqual(r.conditions,recipe.settings.conditions);
assert.equal(r.player.inherit.hero,false);
assert.equal(r.count,150);
assert.equal(r.retention,"reports_only");
assert.deepEqual([...targets(recipe.live).keys()],["to/28","to/226","31/237","32/237"]);
const changed = prepare(recipe,"to/28").body.request;
assert.deepEqual(changed.player.picks.map(p=>p.province),[37,237,12]);
assert.deepEqual(changed.player.picks.map(p=>p.excluded),[["u3","u4"],["u7","u8"],["u12"]]);
assert.equal(changed.player.picks[0].adjustments,undefined);
assert.deepEqual(changed.enemy,r.enemy);
const overlap = structuredClone(recipe);
overlap.settings.player.picks[0].excluded = ["u1", "u5"];
const merged = prepare(overlap,"to/28").body.request;
assert.deepEqual(merged.player.picks.at(-1).excluded,["u1","u5"]);
const snapshot = {orders_hash:"new",player:{units:[
  {uid:1,source:2}, {uid:2,source:0}, {uid:5,source:0}, {uid:6,source:0}
]}};
const notes = selectionNotes(overlap.live,merged,snapshot).join("\n");
assert.match(notes,/省 37 · 1 人/);
assert.match(notes,/未从主回合省 37出战.*Leader 1 #1/);
assert.match(notes,/省 237 · 2 人.*Leader 5/);
assert.match(notes,/省 12 · 保留原排除项 u1，u5/);
assert.match(selectionNotes(overlap.live,merged).join("\n"),/合并前 省 37 · 2 人/);
assert.throws(()=>selectionNotes(overlap.live,merged,{orders_hash:"changed"}),/命令已发生变化/);
const full = structuredClone(recipe);
full.settings.player.picks[1].excluded = [];
assert.deepEqual(prepare(full).body.request.player.picks[1].excluded,[]);
const storm = structuredClone(recipe);
storm.settings.fort_battle = {mode:"storm", type:2, wall:144, retreat:"none"};
storm.settings.enemy = {nation:107,picks:[],research:{blood:5}};
const guards = prepare(storm,"31/237").body.request;
assert.deepEqual(guards.fort_battle,storm.settings.fort_battle);
assert.deepEqual(guards.enemy.picks,[]);
assert.deepEqual(guards.player.picks[0].excluded,["u5","u6","u8"]);
const defending = structuredClone(storm);
defending.settings.attacker = "enemy";
defending.settings.player.picks = [];
defending.settings.enemy.picks = [{...own(28),nation:107,file_index:1}];
for (const fort of [true,false]) {
  if (!fort) {
    delete defending.settings.fort_battle;
    defending.settings.pd = 12;
  }
  const {body:{request},warnings} = prepare(defending);
  assert.deepEqual(request.player.picks,[]);
  assert.equal("retest_orders_hash" in request,false);
  assert.match(warnings.join(" "),fort ? /要塞自动守卫/ : /仅由省防部队/);
  assert.deepEqual(selectionNotes(defending.live,request,{orders_hash:null,player:{units:[]}}),[]);
  assert.equal(prepare(defending,"to/28").body.request.retest_orders_hash,"new");
}
defending.settings.pd = 0;
assert.throws(()=>prepare(defending),/没有我方/);
defending.settings.player.picks = [recipe.settings.player.picks[0]];
assert.equal("retest_orders_hash" in prepare(defending).body.request,false);
storm.settings.fort_battle = {mode:"combined", type:2, inside:[237]};
storm.live.groups[0].units[0].order.destination=237;
assert.deepEqual(prepare(storm,"combined/237").body.request.player.picks.map(p=>p.excluded),
  [["u3","u4"],["u5","u6","u7"],["u12"]]);
const mixed = structuredClone(storm);
mixed.live.groups[0].units.push(
  {...leader(9),order:{code:2,destination:237}},troop(10,9),
  {...leader(11),order:{code:46,destination:237}},troop(12,11),
  {...leader(13),order:{code:2,destination:123}},troop(14,13));
assert.deepEqual(targets(mixed.live).get("to/237"),["Leader 1","Leader 11"]);
assert.equal(targets(mixed.live).has("to/123"),false);
for (const key of ["to/237","combined/237"]) {
  const selected = prepare(mixed,key).body.request.player.picks;
  assert.deepEqual(selected[0].excluded,["u3","u4","u9","u10","u13","u14"]);
  assert.equal(selected.some(p=>p.province===237),key==="combined/237");
}
assert.deepEqual(prepare(mixed).body.request.player.picks[1].excluded,["u1","u2"]);
const custom = {kind:"custom",province:0,phase:"before",nation:79,file_index:0,
  excluded:["c7.1"],groups:[{id:7,count:2,commander:false,captain:{uid:3}}]};
mixed.settings.player.picks.push(custom);
mixed.settings.enemy=recipe.settings.enemy;
const reassigned = prepare(mixed,"to/237").body.request;
const {file_index,...savedCustom} = custom;
assert.deepEqual(reassigned.player.picks.at(-1),{...savedCustom,sourceId:"archive"});
assert.deepEqual(reassigned.enemy,r.enemy);
assert.match(selectionNotes(mixed.live,reassigned,{orders_hash:"new",
  player:{units:[],warnings:["未编队士兵"]},enemy:{warnings:["估计"]}}).join(" "),
  /保留自建军.*我方 · 未编队士兵.*敌方 · 估计/);
assert.throws(()=>prepare(recipe,"to/777"),/没有找到/);
const solo = structuredClone(recipe);
solo.settings.player.picks=[];
solo.settings.player.pretender={uid:0,nation:79,originalScript:[99],items:[5],original:[1]};
solo.live.god={uid:0,commander:"Hero",script:{slots:[{id:1},{marker:65535}]},equipment:{items:[1]}};
assert.deepEqual(prepare(solo).body.request.player.pretender,
  {uid:0,nation:79,originalScript:[1,65535],items:[5],original:[1]});
solo.live.god.uid=8;
assert.throws(()=>prepare(solo),/神明/);
const fallback = structuredClone(recipe);
fallback.live.orders_hash=null;
fallback.live.stale_orders=true;
assert.match(prepare(fallback).warnings.join(" "),/不匹配/);
assert.throws(()=>prepare(fallback,"to/28"),/无法按目的省/);
console.log("Verified both retest selection policies, including fort variants, gear resets and archived sources.");
