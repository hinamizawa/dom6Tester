"use strict";

// Codes from the strategic command byte. The province argument is interpreted
// only by the paired-order reader, never for a turn-start or replay record.
const Strategy = (() => {
  const identity = u => u?.uid == null ? null :
    [u.uid, u.pretender && u.commander ? null : u.id, Boolean(u.commander), Boolean(u.pretender)].join("/");
  const sameGod = (u, god) => Boolean(god && u?.uid === god.uid && u.commander && (u.pretender ?? u.id === god.id));
  const names = {
    0:"防守 / 围城", 1:"移动", 2:"隐匿", 3:"巡逻", 4:"研究", 5:"提升道系", 6:"传教",
    7:"搜索魔法地点", 8:"猎血", 9:"施放仪式", 10:"成为先知", 11:"锻造", 12:"招募",
    14:"召回神明", 16:"治疗", 17:"召集盟友", 18:"建造实验室", 19:"建造神庙", 20:"建造堡垒",
    30:"劫掠", 31:"强攻城堡", 32:"突围", 33:"献祭", 34:"煽动起义", 43:"传教",
    44:"拆除堡垒", 45:"拆除实验室", 46:"移动后巡逻", 47:"攻击", 48:"暗杀", 49:"死亡竞技",
    50:"进入地点", 60:"每月施放仪式", 64:"拆除神庙", 65:"袭扰", 68:"潜行攻击", 69:"宣称王座",
    71:"每月锻造", 73:"等待", 74:"隐匿等待", 84:"补充坐骑", 85:"自动搜索", 86:"大共鸣"
  };
  function orderLabel(order) {
    if (!order) return "命令未知";
    const {code, destination} = order;
    const name = code === 2 && destination ? "潜行" : names[code] ?? "命令 #" + code;
    return destination ? name + " → 省 " + destination : name;
  }

  function orderGroupLabel(key) {
    if (key==="unknown") return "命令未知";
    const [code,arg]=key.split("/");
    if (code==="to") return "全部前往省 "+arg;
    const label=orderLabel({code:Number(code),destination:arg?Number(arg):null});
    return names[code] ? label+" · #"+code : label;
  }

  function groups(units) {
    const leaders = new Map(units.filter(u => u.commander).map(u => [u.key, u.order]));
    const filters = new Map();
    if (![...leaders.values()].some(Boolean)) return filters;
    for (const u of units) {
      const key = u.commander ? u.key : u.leader;
      if (!leaders.has(key)) continue;
      const order = leaders.get(key);
      const codes = [order ? order.code+"/"+(order.destination ?? "") : "unknown"];
      if (order?.destination) codes.push("to/"+order.destination);
      for (const code of codes) {
        if (!filters.has(code)) filters.set(code, new Set());
        filters.get(code).add(u.key);
      }
    }
    return filters;
  }

  // Separate networks. Each role counts once per unit, even if a script
  // repeats the spell or the unit has an item with the same effect.
  const circles = ["共鸣主", "共鸣奴", "巫宴主", "巫宴奴", "合唱主", "合唱奴"];
  const spells = {1263:0, 1264:1, 1381:2, 1382:3, 284:4, 285:5};
  const traits = {538:1, 3161:1, 3164:1, 3220:1, 464:4, 1368:4, 1367:5, 3869:5};
  const gear = {96:2, 224:0, 367:0, 368:1, 398:3};
  function roles(unit, edit) {
    const found = new Map();
    function add(index, source) {
      if (index == null) return;
      const role = circles[index];
      if (!found.has(role)) found.set(role, new Set());
      found.get(role).add(source);
    }
    add(traits[unit.id], "兵种");
    for (const slot of unit.script?.slots ?? []) add(spells[slot.id], "脚本");
    if (unit.paths?.slice(0, 9).some(level => level > 0)) {
      for (const item of edit?.items ?? unit.equipment?.items ?? []) add(gear[item], "装备");
    }
    return found;
  }

  function roleText(unit, edit) {
    return [...roles(unit, edit)].map(([role, reasons]) => role + " (" + [...reasons].join("+") + ")").join(" · ");
  }

  function totals(members) {
    const counts = new Map();
    for (const [unit, edit] of members) {
      for (const role of roles(unit, edit).keys()) counts.set(role, (counts.get(role) ?? 0) + 1);
    }
    return ["共鸣", "巫宴", "合唱"].flatMap(name => {
      const masters = counts.get(name + "主") ?? 0, slaves = counts.get(name + "奴") ?? 0;
      return masters || slaves ? [`${name} 主 ${masters} / 奴 ${slaves}`] : [];
    }).join(" · ");
  }

  function projected(picks, known, god) {
    const members = [];
    for (const pick of picks) {
      const active = pick.units.filter(u => {
        if (u.uid == null) return !pick.excluded.includes(u.key);
        const group = known.get(identity(u)) ?? known.get(u.uid);
        return group.winner === pick && !group.excluded && !sameGod(u, god);
      });
      for (const unit of active) {
        const edit = pick.adjustments?.find(a => a.key === unit.key);
        members.push([unit, edit]);
      }
    }
    return members;
  }

  // Keep only deliberate edits. A refreshed order can change an unrelated
  // slot, or can already contain the requested value (including empty).
  function refreshGear(edit, gear) {
    if (!edit?.items) return {edit, reset:0};
    const {items, original, ...rest} = edit;
    const current = gear?.items;
    if (!current || current.length !== original?.length || current.length !== items.length)
      return {edit:rest, reset:1};
    const locked = new Set(gear.slots?.filter(s => s.locked).map(s => s.index));
    let reset = 0;
    const next = current.map((value, i) => {
      if (items[i] === original[i] || value === items[i]) return value;
      if (!gear.reason && !locked.has(i) && original[i] === value) return items[i];
      reset++;
      return value;
    });
    if (next.some((v, i) => v !== current[i])) Object.assign(rest, {original:current, items:next});
    return {edit:rest, reset};
  }

  function refreshAdjustments(pick, units, same = () => true) {
    const byKey = new Map(units.map(u => [u.key, u]));
    const adjustments = [];
    let reset = 0;
    for (const edit of pick.adjustments ?? []) {
      if (!edit.items) continue;
      const unit = byKey.get(edit.key);
      const gear = unit?.uid === edit.uid && same(edit.key) ? unit?.equipment : null;
      const result = refreshGear(edit, gear);
      reset += result.reset;
      if (result.edit.items) adjustments.push(result.edit);
    }
    return {adjustments, reset};
  }

  function reconcile(pick, next, follow) {
    const previous = new Map(pick.units.map(unit => [unit.key, unit]));
    const leaders = new Set(next.units.filter(u => u.commander).map(u => u.key));
    const excluded = new Set(pick.excluded);
    const seen = new Set();
    let transfers = 0;
    if (pick.province !== next.province || previous.size !== next.units.length) throw Error("部队来源有变化, 请重读回合");
    for (const unit of next.units) {
      const old = previous.get(unit.key);
      if (!old || seen.has(unit.key) || old.uid !== unit.uid || old.id !== unit.id ||
          Boolean(old.commander) !== Boolean(unit.commander) || Boolean(old.pretender) !== Boolean(unit.pretender)) throw Error("单位身份有变化, 请重读回合");
      seen.add(unit.key);
      if (!unit.commander && unit.leader !== old.leader) {
        transfers++;
        if (follow) {
          if (leaders.has(unit.leader) && !excluded.has(unit.leader)) excluded.delete(unit.key);
          else excluded.add(unit.key);
        }
      }
    }
    const {adjustments, reset} = refreshAdjustments(pick, next.units);
    const updated = {...pick, units: next.units, rosterHash: next.rosterHash, excluded: [...excluded]};
    if (adjustments.length) updated.adjustments = adjustments;
    else delete updated.adjustments;
    return {updated, transfers, reset};
  }
  function refreshedPicks(picks, changes) {
    // As in the manual roster editor, propagate a changed inclusion to every
    // observation of that UID. Never rewrite an archived order or its squad.
    const decisions = new Map();
    for (const [before, after] of changes) {
      const old = new Set(before.excluded), current = new Set(after.excluded);
      for (const u of after.units) {
        if (u.uid != null && old.has(u.key) !== current.has(u.key)) decisions.set(identity(u), current.has(u.key));
      }
    }
    return picks.map(pick => {
      if (changes.has(pick)) return changes.get(pick);
      if (!decisions.size || !pick.units.some(u => decisions.has(identity(u)))) return pick;
      const excluded = new Set(pick.excluded);
      for (const u of pick.units) {
        if (!decisions.has(identity(u))) continue;
        if (decisions.get(identity(u))) excluded.add(u.key);
        else excluded.delete(u.key);
      }
      return {...pick, excluded:[...excluded]};
    });
  }
  return {names, identity, sameGod, orderLabel, orderGroupLabel, groups, roles, roleText, circles, totals, projected, refreshGear, refreshAdjustments, reconcile, refreshedPicks};
})();

if (typeof module !== "undefined") module.exports = Strategy;
