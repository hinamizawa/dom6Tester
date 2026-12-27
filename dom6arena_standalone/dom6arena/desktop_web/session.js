"use strict";
const SessionLog = (() => {
  const panel = id("run-log"), output = id("run-times");
  let batch = "", local = "", revision = 0;
  let timer, start;
  const clock = id("run-elapsed");
  function tick() {
    const elapsed = Math.floor((performance.now()-start)/1000);
    clock.textContent = Math.floor(elapsed/60)+":"+String(elapsed%60).padStart(2,"0");
  }
  function stop() {
    if (timer!=null) tick();
    clearInterval(timer);
    timer=null;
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
  on(id("download-run-log"),"click",async()=>{
    const text = await refresh(true);
    if (!text) return;
    const a = element("a");
    a.href = URL.createObjectURL(new Blob([text+"\n"],{type:"text/plain;charset=utf-8"}));
    a.download = (batch||"Dom6Tester") + "-run.log";
    a.click();
    setTimeout(()=>URL.revokeObjectURL(a.href),10000);
  });
  const token = crypto.randomUUID();
  const update = closed => fetch("tab",{method:"POST", keepalive:true,
    headers:{"Content-Type":"application/json"},body:JSON.stringify({token,closed})}).catch(()=>{});
  window.addEventListener("pageshow",()=>update(false));
  window.addEventListener("pagehide",()=>update(true));
  return {refresh,history:key=>{stop();clock.textContent="";select(key);},started:()=>select(),begin,stop,failed};
})();
