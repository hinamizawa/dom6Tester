"use strict";
const {test} = require("node:test");
const assert = require("node:assert/strict");
const checks = require("../dom6arena/desktop_web/script-check.js");
const guide = require("../dom6arena/desktop_web/guide-filters.js");
const editor = require("../dom6arena/desktop_web/custom.js");

test("research minima ignore rituals, markers, unknown IDs and priest eligibility",()=>{
  const spells={
    224:{school:"7",path1:"9",pathlevel1:"3"},
    1:{school:"3",researchlevel:9,path1:1,pathlevel1:3,path2:2,pathlevel2:1,gemcost:2},
    2:{school:"2",researchlevel:8,path1:4,ritual:1},
    3:{school:"3",researchlevel:5,path1:1,gemcost:2},
    4:{school:"5",researchlevel:0,path1:3}
  };
  const unit={paths:[0,2,0,0,0,0,0,0,0,3],gems:[0,3],script:{slots:[{marker:65535},...[1,2,3,224,12345,4].map(id=>({id}))]}};
  const source={nation:13,recorded_spells:[1,2,3,4]}, levels={cons:4,evo:3,thau:6};
  const result=checks.scan([{unit,source}],spells,levels,13);
  assert.deepEqual(result.changes,{cons:9});
  assert.equal(levels.cons,4);
  assert.equal(result.rows.length,6);
  assert.equal(result.rows[0].round,2);
  assert.match(result.rows[0].issues.join(" "),/A2.*W0/);
  assert.match(result.rows[2].issues.join(" "),/累计需 4/);
  assert.deepEqual(result.rows[3].issues,["本国神术表未列入"]);
  assert.match(result.rows[4].issues.join(" "),/资料不足/);
  assert.deepEqual(checks.scan([{unit,source}],spells,levels,14).rows[3].issues,["本国法术表待核实"]);
});
test("linked path gains, repeated rolls and zero outcomes",()=>{
  const levels=guide.distributions({F:"1",nbr1:"2",rand1:"100",link1:"2",mask1:"384",rand2:"25",mask2:"512"});
  assert.deepEqual(levels,{F:{1:.25,3:.5,5:.25},A:{0:.25,2:.5,4:.25},W:{0:.75,1:.25}});
  const sites=guide.facets("site",[{level:"0",lab:"1",recruits:["Sage"]}]);
  assert.deepEqual(sites.flatMap(f=>f.choices.map(c=>c[0])).sort(),["0","实验室","可招募","Sage"].sort());
});
test("custom role and nation match one row, equipment counts occupied hands",()=>{
  const unit=[44,"Rider",8,0,[],false,false,false];
  const row={recruit:["EA A · 城堡士兵","EA B · 城堡指挥官"],mask1:128};
  assert.equal(editor.matches(unit,row,"EA A","指挥官","",""),false);
  assert.equal(editor.matches(unit,row,"EA B","指挥官","magic","F"),true);
  assert.equal(editor.matches(unit,row,"","","mod",""),false);
  const gear=new Map([[1,{type:"2-h wpn"}],[2,{type:"shield"}]]);
  assert.match(editor.capacity([["hands",2,["2-h wpn","shield"]]],[1,2,42],gear),/3\/2 超额.*#42/);
  assert.match(editor.capacity(null,[],gear),/未知/);
});
