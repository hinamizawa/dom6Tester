"use strict";

// Drafts stay private to this dialog. The only army mutation is the normal
// addPick path after the player explicitly applies the new hypothesis.
FieldGuide.plan = async function plan(source = null, number = null) {
  const R = IndependentRules, S = IndependentScout, {action, dialog, link, node} = FieldGuide;
  const p = source?.provinces?.[number] || {scout_report:{units:[]}};
  const box = dialog(source ? "推测独立军 · 省 " + number : "独立军谱");
  const message = element("small","正在读取原版编制…");
  box.append(message);
  let data;
  try {
    const response = await fetch(new URL("independent.json",location.href));
    if (!response.ok) throw new Error("无法载入独立军谱.");
    data = await response.json();
  } catch (error) { message.textContent = error.message; return; }
  if (!box.open) return;
  const report = p.scout_report || {units:[]};
  const province = {...p, scout_report:report};
  const original = source ? S.suggest(data,province) : {opts:{...R.defaults}};
  const previous = source && selections.enemy.find(k => k.kind === "scout" && k.sourceId === source.id && k.province === number);
  const saved = previous?.formation;
  const settings = {...R.defaults, ...original.opts, ...saved?.options};
  let result, chosen, draft, cursor = 0;
  const templates = new Map(data.rows.map(row => [row.id,row]));
  const filters = node("div","bar guide-filters"), elements = {};
  const layout = node("div","guide-columns"), list = node("div","guide-results"), panel = node("section","guide-sheet");
  const bar = node("div","bar"), count = element("small"), totals = element("strong"), search = element("input");
  const pop = [["","全部居民"],...Object.entries(data.names).map(([key,name]) => [key,key + " · " + name])];
  const thrones = [["","自定王座条件"],...Object.entries(data.thrones).map(([key,v])=>[key,v[0]])];
  function add(key,title,choices=null,max=0) {
    const label = element("label",title);
    const control = elements[key] = element(choices ? "select" : "input");
    if (choices) options(control,choices);
    else if (max) {
      control.type = "number";
      control.min = "0"; control.max = String(max); control.step = "1";
    } else control.type = "checkbox";
    control.onchange = () => {
      if (max && (!control.checkValidity() || !control.value)) {
        control.value = settings[key];
        return;
      }
      settings[key] = control.type === "checkbox" ? control.checked :
        (["trait","throne","poptype"].includes(key) ? control.value : Number(control.value));
      if (key === "throne" && control.value) {
        const [,level,trait] = data.thrones[control.value];
        settings.vp = level;
        settings.trait = trait;
      } else if (key === "vp" || key === "trait") settings.throne = "";
      rank();
    };
    label.append(control); filters.append(label);
  }
  add("era","时代",[[1,"EA"],[2,"MA"],[3,"LA"]]);
  add("terrain","地形",[...R.lands]);
  add("coast","沿海");
  add("strength","独立军强度",null,25);
  add("population","初始人口",null,10000000);
  add("poptype","居民",pop);
  add("throne","王座",thrones);
  add("vp","胜利点",[0,1,2,3].map(n => [n,n]));
  add("trait","属性",[["plain","普通"],["evil","邪恶"],["wild","荒野"],["both","双重"],["sea","海洋"]]);
  const info = element("small","原版 " + data.version + " · 百分比为开局生成权重. 候选按线索匹配度排序, 不代表当前驻军概率. 数量区间为第 5–95 百分位.");
  if (source) {
    const reportLine = element("details");
    reportLine.open = true;
    const note = report.total ? "约 " + report.total + " 人" : "总数未知";
    reportLine.append(element("summary","原始侦察 · " + note + (original.relaxed ? " · 居民类型不符, 已放宽匹配" : "")),
      element("p",report.text || report.units.map(u => u.name + " × " + (u.count || "?")).join(" / ")));
    if (report.besieging) reportLine.append(element("strong",
      "侦察发现围城部队, 所属国家未确认. 下方独立军编制仅用于假设测试."));
    if (report.unmatched?.length) reportLine.append(element("small","未识别 · " + report.unmatched.join(" / ")));
    box.append(reportLine);
  }
  message.remove();
  box.append(info,filters,bar,layout);
  layout.append(list,panel);
  search.type = "search";
  search.placeholder = "筛选名称、兵种或编制编号";
  search.setAttribute("aria-label",search.placeholder);
  search.oninput = () => renderList();
  bar.append(search,action("重置条件",() => {
    Object.assign(settings,R.defaults,original.opts);
    search.value = "";
    rank();
  }),count,totals);
  const error = element("small");
  error.setAttribute("role","alert");
  const apply = action(previous ? "更新敌方方案" : "加入敌方",async () => {
    if (!draft || !source || S.validate(draft)) return;
    apply.disabled = true;
    error.textContent = "正在核对原始记录…";
    try {
      const candidate = {kind:"scout",copy:"scout",nation:0,province:number,
        title:"推测独立军 · " + S.key(chosen), formation:structuredClone(draft)};
      await addPick("enemy",candidate,source,"before");
      if (selections.enemy.some(k => k.formation === candidate.formation)) box.close();
      else error.textContent = "来源已变化或正在读取, 请重试.";
    } catch (problem) { error.textContent = problem.message; }
    finally { apply.disabled = false; }
  });
  if (source) {
    apply.className = "primary";
    bar.append(apply);
  }
  box.append(error,element("small",source ?
    "保留可识别的实际单位及其编队, 仅补足不足的同兵种人数. 方案只带固定装备, 随机装备、法力、宝石与地点效果需另行核实." :
    "可在没有存档时查阅或试算. 从地图上的侦察省份进入可将方案加入敌方."));
  function title(c) {
    return (data.names[c.base.row.pool] || "额外守军") + " · " + S.key(c);
  }
  function rank(restore=false) {
    for (const [key,control] of Object.entries(elements)) {
      if (key === "coast") control.checked = settings.coast;
      else control.value = settings[key];
    }
    elements.coast.disabled = !R.surface.includes(settings.terrain);
    const sea = R.sea.includes(settings.terrain);
    elements.trait.disabled = sea;
    if (sea) elements.trait.value = "sea";
    result = S.rank(data,province,settings);
    renderList();
    const match = restore && saved && result.list.find(c => S.key(c) === saved.base + "/" + saved.extra);
    if (match || result.list.length) select(match || result.list[0],match ? structuredClone(saved) : null);
    else {
      panel.replaceChildren(element("p","无符合条件的开局编制. 可尝试不限居民、改换地形或调整强度."));
      apply.disabled = true;
      draft = null;
      error.textContent = totals.textContent = "";
    }
  }
  function renderList() {
    const text = search.value.trim().toLowerCase();
    const found = result.list.filter(c => !text || [title(c),...[...c.types.keys()].map(k => k + " " + data.units[k])]
      .join(" ").toLowerCase().includes(text));
    list.replaceChildren();
    list.scrollTop = cursor = 0;
    count.textContent = found.length + " 种 · 有效强度 " + result.model.ctx.s;
    const more = action("显示更多",() => {
      more.remove();
      for (const c of found.slice(cursor,cursor+40)) {
        const btn = action("",() => select(c));
        btn.dataset.key = S.key(c);
        btn.setAttribute("aria-pressed",String(chosen === c));
        btn.append(element("strong",title(c)),element("span",R.percent(c.p) + " · 约 " + Math.round(c.mean) + " 人"),
          element("small",[...c.types.keys()].slice(0,5).map(k => data.units[k] || "#" + k).join(" / ")));
        btn.title = "开局权重 " + R.exact(c.p);
        if (source) btn.append(element("small", "线索符合 " + c.hits.length + "/" + result.seen.length +
          (c.site ? " · 地点吻合" : "") + (c.missing.length ? " · 未匹配 " + c.missing.map(u=>u.name).join(", ") : "")));
        list.append(btn);
      }
      cursor += 40;
      if (cursor < found.length) list.append(more);
    });
    more.click();
  }
  function select(c, initial) {
    chosen = c;
    draft = initial || S.draft(c,settings,report,source ? "report" : "mean");
    for (const btn of list.querySelectorAll("[data-key]")) btn.setAttribute("aria-pressed",String(btn.dataset.key === S.key(c)));
    draw();
  }
  function summary() {
    const sizes = S.counts(draft);
    error.textContent = S.validate(draft);
    totals.textContent = "方案 · " + sizes.leaders + " 将 / " + sizes.troops + " 兵";
    apply.disabled = !!error.textContent;
  }
  function draw() {
    const c = chosen;
    const preset = node("div","bar");
    for (const [mode,label] of [["report","按侦察"],["low","偏少"],["mean","均值"],["high","偏多"]]) {
      if (mode !== "report" || source) preset.append(action(label,() => {
        draft = S.draft(c,settings,report,mode);
        draw();
      }));
    }
    panel.replaceChildren(element("h3",title(c)),element("p","开局人数 " + S.range(S.totals(c)) +
      (source ? " · 结合侦察 " + S.range(S.estimate(c)) : "")),preset);
    for (const row of S.rows(c)) if (row.site) panel.append(link("site",row.site,data.sites[row.site]));
    for (const g of draft.groups) {
      const group = templates.get(g.row).groups[g.index], section = node("section","guide-group");
      function quantity(obj,label,change) {
        const line = node("div","bar"), input = element("input");
        input.type = "number"; input.min = "0"; input.max = "10000"; input.value = obj.count;
        input.setAttribute("aria-label",label + " " + data.units[obj.id] + " 数量");
        input.oninput = () => { obj.count = input.valueAsNumber; change?.(); summary(); };
        line.append(element("small",label),link("unit",obj.id,data.units[obj.id]),input);
        return line;
      }
      const leave = element("label","无将时保留士兵"), check = element("input");
      check.type = "checkbox"; check.checked = !!g.keepTroops;
      leave.prepend(check);
      function sync() {
        leave.hidden = !!g.count;
        section.classList.toggle("guide-skipped",!g.count && !g.keepTroops);
      }
      check.onchange = () => {g.keepTroops = check.checked; sync(); summary();};
      section.append(quantity(g,group.name || "指挥官",sync),leave);
      sync();
      for (const item of group.gear || []) {
        if (Array.isArray(item)) section.append(link("item",item[0],data.items[item[0]] + (item[1] === 100 ? " · 固定" : " · " + item[1] + "%, 未加入")));
        else section.append(element("small","随机装备 " + item + " · 未加入 "));
      }
      for (const troop of g.troops) {
        const [role,,formula] = group.troops[troop.line];
        section.append(quantity(troop,(R.roles[role] || "士兵") + " · " + formula));
      }
      if (g.troops.length) section.append(element("small","人数为本组总数, 多将均分. 超出每将五名的护卫编入普通分队."));
      panel.append(section);
    }
    panel.scrollTop = 0;
    summary();
  }
  rank(true);
};
