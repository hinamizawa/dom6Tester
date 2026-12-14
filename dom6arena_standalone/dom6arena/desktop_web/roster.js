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
  return {rows, apply};
}

function editRoster(side, pick) {
  const dialog = id("roster-dialog"), list = id("roster-list");
  const query = id("roster-query"), role = id("roster-role"), type = id("roster-type"), squad = id("roster-squad");
  const {rows, apply} = rosterSelection(selections[side], pick);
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
    const removed = rows.filter(row => row.group.excluded);
    const contributing = rows.filter(row => !row.group.excluded && row.group.winner === pick).length;
    id("roster-count").textContent = `匹配 ${matches.length} · 本来源采用 ${contributing} / ${rows.length} · 排除 ${removed.length}`;
    const notes = [];
    if (duplicates) notes.push(`有 ${duplicates} 条重复记录，采用最新回合，同回合采用先加入的来源。勾选状态对同一单位的所有记录生效。`);
    if (pick.kind === "scout") {
      notes.push("侦察估计中的匿名单位按本次来源单独筛选。");
      if (side === "enemy" && removed.length) notes.push("应用排除会重置该省的手动人数。");
    }
    if (removed.some(row => row.unit.commander)) notes.push("排除指挥官不会排除其士兵。失去指挥的士兵可能无法出战。");
    if (removed.length === rows.length) notes.push("该来源未保留任何单位。");
    id("roster-note").textContent = notes.join(" ");
    id("roster-include").disabled = id("roster-exclude").disabled = !matches.length;
    id("roster-restore").disabled = !removed.length;
  }

  function showPage() {
    list.replaceChildren();
    list.scrollTop = 0;
    if (!matches.length) list.append(element("p", "没有匹配的单位"));
    for (const {unit, group} of matches.slice(page * pageSize, (page + 1) * pageSize)) {
      const row = element("label"), checkbox = element("input");
      checkbox.type = "checkbox";
      checkbox.checked = !group.excluded;
      checkbox.addEventListener("change", () => {
        group.excluded = !checkbox.checked;
        if (role.value === "excluded") filter();
        else summary();
      });
      const label = element("span", unit.commander && unit.commander !== unit.name ?
        `${unit.commander} · ${unit.name}` : unit.name);
      const info = [unit.commander ? "指挥官" : "士兵", `兵种 ${unit.id}`];
      if (unit.uid != null) info.push(`ID ${unit.uid}`);
      if (names.get(unit.commander)?.size > 1) info.push("同名，ID 不同");
      if (unit.squad != null) info.push(`小队 ${unit.squad}`);
      if (unit.slots?.length) info.push(`统领小队 ${unit.slots.join("、")}`);
      label.append(element("small", info.join(" · ")));
      row.append(checkbox, label);
      if (group.records > 1) {
        const owner = group.winner;
        row.append(element("strong", owner === pick ? "重复 · 采用此记录" : `重复 · 采用 T${owner.turn} 省 ${owner.province}`));
      }
      list.append(row);
    }
    id("roster-pages").hidden = matches.length <= pageSize;
    id("roster-page").textContent = `${page + 1} / ${Math.ceil(matches.length / pageSize)}`;
    id("roster-prev").disabled = page === 0;
    id("roster-next").disabled = (page + 1) * pageSize >= matches.length;
    summary();
  }

  function filter() {
    const text = query.value.trim().toLowerCase();
    matches = rows.filter(({unit, group}) => {
      if ((role.value === "commander" && !unit.commander) || (role.value === "troop" && unit.commander)) return false;
      if ((role.value === "duplicate" && group.records < 2) || (role.value === "excluded" && !group.excluded)) return false;
      if ((type.value && String(unit.id) !== type.value) || (squad.value && String(unit.squad) !== squad.value)) return false;
      return !text || String(unit.id) === text || String(unit.uid ?? "") === text ||
        (unit.name + " " + unit.commander).toLowerCase().includes(text);
    });
    page = 0;
    showPage();
  }

  function change(target, excluded) {
    for (const {group} of target) group.excluded = excluded;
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
    dialog.close();
    refreshArmies();
  });
  bind(dialog, "close", () => { listeners.abort(); list.replaceChildren(); });
  filter();
  dialog.showModal();
  query.focus();
}
