"use strict";

const {test} = require("node:test");
const assert = require("node:assert/strict");
const {forecast, infer, aggregate, wallLabel} = require("../dom6arena/desktop_web/siege.js");

test("fractional contributions combine across picks, but guards truncate independently", () => {
  const pick = (count, attack10, repair10, attacking=true, repairing=true) =>
    ({units:[{count, attack10, repair10, attacking, repairing}]});
  const several = [pick(2, 9, 3), pick(1, 9, 3, false), pick(1, 3, 1, true, false)];
  assert.equal(aggregate(several, "attack").points, 3);
  assert.equal(aggregate(several, "attack", true).points, 2);
  assert.equal(aggregate(several, "repair", true).points, 0);
  assert.equal(aggregate(several, "repair", true).points + aggregate([pick(1,0,9)], "repair").points, 0);
  assert.equal(aggregate([pick(30,62,6)], "attack").points, 186);
  assert.equal(aggregate([pick(1,null,6)], "attack").points, null);
  const mount = pick(10,17,4);
  mount.units[0].unsquadded = true;
  for (const recorded of [true,false]) {
    assert.equal(aggregate([mount],"attack",recorded).points,0);
    assert.equal(aggregate([mount],"repair",recorded).points,4);
  }
});

test("apply a reduced cap before damage, breach time and deadline", () => {
  assert.deepEqual(forecast(600,500,84,34,false,1), {surplus:50,damage:50,next:450,turns:10,extra:450});
  assert.equal(forecast(600,500,33,34,true,1).next,500);
  assert.equal(forecast(600,500,85,34,true,5).turns,20);
  assert.equal(forecast(null,500,84,34,false,1).next,null);
});

test("wall, deadline and Immaculate Fort", () => {
  assert.deepEqual(forecast(187,200,43,30,false,1),{turns:15,surplus:13,damage:13,next:174,extra:174});
  assert.deepEqual(forecast(187,200,43,30,true,1),{turns:32,surplus:13,damage:6,next:181,extra:361});
  assert.deepEqual(forecast(187,200,31,30,true,187),{turns:null,surplus:1,damage:0,next:187,extra:1});
  assert.deepEqual(forecast(195,200,40,50,true,10),{turns:null,surplus:-10,damage:-10,next:200,extra:50});
  assert.equal(forecast(0,200,0,100,false,1).turns,0);
  assert.equal(forecast(1,200,100,100,false,1).turns,null);
  assert.equal(forecast(null,200,100,1,false,1).turns,null);
  assert.equal(forecast(10,null,1,100,false,1).next,null);
  assert.equal(forecast(10,null,100,1,false,1).next,0);
});

test("minimum deadline increment agrees with repeated siege ticks", () => {
  for (const immaculate of [false,true]) for (const wall of [1,2,15,16,100,501])
    for (const difference of [-25,-1,0,1,2,3,20,32]) for (const h of [1,2,5,20]) {
      const f = forecast(wall,1000,50+difference,50,immaculate,h);
      const tick = extra => {
        let left = wall;
        const n = difference + extra;
        for (let i = 0; i < h && left; i++)
          left = Math.min(1000,Math.max(0,left-(immaculate && n > 0 ? n >> 1 : n)));
        return left;
      };
      assert.equal(tick(f.extra),0);
      if (f.extra) assert.ok(tick(f.extra-1)>0);
    }
});

test("inference is conditional, uses a range where necessary and skips capped observations", () => {
  assert.deepEqual(infer(200,187,200,69,false),{low:56,high:56});
  assert.deepEqual(infer(200,187,200,69,true),{low:42,high:43});
  assert.deepEqual(infer(443,476,500,1,true),{low:34,high:34});
  assert.deepEqual(infer(187,187,200,5,true),{low:4,high:5});
  assert.deepEqual(infer(187,187,200,5,true,true),{low:4,high:4});
  assert.deepEqual(infer(187,180,200,55,true,true),{low:41,high:41});
  assert.deepEqual(infer(200,187,200,69,true,true),{conflict:true});
  for (const [previous,now] of [[200,0],[187,200],[null,187],[222,187],[187,null]])
    assert.equal(infer(previous,now,200,69,false),null);
  assert.match(wallLabel({wall:0, siege_notice:"breached"}), /城墙 0.*已破墙/);
  assert.match(wallLabel({wall_base:200}), /未知/);
});
