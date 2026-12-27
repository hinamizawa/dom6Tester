"use strict";

const {test} = require("node:test");
const assert = require("node:assert/strict");
const Strategy = require("../dom6arena/desktop_web/strategy.js");

test("wrapped map clicks use the same province in every direction and on other planes", () => {
  const file = require.resolve("../dom6arena/desktop_web/map-tools.js");
  const source = require("node:fs").readFileSync(file, "utf8");
  const node = {addEventListener() {}, querySelectorAll() { return []; }};
  const view = {x: 11.5, y: -8.25, scale: .75};
  const plane = {width: 3, height: 2, first: 271, pixels: [1, 2, 0, 3, 4, 5], anchors: Array(5)};
  const hit = require("node:vm").runInNewContext(source + "\nprovinceAt", {
    view, plane, armies: {}, id: () => node, on() {}, document: node, canvas: node
  });
  for (const dx of [-6, -3, 0, 3, 6]) for (const dy of [-4, -2, 0, 2, 4]) {
    const x = view.x + dx * view.scale, y = view.y + dy * view.scale;
    assert.equal(hit(x, y), 271);
    assert.equal(hit(x - .1, y - .1), 275);
    assert.equal(hit(x - .1, y), null);
    assert.equal(hit(x, y - .1), 273);
  }
});

test("map mode shares wrap axes and last-painted hits with the renderer", () => {
  const file=require.resolve("../dom6arena/desktop_web/map-tools.js");
  const node={addEventListener(){},querySelectorAll(){return []}};
  const project=require("node:vm").runInNewContext(require("node:fs").readFileSync(file,"utf8")+"\nmapProjection",
    {armies:{},id:()=>node,on(){},document:node,canvas:node});
  const map={width:2,height:2,pixels:[1,2,3,4],first:77,anchors:Array(4),wrap:[true,false]};
  const view={x:0,y:0,scale:10};
  const frame=project(map,view,14,14,"map");
  assert.equal(frame.pattern,"repeat-x");
  assert.equal(frame.hit(-1,0).num,78);
  assert.equal(frame.hit(0,21),null);
  frame.overlay(79,0,0,20,20,"flag");
  frame.overlay(80,0,0,9,9,"fort");
  assert.equal(frame.hit(8,8).num,80);
  assert.equal(frame.hit(10,10).num,79);
  for (const mode of ["map","single"]) {
    const fit=project(map,view,20,20,mode);
    assert.equal(fit.pattern,"no-repeat");
    assert.equal(fit.hit(-1,0),null);
  }
});

function borderMap(rows,provinces,wrap=[false,false],original=false) {
  const file=require.resolve("../dom6arena/desktop_web/cartography.js");
  const node={addEventListener(){},querySelector(){}};
  class Path {
    constructor() { this.steps=[]; }
    moveTo(x,y) { this.steps.push(["M",x,y]); }
    lineTo(x,y) { this.steps.push(["L",x,y]); }
    closePath() { this.steps.push(["Z"]); }
  }
  const layers={borders:true};
  const atlas=require("node:vm").runInNewContext(require("node:fs").readFileSync(file,"utf8")+"\nAtlas",
    {id:()=>node,on(){},document:node,canvas:node,layers,Path2D:Path,rgb:()=>[0,0,0]});
  const map={width:rows[0].length,height:rows.length,first:271,pixels:rows.flat(),wrap,terrain:{},
    anchors:provinces.map(p=>[0,0,[p.wall?"wall":"plains"]])};
  const source={provinces:Object.fromEntries(provinces.map((p,i)=>[271+i,p]))};
  map.land=atlas.landFor(map,source,original);
  const strokes=[];
  const ctx={createImageData:()=>({data:[]}),putImageData(){},save(){},restore(){},
    setLineDash(dash) {this.dash=dash;},
    stroke(path) {strokes.push([path,this.lineWidth,this.dash.length]);}};
  atlas.paint(map,ctx,false);
  return {map,atlas,ctx,layers,strokes,...map.borders};
}

test("national lines use the displayed turn's field owner, even under siege or revealed terrain",()=>{
  const {known,uncertain}=borderMap([[1,2,3,4,5,6,7]],
    [{owner:8},{owner:8,fort:{owner:4}},{owner:9},{hidden:true,owner:11},{owner:0},{owner:5},{wall:true}],undefined,true);
  assert.deepEqual(known.steps,[["M",2,0],["L",2,1]]);
  assert.deepEqual(uncertain.steps,[["M",3,0],["L",3,1],["M",5,0],["L",5,1]]);
});

test("national borders join loops and follow only real wrap axes, with lighter dashed unknown edges",()=>{
  const countries=[{owner:8},{owner:9}];
  const island=borderMap([[1,1,1],[1,2,1],[1,1,1]],countries);
  assert.equal(island.known.steps.filter(s=>s[0]==="M").length,1);
  assert.deepEqual(island.known.steps.at(-1),["Z"]);
  assert.equal(island.uncertain.steps.length,0);
  const {map,atlas,ctx,layers,strokes,known}=borderMap([[1,2],[1,2],[1,2]],countries,[true,false]);
  assert.deepEqual(known.steps,[["M",0,0],["L",0,3],["M",2,0],["L",2,3],["M",1,0],["L",1,3]]);
  const vertical=borderMap([[1],[2]],countries,[false,true]);
  assert.deepEqual(vertical.known.steps,[["M",0,0],["L",1,0],["M",0,2],["L",1,2],["M",0,1],["L",1,1]]);
  layers.borders=false;
  atlas.borders(map,ctx,.2);
  assert.equal(strokes.length,0);
  layers.borders=true;
  atlas.borders(map,ctx,.2);
  assert.deepEqual(strokes.map(s=>s[2]),[2,2,0,0]);
  assert.ok(strokes[2][1]>strokes[0][1] && strokes[2][1]*.2>2);
  assert.equal(strokes[2][0],known);
});

test("whole-team actions expand sparse matches once across all pages and keep unattached troops independent",()=>{
  const file=require.resolve("../dom6arena/desktop_web/roster.js");
  const {matchingTeams,rosterSourceLabel}=require("node:vm").runInNewContext(
    require("node:fs").readFileSync(file,"utf8")+"\n({matchingTeams,rosterSourceLabel})",{Strategy});
  const rows=records().map(unit=>({unit}));
  const rest=Array.from({length:160},(_,i)=>({unit:{key:"t"+i,leader:"u0"}}));
  const team=[rows[0],rows[2],...rest];
  const teams=new Map([[rows[0],team],[rows[1],[rows[1],rows[3]]]]);
  const byKey=new Map(rows.map(r=>[r.unit.key,r]));
  assert.deepEqual([...matchingTeams([rest[155]],byKey,teams)],team);
  assert.deepEqual([...matchingTeams([rows[0],rows[2],rows[4]],byKey,teams)],[rows[4],...team]);
  assert.match(rosterSourceLabel({kind:"own",turn:6,province:12,with_orders:true}),/T6 省 12.*匹配命令/);
  assert.match(rosterSourceLabel({kind:"battle",observer:2,nation:3,phase:"after"}),/其他视角战报战后/);
});

test("pending orders win same-turn ties for the whole squad in either selection order", () => {
  const file = require.resolve("../dom6arena/desktop_web/roster.js");
  const source = require("node:fs").readFileSync(file, "utf8");
  const select = require("node:vm").runInNewContext(source + "\nrosterSelection", {Strategy});
  const live = {kind:"own", turn:5, units:records(), excluded:[], with_orders:true};
  const archive = {...live, units:records(), with_orders:false, excluded:["u2"]};
  archive.units[2].leader = "u1";
  for (const picks of [[live, archive], [archive, live]]) {
    const {rows} = select(picks, live);
    assert.ok(rows.every(r => r.group.winner === live));
    assert.equal(rows[2].group.excluded, true);
    assert.equal(rows[2].unit.leader, "u0");
  }
  const newer = {...archive, turn:6};
  assert.ok(select([live, newer], live).rows.every(r => r.group.winner === newer));
});

test("a recorded ordinary commander keeps its identity on a pretender chassis", () => {
  const unit = {key:"u0", uid:0, id:158, commander:"Raven", pretender:false};
  const god = {...unit, pretender:true};
  assert.notEqual(Strategy.identity(unit), Strategy.identity(god));
  assert.equal(Strategy.sameGod(unit, god), false);
  assert.equal(Strategy.sameGod(god, god), true);
  assert.equal(Strategy.identity(god), Strategy.identity({...god, id:251}));
  assert.notEqual(Strategy.identity(unit), Strategy.identity({...unit, id:251}));
  assert.notEqual(Strategy.identity(god), Strategy.identity({...god, uid:1}));
  const pick = {units:[unit], province:3, excluded:[]};
  assert.throws(() => Strategy.reconcile(pick, {...pick, units:[god]}, false), /身份/);
});

function records() {
  return [
    {key:"u0", uid:0, id:30, commander:"Iris", order:{code:1,destination:42}, equipment:{items:[10]}, paths:[1]},
    {key:"u1", uid:1, id:30, commander:"Iris", order:{code:46,destination:42}},
    {key:"u2", uid:2, id:538, leader:"u0"},
    {key:"u3", uid:3, id:538, leader:"u1"},
    {key:"u4", uid:4, id:538}
  ];
}

test("an order selects the commander's actual squad, a destination combines orders", () => {
  const groups = Strategy.groups(records());
  assert.deepEqual([...groups.get("1/42")], ["u0","u2"]);
  assert.deepEqual([...groups.get("to/42")], ["u0","u1","u2","u3"]);
  assert.equal(Strategy.orderGroupLabel("1/42"),"移动 → 省 42 · #1");
  assert.equal(Strategy.orderGroupLabel("to/42"),"全部前往省 42");
  const same=records();
  same[0].order={code:6};
  same[1].order={code:43};
  assert.deepEqual([...Strategy.groups(same).get("43/")],["u1","u3"]);
  assert.notEqual(Strategy.orderGroupLabel("6/"),Strategy.orderGroupLabel("43/"));
  assert.equal(Strategy.groups(records().map(u => ({...u,order:null}))).size, 0);
  assert.equal(Strategy.orderLabel({code:2}), "隐匿");
  assert.equal(Strategy.orderLabel({code:2,destination:99}), "潜行 → 省 99");
  assert.equal(Strategy.orderLabel({code:202}), "命令 #202");
});

test("refresh preserves individual choices, manual gear and filters by default", () => {
  const pick = {province:5, units:records(), excluded:["u1","u3"], rosterHash:"old",
                adjustments:[{key:"u0",uid:0,original:[10],items:[73]}]};
  const next = {province:5, units:records().reverse(), rosterHash:"fresh"};
  next.units[2].leader = "u1";
  next.units[1].leader = "u0";
  const {updated, transfers, reset} = Strategy.reconcile(pick, next, false);
  assert.equal(transfers, 2);
  assert.equal(reset, 0);
  assert.deepEqual(updated, {...pick,units:next.units,rosterHash:"fresh"});
  assert.equal(pick.rosterHash, "old");
  const follow = Strategy.reconcile(pick, next, true);
  assert.deepEqual(follow.updated.excluded, ["u1","u2"]);
  const older = {units:[{uid:2,id:538,key:"a"},{uid:3,id:538,key:"b"},{uid:null,key:"unknown"}],excluded:["b","unknown"]};
  const merged = Strategy.refreshedPicks([pick,older],new Map([[pick,follow.updated]]));
  assert.deepEqual(merged[1].excluded,["unknown","a"]);
  assert.deepEqual(older.excluded,["b","unknown"]);
  const recycled = {...older, units:older.units.map(u => ({...u,id:999}))};
  assert.deepEqual(Strategy.refreshedPicks([pick,recycled],new Map([[pick,follow.updated]]))[1].excluded,["b","unknown"]);
  assert.equal(merged[1].units,older.units);
  delete next.units[1].leader;
  assert.deepEqual(Strategy.reconcile(pick, next, true).updated.excluded, ["u1","u3","u2"]);
  next.units[4].equipment.items = [91];
  const changed = Strategy.reconcile(pick, next, true);
  assert.equal(changed.reset, 1);
  assert.equal(changed.updated.adjustments, undefined);
  assert.deepEqual(pick.adjustments[0].items, [73]);
});

test("refresh keeps unrelated orders and only resets conflicting gear slots", () => {
  const edit = {key:"u0",uid:0,original:[0,298,284,-291,0],items:[54,0,284,-291,318],deploy:true};
  const gear = {items:[77,298,138,-291,0],slots:[{index:3,locked:true}]};
  const update = Strategy.refreshGear(edit, gear);
  assert.deepEqual(update, {edit:{...edit, original:gear.items, items:[77,0,138,-291,318]}, reset:1});
  assert.equal(Strategy.refreshGear(edit, {items:edit.items}).reset, 0);
  assert.deepEqual(Strategy.refreshGear(edit, {items:edit.items}).edit, {key:"u0",uid:0,deploy:true});
  assert.deepEqual(edit.original,[0,298,284,-291,0]);
});

test("switching sources preserves independent gear edits and skips stale identities", () => {
  const change = {key:"u0", uid:0, original:[1,2,3,4], items:[11,2,33,44]};
  const pick = {adjustments:[change, {key:"u1", uid:1, deploy:true}]};
  const units = [{key:"u0", uid:0, equipment:{items:[1,22,30,44]}}];
  const result = Strategy.refreshAdjustments(pick, units, key => key === "u0");
  assert.equal(result.reset, 1);
  assert.deepEqual(result.adjustments, [{key:"u0", uid:0, original:[1,22,30,44], items:[11,22,30,44]}]);
  assert.deepEqual(Strategy.refreshAdjustments(pick, units, () => false), {adjustments:[],reset:1});
  units[0].uid = 2;
  assert.deepEqual(Strategy.refreshAdjustments(pick, units), {adjustments:[],reset:1});
  assert.deepEqual(change.original, [1,2,3,4]);
});

test("refresh does not transfer edits to a changed, missing or duplicated identity", () => {
  const pick = {province:5, units:records(), excluded:[]};
  for (const change of [{uid:90},{id:1},{commander:null},{key:"u1"}]) {
    const units = records();
    Object.assign(units[0], change);
    assert.throws(() => Strategy.reconcile(pick, {province:5,units}, true));
  }
  assert.throws(() => Strategy.reconcile(pick, {province:5,units:records().slice(1)}, false));
});

test("role evidence deduplicates and includes gear edits, traits and all three pairs", () => {
  const mage = {id:538, paths:[1], script:{slots:[{id:1264},{id:1264},{marker:0}]},equipment:{items:[368]}};
  assert.equal(Strategy.roles(mage).get("共鸣奴").size, 3);
  assert.equal(Strategy.totals([[mage],[mage,{items:[96]}]]), "共鸣 主 0 / 奴 2 · 巫宴 主 1 / 奴 0");
  assert.equal(Strategy.roles({...mage, paths:[],id:10,script:null}).size, 0);
  const all = {script:{slots:[1263,1264,1381,1382,284,285].map(id => ({id}))}};
  assert.deepEqual([...Strategy.roles(all).keys()], Strategy.circles);
  assert.equal(Strategy.totals([[{id:464}],[{id:1367}]]), "合唱 主 1 / 奴 1");
});

test("forecast counts every selected commander and soldier once, even without a squad", () => {
  const units = records(), pick = {kind:"own",sourceId:"primary",units,excluded:[]};
  const known = new Map(units.map(u => [u.uid,{winner:pick,excluded:false}]));
  const projected = god => Strategy.projected([pick],known,god).map(([u])=>u.uid);
  assert.deepEqual(projected(), [0,1,2,3,4]);
  assert.deepEqual(projected(units[0]), [1,2,3,4]);
  known.get(3).excluded = true;
  assert.deepEqual(projected(), [0,1,2,4]);
  // A legacy partial deployment list must not hold anyone else back.
  pick.adjustments = [{key:"u1",uid:1,deploy:true}];
  pick.deployTroops = ["u4"];
  assert.deepEqual(projected(), [0,1,2,4]);
  known.get(0).winner = {};
  assert.deepEqual(projected(), [1,2,4]);
  known.get(2).excluded = known.get(4).excluded = true;
  assert.deepEqual(projected(), [1]);
});
