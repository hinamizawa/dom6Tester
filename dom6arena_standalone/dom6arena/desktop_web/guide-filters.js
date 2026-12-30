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
  // Marginal probabilities. Linked points go to one path in a single roll.
  function distributions(row) {
    const result = {}, paths = [..."FAWESDNGBH"];
    for (const path of paths) {
      let dist = {[+row[path] || 0]:1};
      for (const key of Object.keys(row).filter(k=>/^mask\d+$/.test(k))) {
        const i = key.slice(4), pool = paths.filter((_,j)=>+row[key] & (128 << j));
        if (!pool.includes(path)) continue;
        const times = +(row["nbr"+i] ?? 1), gain = +(row["link"+i] ?? 1);
        const chance = +(row["rand"+i] ?? 100)/100/pool.length;
        if (!(times > 0 && times <= 100 && chance > 0 && chance <= 1 && gain > 0)) continue;
        for (let j=0;j<times;j++) {
          const next = {};
          for (const [level,p] of Object.entries(dist)) {
            if (chance < 1) next[level]=(next[level]||0)+p*(1-chance);
            next[+level+gain]=(next[+level+gain]||0)+p*chance;
          }
          dist=next;
        }
      }
      if (Object.keys(dist).some(v=>+v>0)) result[path]=dist;
    }
    return result;
  }
  const effects = {lab:"实验室",fort:"城堡",scale1:"天平",scale2:"天平",unr:"动乱",heal:"治疗",disease:"疾病",
    curse:"诅咒",horror:"恐怖",scry:"窥视",adventure:"冒险",voidgate:"虚空门",domspread:"神域",rit:"仪式",
    conj:"召唤折扣",alter:"变化折扣",evo:"塑能折扣",const:"构造折扣",ench:"附魔折扣",thau:"奇术折扣",blood:"血系折扣",
    popgrowth:"人口增长",recpoints:"招募点",exp:"经验",claimed:"宣称加成",recruits:"可招募",sum1:"召唤"};
  const siteEffects = row => Object.keys(effects).filter(k=>row[k] && row[k]!=="0").map(k=>effects[k]);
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
      add("招募地点",r => (r.recruit ?? []).map(v => v.split(" · ")[2]));
    } else if (kind === "spell") {
      add("学派",r => [r.school], k => schools[k] ?? "其他 #" + k);
      const known = available(source);
      if (known) add("回合记录",r => [known.has(+r.id) ? "已列入" : "未列入"]);
      add("施法场合",r=>r.ritual==null ? [] : [+r.ritual ? "仪式" : +r.school>=0 ? "战斗" : "特殊效果"]);
      add("国家限制",r=>r.nations ? ["国家专属",...r.nations.map(n=>"#"+n)] : []);
      add("召唤目标",r=>r.summons?.length ? ["召唤单位"] : []);
    } else if (kind === "item") {
      add("物品栏位",r => [r.type]);
      add("构造等级",r => [r.constlevel ?? r.level],v => "构造 " + v);
    } else if (kind === "site") {
      add("地点地形",locations,bit => terrains[bit]);
      add("地点产出",income,k => outputNames[k] || k);
      add("发现等级",r=>[r.level]);
      add("地点效果",siteEffects);
      add("招募兵种",r=>r.recruits || []);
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
  return {forge,facets,matches,available,locations,terrains,income,outputNames,distributions,siteEffects};
})();
if (typeof module !== "undefined") module.exports = GuideFilters;
