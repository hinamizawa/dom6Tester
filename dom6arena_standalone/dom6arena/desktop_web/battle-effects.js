// World effects are frozen from verified turns by the worker. The UI only excludes IDs.
globalThis.BattleEffects = (() => {
  const source = id("global-source"), inherit = id("inherit-thrones");
  const choices = id("effects-choices"), summary = id("effects-summary");
  const names = {player:"我方回合", enemy:"敌方回合", none:"关闭", legacy:"旧方案"};
  let sites = new Set(), spells = new Set(), claims = new Set(), stamp = "", defaults = {};
  function request() {
    if (source.value === "legacy") return null;
    const opt = {source:source.value, thrones:inherit.checked, excluded_sites:[...sites], excluded_spells:[...spells]};
    if (claims.size) opt.excluded_claims = [...claims].map(k=>k.split("/").map(Number));
    return opt;
  }
  function describe(opt) {
    if (!opt) return "旧方案 · 不重建";
    const exclusions = [
      ...(opt.excluded_claims ?? []).map(([n,s])=>"#"+n+" 王座 #"+s),
      ...(opt.excluded_sites ?? []).map(s=>"王座 #"+s),
      ...(opt.excluded_spells ?? []).map(s=>"结界 #"+s)
    ];
    return "王座" + (opt.thrones ? "继承" : "关闭") + " · 结界" + names[opt.source] +
      (exclusions.length ? " · 排除 " + exclusions.join("、") : "");
  }
  function trial(view) {
    const thrones = Object.entries(view.thrones).flatMap(([n,c])=>c.sites.map(s=>"国家 #" + n + " 王座 #" + s));
    const globals = view.globals.map(s=>(s.name || "结界 #" + s.spell) + " · 国家 #" + s.nation);
    const verified = view.verified == null ? "无额外效果" : view.verified ? "开战核对通过" : "开战核对不完整";
    return ["世界效果", verified, ...thrones, ...globals].join(" · ");
  }
  function check(excluded, number, label, legacySite) {
    const row = element("label"), box = element("input");
    box.type = "checkbox";
    box.checked = !excluded.has(number) && !sites.has(legacySite);
    box.onchange = () => {
      if (sites.delete(legacySite)) {
        for (const side of ["player","enemy"]) {
          const n = armies[side].nation.value;
          if (turns[side]?.battle_effects?.thrones?.[n]?.sites.includes(legacySite))
            claims.add(n+"/"+legacySite);
        }
      }
      if (box.checked) excluded.delete(number); else excluded.add(number);
      refresh();
    };
    row.append(box, document.createTextNode(" " + label));
    choices.append(row);
  }
  function key() { return [turns.player?.id, turns.enemy?.id].join("/"); }
  function restore(opt) {
    stamp = key();
    source.value = opt?.source ?? "legacy";
    inherit.checked = !!opt && opt.thrones !== false;
    sites = new Set(opt?.excluded_sites);
    claims = new Set((opt?.excluded_claims ?? []).map(([n,s])=>n+"/"+s));
    spells = new Set(opt?.excluded_spells);
    refresh();
  }
  function refresh() {
    if (stamp !== key()) return restore(defaults);
    const opt = request();
    inherit.disabled = !opt;
    if (!opt) inherit.checked=false;
    summary.textContent = "世界效果 · " + describe(opt);
    choices.replaceChildren();
    if (!opt) return;
    for (const side of ["player","enemy"]) {
      const main = turns[side], n = armies[side].nation.value;
      const rows = main?.battle_effects?.thrones?.[n]?.sites ?? [];
      if (inherit.checked) for (const s of rows) {
        const p = Object.values(main.provinces).find(p=>p.throne?.id === s);
        check(claims, n+"/"+s, armies[side].label + " · " + (p?.throne.name || "王座") + " #" + s, s);
      }
    }
    const world = turns[opt.source]?.battle_effects;
    for (const s of world?.globals ?? []) {
      check(spells, s.spell, (s.name || "结界") + " #" + s.spell + " · 国家 #" + s.nation);
    }
    if (!choices.childElementCount) choices.append(element("small","当前来源未选入额外战斗效果"));
    for (const note of world?.notes ?? []) choices.append(element("small",note));
  }
  source.onchange = () => { spells.clear(); refresh(); };
  inherit.onchange = refresh;
  return {request, refresh, restore, describe, trial, init(settings) {
    defaults = {source:settings.global_source || "player", thrones:settings.inherit_thrones !== false};
    restore(defaults);
  }};
})();
