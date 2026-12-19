"use strict";

function dominionLabel(value) {
  if (value === undefined) return "神域未固定";
  return value === 0 ? "中立神域" : (value > 0 ? "我方神域 " : "敌方神域 ") + Math.abs(value);
}

function setDominion(value) {
  id("dominion-side").value = Math.sign(value);
  const candles = id("dominion-candles");
  candles.disabled = value === 0;
  options(candles, value ? Array.from({length: 10}, (_, i) => [i + 1, i + 1]) : [[0, 0]]);
  candles.value = Math.abs(value);
}

// Persist edits only for the selected enemy turn, nation and scout provinces.
function setupBattleOptions() {
  setDominion(0);
  id("dominion-side").onchange = event => {
    setDominion(Number(event.target.value) * (Number(id("dominion-candles").value) || 1));
  };
  const dominion = () => Number(id("dominion-side").value) * Number(id("dominion-candles").value);
  const pdInput = id("pd"), panel = id("assumptions"), gems = id("enemy-gems");
  const scoutRows = id("scout-counts"), extras = id("extras"), troops = id("troop-id");
  let source = null, nation = "";
  armies.enemy.nation.closest("fieldset").append(panel);

  const defender = () => id("attacker").value === "player" ? "enemy" : "player";
  function hasForce(side) {
    return Boolean(armies[side].nation.value && (selections[side].length || armies[side].pretender.selected ||
      (side === defender() && pdInput.validity.valid && pdInput.valueAsNumber > 0)));
  }

  for (const level of [0, 1, 6, 11, 16, 20, 30]) {
    const button = element("button", level);
    button.type = "button";
    button.addEventListener("click", () => {
      pdInput.value = level;
      refreshArmies();
    });
    id("pd-presets").append(button);
  }
  pdInput.addEventListener("input", refreshArmies);
  id("attacker").addEventListener("change", refreshArmies);
  id("terrain").addEventListener("change", refreshArmies);
  for (const side of Object.values(armies)) side.nation.addEventListener("change", refreshArmies);

  function refreshDefense() {
    const sea = id("terrain").value === "sea";
    const side = defender(), {label, nation} = armies[side];
    const independent = armies.enemy.nation.value === "0";
    const noDefense = independent && side === "enemy";
    id("dominion-side").querySelector('[value="-1"]').disabled = independent;
    if (independent && dominion() < 0) setDominion(0);
    if (noDefense) pdInput.value = 0;
    pdInput.disabled = noDefense;
    pdInput.setCustomValidity(sea && pdInput.valueAsNumber > 0 ? "海洋战场暂不支持省防，请设为 0" : "");
    const owner = nation.value ? nation.selectedOptions[0].text : "请选择国家";
    const only = hasForce(side) && !selections[side].length && !armies[side].pretender.selected;
    const hint = noDefense ? "独立军不额外生成国家省防" :
      sea ? "海洋不设置省防" : (only ? "仅省防出战" : "测试地图省防");
    const notice = id("pd-defender");
    notice.textContent = pdInput.validity.valid ? `${label}防守 · ${owner} · ${hint}` :
      pdInput.validity.customError ? pdInput.validationMessage : "省防等级须为 0 到 100 的整数";
    notice.classList.toggle("invalid", !pdInput.validity.valid);
    notice.title = sea ? "" : "省防使用测试地图人口类型 27，实际兵种请查看战斗详情。";
    for (const button of id("pd-presets").children) {
      button.disabled = noDefense;
      button.setAttribute("aria-pressed", Number(button.textContent) === pdInput.valueAsNumber);
    }
    for (const [key, army] of Object.entries(armies)) {
      army.list.classList.toggle("pd-only", key === side && only);
    }
  }

  function amount(name, value, min, max) {
    const input = element("input");
    input.type = "number";
    input.setAttribute("aria-label", name);
    input.min = min;
    input.max = max;
    input.defaultValue = value;
    input.required = true;
    return input;
  }

  const gemInputs = ["火 F", "气 A", "水 W", "土 E", "星 S", "死 D", "自 N", "幻 G", "血奴 B"].map(name => {
    const label = element("label", name);
    const input = amount("敌方法师 · " + name, 3, 0, 40);
    label.append(input);
    id("gem-fields").append(label);
    return input;
  });

  function addScout(pick) {
    const {province, turn, sourceId} = pick;
    const group = element("div");
    group.dataset.province = province;
    group.dataset.source = sourceId;
    const heading = element("div", `第 ${turn} 回合 · 省 ${province} · 侦察兵力`);
    heading.className = "assumption-heading";
    group.append(heading);
    scoutRows.append(group);
    if (pick.excluded?.length) {
      group.dataset.filtered = "1";
      group.append(element("small", "已逐个筛选单位。请先在名单中全部恢复，再调整人数。"));
      return;
    }
    for (const unit of pickInfo(pick).scout_counts[province]) {
      const row = element("div");
      row.className = "assumption-row";
      const count = amount(`省 ${province} · ${unit.name} 测试人数`, unit.count, 0, 5000);
      count.dataset.unit = unit.id;
      count.disabled = !unit.editable;
      const origin = unit.estimated ? "估计" : "观测";
      row.append(element("span", unit.name), element("small", `${origin} ${unit.count}`), count);
      group.append(row);
    }
  }

  function searchTroops() {
    const query = id("troop-search").value.trim().toLowerCase();
    const matches = source.troop_types.filter(unit => String(unit.id) === query || unit.name.toLowerCase().includes(query));
    options(troops, matches.map(unit => [unit.id, `${unit.id} · ${unit.name}`]), matches.length ? undefined : "未找到可添加的兵种");
    id("add-troop").disabled = !matches.length;
  }

  function extraRow(uid, title, quantity) {
    const row = element("div");
    row.className = "assumption-row extra-row";
    const count = amount(title + " 增援人数", quantity, 1, 5000);
    count.dataset.unit = uid;
    const remove = element("button", "移除");
    remove.type = "button";
    remove.setAttribute("aria-label", "移除 " + title);
    remove.addEventListener("click", () => { row.remove(); updateSummary(); });
    row.append(element("span", title), count, remove);
    extras.append(row);
  }

  function addTroop() {
    const quantity = id("troop-count");
    if (!troops.value || !quantity.reportValidity()) return;
    const existing = [...extras.querySelectorAll("input")].find(input => input.dataset.unit === troops.value);
    if (existing) {
      if (!existing.reportValidity()) return;
      existing.value = existing.valueAsNumber + quantity.valueAsNumber;
    } else {
      extraRow(troops.value, troops.selectedOptions[0].text, quantity.value);
    }
    updateSummary();
  }

  function editedCounts() {
    return [...scoutRows.querySelectorAll("input:enabled")].filter(input => input.valueAsNumber !== Number(input.defaultValue));
  }

  function updateSummary() {
    const notes = [];
    const custom = gems.value === "custom";
    id("custom-gems").hidden = !custom;
    const total = gemInputs.reduce((n, input) => n + input.valueAsNumber, 0);
    const gemHint = id("gem-total");
    gemHint.textContent = Number.isFinite(total) ? `每名法师携带 ${total} / 40` : "请填写全部九种数量";
    gemHint.classList.toggle("invalid", !(total <= 40) || gemInputs.some(input => !input.validity.valid));
    if (gems.value !== "recorded") notes.push(custom ? "自定义宝石" : gems.selectedOptions[0].text);
    const changes = editedCounts();
    if (!id("independent-leaders").hidden) notes.push(id("infer-commanders").checked ? "推定领队" : "不推定领队");
    if (changes.length) notes.push(`调整 ${changes.length} 项`);
    const extra = [...extras.querySelectorAll("input")];
    const quantity = extra.reduce((n, input) => n + input.valueAsNumber, 0);
    if (extra.length) notes.push(Number.isFinite(quantity) ? `增援 ${quantity} 人` : "增援待填");
    id("extra-total").textContent = extra.length && Number.isFinite(quantity) ? `合计 ${quantity} 人` : "";
    id("assumption-summary").textContent = notes.join(" · ") || "保持原始数据";
  }

  function reset() {
    gems.value = "recorded";
    id("infer-commanders").checked = true;
    for (const input of [...gemInputs, ...scoutRows.querySelectorAll("input")]) input.value = input.defaultValue;
    extras.replaceChildren();
    id("troop-search").value = "";
    id("troop-count").value = 1;
    troops.replaceChildren();
    if (!panel.hidden && panel.open) searchTroops();
    updateSummary();
  }

  function refresh(enemyInfo) {
    refreshDefense();
    panel.hidden = !enemyInfo || !(selections.enemy.length || armies.enemy.pretender.selected);
    id("reinforcements").hidden = !selections.enemy.length;
    id("independent-leaders").hidden = true;
    if (!selections.enemy.length) extras.replaceChildren();
    if (source !== enemyInfo || nation !== armies.enemy.nation.value || panel.hidden) {
      source = enemyInfo;
      nation = armies.enemy.nation.value;
      scoutRows.replaceChildren();
      panel.open = false;
      reset();
    }
    if (panel.hidden) return;
    const scouts = new Map(selections.enemy.filter(pick => pick.kind === "scout" &&
      pickInfo(pick)?.scout_counts?.[pick.province]?.length).map(pick => [pick.province, pick]));
    id("independent-leaders").hidden = nation !== "0" || ![...scouts.values()].some(
      p => p.units.length && p.units.every(u => u.uid == null && !u.commander));
    for (const group of [...scoutRows.children]) {
      const pick = scouts.get(Number(group.dataset.province));
      if (pick && group.dataset.source === pick.sourceId &&
          Boolean(group.dataset.filtered) === Boolean(pick.excluded?.length)) scouts.delete(pick.province);
      else group.remove();
    }
    for (const pick of scouts.values()) addScout(pick);
    updateSummary();
  }

  function checked(input) {
    if (!input.validity.valid) {
      if (panel.contains(input)) panel.open = true;
      input.reportValidity();
      throw new Error(input.validity.customError ? input.validationMessage : `请输入 ${input.min} 到 ${input.max} 的整数`);
    }
    return input.valueAsNumber;
  }

  function assumptions() {
    const result = {gems: gems.value, counts: {}, extra: []};
    if (!panel.hidden && !id("independent-leaders").hidden) result.infer_commanders = id("infer-commanders").checked;
    if (gems.value === "custom") {
      result.custom = gemInputs.map(checked);
      if (result.custom.reduce((a, b) => a + b) > 40) {
        panel.open = true;
        throw new Error("每名法师最多携带 40 个宝石和血奴");
      }
    }
    let total = 0;
    for (const input of editedCounts()) {
      const key = input.closest("[data-province]").dataset.province;
      const count = checked(input);
      (result.counts[key] ??= {})[input.dataset.unit] = count;
      total += count;
    }
    for (const input of extras.querySelectorAll("input")) {
      const count = checked(input);
      result.extra.push({id: Number(input.dataset.unit), count});
      total += count;
    }
    if (total > 5000) {
      panel.open = true;
      throw new Error("手动设定和新增的士兵合计不能超过 5000 人");
    }
    return result;
  }

  panel.addEventListener("toggle", () => { if (panel.open && !troops.length) searchTroops(); });
  id("troop-search").addEventListener("input", searchTroops);
  id("add-troop").addEventListener("click", addTroop);
  id("reset-assumptions").addEventListener("click", reset);
  panel.addEventListener("input", updateSummary);

  function restore({gems: mode, custom, counts, extra, infer_commanders}) {
    reset();
    id("infer-commanders").checked = infer_commanders !== false;
    gems.value = mode;
    if (mode === "custom") gemInputs.forEach((input, i) => { input.value = custom[i]; });
    for (const group of scoutRows.children) {
      const edits = counts[group.dataset.province];
      if (!edits) continue;
      for (const input of group.querySelectorAll("input:enabled")) {
        input.value = edits[input.dataset.unit] ?? input.defaultValue;
      }
    }
    for (const {id, count} of extra) {
      const unit = source.troop_types.find(t => t.id === id);
      extraRow(id, id + " · " + unit.name, count);
    }
    updateSummary();
    panel.open = mode !== "recorded" || extra.length > 0 || editedCounts().length > 0;
  }

  return {refresh, hasForce, pd: () => checked(pdInput), dominion, assumptions, restore};
}
