"use strict";

// Advisory vanilla requirements. Never reconstruct a national spell from paths.
const ScriptCheck = (() => {
  const keys = ["conj","alt","evo","cons","enc","thau","blood"], paths = "FAWESDNGBH";
  function scan(casters, spells, levels, nation) {
    const rows = [], changes = {}, lists = new Map();
    for (const {unit, source} of casters) {
      const used = Array(9).fill(0);
      if (!lists.has(source)) lists.set(source, source?.nation === nation && Array.isArray(source.recorded_spells)
        ? new Set(source.recorded_spells) : null);
      const known = lists.get(source);
      for (const [i,slot] of (unit.script?.slots || []).entries()) {
        if (!(slot.id > 0)) continue;
        const s = spells[slot.id], issues = [], need = [];
        const row = {unit, turn:source?.turn, round:i+1, id:slot.id, name:s?.name || slot.name, issues, need};
        rows.push(row);
        if (s?.school == null || s.path1 == null) {
          issues.push("基础资料不足，请核对编号或 Mod"); continue;
        }
        if (+s.ritual) issues.push("原版仪式");
        const key = keys[s.school], target = Number(s.researchlevel);
        if (key && target >= 0 && target <= 9) {
          const level = levels[key] ?? 8;
          row.school = {key, level, target};
          if (level < target) {
            issues.push("科研不足");
            if (!+s.ritual) changes[key] = Math.max(changes[key] || 0, target);
          }
        } else if (+s.school !== 7) issues.push("特殊法术，请核对可用性");
        if (known && !known.has(+slot.id)) issues.push(+s.school === 7 ? "本国神术表未列入" : "当前国家法术表未列入");
        if (!known && (+s.school === 7 || s.nations)) issues.push("本国法术表待核实");
        if (s.nations && !s.nations.includes(nation)) issues.push("原版国家限制");
        for (const n of [1,2]) {
          const p = +s["path"+n], rank = +s["pathlevel"+n];
          if (!paths[p] || !rank) continue;
          need.push(paths[p]+rank);
          if (unit.paths?.[p] == null) issues.push(paths[p]+" 等级未知");
          else if (unit.paths[p] < rank) issues.push("基础 "+paths[p]+unit.paths[p]+" 不足");
        }
        if (+s.gemcost > 0 && +s.path1 >= 0 && +s.path1 < 9) {
          const p = +s.path1, cost = +s.gemcost, label = p === 8 ? "血奴" : paths[p]+" 宝石";
          used[p] += cost;
          need.push(label+" ×"+cost);
          if (unit.gems?.[p] == null) issues.push(label+"数量未知");
          else if (used[p] > unit.gems[p]) issues.push(label+"累计需 "+used[p]+"，记录有 "+unit.gems[p]);
        }
      }
    }
    return {rows,changes};
  }
  function levels(panel) {
    const evidence=researchEvidence(panel);
    return Object.fromEntries(keys.map(k=>{
      const input=panel.inputs[k];
      const fallback=evidence?.corrected.includes(k) || (!input.value && evidence?.fallback);
      return [k,fallback ? evidence.original?.[k] ?? evidence.fallback ?? 8 : Number(input.value || 8)];
    }));
  }
  function selected(panel) {
    const god = panel.pretender.selected, result = [];
    if (god) result.push({unit:god,source:turns[panel.side]});
    const picks=selections[panel.side], sources=new Map();
    for (const pick of picks) {
      const source=pick.kind==="battle" ? {turn:pick.turn} : pickInfo(pick);
      for (const u of pick.units) if (u.script) sources.set(u,source);
    }
    for (const [unit] of Strategy.projected(picks,rosterSelection(picks).known,god))
      if (unit.script) result.push({unit,source:sources.get(unit)});
    return result;
  }
  function plan(panel, guide, casters = selected(panel)) {
    return scan(casters,guide.tables.spell,levels(panel),Number(panel.nation.value));
  }
  async function preview(panel, god) {
    const guide = await FieldGuide.data();
    if (god && panel.pretender.selected !== god) return;
    const compute = () => plan(panel,guide,god ? [{unit:god,source:turns[panel.side]}] : undefined);
    const result = compute(), {rows,changes} = result;
    const box = FieldGuide.dialog(panel.label + (god ? "神明" : "") + " · 脚本核对");
    box.append(element("p","按原版资料与记录的基础道系、携带量逐轮估算。装备、共鸣、额外宝石、模组、目标和临场施法仍需核对。神术由国家法术表决定。"));
    const edits = Object.entries(changes);
    if (edits.length) {
      const button = FieldGuide.action("仅提高缺少的学派", () => {
        if (JSON.stringify(result) !== JSON.stringify(compute())) {
          status("名单或科研已变化，请重新核对。"); box.close(); return;
        }
        for (const [key,value] of edits) panel.inputs[key].value=value;
        syncResearch(panel);
        box.close();
        status(panel.label+" · 仅调整本次模拟的科研假设。");
      });
      box.append(element("strong",edits.map(([k,v])=>schools[k]+" "+levels(panel)[k]+" → "+v).join(" · ")+"　"),button);
    } else box.append(element("strong",rows.length?"没有可自动提高的学派。":"已选部队没有指定法术。"));
    const table = element("table"); table.className="guide-compare";
    const line = (tag,values) => {
      const tr = element("tr");
      for (const text of values) tr.append(element(tag,text));
      table.append(tr);
    };
    line("th",["指挥官","轮次","法术","科研 (当前 / 需要)","基础要求","提示"]);
    for (const r of rows) line("td",[
      [...new Set([r.turn && "T"+r.turn,r.unit.commander,r.unit.name,
        r.unit.uid != null && r.unit.uid<=0xffffffff ? "#"+r.unit.uid : ""].filter(Boolean))].join(" "),
      r.round,"#"+r.id+" "+(r.name||"未知"),r.school ? schools[r.school.key]+" "+r.school.level+" / "+r.school.target : "—",
      r.need.join(" · "),r.issues.join(" · ")||"—"]);
    box.append(table);
  }
  async function warnings() {
    const panels = Object.values(armies);
    if (!panels.some(p=>selected(p).some(c=>c.unit.script?.slots.some(s=>s.id>0)))) return "";
    const guide = await FieldGuide.data();
    return panels.map(p=>{
      const risks=plan(p,guide).rows.filter(r=>r.issues.length);
      return risks.length ? p.label+" "+risks.length+" 处需核对 · "+risks.slice(0,3)
        .map(r=>"#"+r.id+" "+r.issues.join("、")).join(" / ") : "";
    }).filter(Boolean).join(" · ");
  }
  return {scan,levels,preview,warnings};
})();
if (typeof module !== "undefined") module.exports = ScriptCheck;
