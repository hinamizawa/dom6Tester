"use strict";

const {test} = require("node:test");
const assert = require("node:assert/strict");
const vm = require("node:vm");
const fs = require("node:fs");
const script = fs.readFileSync(require.resolve("../dom6arena/desktop_web/fort-battle.js"),"utf8");
const logic = require("../dom6arena/desktop_web/fort-battle.js");

function desktop() {
  const nodes = new Map();
  class Node {
    constructor(tag, text) {
      this.tag = tag;
      this.textContent = text;
      this.dataset = {};
      this.children = [];
      this.validity = {valid:true};
    }
    get valueAsNumber() { return Number(this.value); }
    append(...items) { this.children.push(...items); }
    replaceChildren(...items) { this.children = items; }
    querySelector(selector) { return id(selector); }
    querySelectorAll(selector) {
      return this.children.flatMap(label => label.children).filter(n=>n.tag==="input" &&
        (selector==="input" || n.checked));
    }
  }
  function id(name) {
    if (!nodes.has(name)) nodes.set(name,new Node("div"));
    return nodes.get(name);
  }
  id("mode").value = "prebattle";
  id("battle-type").value = "field";
  id("fort-retreat").value = "arena";
  id("attacker").value = "player";
  const army = (label, value) => ({label, nation:{value, options:[{value:"107"}], selectedOptions:[{textContent:label}]},pretender:{}});
  const page = {id, element:(tag,text)=>new Node(tag,text), options(){}, fillResearch(){}, refreshProvince(){},
    armies:{player:army("我方","67"),enemy:army("敌方","")},
    selections:{player:[{province:250,units:[1,2],excluded:["one"]},{province:7,units:[1],excluded:[]}], enemy:[]},
    province:250, info:{turn:42, provinces:{250:{fort:{id:2, owner:107, wall:187, name:"堡垒"}}}},
    Workbench:{fortField(land){page.land=land;}}, retentionHint(){}, status(){},
    refreshArmies(){page.FortBattle.refresh();}};
  vm.runInNewContext(script, page);
  page.FortBattle.init({1:"木栅堡",2:"堡垒",31:"黄铜之城"});
  return page;
}

test("configured retreat is a default, saved storms keep their own exits",()=>{
  const {id,FortBattle:f}=desktop();
  f.init({1:"木栅堡",2:"堡垒"},"none");
  assert.equal(id("fort-retreat").value,"none");
  f.restore({mode:"storm",type:2,wall:0,retreat:"arena"});
  assert.equal(f.request().retreat,"arena");
  f.restore(null);
  assert.equal(id("fort-retreat").value,"none");
});

test("calculator sets wall, type and holder for a guards-only storm without editing either army",()=>{
  const {id,FortBattle:f,selections,armies,info} = desktop();
  const original = structuredClone(selections);
  assert.equal(f.request(),null);
  f.fromMap(true,85);
  assert.equal(id("mode").value,"auto");
  assert.equal(id("pd-settings").hidden,true);
  assert.equal(armies.enemy.nation.value,107);
  assert.match(id("fort-note").textContent,/仅有自动守卫/);
  assert.match(id("fort-note").textContent,/已破墙/);
  assert.deepEqual(structuredClone(f.request()),{mode:"storm",type:2,wall:85,inside:[],retreat:"arena"});
  assert.equal(info.provinces[250].fort.wall,187);
  assert.deepEqual(original,selections);
  armies.enemy.nation.value="57";
  f.fromMap(true,0);
  assert.match(id("fort-note").textContent,/与记录 #107 不同/);
  assert.equal(armies.enemy.nation.value,"57");
  assert.equal(f.request().wall,0);
  id("battle-type").value="field";
  id("battle-type").onchange();
  assert.equal(id("mode").value,"prebattle");
  assert.equal(id("pd-settings").hidden,false);
  assert.equal(f.request(),null);
});

test("storming the selected player's fort assigns the outside army to attack",()=>{
  const {id,FortBattle:f,armies,info} = desktop();
  info.provinces[250].fort.owner = 67;
  info.provinces[250].owner = 107;
  f.fromMap(true);
  assert.equal(id("attacker").value,"enemy");
  assert.equal(armies.enemy.nation.value,107);
  assert.equal(f.request().wall,187);
});

test("restored combined relief splits sources, keeps the pretender and both sides can attack",()=>{
  const {id,FortBattle:f,armies} = desktop();
  armies.player.pretender.selected={province:42};
  const model={mode:"combined",type:31,inside:[250,42],retreat:"arena",wall:null};
  f.restore(f.settings(model));
  assert.deepEqual(structuredClone(f.request()), model);
  assert.match(id("fort-note").textContent,/要塞归 我方/);
  assert.match(f.describe(model),/#250、#42/);
  id("attacker").value="enemy";
  f.refresh();
  assert.match(id("fort-note").textContent,/要塞归 敌方/);
  assert.deepEqual(structuredClone(f.request().inside),[]);
  for (const mode of ["relief","breakout"]) {
    f.restore(f.settings({...model,mode,retreat:"none"}));
    assert.deepEqual(structuredClone(f.request()),{...model,mode,retreat:"arena",inside:[]});
  }
  for (const change of [{mode:"bogus"},{type:23},{wall:-1},{wall:32768},{inside:["42"]},{retreat:"7"}])
    assert.throws(()=>f.settings({...model,...change}));
  f.restore(null);
  assert.equal(f.request(),null);
});

test("fort ownership is distinct from field control and unobserved retreats are not counted as zero",()=>{
  const base = {player:67, enemy:107, winner:67};
  const a = {...base,fort_battle:{mode:"storm",type:2,field_owner:67,fort_owner:107,captured:false,
    retreats:{player:0,enemy:4,player_dead:2,enemy_dead:null},guards:{troops_lost:12,commanders_lost:1}}};
  const b = {...base,fort_battle:{mode:"storm",type:2,field_owner:67,fort_owner:null,captured:null}};
  const summary = logic.statistics([a,b]);
  assert.equal(summary["攻方夺堡"],"0 / 1");
  assert.equal(summary["夺堡未核实"],1);
  assert.match(summary["战后城外控制"],/我方 2/);
  assert.match(summary["战后要塞控制"],/敌方 1 · 未知 1/);
  assert.equal(summary["敌方已追踪 (异省生还 / 撤退死亡)"],"4 (1 场) / —");
  assert.equal(summary["我方已追踪 (异省生还 / 撤退死亡)"],"0 (1 场) / 2 (1 场)");
  assert.equal(summary["自动守卫累计损失 (兵 / 将)"],"12 (1 场) / 1 (1 场)");
  assert.deepEqual(logic.statistics([base]),{});
});
