"use strict";

globalThis.FortBattle = (() => {
  const modes = {storm:"强攻城堡", breakout:"突围", relief:"解围", combined:"联合解围"};
  let types = {}, origin = null, beforeFort = null, defaultRetreat = "arena";
  const validWall = n => n == null || Number.isInteger(n) && n >= 0 && n <= 32767;
  function settings(raw) {
    if (raw == null) return null;
    const {mode, type, wall = null, inside = [], retreat = "arena"} = raw;
    if (!Object.hasOwn(modes, mode) || !Number.isInteger(type) || !Object.hasOwn(types, type))
      throw Error("请核对战斗和要塞类型");
    if (!validWall(wall)) throw Error("剩余城墙须为 0 至 32767 的整数, 未知可留空");
    if (!Array.isArray(inside) || !inside.every(n => Number.isInteger(n) && n > 0 && n <= 65535))
      throw Error("突围部队来源省份无效");
    if (!["none", "arena"].includes(retreat)) throw Error("请核对攻城方撤退设置");
    return {mode, type, wall, inside: mode === "combined" ? [...new Set(inside)] : [],
      retreat: mode === "storm" ? retreat : "arena"};
  }
  function describe(f) {
    if (!f) return "野战";
    const inside = f.mode === "combined" && f.inside?.length ? "突围来源 #" + f.inside.join("、#") : "";
    return [modes[f.mode] ?? "要塞战", types[f.type] ?? "#" + f.type,
      "城墙 " + (f.wall ?? "未知"), f.mode === "storm" && f.wall !== 0 && "假设已破墙",
      f.retreat === "none" && "攻城方无友方退路", inside].filter(Boolean).join(" · ");
  }
  function control(rows, key) {
    const counts = {player:0, enemy:0, third:0, unknown:0};
    for (const row of rows) {
      const owner = row.fort_battle[key];
      counts[owner == null ? "unknown" : owner === row.player ? "player" : owner === row.enemy ? "enemy" : "third"]++;
    }
    return "我方 " + counts.player + " · 敌方 " + counts.enemy +
      (counts.third ? " · 第三方 " + counts.third : "") + (counts.unknown ? " · 未知 " + counts.unknown : "");
  }
  // Missing observations are not zero losses.
  function totals(rows, group, key) {
    const values = rows.map(r => r.fort_battle[group]?.[key]).filter(Number.isInteger);
    if (!values.length) return "—";
    return values.reduce((a,b) => a+b, 0) + (values.length < rows.length ? " (" + values.length + " 场)" : "");
  }
  function statistics(scored) {
    const rows = scored.filter(r => r.fort_battle);
    if (!rows.length) return {};
    const result = {"战后城外控制":control(rows,"field_owner"), "战后要塞控制":control(rows,"fort_owner")};
    if (rows.some(r => r.fort_battle.mode === "storm")) {
      const known = rows.filter(r => typeof r.fort_battle.captured === "boolean");
      result["攻方夺堡"] = known.length ? known.filter(r=>r.fort_battle.captured).length + " / " + known.length : "—";
      if (known.length < rows.length) result["夺堡未核实"] = rows.length - known.length;
      result["自动守卫累计损失 (兵 / 将)"] = totals(rows,"guards","troops_lost") + " / " + totals(rows,"guards","commanders_lost");
    }
    for (const [side, label] of [["player","我方"], ["enemy","敌方"]]) {
      result[label+"已追踪 (异省生还 / 撤退死亡)"] = totals(rows,"retreats",side) + " / " + totals(rows,"retreats",side+"_dead");
    }
    return result;
  }
  function summary(rows) {
    const box = id("fort-summary");
    const fort = rows.find(row => row.fort_battle)?.fort_battle;
    id("pd-loss-title").textContent = (fort ? "自动守卫" : "省防") + "损失（士兵 / 指挥官）";
    box.hidden = !fort;
    if (!fort) return;
    const fields = statistics(Metrics.scoredRows(rows));
    const strip = element("span");
    strip.className = "fort-totals";
    for (const [label, value] of Object.entries(fields)) {
      const item = element("span", label + " ");
      item.append(element("strong", value));
      strip.append(item);
    }
    box.replaceChildren(element("strong",describe(fort)), strip);
  }
  function describeTrial(row, nations) {
    const f = row.fort_battle;
    const name = n => n == null ? "未知" : nations[n] ?? "#" + n;
    const g = f.guards, r = f.retreats;
    return [describe(f), "原守城国 " + name(f.holder), "战后城外 " + name(f.field_owner),
      "战后要塞 " + name(f.fort_owner),
      f.mode === "combined" && "安排突围 " + f.breakout_units + " · 安排外援 " + f.external_units,
      g && "自动守卫 (兵 / 将) " + g.troops + " / " + g.commanders +
        ", 损失 " + g.troops_lost + " / " + g.commanders_lost,
      r && "已追踪 (异省生还 / 撤退死亡) 我方 " + (r.player ?? "—") + " / " + (r.player_dead ?? "—") +
        ", 敌方 " + (r.enemy ?? "—") + " / " + (r.enemy_dead ?? "—")].filter(Boolean).join(" · ");
  }
  function annotate(tr, row, nations) {
    const f = row.fort_battle;
    if (!f) return;
    const text = f.mode === "storm" ?
      f.captured == null ? "夺堡未核实" : f.captured ? "攻方夺堡" : "攻方未夺堡" : modes[f.mode];
    const badge = element("small", text);
    badge.title = describeTrial(row, nations);
    tr.cells[1].append(badge);
    tr.cells[2].append(element("div", "城内 " + (f.fort_owner == null ? "未知" : nations[f.fort_owner] ?? "#" + f.fort_owner)));
    if (f.guards) tr.cells[5].textContent = "守卫 " + f.guards.troops_lost + " / " + f.guards.commanders_lost;
  }

  const mode = () => id("battle-type").value;
  const holderSide = () => mode() === "storm" ?
    (id("attacker").value === "player" ? "enemy" : "player") : id("attacker").value;
  const selectedInside = () => Array.from(id("fort-inside").querySelectorAll("input:checked"), e => Number(e.value));
  function showInside(selected) {
    const box = id("fort-inside");
    box.hidden = mode() !== "combined";
    if (box.hidden) return;
    const side = id("attacker").value;
    const sources = new Set(selections[side].filter(p=>p.kind !== "custom").map(p=>p.province));
    const god = armies[side].pretender.selected;
    if (god?.province) sources.add(god.province);
    const custom = selections[side].some(p=>p.kind === "custom");
    const signature = JSON.stringify([side,custom,...sources]);
    if (!selected && box.dataset.sources === signature) return;
    selected ??= box.dataset.sources ? selectedInside() : [origin?.province];
    box.dataset.sources = signature;
    box.replaceChildren(element("small","勾选从城内突围的进攻方来源省份, 其余来源及无法定位的增援从城外进攻."));
    if (custom) box.append(element("small","自建军按编辑器的突围选项分配，编队士兵跟随带队指挥官。"));
    for (const n of sources) {
      const label = element("label"), input = element("input");
      input.type = "checkbox";
      input.value = n;
      input.checked = selected.includes(n);
      label.append(input, " #" + n);
      box.append(label);
    }
  }
  function refresh() {
    const field = mode() === "field", storm = mode() === "storm";
    id("pd-settings").hidden = !field;
    id("fort-options").hidden = field;
    id("mode").querySelector('[value="prebattle"]').disabled = !field;
    if (id("create-opening")) id("create-opening").hidden = !field;
    if (id("keep-opening")) id("keep-opening").disabled = !field;
    if (field) return;
    showInside();
    const holder = armies[holderSide()], name = holder.nation.selectedOptions[0]?.textContent || "未选国家";
    const notices = [];
    if (origin) {
      notices.push("由 T" + origin.turn + " 省 #" + origin.province + " 带入");
      if (origin.hash && !loadedTurns().some(t => t.turn_hash === origin.hash))
        notices.push("原回合已切换, 请核对沿用的要塞和城墙");
      if (origin.owner != null && holder.nation.value && origin.owner !== Number(holder.nation.value))
        notices.push("守方与记录 #" + origin.owner + " 不同, 按当前选择模拟");
    }
    notices.push("要塞归 " + holder.label + " " + name, storm ? "自动守卫 + 另选驻军, 不计省防" :
      "攻方为" + modes[mode()] + "部队, 守方为围城军, 不计省防");
    if (storm) {
      if (id("fort-wall").value !== "0") notices.push("仅模拟已破墙后的强攻");
      if (!holder.pretender.selected && !selections[holderSide()].some(p => p.units.length > p.excluded.length))
        notices.push("假设城内仅有自动守卫, 请核对隐藏驻军");
    } else if (id("fort-wall").value === "") notices.push("城墙未知, 按要塞基础耐久模拟");
    if (mode() === "combined") {
      const n = selectedInside().length;
      if (!selections[id("attacker").value].some(p=>p.kind==="custom") &&
          (!n || n === id("fort-inside").querySelectorAll("input").length))
        notices.push("请核对城内和城外两支部队");
    }
    notices.push("仅自动或批量结算. 退路按测试地图和所选设置.");
    id("fort-note").textContent = notices.join("\n");
  }
  function request() {
    if (mode() === "field") return null;
    const wall = id("fort-wall");
    if (!wall.validity.valid) throw Error("请核对剩余城墙");
    return settings({mode:mode(), type:Number(id("fort-type").value), wall:wall.value === "" ? null : wall.valueAsNumber,
      inside:selectedInside(), retreat:id("fort-retreat").value});
  }
  function selectMode() {
    const field = mode() === "field";
    id("fort-retreat-group").hidden = mode() !== "storm";
    if (!field && id("mode").value === "prebattle") {
      beforeFort = "prebattle";
      id("mode").value = "auto";
    } else if (field && beforeFort && id("mode").value === "auto") id("mode").value = beforeFort;
    if (field) beforeFort = null;
    refreshArmies();
    retentionHint();
  }
  function restore(f) {
    beforeFort = origin = null;
    id("battle-type").value = f?.mode ?? "field";
    id("fort-type").value = f?.type ?? 1;
    id("fort-wall").value = f?.wall ?? "";
    id("fort-retreat").value = f?.retreat ?? defaultRetreat;
    id("fort-inside").replaceChildren();
    delete id("fort-inside").dataset.sources;
    showInside(f?.inside);
    selectMode();
  }
  function fromMap(storm, wall) {
    const land = info?.provinces[province], fort = land?.fort;
    if (!fort || !Object.hasOwn(types, fort.id)) throw Error("请在地图上选择有要塞记录的省份");
    if (wall === undefined) wall = fort.wall;
    if (!validWall(wall)) throw Error("请核对剩余城墙");
    if (storm) {
      id("battle-type").value = "storm";
      // Match an already selected holder without ever replacing a roster.
      if (fort.owner && Number(armies.player.nation.value) === fort.owner)
        id("attacker").value = "enemy";
      else if (fort.owner && Number(armies.enemy.nation.value) === fort.owner)
        id("attacker").value = "player";
    }
    origin = {province, turn:info.turn, hash:info.turn_hash, owner:fort.owner};
    id("fort-type").value = fort.id;
    id("fort-wall").value = wall ?? "";
    function fillEmpty(side, nation) {
      const panel = armies[side];
      if (!panel.nation.value && !selections[side].length && nation &&
          Array.from(panel.nation.options).some(opt => opt.value === String(nation))) {
        panel.nation.value = nation;
        fillResearch(panel);
        refreshProvince();
      }
    }
    fillEmpty(holderSide(), fort.owner);
    if (storm && land.owner !== fort.owner) fillEmpty(id("attacker").value, land.owner);
    Workbench.fortField(land, "T" + info.turn + " 省 #" + province + " · " + fort.name);
    showInside([province]);
    selectMode();
    status((id("field-source").value === "manual" ? "已带入要塞, 战场沿用手动设置." :
      "要塞和战场已带入, 原选兵及手动设置保留.") + " 请核对进攻方、城内外兵力和守城国.");
  }
  function init(names, retreat) {
    types = names ?? {};
    defaultRetreat = retreat === "none" ? "none" : "arena";
    id("fort-retreat").value = defaultRetreat;
    options(id("fort-type"), Object.entries(types).map(([k,v]) => [k,k+" · "+v]));
    id("battle-type").onchange = selectMode;
    id("fort-wall").oninput = refresh;
    id("fort-inside").onchange = refresh;
    id("fort-read").onclick = () => {
      try { fromMap(false); }
      catch (error) { status(error.message); }
    };
  }
  return {init, request, settings, describe, refresh, restore, fromMap, annotate, summary, statistics, describeTrial};
})();

if (typeof module !== "undefined") module.exports = globalThis.FortBattle;
