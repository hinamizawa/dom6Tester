"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const {school, snapshot, change, targets, schedule} = require("../dom6arena/desktop_web/research-points.js");
const profile = (level, points) => ({levels: {evo: level, enc: 0}, points: {evo: points, enc: 0}});
const read = (...profiles) => snapshot(profiles, ["evo", "enc"], 2);

test("queue targets preserve repeats, empty queues and progress zero",()=>{
  const p=profile(0,0), names={evo:"E",enc:"C"};
  assert.deepEqual(targets(p,["evo","evo","enc"],0,names),{next:"E1",later:"E2 → C1",remaining:20});
  assert.deepEqual(targets(p,[],0,names),{next:null,later:"",remaining:null});
  assert.equal(targets({...p,queue_conflict:true},["evo"],0,names),null);
  assert.equal(targets(p,null,0,names),null);
  assert.equal(targets(p,["evo"],null,names).remaining,null);
});

test("a changed price schedule blocks the interval even with a manual override",()=>{
  assert.equal(schedule([0,0],4,false).price,0);
  assert.equal(schedule([null,0],4,false).price,null);
  assert.equal(schedule([null,0],4,true).price,4);
  assert.equal(schedule([0,1,0],0,true).price,null);
  assert.ok(schedule([2,3],3,false).warning);
});

test("each selected schedule starts at its own first price", () => {
  for (const [i, price] of [20, 25, 50, 100, 200].entries()) {
    assert.deepEqual(school(profile(0, 0), "evo", i), {spent: 0, remaining: price});
  }
  assert.equal(school(profile(8, 10), "evo", 4).remaining, 14890);
  assert.equal(school(profile(1, 0), "evo", null), null);
});

test("level changes include the balance of the old level and every intervening level", () => {
  const old = read(profile(2, 190)), current = read(profile(4, 17));
  assert.deepEqual(change(old, current, 4), {gains: {evo: 427, enc: 0}, total: 427, average: 106.75});
  assert.equal(change(old, old, 1).average, 0);
  assert.equal(change(old, current, 0).average, null);
  assert.equal(change(current, old, 2).total, null);
});

test("disputed partial points block both neighbouring intervals for that school", () => {
  const earlier = read(profile(4, 0)), next = read(profile(4, 180));
  const disputed = read(profile(4, 40), profile(4, 41));
  assert.deepEqual(disputed, {evo: null, enc: 0});
  assert.equal(change(earlier, disputed, 1).total, null);
  assert.deepEqual(change(disputed, next, 1), {gains: {enc: 0}, total: null, average: null});
  assert.deepEqual(read(profile(4, 0), profile(4, 0)), earlier);
});

test("missing, invalid, capped or decreasing progress never means zero gain", () => {
  const earlier = read(profile(0, 41));
  for (const value of [undefined, {}, profile(0, -1), profile(0, 50), profile(9, 0),
                       profile(0, null), profile(0, 40)]) {
    assert.equal(change(earlier, read(value), 1).average, null);
  }
});
