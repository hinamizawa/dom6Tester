"use strict";

// Keep the original launch controls, listeners and enabled states. Shortcuts
// into test/replay pages only navigate. Nothing here submits or replays a test.
globalThis.WorkspaceNav = (() => {
  const context=element("div"), observer=element("strong"), progress=element("span"), assumptions=element("span");
  context.id="workspace-context";
  context.append(observer,assumptions,progress);
  const nav=document.querySelector(".masthead nav");
  function scroll(target) {
    if (!target) return;
    const parent=target.closest("details");
    if (parent) parent.open=true;
    target.scrollIntoView({block:"center"});
    const control=target.matches("details")?target.querySelector("summary"):target;
    control?.focus({preventScroll:true});
  }
  function action(label,fn,target) {
    const b=element("button",label);
    b.type="button";
    on(b,"click",fn);
    if (target) {
      const sync=()=>{b.disabled=target.disabled;};
      new MutationObserver(sync).observe(target,{attributes:true,attributeFilter:["disabled"]});
      sync();
    }
    return b;
  }
  const link=(text,key)=>action(text,()=>scroll(id(key)));
  const launch=(text,key)=>action(text,()=>id(key).click(),id(key));
  function group(name,...items) {
    const folder=element("details"), label=element("summary",name), list=element("div");
    folder.className="workspace-group";
    list.append(...items);
    folder.append(label,list);nav.append(folder);
    folder.ontoggle=()=>{
      if (!folder.open) return;
      for (const peer of nav.querySelectorAll("details[open]")) if (peer!==folder) peer.open=false;
      list.style.left="";
      const rect=list.getBoundingClientRect();
      if (rect.right>innerWidth-15) list.style.left=(innerWidth-15-rect.right)+"px";
    };
    list.addEventListener("click",event=>{
      if (!event.target.closest("button,a")) return;
      const restore=folder.contains(document.activeElement);
      folder.open=false;
      if (restore) label.focus({preventScroll:true});
    });
    folder.addEventListener("keydown",e=>{
      if (e.key==="Escape") { folder.open=false;label.focus(); }
    });
    folder.addEventListener("focusout",e=>{
      if (e.relatedTarget && !folder.contains(e.relatedTarget)) folder.open=false;
    });
  }
  function defaults(values) {
    if (values.compact_navigation===false || context.isConnected) return;
    const home=id("campaign-home");
    const guide=Array.from(home.querySelectorAll(".guide-nav button"));
    const campaign=action("战役首页",()=>{
      if (home.querySelector(".guide-browser").hidden) guide[0].click();
      scroll(home);
    });
    const map=nav.querySelector('a[href="#workspace"]'), results=nav.querySelector('a[href="#reports"]'), replays=nav.querySelector(".replay-option");
    map.textContent="战场地图";
    results.textContent="当前测试";
    nav.classList.add("workspace-groups");
    group("战役",campaign,link("国家视角","turn"),launch("查找存档","find-game"),
      id("open-library"),launch("重新读取","reload"));
    group("战场",map,id("open-lab"),link("交战配置","battle-type"),link("双方部队","armies"),
      ...Object.values(armies).map(a=>action(a.label+"自建军",()=>a.custom.click(),a.custom)),
      link("地形与天平","field-source"),link("战场效果","global-source"),
      launch("围城计算","siege"),launch("战前方案","open-studio"));
    group("情报",id("open-ledger"),id("open-world"),id("open-research"),launch("神明与祝福","designs"));
    group("战报",results,launch("关键单位","track-units"),launch("历史测试与回放","open-tests"),
      action("复测与配置比较",()=>{id("open-tests").click();scroll(id("compare-tests"));}));
    group("资料",action("万物图鉴",()=>FieldGuide.open()),launch("独立军谱","guide-independents"),id("open-geography"));
    const audio=element("small",values.mute_game_windows===false?"游戏窗口沿用游戏音量":"游戏窗口静音");
    audio.title="arena_config.json · mute_game_windows";
    group("设置",launch("路径设置","settings"),link("地图显示","map-layers"),
      action("切换配色",()=>guide.at(-1).click()),link("测试设置","mode"),
      link("存储设置","studio-storage"),replays,audio);
    document.addEventListener("pointerdown",event=>{
      if (!nav.contains(event.target)) for (const d of nav.querySelectorAll("details[open]")) d.open=false;
    });
    home.before(context);
    new MutationObserver(updateProgress).observe(id("status"),{childList:true,subtree:true,characterData:true});
    new MutationObserver(updateProgress).observe(id("cancel"),{attributes:true,attributeFilter:["disabled"]});
    new MutationObserver(updateAssumptions).observe(id("field-overrides"),{attributes:true,attributeFilter:["hidden"]});
    id("field-source").addEventListener("change",updateAssumptions);
    document.addEventListener("toggle",event=>{
      if (event.target.tagName==="DIALOG" && event.target.open) setContext(event.target);
    },true);
    refresh(info);
  }
  function updateAssumptions() {
    assumptions.textContent=(id("field-source").value==="manual" || !id("field-overrides").hidden)?"手动战场":"";
  }
  function setContext(dialog) {
    const text=[observer.textContent,progress.textContent].filter(Boolean).join(" · ");
    if (text) dialog.dataset.workspace=text;
    else delete dialog.dataset.workspace;
  }
  function updateProgress() {
    progress.textContent=id("cancel").disabled?"":"测试中 · "+id("status").textContent;
    progress.title=progress.textContent;
    for (const d of document.querySelectorAll("dialog[open]")) setContext(d);
  }
  function campaign(turn) {
    // A linked enemy shares the player's primary, even after an independent
    // enemy folder has been selected and its control is hidden again.
    const key=turn===turns.player?"player":"enemy";
    return turn.game || (!turn.archive && turn===turns[key] && sourceControl(key,"game").value) || turn.filename;
  }
  function refresh(turn) {
    if (!context.isConnected) return;
    observer.textContent=turn?[campaign(turn),
      "T"+turn.turn,turn.nations[turn.nation]??turn.nation,
      turn.archive?"历史":"",side()==="enemy"?"敌方视角":""].filter(v=>v!=="").join(" · "):"";
    observer.title=observer.textContent;
    updateAssumptions();
    updateProgress();
    context.hidden=!turn && id("cancel").disabled;
  }
  function summarize(panel,picks,members) {
    if (!context.isConnected) return;
    const box=panel.list.closest("fieldset");
    let brief=box.querySelector(".army-brief");
    if (!brief) {
      brief=element("div");
      brief.className="army-brief";
      const toggle=action("收起",()=>{
        const folded=box.classList.toggle("compact-army");
        toggle.textContent=folded?"展开":"收起";
        toggle.setAttribute("aria-expanded",String(!folded));
      });
      toggle.setAttribute("aria-expanded","true");
      const flag=element("small");
      const watch=()=>{ flag.textContent=box.querySelector(".research .edited")?"科研已改":""; };
      new MutationObserver(watch).observe(box.querySelector(".research"),
        {subtree:true,attributes:true,attributeFilter:["class"]});
      watch();
      brief.append(element("strong"),flag,toggle);
      box.querySelector("legend").after(brief);
    }
    const leaders=members.reduce((sum,[u])=>sum+Number(!!u.commander),0);
    brief.firstChild.textContent=[panel.nation.selectedOptions[0]?.textContent,
      "已选 "+leaders+" 将 · "+(members.length-leaders)+" 兵",
      picks.some(p=>p.kind==="custom")?"含自建军":"",
      picks.some(p=>p.kind==="scout")?"含估计":"",
      picks.some(p=>p.adjustments?.length)?"已调整":""].filter(Boolean).join(" · ");
    brief.title="去重并应用筛选后的选择. 不含手动调数、省防和自动守卫.";
  }
  return {defaults,refresh,summarize,campaign};
})();
