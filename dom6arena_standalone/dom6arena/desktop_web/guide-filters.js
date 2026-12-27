"use strict";

// Never infer a nation's spell list from the school threshold.
const GuideFilters = (() => {
  const terrains = {1:"平原",2:"森林",4:"山地",8:"荒地",16:"农田",32:"海洋",64:"海岸",128:"沼泽",
    256:"深海",512:"洞穴",16384:"唯一",32768:"海底山脉",65536:"海底森林",131072:"海底沿岸"};
  const outputNames = {gold:"金币",res:"资源",sup:"补给"};
  const locations = row => Object.keys(terrains).filter(bit => Number(row.loc) & bit);
  const income = row => [..."FAWESDNGB", ...Object.keys(outputNames)].filter(k => +row[k] > 0);
  function forge(row) {
    const cost = [null,5,10,15,25,40,60,80,100,120];
    const result = [];
    for (const [n, prefix] of [[1,"main"],[2,"secondary"]]) {
      const path = row[prefix + "path"], amount = cost[row[prefix + "level"]];
      if (!path && n === 2) continue;
      const factor = 1 + Number(row["itemcost" + n] ?? 0) / 100;
      if (!amount || !/^[FAWESDNGB]$/.test(path) || !Number.isFinite(factor) || factor < 0) return null;
      result.push(Math.round(amount * factor) + path);
    }
    return result.join(" + ");
  }
  function available(source) {
    return Array.isArray(source?.recorded_spells) ? new Set(source.recorded_spells) : null;
  }
  function facets(kind, rows, schools, source) {
    const filters = [];
    function add(title, values, label = s => s) {
      const keys = [...new Set(rows.flatMap(values).filter(k => k != null && k !== ""))];
      if (!keys.length) return;
      keys.sort((a,b) => String(a).localeCompare(String(b),"zh",{numeric:true}));
      filters.push({title, choices:keys.map(k => [String(k),label(k)]),
        match:(row, key) => values(row).some(v => String(v) === key)});
    }
    if (kind === "unit") {
      add("招募国家",r => (r.recruit ?? []).map(v => v.split(" · ")[0]));
      add("招募身份",r => (r.recruit ?? []).map(v => v.split(" · ")[1]));
    } else if (kind === "spell") {
      add("学派",r => [r.school], k => schools[k] ?? "其他 #" + k);
      const known = available(source);
      if (known) add("回合记录",r => [known.has(+r.id) ? "已列入" : "未列入"]);
    } else if (kind === "item") {
      add("物品栏位",r => [r.type]);
      add("构造等级",r => [r.constlevel ?? r.level],v => "构造 " + v);
    } else if (kind === "site") {
      add("地点地形",locations,bit => terrains[bit]);
      add("地点产出",income,k => outputNames[k] || k);
    }
    return filters;
  }
  function matches(kind, row, predicates) {
    // Both recruitment filters must describe the same national roster.
    if (kind === "unit" && row.recruit?.length > 1) {
      return row.recruit.some(entry => predicates.every(test => test({recruit:[entry]})));
    }
    return predicates.every(test => test(row));
  }
  return {forge,facets,matches,available,locations,terrains,income,outputNames};
})();
if (typeof module !== "undefined") module.exports = GuideFilters;
