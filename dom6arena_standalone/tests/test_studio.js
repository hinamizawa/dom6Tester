"use strict";
const {test} = require("node:test");
const assert = require("node:assert/strict");
const vm = require("node:vm");
const fs = require("node:fs");
const source = fs.readFileSync(require.resolve("../dom6arena/desktop_web/studio.js"), "utf8");

function desktop() {
  const nodes = new Map(), calls = [];
  class Node {
    constructor(tag, text) { this.tag = tag; this.textContent = text; this.children = []; }
    set id(value) { nodes.set(value, this); }
    append(...nodes) { this.children.push(...nodes); }
    after(...nodes) { this.append(...nodes); }
    setAttribute() {}
    replaceChildren(...nodes) { this.children = nodes; }
    cloneNode() { return new Node(this.tag); }
    showModal() { this.open = true; }
    querySelector(tag) { return this.children.find(n => n.tag === tag); }
  }
  function id(name) {
    if (!nodes.has(name)) nodes.set(name, new Node("div"));
    return nodes.get(name);
  }
  const page = {id, element: (tag, text) => new Node(tag, text), document: {body: new Node("body")},
    clearTimeout, setTimeout, api: async (route, args, data) => {
      calls.push({route, args, data});
      if (route === "tests") return {entries: [{batch: "batch", game: "Game", turn: 5, size: 20}], warnings: []};
      return {plans: [], warnings: []};
    }};
  vm.runInNewContext(source, page);
  return {id, calls, studio: page.Studio, page};
}

test("studio retests load their own controls from the delayed Web defaults", () => {
  const {id,studio} = desktop();
  id("studio-retention").value = "typical";
  studio.applyDefaults({retention:"reports_only",compress_replays:false});
  assert.equal(id("studio-retention").value, "reports_only");
  assert.equal(id("studio-compress-replays").checked, false);
  studio.applyDefaults({retention:"representative",compress_replays:true});
  assert.equal(id("studio-retention").value, "representative");
  assert.equal(id("studio-compress-replays").checked, true);
});

test("direct history restores the selected frozen revision only after confirmation", async () => {
  const {page,studio} = desktop();
  const ref = {id:"P123",version:1,sha256:"a".repeat(64)}, recipe = {warnings:["verify"]};
  let accepted = false, loaded = 0;
  page.keepIds = () => "existing";
  page.replacementLoss = keys => {
    assert.deepEqual([...keys],["player","enemy"]);
    return "both armies selected";
  };
  page.confirm = text => {
    assert.match(text,/verify[\s\S]*both armies selected/);
    return accepted;
  };
  page.api = async (route, args, data) => {
    assert.equal(route,"studio");
    if (data.op === "list") return {plans:[{id:ref.id,head:2,versions:[ref,{sha256:"b".repeat(64)}]}]};
    assert.equal(data.op,"rebuild");
    assert.equal(data.keep,"existing");
    assert.equal(data.player,ref);
    assert.equal(data.enemy,ref);
    return recipe;
  };
  page.reuseBatch = (batch, body) => {
    assert.equal(batch,null);
    assert.equal(body,recipe);
    ++loaded;
    return true;
  };
  await assert.rejects(studio.restoreHistory({...ref,version:2}), /原方案版本/);
  assert.equal(await studio.restoreHistory(ref),false);
  assert.equal(loaded,0);
  accepted = true;
  assert.equal(await studio.restoreHistory(ref),true);
  assert.equal(loaded,1);
});

test("reuse checks the original independent draft and exclusions before updating the battlefield", async () => {
  const source = fs.readFileSync(require.resolve("../dom6arena/desktop_web/reuse.js"), "utf8");
  const formation = {version:1,base:"G025.01",extra:"none",groups:[{id:141,count:1,troops:[{id:139,count:35}]}]};
  const pick = {kind:"scout",copy:"scout",province:201,nation:0,formation,excluded:["u2"],
                rosterHash:"original",title:"Custom scouts"};
  const turn = {id:"archived",turn:38,archive:true,planes:[{}],nations:{67:"Ind",0:"Independents"}};
  const settings = {mode:"auto",terrain:"plains",attacker:"player",retention:"reports_only",
    player:{nation:67,picks:[{kind:"own",copy:"own",nation:67,province:41}]},
    enemy:{nation:68,source_nation:0,picks:[pick]}};
  const stop = new Error("preview only");
  const page = {running:false,structuredClone,Workbench:{terrainOption(){}},pruneAdjustments:()=>0,
    armies:{player:{},enemy:{}}, id:key=>({options:[{value:settings[key]}]}),
    api:async (action,args,data) => {
      if (action==="preview") {
        assert.deepEqual(data.enemy[0].formation,formation);
        assert.equal(data.enemy[0].title,pick.title);
        assert.equal(data.enemy[0].excluded[0],"u2");
        throw stop;
      }
      assert.equal(action,"roster");
      if (data.side==="enemy") {
        assert.deepEqual(data.pick.formation,formation);
        assert.notEqual(data.pick.formation,formation);
        assert.equal(data.pick.rosterHash,"original");
      }
      return {units:[{key:"u1"},{key:"u2"}],rosterHash:data.pick.rosterHash};
    }};
  const reuse = vm.runInNewContext(source + "\nreuseBatch",page);
  await assert.rejects(reuse(null,{settings,sources:[turn,turn]}), error => error === stop);
});

test("historical reuse preserves both sides' record-bound formation edits through preview", async () => {
  const script = fs.readFileSync(require.resolve("../dom6arena/desktop_web/reuse.js"), "utf8");
  const layouts = [
    {record:"left",slot:-1,changes:{x:-8,y:1}},
    {record:"left",slot:3,changes:{formation:4,stance:6}}
  ];
  const own = {kind:"own",copy:"own",province:44,nation:67,layouts,excluded:["u2"]};
  const battle = {kind:"battle",copy:"attacker",province:92,nation:14,seq:2,seed:8314};
  const opponent = {...battle,phase:"after",layouts:[{record:"right",slot:1,changes:{target:5}}]};
  const turn = {id:"archived",turn:33,archive:true,planes:[{}],nations:{67:"Ind",14:"Pyrene"},
    reports:{92:[battle]}};
  const settings = {mode:"auto",terrain:"plains",attacker:"player",retention:"reports_only",
    player:{nation:67,picks:[own]},enemy:{nation:14,picks:[opponent]}};
  const stop = new Error("preview only");
  const page = {running:false,structuredClone,Workbench:{terrainOption(){}},pruneAdjustments:()=>0,
    armies:{player:{},enemy:{}},id:key=>({options:[{value:settings[key]}]}),
    api:async (action,args,data) => {
      if (action==="preview") {
        assert.deepEqual(data.player[0].layouts,own.layouts);
        assert.deepEqual(data.enemy[0].layouts,opponent.layouts);
        assert.equal(data.enemy[0].phase,"after");
        assert.equal(data.player[0].excluded[0],"u2");
        data.player[0].layouts[0].changes.x=1;
        assert.equal(own.layouts[0].changes.x,-8);
        throw stop;
      }
      assert.equal(action,"roster");
      const original = data.side==="enemy" ? opponent : own;
      assert.deepEqual(data.pick.layouts,original.layouts);
      assert.notEqual(data.pick.layouts,original.layouts);
      return {units:[{key:"u1"},{key:"u2"}],rosterHash:"fresh"};
    }};
  const reuse = vm.runInNewContext(script + "\nreuseBatch",page);
  await assert.rejects(reuse(null,{settings,sources:[turn,turn]}), error => error === stop);
});

test("optional tactical world and compression never silently override reports-only defaults", () => {
  const {id, studio} = desktop();
  const recipe = {mode: "auto", retention: "reports_only"};
  studio.options(recipe);
  assert.equal(!!recipe.keep_opening, false);
  assert.equal(!!recipe.compress_replays, false);
  assert.equal(recipe.retention, "reports_only");
  id("keep-opening").checked = id("compress-replays").checked = true;
  studio.options(recipe);
  assert.equal(recipe.keep_opening, true);
  assert.equal(recipe.compress_replays, true);
  const prebattle = {mode: "prebattle"};
  studio.options(prebattle);
  assert.deepEqual(prebattle, {mode: "prebattle"});
});

test("tree loads without jobs and archived view forwards only a library identifier", async () => {
  const {id, calls, studio} = desktop();
  await id("open-studio").onclick();
  assert.equal(id("studio").open, true);
  assert.deepEqual(calls.map(item => item.route), ["studio", "tests"]);
  assert.equal(calls[0].data.op, "list");
  assert.equal(id("studio").children.at(-1).children.length, 1);
  await studio.viewTurn("abc");
  assert.deepEqual({...calls.at(-1).data}, {op: "view", libraryId: "abc"});
});
