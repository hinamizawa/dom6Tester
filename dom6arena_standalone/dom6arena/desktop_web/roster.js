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

function hasRosterLeader(leader, known, pick, god, primaryId) {
  const group = known.get(leader?.uid);
  if (group?.winner !== pick) return false;
  // A separately selected god keeps its current squads only. Its underlying
  // exclusion is suspended until the independent selection is cleared.
  if (leader.uid === god?.uid) {
    return primaryId != null && pick.sourceId === primaryId && pick.kind !== "battle";
  }
  return !group.excluded;
}

// Changes belong to one observation. Never transfer gear or a deployment
// override to a newer record of the same unit.
function pruneAdjustments(picks, god, primaryId, notify = true) {
  if (!picks.some(pick => pick.adjustments?.length || pick.deployTroops?.length)) return;
  const {known} = rosterSelection(picks);
  let removed = 0;
  for (const pick of picks) {
    function active(uid) {
      const group = known.get(uid);
      return group?.winner === pick && !group.excluded && god?.uid !== uid;
    }
    if (pick.adjustments) {
      const keep = pick.adjustments.filter(edit => active(edit.uid));
      removed += pick.adjustments.length - keep.length;
      if (keep.length) pick.adjustments = keep;
      else delete pick.adjustments;
    }
    if (pick.deployTroops) {
      const byKey = new Map(pick.units.map(unit => [unit.key, unit]));
      const keep = pick.deployTroops.filter(key => {
        const unit = byKey.get(key);
        return unit && active(unit.uid) && !hasRosterLeader(byKey.get(unit.leader), known, pick, god, primaryId);
      });
      removed += pick.deployTroops.length - keep.length;
      if (keep.length) pick.deployTroops = keep;
      else delete pick.deployTroops;
    }
  }
  if (removed && notify) status(`因来源或参战名单变更，已移除 ${removed} 个单位的装备或出战调整，请重新核对`);
  return removed;
}

// A line always represents whole, source-local records, even if it spans
// several pages in the individual view. Show superseded observations separately
// so players can see which choices affect a newer source.
function rosterLines(matches, pick) {
  const groups = new Map();
  for (const row of matches) {
    const {unit, group} = row;
    if (unit.commander) continue;
    const key = [unit.leader, unit.squad, unit.id, unit.uid != null, group.winner === pick].join("/");
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(row);
  }
  const teams = new Map();
  for (const members of groups.values()) {
    const leader = members[0].unit.leader;
    if (!teams.has(leader)) teams.set(leader, []);
    teams.get(leader).push(members);
  }
  const lines = [];
  for (const row of matches) {
    if (!row.unit.commander) continue;
    lines.push([row], ...(teams.get(row.unit.key) ?? []));
    teams.delete(row.unit.key);
  }
  for (const rest of teams.values()) lines.push(...rest);
  return lines;
}

function setRosterQuantity(members, count) {
  // When adding, preserve individual choices before taking more by source order.
  const kept = members.filter(row => !row.group.excluded);
  const ordered = kept.concat(members.filter(row => row.group.excluded));
  ordered.forEach((row, i) => { row.group.excluded = i >= count; });
}

// Both the roster and the bulk confirmation edit the existing observation.
// Never mutate a saved gear edit while a roster dialog can still be cancelled.
function soloEdit(unit, current, enabled) {
  const edit = {key: unit.key, uid: unit.uid, ...current};
  if (enabled) edit.deploy = true;
  else delete edit.deploy;
  return edit.items || edit.deploy ? edit : null;
}

function showAttackIssue(side, issue, unchanged) {
  const dialog = id("attack-dialog"), list = id("attack-list"), all = id("attack-all");
  const label = armies[side].label;
  const candidates = issue.solo.map(({index, key, uid}) => {
    const pick = selections[side][index];
    const unit = pick.units.find(u => u.key === key && u.uid === uid);
    if (!unit) throw new Error("参战名单已变化，请重新核对");
    return {pick, unit};
  });
  id("attack-title").textContent = label + (candidates.length ? "进攻 · 确认单独出战" : "进攻 · 没有可出战的编队");
  const note = id("attack-note");
  if (candidates.length) {
    note.textContent = `仅选中了 ${candidates.length} 名未带兵的指挥官。要让以下指挥官全部单独进攻吗？也可返回「筛选」逐人指定。`;
  } else if (!issue.commanders) {
    note.textContent = "进攻方缺少指挥官。请加入一名带兵的指挥官，或在「筛选」中为指挥官勾选「单独出战」。仅加派未编队士兵无法进攻。";
  } else if (issue.soldiers) {
    note.textContent = `已选 ${issue.commanders} 名指挥官和 ${issue.soldiers} 名士兵，没有保留完整编队。请在「筛选」中恢复编队，或勾选「单独出战」。未编队士兵需另行指定。`;
  } else {
    note.textContent = "部分指挥官缺少身份或命令记录，无法全部单独出战。请在「筛选」中逐人指定，或换用有完整指挥官记录的回合。";
  }
  list.replaceChildren();
  for (const {pick, unit} of candidates) {
    const name = unit.commander === unit.name ? unit.name : unit.commander + " · " + unit.name;
    list.append(element("li", `${name} · ID ${unit.uid} · T${pick.turn} · 省 ${pick.province}`));
  }
  list.hidden = all.hidden = !candidates.length;
  id("attack-back").onclick = () => dialog.close();
  all.onclick = () => {
    dialog.close();
    try {
      unchanged();
      for (const {pick, unit} of candidates) {
        const edits = pick.adjustments ??= [];
        const i = edits.findIndex(e => e.key === unit.key);
        edits[i < 0 ? edits.length : i] = soloEdit(unit, edits[i], true);
      }
      refreshArmies();
      id("start").click();
    } catch (error) {
      status(error.message);
    }
  };
  dialog.onclose = () => { all.onclick = null; };
  status("未开始测试，请核对进攻方的出战选择");
  dialog.showModal();
}

function editRoster(side, pick) {
  const dialog = id("roster-dialog"), list = id("roster-list");
  const query = id("roster-query"), role = id("roster-role"), type = id("roster-type"), squad = id("roster-squad");
  const {rows, apply, known} = rosterSelection(selections[side], pick);
  const god = armies[side].pretender.selected;
  const independent = row => god && row.unit.uid === god.uid;
  const included = row => independent(row) || !row.group.excluded;
  const adopted = row => row.group.winner === pick && included(row) && !independent(row);
  const byKey = new Map(rows.map(row => [row.unit.key, row]));
  const teams = new Map();
  for (const [index, row] of rows.entries()) {
    row.number = index + 1;
    const leader = byKey.get(row.unit.leader);
    if (!leader) continue;
    if (!teams.has(leader)) teams.set(leader, [leader]);
    teams.get(leader).push(row);
  }
  function unassigned(row) {
    if (row.unit.commander) return false;
    const leader = byKey.get(row.unit.leader)?.unit;
    return !hasRosterLeader(leader, known, pick, god, turns[side]?.id);
  }
  const hasTroops = row => teams.get(row)?.some(member => member !== row && adopted(member));
  const deploy = id("roster-deploy"), deployed = new Set(pick.deployTroops);
  const adjustments = new Map((pick.adjustments || []).map(edit => [edit.key, edit]));
  const order = id("roster-order"), circle = id("roster-circle"), orders = Strategy.groups(pick.units);
  options(order, [...orders].map(([name, members]) => [name, name + " · " + members.size]), "全部本回合命令");
  order.hidden = !orders.size;
  options(circle, Strategy.circles.map(name => [name, name]), "全部法阵身份");
  circle.hidden = !rows.some(r => r.unit.commander || Strategy.roles(r.unit).size);
  const items = new Map(pickInfo(pick).catalog.map(item => [item.id, item.name]));
  const gems = ["火宝石", "气宝石", "水宝石", "土宝石", "星钻", "死亡宝石", "自然宝石", "幻术宝石", "血奴"];
  function carried(unit) {
    const gear = adjustments.get(unit.key)?.items ?? unit.equipment?.items ?? [];
    return gear.filter(Boolean).map(key => items.get(key) || "#" + key);
  }
  function stats(unit) {
    const parts = [], health = unit.health;
    if (health) parts.push(`HP ${health.hp}`, `XP ${health.xp}`, ...health.conditions);
    if (health?.stars != null) parts.push(`${health.stars} 星 · 普通统率估计 ${health.leadership}`);
    if (unit.paths) {
      const paths = unit.paths.flatMap((level, i) => level ? ["FAWESDNGBH"[i] + level] : []);
      if (paths.length) parts.push(paths.join(" "));
    }
    unit.gems?.forEach((n, i) => { if (n) parts.push(gems[i] + " ×" + n); });
    return parts.join(" · ");
  }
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

  // Bulk actions cover every matching page. Keep changes inside the dialog
  // until Apply, including when switching between a squad and individuals.
  const pageSize = 100;
  let matches, lines, loose, updates, page = 0, grouped = true, detail;

  function summary() {
    const removed = rows.filter(row => !included(row));
    const contributing = rows.filter(adopted);
    const leaders = contributing.filter(row => row.unit.commander);
    const roles = Strategy.totals(contributing.map(({unit}) => [unit, adjustments.get(unit.key)]));
    id("roster-circles").hidden = !roles;
    id("roster-circles").textContent = roles ? "本来源勾选 · " + roles + " (含留守, 仅预计)" : "";
    loose = contributing.filter(row => row.unit.uid != null && unassigned(row));
    const extra = loose.filter(row => deployed.has(row.unit.key)).length;
    deploy.checked = extra > 0 && extra === loose.length;
    deploy.indeterminate = extra > 0 && extra < loose.length;
    id("roster-deploy-row").hidden = !loose.length;
    id("roster-deploy-label").textContent = `自动进攻时加派本来源已保留的未编队士兵（${extra} / ${loose.length}），站位由游戏决定`;
    const edited = leaders.filter(row => adjustments.has(row.unit.key)).length;
    id("roster-count").textContent = `本来源采用 ${contributing.length} / ${rows.length} · 指挥官 ${leaders.length} · 士兵 ${contributing.length - leaders.length} · 排除 ${removed.length} · 调整 ${edited + extra}`;
    const notes = [];
    if (duplicates) notes.push(`有 ${duplicates} 条重复记录，采用最新回合，同回合采用先加入的来源。勾选状态对同一单位的所有记录生效。`);
    if (rows.some(independent)) notes.push("单独加入的神明只出战一次，在主面板中调整装备或取消参战。");
    if (pick.kind === "scout" && rows.some(row => row.unit.uid == null)) {
      notes.push("匿名侦察估计按来源单独筛选，不支持指定未编队出战。");
      if (side === "enemy" && removed.length) notes.push("应用排除会重置该省的手动人数。");
    }
    if (removed.some(row => row.unit.commander)) notes.push("排除指挥官不会排除其士兵。");
    if (!contributing.length) notes.push("合并后本来源未加入任何单位。");
    else if (side === id("attacker").value && id("mode").value !== "prebattle") {
      if (loose.length > extra) notes.push(`${loose.length - extra} 名未编队士兵将留守。`);
      if (!god && !leaders.some(r => adjustments.get(r.unit.key)?.deploy || hasTroops(r))) {
        notes.push("本来源没有可自动进攻的指挥官。可勾选「单独出战」，或从其他来源加入带兵的指挥官。");
      }
    }
    id("roster-note").textContent = notes.join(" ");
    id("roster-include").disabled = id("roster-exclude").disabled = !matches.some(row => !independent(row));
    id("roster-only").disabled = id("roster-include").disabled;
    id("roster-restore").disabled = !removed.length;
    for (const update of updates) update();
  }

  function change(target, excluded) {
    for (const row of target) if (!independent(row)) row.group.excluded = excluded;
    changed();
  }

  function changed() {
    if (["excluded", "edited", "standalone"].includes(role.value)) filter(page, list.scrollTop);
    else summary();
  }

  function individual(record) {
    const {unit, group} = record, locked = independent(record);
    const line = element("div"), choice = element("label"), checkbox = element("input");
    checkbox.type = "checkbox";
    checkbox.disabled = Boolean(locked);
    checkbox.onchange = () => change([record], !checkbox.checked);
    updates.push(() => { checkbox.checked = included(record); });
    const label = element("span", unit.commander && unit.commander !== unit.name ?
      `${unit.commander} · ${unit.name}` : unit.name);
    const info = [unit.commander ? "指挥官" : "士兵", `兵种 ${unit.id}`];
    if (unit.uid != null) info.push(`ID ${unit.uid}`);
    else info.push(`本来源序号 ${record.number}`);
    if (unit.order) info.push(Strategy.orderLabel(unit.order));
    const roles = Strategy.roleText(unit, adjustments.get(unit.key));
    if (roles) info.push(roles);
    if (names.get(unit.commander)?.size > 1) info.push("同名，ID 不同");
    if (unit.squad != null) info.push(`小队 ${unit.squad}`);
    if (unit.slots?.length) info.push(`统领小队 ${unit.slots.join("、")}`);
    label.append(element("small", info.join(" · ")));
    const details = !locked && stats(unit);
    if (details) label.append(element("small", details));
    choice.append(checkbox, label);
    if (unit.commander) {
      // Keep the disclosure outside the checkbox label. Inspecting orders must
      // never add or exclude a commander, even in a duplicate source.
      const identity = element("div");
      identity.className = "roster-identity";
      identity.append(choice, locked ? battleScript(god.script, turns[side].turn) :
        battleScript(unit.script, pick.turn));
      line.append(identity);
    } else line.append(choice);
    if (locked) line.append(element("strong", "已单独加入神明"));
    else if (group.records > 1) {
      const owner = group.winner;
      line.append(element("strong", owner === pick ? "重复 · 采用此记录" : `重复 · 采用 T${owner.turn} 省 ${owner.province}`));
    }
    if (unit.commander) line.className = "roster-leader";
    if (teams.has(record)) {
      const team = teams.get(record).filter(row => !independent(row));
      const button = element("button");
      button.className = "roster-team";
      button.title = "整队操作包括当前筛选未显示的部下";
      button.onclick = () => change(team, team.every(included));
      updates.push(() => {
        const kept = team.filter(included).length;
        button.textContent = `${kept === team.length ? "取消" : "选中"}整队 · ${kept}/${team.length}`;
      });
      line.append(button);
    }
    if (!locked && unit.commander && group.winner === pick) {
      if (unit.equipment && unit.uid != null) {
        const solo = element("label"), toggle = element("input");
        solo.className = "roster-solo";
        solo.title = "没有带兵时也参加自动进攻。取消勾选不会阻止带兵的指挥官出战。";
        toggle.type = "checkbox";
        toggle.setAttribute("aria-label", `${unit.commander} ID ${unit.uid} · 单独出战`);
        toggle.onchange = () => {
          const next = soloEdit(unit, adjustments.get(unit.key), toggle.checked);
          if (next) adjustments.set(unit.key, next);
          else adjustments.delete(unit.key);
          changed();
        };
        solo.append(toggle, "单独出战");
        const edit = element("button");
        edit.className = "edit-gear";
        updates.push(() => {
          const current = adjustments.get(unit.key);
          toggle.checked = !group.excluded && Boolean(current?.deploy);
          toggle.disabled = group.excluded;
          edit.textContent = gearLabel(unit, current);
          edit.title = carried(unit).join(" · ");
          edit.classList.toggle("changed", Boolean(current));
          edit.disabled = group.excluded;
          edit.setAttribute("aria-label", `${unit.commander} ID ${unit.uid} · ${edit.textContent}`);
        });
        edit.onclick = () => editGear(side, unit, pickInfo(pick), adjustments.get(unit.key), false, result => {
          if (result.items || result.deploy) adjustments.set(unit.key, {key: unit.key, uid: unit.uid, ...result});
          else adjustments.delete(unit.key);
          filter(page, list.scrollTop);
        });
        line.append(solo, edit);
      } else line.append(element("small", "装备未知"));
    }
    return line;
  }

  function troopLine(members) {
    const {unit, group} = members[0];
    const line = element("div"), choice = element("label"), checkbox = element("input");
    line.className = "roster-troops";
    checkbox.type = "checkbox";
    checkbox.onchange = () => change(members, !checkbox.checked);
    const leader = byKey.get(unit.leader);
    const scope = leader ? `${leader.unit.commander} · 小队 ${unit.squad}` :
      unit.uid == null && pick.kind === "scout" ? "侦察估计" : "未编队";
    const label = element("span", unit.name);
    label.append(element("small", `${scope} · 兵种 ${unit.id}`));
    choice.append(checkbox, label);
    line.append(choice);
    const duplicates = members.filter(row => row.group.records > 1).length;
    if (duplicates) line.append(element("strong", group.winner === pick ?
      `重复 ${duplicates} · 采用此处` : "采用其他来源"));
    const count = element("input");
    count.type = "number";
    count.className = "roster-quantity";
    count.min = 0;
    count.max = members.length;
    count.setAttribute("aria-label", `${scope} · ${unit.name} 保留数量`);
    count.onchange = () => {
      const n = count.valueAsNumber;
      if (!Number.isInteger(n)) return summary();
      setRosterQuantity(members, Math.min(members.length, Math.max(0, n)));
      changed();
    };
    updates.push(() => {
      const kept = members.filter(included).length;
      checkbox.checked = kept === members.length;
      checkbox.indeterminate = kept > 0 && kept < members.length;
      count.value = kept;
    });
    const open = element("button", "逐个选择");
    open.className = "roster-open";
    open.setAttribute("aria-label", `${scope} · ${unit.name} 逐个选择`);
    open.onclick = () => {
      detail = {members: new Set(members), page, position: list.scrollTop, title: `${scope} · ${unit.name}`};
      filter();
      id("roster-view").focus();
    };
    line.append(count, element("span", "/ " + members.length), open);
    return line;
  }

  function showPage(position = 0) {
    updates = [];
    list.replaceChildren();
    if (!matches.length) list.append(element("p", "没有匹配的单位"));
    for (const line of lines.slice(page * pageSize, (page + 1) * pageSize)) {
      list.append(grouped && !detail && !line[0].unit.commander ? troopLine(line) : individual(line[0]));
    }
    list.scrollTop = position;
    id("roster-pages").hidden = lines.length <= pageSize;
    id("roster-page").textContent = `${page + 1} / ${Math.ceil(lines.length / pageSize)}`;
    id("roster-prev").disabled = page === 0;
    id("roster-next").disabled = (page + 1) * pageSize >= lines.length;
    summary();
  }

  function filter(index = 0, position = 0) {
    const text = query.value.trim().toLowerCase();
    matches = rows.filter(row => {
      const {unit, group} = row;
      if (detail && !detail.members.has(row)) return false;
      if (order.value && !orders.get(order.value)?.has(unit.key)) return false;
      if (circle.value && !Strategy.roles(unit, adjustments.get(unit.key)).has(circle.value)) return false;
      if (role.value === "formed" && !unit.formed) return false;
      if (role.value === "standalone" && (!unit.commander || hasTroops(row))) return false;
      if (role.value === "idle" && (!unit.idle || independent(row) || group.winner !== pick)) return false;
      if (role.value === "conditions" && !unit.health?.conditions.length) return false;
      if (role.value === "gems" && !unit.gems?.some(Boolean)) return false;
      if (role.value === "loose" && !unassigned(row)) return false;
      if (role.value === "edited" && !adjustments.has(unit.key) && !deployed.has(unit.key)) return false;
      if ((role.value === "commander" && !unit.commander) || (role.value === "troop" && unit.commander)) return false;
      if ((role.value === "duplicate" && group.records < 2) || (role.value === "excluded" && included(row))) return false;
      if ((type.value && String(unit.id) !== type.value) || (squad.value && String(unit.squad) !== squad.value)) return false;
      if (!text || String(unit.id) === text || String(unit.uid ?? "") === text) return true;
      if (/^\d+$/.test(text)) return false;
      const spells = unit.script?.slots.map(slot => slot.name) || [];
      return [unit.name, unit.commander, stats(unit), Strategy.roleText(unit, adjustments.get(unit.key)),
        unit.order && Strategy.orderLabel(unit.order), ...spells, ...carried(unit)]
        .some(value => value?.toLowerCase().includes(text));
    });
    lines = grouped && !detail ? rosterLines(matches, pick) : matches.map(row => [row]);
    id("roster-view").textContent = detail ? "返回编队" : grouped ? "逐个显示" : "按编队显示";
    const hint = detail?.title ?? (grouped ? "按原编队分组，调数只影响匹配项。点击指挥官只改变本人。" : "逐个显示，坐骑跟随骑手。");
    id("roster-scope").textContent = `匹配 ${matches.length} 个单位 · ${hint}`;
    page = Math.min(index, Math.max(0, Math.ceil(lines.length / pageSize) - 1));
    showPage(position);
  }

  const listeners = new AbortController();
  const bind = (node, action, fn) => node.addEventListener(action, fn, {signal: listeners.signal});
  function refilter() {
    detail = null;
    filter();
  }
  bind(query, "input", refilter);
  for (const selector of [role, type, squad, order, circle]) bind(selector, "change", refilter);
  bind(id("roster-view"), "click", () => {
    const last = detail;
    if (!last) grouped = !grouped;
    detail = null;
    filter(last?.page, last?.position);
  });
  bind(id("roster-prev"), "click", () => { page--; showPage(); });
  bind(id("roster-next"), "click", () => { page++; showPage(); });
  bind(id("roster-include"), "click", () => change(matches, false));
  bind(id("roster-exclude"), "click", () => change(matches, true));
  bind(id("roster-only"), "click", () => {
    const kept = new Set(matches);
    for (const row of rows) if (!independent(row)) row.group.excluded = !kept.has(row);
    refilter();
  });
  bind(id("roster-restore"), "click", () => {
    for (const row of rows) if (!independent(row)) row.group.excluded = false;
    refilter();
  });
  id("roster-formed").disabled = !rows.some(row => row.unit.formed);
  bind(id("roster-formed"), "click", () => {
    for (const row of rows) if (!independent(row)) row.group.excluded = !row.unit.formed;
    refilter();
  });
  bind(deploy, "change", () => {
    deployed.clear();
    if (deploy.checked) for (const row of loose) deployed.add(row.unit.key);
    changed();
  });
  bind(id("roster-cancel"), "click", () => dialog.close());
  bind(id("roster-apply"), "click", () => {
    apply();
    const extra = loose.map(row => row.unit.key).filter(key => deployed.has(key));
    if (extra.length) pick.deployTroops = extra;
    else delete pick.deployTroops;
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
