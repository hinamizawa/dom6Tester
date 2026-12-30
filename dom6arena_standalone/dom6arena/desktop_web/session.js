"use strict";
const SessionLog = (() => {
  const panel = id("run-log"), output = id("run-times");
  let batch = "", local = "", revision = 0;
  let timer, start;
  const clock = id("run-elapsed");
  const live=element("div"), workers=new Map();
  live.id="run-workers";
  live.className="hint";
  panel.before(live);
  let tracking=null;
  function showWorkers(){
    const now=performance.now();
    const lines=Array.from(workers,([id,w])=>{
      const age=Math.max(0,Math.floor((now-w.updated)/1000));
      return "试跑 "+id+" · "+w.step+" · "+age+" 秒前更新"+(age>=10?" · 等待中":"");
    });
    for (const target of [live,tracking?.target]) if(target){
      target.hidden=!lines.length;
      target.textContent=lines.join("　|　");
    }
  }
  const validBatch=name=>typeof name==="string" && /^Arena[0-9]{6}_[a-z0-9_]{8}$/.test(name);
  function progress(events){
    for(const e of events){
      if(e.job && tracking){
        const name=e.job.split(/[\\/]/).pop();
        if(validBatch(name)) tracking.record.batch=name;
      }
      if (e.stage==="trial" || e.stage==="worker")
        workers.set(e.attempt,{step:e.label||"等待可用进程",updated:performance.now()-1000*(e.age||0)});
      if (e.result || e.failure) workers.delete((e.result||e.failure).attempt);
      if (e.done || e.cancelled || e.exit!=null) workers.clear();
      if (tracking) {
        if (e.done) tracking.record.status="完成";
        if (e.exit) tracking.record.status="任务失败";
        if (e.cancelled) tracking.record.status="已取消";
      }
    }
    showWorkers();
    refresh();
  }
  function tick() {
    showWorkers();
    const elapsed = Math.floor((performance.now()-start)/1000);
    clock.textContent = Math.floor(elapsed/60)+":"+String(elapsed%60).padStart(2,"0");
  }
  function stop() {
    if (timer!=null) tick();
    clearInterval(timer);
    timer=null;
    workers.clear();
    showWorkers();
  }
  function begin() {
    stop();
    start=performance.now();
    tick();
    timer=setInterval(tick,1000);
    select("","正在核对输入");
  }
  function failed(error) {
    stop();
    if(tracking) tracking.record.status="启动失败";
    select("",((performance.now()-start)/1000).toFixed(2)+"s  启动失败 · "+
      (error?.diagnostic || "未收到有效响应，请查看本机错误提示"));
    panel.open=true;
  }
  async function refresh(force=false) {
    if (!panel.open && !force) return;
    const version = ++revision;
    let value;
    try { value = local || (await api("run-log",batch ? {batch} : null)).join("\n") || "暂无运行记录"; }
    catch (e) { value = e.diagnostic || "无法获取运行日志"; }
    if (revision !== version) return;
    const top=output.scrollTop, follow=output.scrollHeight-top-output.clientHeight < 20;
    output.textContent = value;
    output.scrollTop = follow ? output.scrollHeight : top;
    return value;
  }
  function select(key="",message="") {
    ++revision;
    batch=key;
    local=message;
    output.replaceChildren();
    refresh();
  }
  panel.addEventListener("toggle",()=>refresh());
  function download(name,text){
    const a = element("a");
    a.href = URL.createObjectURL(new Blob([text+"\n"],{type:"text/plain;charset=utf-8"}));
    a.download = name+"-run.log";
    a.click();
    setTimeout(()=>URL.revokeObjectURL(a.href),10000);
  }
  on(id("download-run-log"),"click",async()=>{
    const text = await refresh(true);
    if (text) download(batch||"Dom6Tester",text);
  });
  // Fetch the same sanitized logs as the single-batch export. Keep failed
  // starts and absent logs explicit, without exporting paths or plan names.
  function series(key,target,entries=[]) {
    if(typeof key!=="string" || !/^[a-zA-Z0-9_-]{1,64}$/.test(key)) throw Error("系列编号无效");
    const runs=entries.map(batch=>({batch}));
    function next(){
      const record={status:"未确认完成"};
      runs.push(record);
      tracking={target,record};
    }
    function finish(){
      if(tracking?.target===target) tracking=null;
      if(target) { target.textContent=""; target.hidden=true; }
    }
    async function save(){
      const lines=["系列 "+key+" · "+runs.length+" 项 · 试跑编号在每个批次内独立计数"];
      for (const [i,{batch,status}] of runs.entries()){
        const ok=validBatch(batch);
        lines.push("",["第 "+(i+1)+" 项",ok?batch:"未取得批次编号",status].filter(Boolean).join(" · "));
        if (!ok) continue;
        try { lines.push((await api("run-log",{batch})).join("\n") || "无日志记录"); }
        catch {lines.push("此批日志不可用");}
      }
      download(key,lines.join("\n"));
    }
    return {next,finish,save};
  }
  const token = crypto.randomUUID();
  const update = closed => fetch("tab",{method:"POST", keepalive:true,
    headers:{"Content-Type":"application/json"},body:JSON.stringify({token,closed})}).catch(()=>{});
  window.addEventListener("pageshow",()=>update(false));
  window.addEventListener("pagehide",()=>update(true));
  return {refresh,progress,series,history:key=>{stop();clock.textContent="";select(key);},started:()=>select(),begin,stop,failed};
})();
