"use strict";
const SessionLog = (() => {
  const panel = id("run-log"), output = id("run-times");
  let batch = "", local = "", revision = 0;
  async function refresh(force=false) {
    if (!panel.open && !force) return;
    const version = ++revision;
    let value;
    try { value = local || (await api("run-log",batch ? {batch} : null)).join("\n") || "暂无运行记录"; }
    catch (e) { value = e.message; }
    if (revision !== version) return;
    output.textContent = value;
    output.scrollTop = output.scrollHeight;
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
  on(id("download-log"),"click",async()=>{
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
  return {refresh,history:select,started:()=>select(),begin:()=>select("","正在核对输入"),
    failed:()=>select("","启动失败，未提交新批次。请查看本机错误提示。")};
})();
