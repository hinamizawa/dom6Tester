"use strict";
const {test}=require("node:test");
const assert=require("node:assert/strict");
const fs=require("node:fs"),path=require("node:path");
const {identify,duplicate,fixedPaths,compareDrafts,rigidMove,previewScripts,positions}=require("../dom6arena/desktop_web/arena-design.js");
const {scan}=require("../dom6arena/desktop_web/script-check.js");
const example=key=>JSON.parse(fs.readFileSync(path.join(__dirname,"../examples",key+".json"),"utf8"));
function rolls(plan){
 return plan.sides.flatMap((s,b)=>s.leaders.map((c,i)=>({key:c.key,id:c.id,tag:"AB"[b]+String(i+1).padStart(2,"0"),paths:[i+1,...Array(9).fill(0)]})));
}
test("all community presets acquire persistent identities and expected counts",()=>{
 for(const [key,sizes] of Object.entries({basic:[15,15],web:[16,15],earth:[16,15],ph:[8,25],phLight:[8,25],phIron:[28,25],phWind:[28,7]})){
  const plan=identify(example(key)),before=structuredClone(plan),list=positions(plan);
  assert.deepEqual(identify(plan),before);
  assert.ok(list.size>0);
  assert.deepEqual(plan.sides.map(s=>s.leaders.reduce((n,c)=>n+1+c.squads.reduce((k,g)=>k+g.count,0),0)),sizes);
  assert.deepEqual(compareDrafts(plan,identify(example(key))),[]);
 }
});
test("cloning also changes the identities of subordinate troops",()=>{
 const plan=identify(example("phIron")),original=plan.sides[0].leaders[4],clone=duplicate(original);
 assert.notEqual(clone.key,original.key);
 assert.notEqual(clone.squads[1].key,original.squads[1].key);
 clone.pos[0]++;assert.notEqual(clone.pos[0],original.pos[0]);
 plan.sides[1].leaders[0].key=original.key;
 assert.throws(()=>identify(plan),/标识/);
});
test("rolls bind by identity through reorder and keep deliberately empty paths",()=>{
 const plan=identify(example("phIron")),roster=rolls(plan),leaders=plan.sides[0].leaders;
 leaders[2].paths=Array(10).fill(0);leaders.reverse();
 const result=fixedPaths(plan,roster);
 assert.equal(result.sides[0].leaders[0].paths[0],8);
 assert.equal(result.sides[0].leaders[5].paths[0],0);
 assert.equal(leaders[0].paths,null);
 for(const bad of [roster.slice(1),[...roster,roster[0]],[{...roster[0],id:37},...roster.slice(1)],[{...roster[0],paths:[1]},...roster.slice(1)]]){
  assert.throws(()=>fixedPaths(plan,bad));
 }
 assert.deepEqual(compareDrafts(plan,structuredClone(plan)),[]);
});
test("old reports require explicit compatibility mode and verified tags",()=>{
 const plan=example("web"),r=rolls(plan).reverse();
 assert.throws(()=>fixedPaths(plan,r));
 assert.equal(fixedPaths(plan,r,{legacy:true}).sides[0].leaders[0].paths[0],1);
 r[1].tag="A01";
 assert.throws(()=>fixedPaths(plan,r,{legacy:true}));
});
test("whole selections stop together at the nearest boundary",()=>{
 const rows=[{pos:[-14,1]},{pos:[3,13]}];
 assert.deepEqual(rigidMove(rows,[0,0],[-12,14]),[-1,2]);
 assert.deepEqual(rigidMove(rows,[3,13],[15,15]),[12,2]);
});
test("script checks ignore actions and preserve unknown paths, original research and spells",()=>{
 const plan=example("web"),before=structuredClone(plan);
 const spell={school:2,researchlevel:5,path1:6,pathlevel1:2,gemcost:1};
 const [{rows,changes}]=previewScripts(plan,{656:spell},scan);
 assert.equal(rows.length,4);assert.equal(rows[0].round,2);
 assert.match(rows[0].issues.join(" "),/N1/);
 assert.match(rows[3].issues.join(" "),/累计需 4/);
 assert.deepEqual(changes,{evo:5});
 assert.deepEqual(plan,before);
});
