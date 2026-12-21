"use strict";

// Recipe files contain hashes and choices. The archive, never a saved path,
// supplies new tokens and recomputes each roster when restoring a plan.
const Workbench = (() => {
  const sides = ["player", "enemy"], undo = [];
  const scales = {turmoil:"秩序 / 混乱", sloth:"生产 / 懒惰", cold:"炎热 / 寒冷",
    death:"成长 / 死亡", misfortune:"幸运 / 厄运", drain:"魔法 / 枯竭"};
  const terrain = {plains:"平原", sea:"海洋", deep:"深海", forest:"森林", swamp:"沼泽", waste:"荒地",
    highland:"高地", farm:"农田", mountains:"山地", cave:"洞穴", freshwater:"淡水"};
  const inherit = {xp:"经验", health:"生命与伤病", hero:"英雄能力"};
  let stamp = "", sources = [], queue = false, cancelled = false, fallback = false;
  function button(label, action) {
    const b = element("button", label);
    b.type = "button";
    on(b, "click", action);
    return b;
  }
  for (const [key, label] of Object.entries(scales)) {
    const input = element("input"), row = element("label", label);
    Object.assign(input, {type:"number", min:-5, max:5, id:key, placeholder:"—", title:"负值偏左, 正值偏右, 留空沿用测试局"});
    row.append(input);
    id("scales").append(row);
  }
  for (const side of sides) {
    const row = element("div", armies[side].label + "继承");
    for (const [key, label] of Object.entries(inherit)) {
      const input = element("input"), field = element("label", label);
      Object.assign(input, {id:side+"-"+key, type:"checkbox", checked:true});
      field.prepend(input);
      row.append(field);
    }
    const bonus = element("input"), label = element("label", "换装时同步增减当前生命值");
    Object.assign(bonus, {id:side+"-gear-hp", type:"checkbox"});
    label.prepend(bonus);
    row.append(label);
    id("inherit").append(row);
  }
  function terrainOption(key) {
    if (!key || [...id("terrain").options].some(o => o.value === key)) return;
    const labels = key.split("+").map(k => terrain[k]);
    if (labels.every(Boolean)) id("terrain").add(new Option(labels.join("、"), key));
  }
  Object.keys(terrain).forEach(terrainOption);
  function sameReport(a, b) {
    return ["kind", "province", "seed", "attacker", "defender", "nation", "copy"].every(k => a[k] === b[k]);
  }
  function views(t) {
    return loadedTurns().filter(v => v.turn === t.turn && !v.map_error &&
      JSON.stringify(v.signature) === JSON.stringify(t.signature));
  }
  async function preferred(source, choice, key) {
    // Same-turn national files verified and captured by the research reader
    // can supply the owner's report even before opening that map separately.
    const sibling = source.research?.[choice.nation];
    if (source.nation !== choice.nation && sibling?.source === "turn" && sibling.sha256 &&
        !loadedTurns().some(t=>t.turn_hash===sibling.sha256)) {
      try {
        const other = await api("archive",null,{libraryId:sibling.sha256,keep:keepIds()});
        if (other.turn === source.turn && other.nation === choice.nation && other.turn_hash === sibling.sha256 &&
            JSON.stringify(source.signature)===JSON.stringify(other.signature) &&
            other.reports?.[choice.province]?.some(r=>sameReport(r,choice))) historyTurns[key].push(other);
      } catch {
        // The national turn may be a local synthetic fixture without an archive.
        choice = {...choice, title:choice.title+" · 未能读取本国视角"};
      }
    }
    if (source.nation !== choice.nation) for (const other of views(source)) {
      if (other.nation !== choice.nation) continue;
      const own = other.reports[choice.province]?.find(r => sameReport(r, choice));
      if (own) return {source:other, choice:{...own, title:choice.title + " · 本国视角"}};
    }
    return {source, choice};
  }
  function keepChanges(old, pick) {
    const same = key => {
      const a = old.units.find(u => u.key === key), b = pick.units.find(u => u.key === key);
      return a && b && a.id === b.id && Boolean(a.commander) === Boolean(b.commander) &&
        (a.uid != null ? Strategy.identity(a) === Strategy.identity(b) :
          b.uid == null && old.sourceId === pick.sourceId && old.turn === pick.turn);
    };
    pick.excluded = [...new Set([...pick.excluded, ...old.excluded.filter(same)])];
    pick.deployTroops = (old.deployTroops ?? []).filter(same);
    pick.adjustments = (old.adjustments ?? []).filter(a => same(a.key) && (!a.items ||
      JSON.stringify(a.original) === JSON.stringify(pick.units.find(u => u.key === a.key).equipment?.items)));
  }
  function setField(settings) {
    const conditions = settings.conditions ?? {};
    terrainOption(settings.terrain);
    id("terrain").value = settings.terrain || "plains";
    for (const k of [...Object.keys(scales), "poptype"]) id(k).value = conditions[k] ?? "";
    id("pd").value = settings.pd ?? 0;
    setDominion(settings.dominion ?? 0);
    const nation = conditions.dominion_nation;
    if (nation && ![...id("field-nation").options].some(o => o.value === String(nation))) {
      id("field-nation").add(new Option("#"+nation, nation));
    }
    id("field-nation").value = nation ?? "";
  }
  function manual() {
    id("field-source").value = "manual";
    id("field-note").textContent = "使用手动设置。天平负值偏左, 正值偏右。留空沿用测试局。";
  }
  function readField() {
    const mode = id("field-source").value;
    if (mode === "manual") return manual();
    const entry = mode === "auto" ? sources[0] : sources[Number(mode)];
    if (!entry) {
      setField({});
      id("field-note").textContent = "未找到可读战场, 已使用测试默认值。";
      return;
    }
    const {dominion_nation:owner, dominion, pd, ...conditions} = entry.field ?? {};
    const opponent = Number(armies.enemy.nation.value), player = Number(armies.player.nation.value);
    if (owner && owner !== player && owner !== opponent) conditions.dominion_nation = owner;
    setField({conditions, terrain:entry.terrain, pd, dominion:owner === opponent && owner ? -dominion : dominion});
    const missing = [!entry.terrain && "地形", pd == null && "省防", dominion == null && "神域",
      Object.keys(scales).some(k => conditions[k] == null) && "部分天平", conditions.poptype == null && "人口类型"].filter(Boolean);
    id("field-note").textContent = entry.label + (missing.length ? " · 未知项沿用测试默认值 " + missing.join("、") : "") +
      " · 天平负值偏左, 正值偏右。";
  }
  function refresh() {
    const signature = JSON.stringify([id("attacker").value, ...sides.map(k => armies[k].nation.value),
      ...sides.flatMap(k => selections[k].map(p => [p.sourceId, p.kind, p.province, p.seq, p.copy, p.phase]))]);
    if (signature === stamp) return;
    stamp = signature;
    const mode = id("field-source").value, home = id("field-nation").value;
    const selected = sources[Number(mode)]?.reference;
    const defending = id("attacker").value === "player" ? "enemy" : "player";
    sources = [];
    for (const side of ["enemy", "player"]) for (const p of selections[side]) {
      if (p.kind === "battle" && (p.field || p.terrain)) sources.push({...p,
        reference:JSON.stringify([side,p.sourceId,p.province,p.seq,p.copy]),
        rank:side === "enemy" ? 0 : 2, label:`${armies[side].label} T${p.turn} 省 ${p.province} · 战报 ${p.seq+1} 开战`});
      const land = pickInfo(p)?.provinces[p.province];
      if (land?.field || land?.terrain) sources.push({...land, rank:side === defending ? 1 : 3,
        reference:JSON.stringify([side,p.sourceId,p.province]),
        label:`${armies[side].label} T${p.turn} 省 ${p.province} · 当前省份`});
    }
    sources.sort((a,b) => a.rank - b.rank);
    options(id("field-source"), [["auto","自动匹配"],["manual","手动设置"],...sources.map((s,i) => [i,s.label])]);
    options(id("field-nation"), [["","使用下方归属"], ...Object.entries({...turns.player?.nations, ...turns.enemy?.nations})
      .filter(([n]) => Number(n) >= 5).map(([n,name]) => [n, name + " #" + n])]);
    if (home && ![...id("field-nation").options].some(o => o.value === home)) {
      id("field-nation").add(new Option("#"+home, home));
    }
    id("field-nation").value = home;
    if (mode === "manual") return manual();
    const index = selected ? sources.findIndex(s => s.reference === selected) : -1;
    if (index >= 0) id("field-source").value = String(index);
    readField();
  }
  function restore(settings) {
    manual();
    setField(settings);
    fallback = Boolean(settings.orders_hash || settings.recheck_orders);
    for (const s of sides) for (const k of Object.keys(inherit)) id(s+"-"+k).checked = settings[s].inherit?.[k] !== false;
    for (const s of sides) id(s+"-gear-hp").checked = settings[s].gear_hp === true;
  }
  function apply(body) {
    body.conditions = {};
    for (const k of [...Object.keys(scales),"poptype"]) {
      const input = id(k);
      if (!input.validity.valid) throw Error("请核对 " + (scales[k] ?? "人口类型"));
      if (input.value) body.conditions[k] = input.valueAsNumber;
    }
    if (id("field-nation").value && body.dominion) {
      body.conditions.dominion_nation = Number(id("field-nation").value);
      body.dominion = Math.abs(body.dominion);
    }
    for (const s of sides) body[s].inherit = Object.fromEntries(Object.keys(inherit).map(k => [k,id(s+"-"+k).checked]));
    for (const s of sides) body[s].gear_hp = id(s+"-gear-hp").checked;
    if (fallback && turns.player.archive || orderPicks().some(p=>p.turnStartFallback)) body.turn_start_warning = true;
  }
  for (const k of ["pd","terrain","dominion-side","dominion-candles","field-nation","poptype",...Object.keys(scales)]) {
    id(k).addEventListener("input", manual);
  }
  id("pd-presets").addEventListener("click", manual);
  id("field-nation").addEventListener("change", () => {
    if (id("field-nation").value && !battleOptions.dominion()) setDominion(1);
  });
  for (const k of ["dominion-side","dominion-candles"]) id(k).addEventListener("change", () => {
    if (k === "dominion-side") id("field-nation").value = "";
  });
  function reread() { readField(); refreshArmies(); }
  on(id("field-source"), "change", reread);
  on(id("field-apply"), "click", () => {
    if (id("field-source").value === "manual") id("field-source").value = "auto";
    reread();
  });

  function resetUndo() { undo.length = 0; id("formation-undo").disabled = true; }
  function editMark(row, mark) {
    const picks = selections[mark.side], pick = picks[mark.pick];
    if (!pick) return;
    const selection = rosterSelection(picks, pick);
    const members = selection.rows.filter(({unit,group}) => group.winner === pick && !group.excluded &&
      (mark.kind === "commander" ? unit.key === mark.key : !unit.commander && unit.squad === mark.squad));
    if (!members.length) return;
    async function remove(targets) {
      if (running || !picks.includes(pick)) return;
      undo.push([mark.side, structuredClone(picks)]);
      for (const t of targets) t.group.excluded = true;
      selection.apply();
      id("formation-undo").disabled = false;
      refreshArmies();
      await openFormation();
    }
    row.append(button(mark.kind === "commander" ? "移除指挥官" : "移除小队", () => remove(members)));
    if (mark.kind !== "commander") {
      const select = element("select");
      select.setAttribute("aria-label","选择士兵");
      options(select, members.map(({unit},i) => [i,unit.name+" · "+unit.key]));
      row.append(select,button("移除士兵", () => remove([members[Number(select.value)]])));
    }
  }
  on(id("formation-undo"),"click",async () => {
    if (!undo.length || running) return;
    const [side, picks] = undo.pop();
    selections[side] = picks;
    id("formation-undo").disabled = !undo.length;
    refreshArmies();
    await openFormation();
  });

  const infoPlan = text => { id("plan-note").textContent = text; };
  async function list() {
    const plans = await api("plans", null, {});
    id("plan-list").replaceChildren(...plans.map(p => {
      const row = element("label"), input = element("input");
      input.type = "checkbox";
      input.value = p.id;
      row.append(input, element("span",p.name), button("载入并派生", () => load(p.id)));
      return row;
    }));
  }
  async function save() {
    const settings = request(), files = [turns.player, turns.enemy];
    delete settings.engine;
    for (const s of sides) for (const pick of settings[s].picks) {
      const file = pickInfo(pick);
      if (!files.includes(file)) files.push(file);
      pick.file_index = files.indexOf(file);
    }
    if (orderPicks().some(p=>p.with_orders) || !turns.player.archive && settings.player.pretender) settings.recheck_orders = true;
    const name = id("plan-name").value.trim();
    await api("plans",null,{name,settings,sources:files.map(t => t.turn_hash)});
    await list();
    infoPlan("已另存 " + name + "。回合按指纹读取, 方案不保存 .2h。");
  }
  async function load(token) {
    const {settings, sources:hashes, name} = await api("plans",null,{id:token});
    const files = new Map();
    for (const h of new Set(hashes)) {
      const source = await api("archive",null,{libraryId:h,keep:[keepIds(), ...[...files.values()].map(t=>t.id)].join(",")});
      if (source.turn_hash !== h) throw Error("方案来源指纹不符");
      files.set(h,source);
    }
    await reuseBatch(null,{settings,sources:hashes.map(h=>files.get(h))});
    id("plan-name").value = name + " · 变体";
    infoPlan("已载入 " + name + (settings.recheck_orders ? " · 采用归档回合初记录, 请核对脚本及编队" : ""));
    return name;
  }
  async function retest() {
    if (running || queue) return;
    const tokens = [...id("plan-list").querySelectorAll("input:checked")].map(t => t.value);
    if (!tokens.length) return infoPlan("请选择一个或多个方案。");
    queue = true;
    cancelled = false;
    const jobs = [], errors = [];
    try {
      for (const token of tokens) {
        if (cancelled) break;
        try {
          const name = await load(token);
          if (cancelled) break;
          infoPlan("正在测试 " + name);
          const job = await run();
          if (job) jobs.push(job);
          else errors.push(name + " 未生成结果");
        } catch (e) { errors.push(e.message); }
      }
    } finally { queue = false; }
    infoPlan((cancelled ? "已取消 · " : "") + "完成 " + jobs.length + " 个方案。" + errors.join(" · "));
    if (jobs.length > 1) await Analysis.compare(jobs);
  }
  on(id("plan-save"),"click",save);
  on(id("plan-run"),"click",retest);
  on(id("plan-refresh"),"click",list);
  on(id("inherit").parentElement,"toggle",e => { if (e.target.open) return list(); });

  function designs() {
    if (!info) return status("请先载入回合。");
    const table = element("table"), header = table.insertRow();
    for (const h of ["国家","神名与称号","状态 / 形态","魔法路径","天平","祝福与次数","来源"]) header.append(element("th",h));
    const files = views(info);
    const paths = p => Object.entries(p ?? {}).filter(([,v])=>v).map(([k,v])=>k+v).join(" ") || "未知";
    for (const n of new Set(files.flatMap(t => Object.keys(t.designs ?? {})))) {
      const rows = files.filter(t=>t.designs?.[n]).sort((a,b)=>Number(b.nation===+n)-Number(a.nation===+n));
      const d = rows[0].designs[n], row = table.insertRow();
      const values = x => JSON.stringify([x.god,x.state,x.scales,x.blessings,x.attributes]);
      const conflict = rows.some(t => values(t.designs[n]) !== values(d));
      const state = ({"-1":"死亡",0:"苏醒",1:"休眠",2:"囚禁"})[d.state] ?? "#"+d.state;
      const live = d.entity;
      for (const v of [info.nations[n] + " #" + n, d.god+" "+d.title, state+" · "+(live?.name ?? (d.ambiguous ? "身份冲突" : "未知")),
        "设计 " + paths(d.private_paths) + " / 当前 " + paths(live?.paths),
        Object.entries(d.scales).map(([k,x])=>scales[k]+" "+x).join(" · "),
        d.blessings.map(b=>b.name+" × "+b.count+(b.tags?.includes("incarnate")?" (具现)":"")).join("、") || "未识别",
        d.file+(conflict?" · 视角冲突":"")]) row.insertCell().textContent = v;
    }
    id("design-table").replaceChildren(table.rows.length>1 ? table : element("p", info.design_warning ?? "未识别设计记录"));
    id("design-dialog").showModal();
  }
  on(id("designs"),"click",designs);
  return {refresh, apply, restore, terrainOption, preferred, sameReport, keepChanges, editMark, resetUndo,
    queued:()=>queue, stop:()=>{ cancelled = true; }};
})();
window.workbench = Workbench;
Workbench.refresh();
