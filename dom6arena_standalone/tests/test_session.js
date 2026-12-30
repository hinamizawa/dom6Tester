"use strict";
const {test}=require("node:test");
const assert=require("node:assert/strict");
const vm=require("node:vm");
const fs=require("node:fs");
const script=fs.readFileSync(require.resolve("../dom6arena/desktop_web/session.js"),"utf8");

function session(){
  const nodes=new Map(), reads=[];
  function element(){
    return {set id(v){nodes.set(v,this);},before(){},replaceChildren(){},addEventListener(){},
      click(){ctx.filename=this.download;}};
  }
  const id=key=>{if(!nodes.has(key)) nodes.set(key,element());return nodes.get(key);};
  const ctx={id,element,on(){},now:0,window:{addEventListener(){}},crypto:{randomUUID(){return "token";}},
    performance:{now:()=>ctx.now},setInterval(f){ctx.tick=f;},clearInterval(){},setTimeout(){},
    Blob,URL:{createObjectURL(blob){ctx.blob=blob;return "blob:";}},
    api:async(route,{batch})=>{
      assert.equal(route,"run-log");
      reads.push(batch);
      if(batch.endsWith("b")) throw Error("private error");
      return ["0.1s  试跑 1  复核战报"];
    }};
  const log=vm.runInNewContext(script+"\nSessionLog;",ctx);
  return {log,id,ctx,reads};
}

test("active trials have independent clocks, waiting is informational and finished trials disappear",()=>{
  const {log,id,ctx}=session(), live=id("run-workers");
  log.begin();
  log.progress([{stage:"trial",attempt:1},{stage:"worker",attempt:2,label:"结算战斗",age:8}]);
  ctx.now=2000;
  ctx.tick();
  assert.match(live.textContent,/试跑 1 .*2 秒前更新/);
  assert.match(live.textContent,/试跑 2 · 结算战斗 · 10 秒前更新 · 等待中/);
  log.progress([{failure:{attempt:1}},{stage:"worker",attempt:2,label:"复核战报",age:.2}]);
  assert.doesNotMatch(live.textContent,/试跑 1|等待中/);
  log.progress([{result:{attempt:2}}]);
  assert.ok(live.hidden);
  log.progress([{stage:"trial",attempt:3},{cancelled:true}]);
  assert.ok(live.hidden);
  log.stop();
});

test("series export uses batch IDs, keeps cancelled and failed starts, and omits private paths",async()=>{
  const {log,ctx,reads}=session(), target={};
  const series=log.series("S123",target);
  series.next();
  log.progress([{job:"C:\\private\\Arena261010_aaaaaaaa"},{stage:"trial",attempt:1}]);
  assert.match(target.textContent,/试跑 1/);
  log.progress([{done:true},{exit:0}]);
  series.next();
  log.progress([{job:"/private/Arena261010_bbbbbbbb"},{exit:1,cancelled:true}]);
  series.next();
  log.progress([{job:"/private/invalid",line:"private",error:"private"},{exit:1}]);
  series.finish();
  await series.save();
  assert.equal(ctx.filename,"S123-run.log");
  assert.deepEqual(reads,["Arena261010_aaaaaaaa","Arena261010_bbbbbbbb"]);
  const text=await ctx.blob.text();
  assert.doesNotMatch(text,/private|invalid/);
  assert.match(text,/第 1 项.*完成\n.*试跑 1/);
  assert.match(text,/第 2 项.*已取消\n此批日志不可用/);
  assert.match(text,/第 3 项.*未取得批次编号.*任务失败/);
  assert.throws(()=>log.series("../private",target));
});
