"use strict";
const {test} = require("node:test");
const assert = require("node:assert/strict");
const guide = require("../dom6arena/desktop_web/guide-filters.js");

test("campaign spell evidence is scoped to actual spell IDs, including an empty list", () => {
  const spells = [{id:"200", school:"0"}, {id:"201", school:"-1"}];
  assert.equal(guide.facets("spell",spells,[],null).length,1);
  assert.equal(guide.facets("spell",spells,[],{recorded_spells:[]})[1].choices.length,1);
  const [school,known] = guide.facets("spell",spells,["召唤"],{recorded_spells:[200]});
  assert.ok(school.match(spells[0],"0"));
  assert.ok(known.match(spells[0],"已列入"));
  assert.ok(!known.match(spells[1],"已列入"));
  assert.equal(guide.available({}),null);
});

test("no inferred recruitment, terrain or forge cost for missing data", () => {
  const rows = [{recruit:["MA A · 城堡指挥官","EA A · 无堡士兵"]},{}];
  const [countries,roles] = guide.facets("unit",rows);
  assert.equal(countries.choices.length,2);
  const matchRole = role => guide.matches("unit",rows[0],
    [row => countries.match(row,"MA A"), row => roles.match(row,role)]);
  assert.ok(matchRole("城堡指挥官"));
  assert.ok(!matchRole("无堡士兵"));
  assert.ok(!roles.match(rows[1],"无堡士兵"));
  assert.ok(countries.match(rows[0],"MA A"));
  assert.deepEqual(guide.locations({loc:514}),["2","512"]);
  assert.deepEqual(guide.income({F:0,A:"1",sup:"10",gold:-1}),["A","sup"]);
  assert.equal(guide.forge({mainpath:"E",mainlevel:"1",secondarypath:"D",secondarylevel:2,itemcost2:50}),"5E + 15D");
  assert.equal(guide.forge({mainpath:"B",mainlevel:0}),null);
  assert.equal(guide.forge({mainlevel:1}),null);
  assert.equal(guide.facets("site",[{id:2}]).length,0);
  assert.ok(guide.facets("item",[{level:0}])[0].match({constlevel:"0"},"0"));
});
