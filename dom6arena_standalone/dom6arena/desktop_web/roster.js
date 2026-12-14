"use strict";

// Only identified units share a decision across picks. A scout's estimated
// archer must stay independent of every other archer of the same type.
function rosterSelection(picks, pick) {
  const known = new Map(), rows = [];
  for (const source of picks) {
    const excluded = new Set(source.excluded);
    for (const unit of source.units) {
      let group = known.get(unit.uid);
      if (!group) {
        group = {winner: source, excluded: false, records: 0};
        if (unit.uid != null) known.set(unit.uid, group);
      }
      if (source.turn > group.winner.turn) group.winner = source;
      group.records++;
      if (excluded.has(unit.key)) group.excluded = true;
      if (source === pick) rows.push({unit, group});
    }
  }

  function apply() {
    pick.excluded = rows.filter(row => row.group.excluded).map(row => row.unit.key);
    for (const other of picks) {
      if (other === pick) continue;
      const excluded = new Set(other.excluded);
      for (const unit of other.units) {
        const group = known.get(unit.uid);
        if (!group || group.records < 2) continue;
        if (group.excluded) excluded.add(unit.key);
        else excluded.delete(unit.key);
      }
      other.excluded = [...excluded];
    }
  }
  return {rows, apply, known};
}

// Changes belong to the resolved commander from one source. Never silently
// transfer gear to a newer observation of the same unit.
function pruneAdjustments(picks, god) {
  if (!picks.some(pick => pick.adjustments?.length)) return;
  const {known} = rosterSelection(picks);
  let removed = 0;
  for (const pick of picks) {
    if (!pick.adjustments) continue;
    const keep = pick.adjustments.filter(edit => {
      const group = known.get(edit.uid);
      return group?.winner === pick && !group.excluded && god?.uid !== edit.uid;
    });
    removed += pick.adjustments.length - keep.length;
    if (keep.length) pick.adjustments = keep;
    else delete pick.adjustments;
  }
  if (removed) status(`因来源或参战名单变更，已移除 ${removed} 位指挥官的装备或出战调整，请重新核对`);
}

function editRoster(side, pick) {
  const dialog = id("roster-dialog"), list = id("roster-list");
  const query = id("roster-query"), role = id("roster-role"), type = id("roster-type"), squad = id("roster-squad");
  const {rows, apply} = rosterSelection(selections[side], pick);
  const god = armies[side].pretender.selected;
  const independent = row => god && row.unit.uid === god.uid;
  const adjustments = new Map((pick.adjustments || []).map(edit => [edit.key, edit]));
  const duplicates = rows.filter(row => row.group.records > 1).length;
  const names = new Map();
  for (const source of selections[side]) {
    for (const unit of source.units) {
      if (!unit.commander || unit.commander === unit.name || unit.uid == null) continue;
      if (!names.has(unit.commander)) names.set(unit.commander, new Set());
      names.get(unit.commander).add(unit.uid);
    }
  }
  const types = new Map(), squads = new Map();
  for (const {unit} of rows) {
    types.set(unit.id, `${unit.name} · ${unit.id}`);
    if (unit.squad != null && !squads.has(unit.squad)) squads.set(unit.squad, "");
    for (const slot of unit.slots ?? []) squads.set(slot, unit.commander);
  }
  const phase = pick.kind === "battle" ? (pick.phase === "before" ? " · 战前" : " · 战后") : "";
  id("roster-source").textContent = `${armies[side].label} · 第 ${pick.turn} 回合 · 省 ${pick.province} · ${pick.title}${phase}`;
  query.value = role.value = "";
  options(type, [...types].sort((a, b) => a[1].localeCompare(b[1])), "全部兵种");
  options(squad, [...squads].sort((a, b) => a[0] - b[0]).map(([key, name]) =>
    [key, `小队 ${key}${name ? " · " + name : ""}`]), "全部小队");
  squad.disabled = !squads.size;

  // Bulk actions cover all matching pages. Individual edits remain local
  // to this dialog until the player confirms them.
  const pageSize = 100;
  let matches, page = 0;

  function summary() {
    const removed = rows.filter(row => !independent(row) && row.group.excluded);
    const contributing = rows.filter(row => !independent(row) && !row.group.excluded && row.group.winner === pick);
    const edited = contributing.filter(row => adjustments.has(row.unit.key)).length;
    id("roster-count").textContent = `匹配 ${matches.length} · 本来源采用 ${contributing.length} / ${rows.length} · 排除 ${removed.length} · 调整 ${edited} 人`;
    const notes = [];
    if (duplicates) notes.push(`有 ${duplicates} 条重复记录，采用最新回合，同回合采用先加入的来源。勾选状态对同一单位的所有记录生效。`);
    if (rows.some(independent)) notes.push("单独加入的神明只出战一次，在主面板中调整装备或取消参战。");
    if (pick.kind === "scout") {
      notes.push("侦察估计中的匿名单位按本次来源单独筛选。");
      if (side === "enemy" && removed.length) notes.push("应用排除会重置该省的手动人数。");
    }
    if (removed.some(row => row.unit.commander)) notes.push("排除指挥官不会排除其士兵。失去指挥的士兵可能无法出战。");
    if (removed.length === rows.length) notes.push("该来源未保留任何单位。");
    id("roster-note").textContent = notes.join(" ");
    id("roster-include").disabled = id("roster-exclude").disabled = !matches.some(row => !independent(row));
    id("roster-restore").disabled = !removed.length;
  }

  function showPage(keepPosition = false) {
    const position = keepPosition ? list.scrollTop : 0;
    list.replaceChildren();
    if (!matches.length) list.append(element("p", "没有匹配的单位"));
    for (const record of matches.slice(page * pageSize, (page + 1) * pageSize)) {
      const {unit, group} = record, locked = independent(record);
      const row = element("div"), choice = element("label"), checkbox = element("input");
      checkbox.type = "checkbox";
      checkbox.checked = locked || !group.excluded;
      checkbox.disabled = Boolean(locked);
      checkbox.addEventListener("change", () => {
        group.excluded = !checkbox.checked;
        if (role.value === "excluded") filter();
        else {
          const button = row.querySelector(".edit-gear");
          if (button) button.disabled = group.excluded;
          summary();
        }
      });
      const label = element("span", unit.commander && unit.commander !== unit.name ?
        `${unit.commander} · ${unit.name}` : unit.name);
      const info = [unit.commander ? "指挥官" : "士兵", `兵种 ${unit.id}`];
      if (unit.uid != null) info.push(`ID ${unit.uid}`);
      if (names.get(unit.commander)?.size > 1) info.push("同名，ID 不同");
      if (unit.squad != null) info.push(`小队 ${unit.squad}`);
      if (unit.slots?.length) info.push(`统领小队 ${unit.slots.join("、")}`);
      label.append(element("small", info.join(" · ")));
      choice.append(checkbox, label);
      row.append(choice);
      if (locked) row.append(element("strong", "已单独加入神明"));
      else if (group.records > 1) {
        const owner = group.winner;
        row.append(element("strong", owner === pick ? "重复 · 采用此记录" : `重复 · 采用 T${owner.turn} 省 ${owner.province}`));
      }
      if (!locked && unit.commander && group.winner === pick) {
        if (unit.equipment && unit.uid != null) {
          const change = adjustments.get(unit.key);
          const edit = element("button", gearLabel(unit, change));
          edit.type = "button";
          edit.className = "edit-gear";
          edit.classList.toggle("changed", Boolean(change));
          edit.disabled = group.excluded;
          edit.setAttribute("aria-label", `${unit.commander} ID ${unit.uid} · ${edit.textContent}`);
          edit.addEventListener("click", () => editGear(side, unit, pickInfo(pick), change, false, result => {
            if (result.items || result.deploy) adjustments.set(unit.key, {key: unit.key, uid: unit.uid, ...result});
            else adjustments.delete(unit.key);
            if (role.value === "edited") filter();
            else showPage(true);
          }));
          row.append(edit);
        } else row.append(element("small", "装备未知"));
      }
      list.append(row);
    }
    list.scrollTop = position;
    id("roster-pages").hidden = matches.length <= pageSize;
    id("roster-page").textContent = `${page + 1} / ${Math.ceil(matches.length / pageSize)}`;
    id("roster-prev").disabled = page === 0;
    id("roster-next").disabled = (page + 1) * pageSize >= matches.length;
    summary();
  }

  function filter() {
    const text = query.value.trim().toLowerCase();
    matches = rows.filter(row => {
      const {unit, group} = row;
      if (role.value === "edited" && !adjustments.has(unit.key)) return false;
      if ((role.value === "commander" && !unit.commander) || (role.value === "troop" && unit.commander)) return false;
      if ((role.value === "duplicate" && group.records < 2) || (role.value === "excluded" && (independent(row) || !group.excluded))) return false;
      if ((type.value && String(unit.id) !== type.value) || (squad.value && String(unit.squad) !== squad.value)) return false;
      return !text || String(unit.id) === text || String(unit.uid ?? "") === text ||
        (unit.name + " " + unit.commander).toLowerCase().includes(text);
    });
    page = 0;
    showPage();
  }

  function change(target, excluded) {
    for (const row of target) if (!independent(row)) row.group.excluded = excluded;
    filter();
  }

  const listeners = new AbortController();
  const bind = (node, action, fn) => node.addEventListener(action, fn, {signal: listeners.signal});
  bind(query, "input", filter);
  for (const selector of [role, type, squad]) bind(selector, "change", filter);
  bind(id("roster-prev"), "click", () => { page--; showPage(); });
  bind(id("roster-next"), "click", () => { page++; showPage(); });
  bind(id("roster-include"), "click", () => change(matches, false));
  bind(id("roster-exclude"), "click", () => change(matches, true));
  bind(id("roster-restore"), "click", () => change(rows, false));
  bind(id("roster-cancel"), "click", () => dialog.close());
  bind(id("roster-apply"), "click", () => {
    apply();
    if (adjustments.size) pick.adjustments = [...adjustments.values()];
    else delete pick.adjustments;
    dialog.close();
    refreshArmies();
  });
  bind(dialog, "close", () => { listeners.abort(); list.replaceChildren(); });
  filter();
  dialog.showModal();
  query.focus();
}
