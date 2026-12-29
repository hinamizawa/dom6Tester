"use strict";

// Only identified units share a decision across picks. A scout's estimated
// archer must stay independent of every other archer of the same type.
function rosterSelection(picks, pick) {
  const known = new Map(), rows = [];
  const priority = source => source.kind === "own" ? (source.with_orders ? 5 : 4) :
    ({observed:3, scout:2})[source.kind] ?? Number(source.phase === "after");
  for (const source of picks) {
    const excluded = new Set(source.excluded);
    for (const unit of source.units) {
      let group = known.get(Strategy.identity(unit));
      if (!group) {
        group = {winner: source, excluded: false, records: 0};
        if (unit.uid != null) known.set(Strategy.identity(unit), group);
      }
      if (source.turn > group.winner.turn ||
          (source.turn === group.winner.turn && priority(source) > priority(group.winner))) group.winner = source;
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
        const group = known.get(Strategy.identity(unit));
        if (!group || group.records < 2) continue;
        if (group.excluded) excluded.add(unit.key);
        else excluded.delete(unit.key);
      }
      other.excluded = [...excluded];
    }
  }
  return {rows, apply, known};
}

function hasRosterLeader(record, pick, god, primaryId) {
  // An inferred formation still has source-local squad links, even though
  // its anonymous leaders have no cross-source unit identity.
  if (record?.group.winner !== pick) return false;
  const {unit:leader, group}=record;
  // A separately selected god keeps its current squads only. Its underlying
  // exclusion is suspended until the independent selection is cleared.
  if (Strategy.sameGod(leader, god)) {
    return primaryId != null && pick.sourceId === primaryId && pick.kind !== "battle";
  }
  return !group.excluded;
}

// Gear belongs to one observation. Never transfer it to a newer record.
function pruneAdjustments(picks, god, notify = true) {
  if (!picks.some(pick => pick.adjustments?.length)) return;
  const {known} = rosterSelection(picks);
  let removed = 0;
  for (const pick of picks) {
    function active(uid) {
      const unit = pick.units.find(u => u.uid === uid);
      const group = known.get(Strategy.identity(unit));
      return group?.winner === pick && !group.excluded && !Strategy.sameGod(unit, god);
    }
    if (pick.adjustments) {
      const keep = pick.adjustments.filter(edit => active(edit.uid));
      removed += pick.adjustments.length - keep.length;
      if (keep.length) pick.adjustments = keep;
      else delete pick.adjustments;
    }
  }
  if (removed && notify) status(`因来源或参战名单变更，已移除 ${removed} 个单位的装备调整，请重新核对`);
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
    const key = [unit.custom_group, unit.leader, unit.squad, unit.id, unit.uid != null, group.winner === pick].join("/");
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

// Expand only explicit source links after intersecting all filters. A loose
// soldier remains a single result even when other loose soldiers share its type.
function matchingTeams(matches, byKey, teams) {
  const leaders=new Set(), result=new Set();
  for (const row of matches) {
    const leader=row.unit.commander ? row : byKey.get(row.unit.leader);
    if (!leader) result.add(row);
    else leaders.add(leader);
  }
  for (const leader of leaders) for (const member of teams.get(leader) ?? [leader]) result.add(member);
  return [...result];
}

function rosterSourceLabel(source) {
  if (source.kind === "custom") return "自建军 · "+source.groups.length+" 组";
  const file=typeof pickInfo==="function" ? pickInfo(source) : null;
  const observer=source.observer ?? file?.nation;
  const kind=source.kind==="own" ? (source.with_orders?"本国现有军队和匹配命令":"本国现有军队") :
    source.kind==="observed"?"当前已知":source.kind==="scout"?"侦察中的已知身份":
      (observer==null?"战报":observer===source.nation?"本国战报":"其他视角战报")+(source.phase==="after"?"战后":"战前");
  return "T"+source.turn+" 省 "+source.province+" · "+kind+(file?.turn_hash?" · "+file.turn_hash.slice(0,7):"");
}

function editRoster(side, pick) {
  const dialog = id("roster-dialog"), list = id("roster-list");
  const query = id("roster-query"), role = id("roster-role"), type = id("roster-type"), squad = id("roster-squad");
  const {rows, apply, known} = rosterSelection(selections[side], pick);
  const god = armies[side].pretender.selected;
  const independent = row => Strategy.sameGod(row.unit, god);
  const included = row => independent(row) || !row.group.excluded;
  const adopted = row => row.group.winner === pick && included(row) && !independent(row);
  const byKey = new Map(rows.map(row => [row.unit.key, row]));
  const teams = new Map();
  const custom = pick.kind === "custom";
  const captains = custom ? CustomUnits.available(side, known) : [];
  const groups = custom && new Map(pick.groups.map((g,i)=>[g.id,i+1]));
  const original = custom ? CustomUnits.assignments(pick.groups, pick.units, captains) : null;
  // Keep original formation buttons available when a whole group is excluded.
  // Never mutate the saved pick while editing or on Cancel.
  function regroup() {
    teams.clear();
    const active = custom && CustomUnits.assignments(pick.groups, rows.filter(adopted).map(r=>r.unit), captains);
    for (const [index, row] of rows.entries()) {
      row.number = index + 1;
      if (custom) {
        const u=pick.units[index];
        row.unit={...u,slots:[]};
        if (!u.commander) {
          const link=active.get(u.custom_group) ?? (!included(row) && original.get(u.custom_group));
          row.unit.leader=link?.key;
          row.unit.captain=link?.label;
          row.unit.formed=original.has(u.custom_group);
        }
      }
      const leader = byKey.get(row.unit.leader);
      if (!leader) continue;
      if (!teams.has(leader)) teams.set(leader, [leader]);
      teams.get(leader).push(row);
    }
  }
  function unassigned(row) {
    if (row.unit.commander) return false;
    if (custom) return !row.unit.captain;
    return !hasRosterLeader(byKey.get(row.unit.leader), pick, god, turns[side]?.id);
  }
  const hasTroops = row => teams.get(row)?.some(member => member !== row && adopted(member));
  const adjustments = new Map((pick.adjustments || []).map(edit => [edit.key, edit]));
  const order = id("roster-order"), circle = id("roster-circle"), orders = Strategy.groups(pick.units);
  options(order, [...orders].map(([key, members]) => [key, Strategy.orderGroupLabel(key) + " · " + members.size]), "全部本回合命令");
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
    if (unit.mercenary) parts.push("雇佣兵");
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
    if (custom && !unit.commander) {
      squads.set(unit.custom_group, original.get(unit.custom_group)?.label);
      continue;
    }
    if (custom) continue;
    if (unit.squad != null && !squads.has(unit.squad)) squads.set(unit.squad, "");
    for (const slot of unit.slots ?? []) squads.set(slot, unit.commander);
  }
  const phase = pick.kind === "battle" ? (pick.phase === "before" ? " · 战前" : " · 战后") : "";
  id("roster-source").textContent = `${armies[side].label} · 第 ${pick.turn} 回合 · 省 ${pick.province} · ${pick.title}${phase}`;
  if (pick.kind === "custom") id("roster-source").textContent = armies[side].label+" · "+rosterSourceLabel(pick);
  query.value = role.value = "";
  options(type, [...types].sort((a, b) => a[1].localeCompare(b[1])), "全部兵种");
  options(squad, [...squads].sort((a, b) => custom ? groups.get(a[0])-groups.get(b[0]) : a[0]-b[0]).map(([key, name]) =>
    [key, (custom ? "自建军第 "+groups.get(key)+" 组" : "小队 "+key)+(name ? " · "+name : "")]), "全部小队");
  squad.disabled = !squads.size;

  // Bulk actions cover every matching page. Keep changes inside the dialog
  // until Apply, including when switching between a squad and individuals.
  const pageSize = 100;
  let matches, whole, lines, updates, page = 0, grouped = true, detail;

  function summary() {
    const removed = rows.filter(row => !included(row));
    const contributing = rows.filter(adopted);
    const leaders = contributing.filter(row => row.unit.commander);
    const roles = Strategy.totals(contributing.map(({unit}) => [unit, adjustments.get(unit.key)]));
    id("roster-circles").hidden = !roles;
    id("roster-circles").textContent = roles ? "本来源预计出战 · " + roles : "";
    const loose = contributing.filter(row => row.unit.uid != null && unassigned(row));
    const edited = leaders.filter(row => adjustments.has(row.unit.key)).length;
    id("roster-count").textContent = `本来源采用 ${contributing.length} / ${rows.length} · 指挥官 ${leaders.length} · 士兵 ${contributing.length - leaders.length} · 排除 ${removed.length} · 换装 ${edited}`;
    const notes = [];
    if (duplicates) notes.push(`有 ${duplicates} 条重复记录. 同场同一方同阶段的战报优先本国视角. 已识别个体按回合从新到旧, 同回合依次采用本国现有军队 (匹配命令优先)、当前已知、侦察、战后、战前. 同级才看加入顺序. 勾选影响同一单位的全部记录.`);
    if (rows.some(independent)) notes.push("单独加入的神明只出战一次，在主面板中调整装备或取消参战。");
    if (pick.kind === "scout" && rows.some(row => row.unit.uid == null)) {
      notes.push("匿名侦察估计按来源单独筛选。");
      if (side === "enemy" && removed.length) notes.push("侦察人数调整后再按名单排除, 已确认的单位优先。");
    }
    if (removed.some(row => row.unit.commander)) notes.push("排除指挥官不会排除其士兵。");
    if (!contributing.length) notes.push("合并后本来源未加入任何单位。");
    if (loose.length) notes.push(`${loose.length} 名未编队士兵，站位由游戏决定，进攻时可能留守。`);
    id("roster-note").textContent = notes.join(" ");
    id("roster-include").disabled = id("roster-exclude").disabled = !matches.some(row => !independent(row));
    id("roster-only").disabled = id("roster-include").disabled;
    for (const key of ["include","exclude","only"]) id("roster-team-"+key).disabled=!whole.some(row=>!independent(row));
    id("roster-restore").disabled = !removed.length;
    for (const update of updates) update();
  }

  function change(target, excluded) {
    for (const row of target) if (!independent(row)) row.group.excluded = excluded;
    changed();
  }

  function changed() {
    if (custom || ["excluded", "edited", "standalone", "loose"].includes(role.value)) filter(page, list.scrollTop);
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
    if (unit.order) info.push(Strategy.orderGroupLabel(unit.order.code+"/"+(unit.order.destination??"")));
    const roles = Strategy.roleText(unit, adjustments.get(unit.key));
    if (roles) info.push(roles);
    if (names.get(unit.commander)?.size > 1) info.push("同名，ID 不同");
    if (custom) {
      info.push("第 "+groups.get(unit.custom_group)+" 组");
      if (!unit.commander) info.push(unit.captain||"未编队");
    } else if (unit.squad != null) info.push(`小队 ${unit.squad}`);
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
    if (window.FieldGuide) line.prepend(FieldGuide.link("unit", unit.id, unit.name, true));
    if (locked) line.append(element("strong", "已单独加入神明"));
    else if (group.records > 1) {
      const owner = group.winner;
      line.append(element("strong", (owner===pick?"重复 · 采用此记录 · ":"重复 · 采用 ")+rosterSourceLabel(owner)));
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
    if (unit.uid != null && group.winner === pick) line.append(Metrics.star(side,pick,unit));
    if (!locked && unit.commander && group.winner === pick) {
      if (unit.equipment && unit.uid != null) {
        const edit = element("button");
        edit.className = "edit-gear";
        updates.push(() => {
          const current = adjustments.get(unit.key);
          edit.textContent = gearLabel(unit, current);
          edit.title = carried(unit).join(" · ");
          edit.classList.toggle("changed", Boolean(current));
          edit.disabled = group.excluded;
          edit.setAttribute("aria-label", `${unit.commander} ID ${unit.uid} · ${edit.textContent}`);
        });
        edit.onclick = () => editGear(side, unit, pickInfo(pick), adjustments.get(unit.key), false, result => {
          if (result.items) adjustments.set(unit.key, {key: unit.key, uid: unit.uid, ...result});
          else adjustments.delete(unit.key);
          filter(page, list.scrollTop);
        });
        line.append(edit);
      } else if (pick.formation && unit.equipment) {
        const fixed = carried(unit);
        line.append(element("small", fixed.length ? "固定装备 · " + fixed.join(" / ") : "无固定装备"));
      } else line.append(element("small", "装备未知"));
    }
    return line;
  }

  function troopLine(members) {
    const {unit} = members[0];
    const line = element("div"), choice = element("label"), checkbox = element("input");
    line.className = "roster-troops";
    checkbox.type = "checkbox";
    checkbox.onchange = () => change(members, !checkbox.checked);
    const leader = byKey.get(unit.leader);
    const scope = custom ? "第 "+groups.get(unit.custom_group)+" 组 · "+(unit.captain||"未编队") :
      leader ? `${leader.unit.commander} · 小队 ${unit.squad}` :
      unit.uid == null && pick.kind === "scout" ? "侦察估计" : "未编队";
    const label = element("span", unit.name);
    label.append(element("small", `${scope} · 兵种 ${unit.id}`));
    choice.append(checkbox, label);
    line.append(choice);
    if (window.FieldGuide) line.prepend(FieldGuide.link("unit", unit.id, unit.name, true));
    const repeats = members.filter(row => row.group.records > 1);
    if (repeats.length) line.append(element("strong", "重复 "+repeats.length+" · 采用 "+
      [...new Set(repeats.map(r=>rosterSourceLabel(r.group.winner)))].join(" / ")));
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
    regroup();
    id("roster-formed").disabled = !rows.some(row => row.unit.formed);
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
      if (role.value === "mercenary" && !unit.mercenary) return false;
      if (role.value === "equipment" && !carried(unit).length) return false;
      if (role.value === "supplies" && !carried(unit).length && !unit.gems?.some(Boolean)) return false;
      if (role.value === "loose" && !unassigned(row)) return false;
      if (role.value === "edited" && !adjustments.has(unit.key)) return false;
      if ((role.value === "commander" && !unit.commander) || (role.value === "troop" && unit.commander)) return false;
      if ((role.value === "duplicate" && group.records < 2) || (role.value === "excluded" && included(row))) return false;
      if ((type.value && String(unit.id) !== type.value) ||
          (squad.value && String(custom ? unit.custom_group : unit.squad) !== squad.value)) return false;
      if (!text || String(unit.id) === text || String(unit.uid ?? "") === text) return true;
      if (/^\d+$/.test(text)) return false;
      const spells = unit.script?.slots.map(slot => slot.name) || [];
      return [unit.name, unit.commander, stats(unit), Strategy.roleText(unit, adjustments.get(unit.key)),
        unit.order && Strategy.orderLabel(unit.order), ...spells, ...carried(unit)]
        .some(value => value?.toLowerCase().includes(text));
    });
    whole=matchingTeams(matches,byKey,teams);
    lines = grouped && !detail ? rosterLines(matches, pick) : matches.map(row => [row]);
    id("roster-view").textContent = detail ? "返回编队" : grouped ? "逐个显示" : "按编队显示";
    const hint = detail?.title ?? (grouped ? "按原编队分组，调数只影响匹配项。点击指挥官只改变本人。" : "逐个显示，坐骑跟随骑手。");
    const spread=whole.filter(row=>!independent(row));
    const commanders=spread.filter(r=>r.unit.commander).length;
    id("roster-scope").textContent = `勾选即参战 · 匹配 ${matches.length} 个单位 · 跨页整队可调整 ${spread.length} 人 (${commanders} 将 / ${spread.length-commanders} 兵, 包括筛选外队员) · ${hint}`;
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
  bind(id("roster-team-include"),"click",()=>change(whole,false));
  bind(id("roster-team-exclude"),"click",()=>change(whole,true));
  const idle = rows.filter(row => row.unit.idle && row.unit.commander && row.group.winner === pick && !independent(row));
  id("roster-idle").disabled = !idle.length;
  bind(id("roster-idle"), "click", () => {
    for (const row of idle) row.group.excluded = true;
    refilter();
  });
  bind(id("roster-compact"), "click", event => {
    const compact = list.classList.toggle("compact");
    event.currentTarget.setAttribute("aria-pressed", compact);
    event.currentTarget.textContent = compact ? "详细显示" : "紧凑显示";
  });
  function only(target) {
    const kept = new Set(target);
    for (const row of rows) if (!independent(row)) row.group.excluded = !kept.has(row);
    refilter();
  }
  bind(id("roster-only"),"click",()=>only(matches));
  bind(id("roster-team-only"),"click",()=>only(whole));
  bind(id("roster-restore"), "click", () => {
    for (const row of rows) if (!independent(row)) row.group.excluded = false;
    refilter();
  });
  bind(id("roster-formed"), "click", () => {
    for (const row of rows) if (!independent(row)) row.group.excluded = !row.unit.formed;
    refilter();
  });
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
