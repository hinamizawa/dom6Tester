"use strict";
const {test} = require("node:test");
const assert = require("node:assert/strict");
const {ground,material} = require("../dom6arena/desktop_web/terrain.js");

function sample(type, z=100, winter=false) {
  const pixels=new Uint16Array(96*96).fill(1);
  const map={width:96,height:96,pixels,heights:new Int16Array(pixels.length).fill(z)};
  return ground(map,[material({types:["fog"]}),material({types:type.split("+"),winter})]);
}
test("terrain is repeatable and distinguishes crops, hills, forest, waste and sea",()=>{
  const surfaces = ["forest","highland","mountains","farm","swamp","plains","sea","waste","cave"];
  const keys = surfaces.map(kind=>sample(kind).rgba.slice(0,80).join(","));
  assert.equal(new Set(keys).size,surfaces.length);
  assert.deepEqual(sample("farm").rgba,sample("farm").rgba);
  assert.notDeepEqual(sample("forest",300,true).rgba,sample("forest",300).rgba);
  const blend = material({types:["forest","mountains","freshwater"]});
  assert.ok(blend.forest && blend.mountain && !blend.sea);
});
test("fog conceals elevations and rivers, negative cave floor is dry",()=>{
  assert.deepEqual(sample("fog",-32000).rgba,sample("fog",500,true).rgba);
  assert.equal(sample("plains",-32000).wet[0],2);
  assert.equal(sample("sea",0).wet[0],1);
  assert.equal(sample("cave",-100).wet[0],0);
  assert.equal(sample("wall",-32000).wet[0],0);
});
