"use strict";

const {test} = require("node:test");
const assert = require("node:assert/strict");
const vm = require("node:vm");
const fs = require("node:fs");
const path = require("node:path");
const script = name => fs.readFileSync(path.join(__dirname, "../dom6arena/desktop_web", name), "utf8");

function harness() {
  const inputs = [];
  function element(tag) {
    const node = {append(){}, after(){}, setAttribute(){}, insertBefore(){}, querySelector(){ return node; }};
    if (tag === "input") inputs.push(node);
    node.parentNode = node;
    return node;
  }
  const context = {id:element, element, layerMenu:element(), on(){}, updateLayers(){},
    document:{body:element()}, refreshProvince(){}, inputs};
  vm.runInNewContext(script("turn-intel.js"), context);
  return context;
}

test("An empty latest battle leaves old leads dated and rehosts separate", () => {
  const {TurnIntel} = harness();
  const src = {turn:8, turn_hash:"active", provinces:{3:{sites:[99]}}};
  const index = TurnIntel.siteIndex(src, {reports:[
    {turn:6, turn_hash:"past", province:3, sites:[6,6,99]},
    {turn:7, turn_hash:"empty", province:3, sites:[]},
    {turn:8, turn_hash:"rehost", province:3, sites:[8]},
    {turn:9, turn_hash:"future", province:3, sites:[9]}
  ]});
  assert.deepEqual(Array.from(index.get(3), o => o.site), [99,6,6]);
  assert.match(index.get(3)[0].label, /本回合/);
  assert.match(index.get(3)[1].label, /T6 仅旧战报/);
});

test("site history matches each occurrence separately when one copy disappears",()=>{
  const {TurnIntel}=harness();
  const source={turn:3,turn_hash:"now",provinces:{4:{sites:[]}}};
  const history={reports:[{turn:1,turn_hash:"one",province:4,sites:[11,11]},
    {turn:2,turn_hash:"two",province:4,sites:[11]}]};
  const items=TurnIntel.siteIndex(source,history).get(4);
  assert.deepEqual(Array.from(items,s=>s.state),["latest","past"]);
  assert.deepEqual(Array.from(items,s=>[...s.turns]),[[2,1],[1]]);
  source.provinces[4].sites=[11];
  assert.deepEqual(Array.from(TurnIntel.siteIndex(source,history).get(4),s=>s.state),["current","past"]);
});

test("scout shares disclose contradictions and models are proportional and bounded",()=>{
  const {TurnIntel}=harness();
  const report={total:15,units:[{count:10},{count:14}]};
  assert.deepEqual({...TurnIntel.scoutShares(report)},{denominator:24,remainder:-9,accounted:24});
  assert.equal(TurnIntel.scoutShares({...report,total:31}).remainder,7);
  const ranks=TurnIntel.modelRanks([[5,4],[6,10],[7,30]],128,4);
  assert.equal(ranks.length,24);
  assert.equal(ranks.filter(n=>n===7).length,18);
  assert.equal(ranks.includes(5),false);
  assert.equal(TurnIntel.modelRanks([[5,4]],32,16).length,2);
});

test("Merged picker uses the exact observer and turn without changing map intelligence", () => {
  const c = harness();
  const src = {id:"first", turn_hash:"abcde", turn:3, signature:{campaign:"world"}, provinces:{1:{own_units:4}},
    filename:"a.trn", nations:{7:"X",8:"Y"}, reports:{}, nation:7};
  const other = {...src, id:"other", turn_hash:"fghij", nation:8, filename:"b.trn",
    reports:{1:[{seq:4, copy:"defender", nation:8, counts:[30,20]}]}};
  c.info = src;
  c.province = 1;
  c.loadedTurns = () => [src,other,{...other,id:"same"},{...other,turn_hash:"xyz",turn:4}];
  const choices = [{title:"view",kind:"own"}];
  c.TurnIntel.merge(choices);
  assert.equal(choices.length,1);
  c.inputs.find(node => node.type === "checkbox" && !node.id).checked = true;
  c.TurnIntel.merge(choices);
  assert.deepEqual(choices.map(o => o.viewId), ["first","other","other"]);
  assert.equal(choices[2].seq,4);
  assert.match(choices[2].title,/b\.trn/);
  assert.equal(src.provinces[1].own_units,4);
});

test("Fort and flags occupy separate slots even with an unidentified besieger", () => {
  const c = harness(), drawn = [];
  c.layers = {flags:true, banners:true, forts:true};
  c.view = {scale:1};
  c.nationFlag = country => ({country, naturalWidth:28});
  c.Path2D = class {};
  c.context = {
    save(){}, restore(){}, stroke(){}, fill(){}, fillRect(){},
    drawImage(image, left, y, width){ drawn.push([image.country, left + width/2]); },
    translate(x){ drawn.push(["fort", x]); }
  };
  function markers(p) {
    drawn.length = 0;
    c.info = {provinces:{201:p}};
    c.TurnIntel.marker(100, 100, 201, true);
    return drawn;
  }
  const fort = {owner:105};
  assert.deepEqual(markers({fort}), [[105,85],["fort",115]]);
  assert.deepEqual(markers({fort, owner:105}), [[105,85],["fort",115]]);
  assert.deepEqual(markers({fort, owner:67, besieged:true}), [[67,70],[105,100],["fort",130]]);
  assert.deepEqual(markers({fort:{}}), [["fort",100]]);
  assert.deepEqual(markers({besieged:true}), []);
  c.layers.forts = false;
  assert.deepEqual(markers({fort, owner:105}), [[105,100]]);
  c.layers.flags = false;
  c.layers.forts = true;
  assert.deepEqual(markers({fort, owner:105}), [["fort",100]]);
});

test("site pictures load at high zoom only for current base slots and reuse cached images",()=>{
  const c=harness(), requests=[];
  c.layers={pictures:true};
  c.view={scale:.5};
  c.FieldGuide={portrait(kind,id){
    requests.push([kind,id]);
    return {naturalWidth:32,naturalHeight:24,addEventListener(){}};
  }};
  const records=[{site:1,state:"current"},{site:1,state:"current"},{site:2,state:"current",mod:true},
    {site:3,state:"past"},{site:4,state:"latest"}];
  assert.equal(c.TurnIntel.sitePictures(records).length,0);
  c.view.scale=1;
  assert.equal(c.TurnIntel.sitePictures(records).length,2);
  assert.equal(c.TurnIntel.sitePictures(records).length,2);
  assert.deepEqual(requests,[["site",1]]);
});

test("opaque, translucent and plain map terrain never expose hidden owner or dynamic terrain",()=>{
  const c={id(){},on(){},canvas:{addEventListener(){}},document:{addEventListener(){},querySelector(){}},
    layers:{grain:false,mist:false},rgb:hex=>hex.slice(1).match(/../g).map(v=>parseInt(v,16))};
  const atlas=vm.runInNewContext(script("cartography.js")+"\nAtlas;",c);
  const source={provinces:{1:{hidden:true,terrain:"forest",owner:14}}};
  const map={width:2,height:2,first:1,anchors:[[0,0,["farm"]]],pixels:[1,1,1,1],paths:[],
    terrain:{farm:["farm","#ffffff"],fog:["fog","#000000"]}};
  let pixel;
  const ctx={createImageData:()=>({data:new Uint8ClampedArray(16)}),putImageData:p=>{pixel=p.data[12];}};
  function observed(original,mist){
    map.original=original;
    map.land=atlas.landFor(map,source,original);
    assert.equal(map.land[0].owner,undefined);
    assert.equal(map.land[0].types[0],original?"farm":"fog");
    c.layers.mist=mist;
    atlas.paint(map,ctx,true);
    return pixel;
  }
  assert.equal(observed(false,false),0);
  const translucent=observed(true,true);
  assert.ok(translucent>0 && translucent<255);
  assert.equal(observed(true,false),255);
});

test("Queue renderer displays repeated school targets and preserves zero, unknown, conflict", () => {
  const src = script("research.js");
  const c = {schools:{conj:"C", alt:"A"}};
  vm.runInNewContext(src.slice(src.indexOf("function queueText("), src.indexOf("function researchQueue(")), c);
  const profile = {levels:{conj:2, alt:4}, queue:["conj","conj","alt"]};
  assert.equal(c.queueText(profile),"C3 → C4 → A5");
  assert.equal(c.queueText(profile,[]),"空队列");
  assert.equal(c.queueText(profile,null),"未知");
  assert.equal(c.queueText({...profile,queue_conflict:true}),"记录冲突");
  assert.equal(profile.levels.conj,2);
});
