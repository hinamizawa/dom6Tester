"use strict";

// Reference cards have their own vanilla table. They never read or write a
// selected person's editable HP, paths, equipment, orders or participation.
window.FieldGuide = (() => {
  const kinds = {unit:"单位", spell:"法术", item:"物品", weapon:"武器", armor:"护甲", site:"魔法地点"};
  const paths = "FAWESDNGBH", pathNames = ["火","气","水","土","星","死","自然","幻","血","圣"];
  const sitePaths = {Fire:"F", Air:"A", Water:"W", Earth:"E", Astral:"S", Death:"D", Nature:"N", Glamour:"G", Blood:"B", Holy:"H"};
  const schools = ["召唤","变化","塑能","构造","附魔","奇术","血系","神圣"];
  const titles = {hp:"HP", size:"体型", str:"力量", att:"攻击", def:"防御", prot:"天生防护", mor:"士气",
    mr:"魔抗", prec:"精度", ap:"战斗移动", mapmove:"地图移动", enc:"疲劳", leader:"统率", undeadleader:"亡灵统率",
    magicleader:"魔法生物统率", rcost:"基础资源", rt:"招募回合", nratt:"攻击次数", len:"长度", ammo:"弹药",
    effect_number:"效果编号", range_base:"基础距离", range_per_level:"每级距离", area_base:"基础范围",
    area_per_level:"每级范围", area_battlefield_pct:"战场范围 %", precision:"精度", effects_count:"效果次数",
    gemcost:"宝石消耗", fatiguecost:"疲劳消耗", type:"类型", rarity:"稀有度", level:"等级", path:"系别", throne:"王座等级",
    trait:"守军类型", gold:"金币", res:"资源", sup:"补给", scale1:"天平", scale2:"天平", unrest:"动乱",
    fireres:"火抗", coldres:"冷抗", shockres:"电抗", poisonres:"毒抗", darkvision:"黑暗视觉",
    holy:"神圣", flying:"飞行", stealthy:"隐秘", undead:"亡灵", magicbeing:"魔法生物", regen:"再生", ethereal:"虚体"};
  const help = {prot:"未加护甲的防护", leader:"基础普通统率. 实际编队以回合文件为准.",
    mr:"抵抗需要魔抗检定的效果", enc:"行动带来的疲劳", holy:"可接受祝福", ap:"战场行动点",
    rcost:"装备调整前的资源数据", stealthy:"潜行能力", res:"省份资源", darkvision:"黑暗中减免的惩罚百分比"};
  const node = (tag, cls, text) => Object.assign(element(tag, text), {className:cls});
  const action = (label, fn) => Object.assign(element("button", label), {type:"button", onclick:fn});
  function dialog(title) {
    const box = node("dialog", "guide-dialog"), header = node("header", "bar");
    box.setAttribute("aria-label", title);
    header.append(element("h2", title), action("关闭", () => box.close()));
    box.append(header);
    box.onclose = () => box.remove();
    document.body.append(box);
    box.showModal();
    return box;
  }
  function portrait(kind, number, label) {
    const img = node("img", "guide-portrait");
    img.loading = "lazy";
    img.alt = "#" + number;
    img.title = (label || "#" + number) + " · 原版参考";
    img.onerror = () => {
      img.hidden = true;
      if (img.parentElement && !img.nextElementSibling?.classList.contains("guide-fallback")) {
        const badge = node("span","guide-portrait guide-missing","#" + number);
        badge.setAttribute("aria-hidden","true");
        img.replaceWith(badge);
      }
    };
    if (["unit","site","item"].includes(kind) && Number.isInteger(+number) && +number >= 0) {
      const url = new URL("portrait", location.href);
      url.search = new URLSearchParams({kind, id:number});
      img.src = url.href;
    } else img.hidden = true;
    return img;
  }

  let source, box, showRecord, previewTimer;
  function data() {
    return source ||= api("field-guide").catch(error => { source = null; throw error; });
  }
  function magic(row, kind) {
    if (kind === "item") return [row.mainpath && row.mainpath + row.mainlevel,
      row.secondarypath && row.secondarypath + row.secondarylevel].filter(Boolean);
    if (kind === "spell") return [1,2].map(i => paths[row["path"+i]] ?
      paths[row["path"+i]] + row["pathlevel"+i] : "").filter(Boolean);
    return [...paths].filter(key => +row[key] > 0).map(key => key + row[key]);
  }
  function random(row) {
    const result = [];
    for (let n=1; row["mask"+n]; n++) {
      const roll = [...paths].filter((_,i) => +row["mask"+n] & (128 << i)).join("/");
      result.push((row["nbr"+n] || 1) + " 次 × " + (row["rand"+n] || 100) + "% · " + roll + " +" + (row["link"+n] || 1));
    }
    return result;
  }
  function subtitle(row, kind) {
    const skill = magic(row,kind).join(" ");
    if (kind === "unit") return [skill, row.hp && "HP " + row.hp, row.mr && "魔抗 " + row.mr,
      row.leader && "统率 " + row.leader, random(row).length && "随机法力"].filter(Boolean).join(" · ");
    if (kind === "spell") return [schools[row.school] && schools[row.school] + row.researchlevel, skill, +row.ritual && "仪式"].filter(Boolean).join(" · ");
    if (kind === "site") return [row.throne && "王座 " + row.throne, row.path, skill].filter(Boolean).join(" · ");
    if (kind === "item") return [row.type, "构造 " + (row.constlevel ?? row.level ?? "?"), skill].filter(Boolean).join(" · ");
    return [row.att && "攻击 " + row.att, row.def && "防御 " + row.def, row.rcost && "资源 " + row.rcost].filter(Boolean).join(" · ");
  }
  function link(kind, number, label, iconOnly = false) {
    const btn = action("", () => open(kind, number));
    btn.className = "guide-link";
    const name = label || "#" + number;
    btn.setAttribute("aria-label", "图鉴 · " + name + " #" + number);
    btn.title = name + " #" + number;
    const icon = portrait(kind,number,name);
    btn.append(icon, node("span", iconOnly ? "guide-fallback" : "", iconOnly ? "#" + number : name));
    const hide = () => {
      clearTimeout(previewTimer);
      btn.querySelector(".guide-peek")?.remove();
    };
    const peek = () => {
      hide();
      previewTimer = setTimeout(async () => {
        const row = (await data().catch(() => null))?.tables[kind]?.[number];
        if (!row || !btn.isConnected || !btn.matches(":hover,:focus-visible")) return;
        const hint = node("span", "guide-peek", "原版 · " + row.name + "  #" + row.id + "\n" + subtitle(row,kind));
        btn.append(hint);
        const r = btn.getBoundingClientRect();
        hint.style.left = Math.max(4, Math.min(r.left, innerWidth - hint.offsetWidth - 8)) + "px";
        hint.style.top = (r.top > hint.offsetHeight + 6 ? r.top - hint.offsetHeight - 4 : r.bottom + 4) + "px";
      }, 350);
    };
    btn.onkeydown = event => {
      if (event.key === "Escape" && btn.querySelector(".guide-peek")) {
        event.preventDefault();
        hide();
      }
    };
    btn.onmouseenter = btn.onfocus = peek;
    btn.onmouseleave = btn.onblur = hide;
    return btn;
  }

  function equipmentComparison(panel, tables, kind, row) {
    const controls = node("div","bar");
    const previous = panel.pinned?.kind === kind ? panel.pinned.row : null;
    controls.append(action(previous === row ? "取消对照" : "设为对照", () => {
      panel.pinned = previous === row ? null : {kind,row};
      detail(tables,kind,row,panel);
    }));
    panel.append(controls);
    if (!previous) return;
    if (previous === row) {
      controls.append(element("small","再选择一件同类装备, 比较原版表值."));
      return;
    }
    controls.append(link(kind,previous.id,"对照 · " + previous.name));
    const table = node("table","guide-compare"), head = element("tr");
    for (const column of ["原版表值",previous.name,row.name]) head.append(element("th",column));
    table.append(head);
    const compare = (label,a,b) => {
      if (a === b || (a == null && b == null)) return;
      const line = element("tr");
      line.append(element("th",label),element("td",a ?? "—"),element("td",b ?? "—"));
      table.append(line);
    };
    compare("构造", previous.constlevel ?? previous.level, row.constlevel ?? row.level);
    compare("锻造消耗",GuideFilters.forge(previous),GuideFilters.forge(row));
    for (const [key,title] of Object.entries(titles)) compare(title,previous[key],row[key]);
    for (const key of paths) compare(key,previous[key],row[key]);
    for (const zone of new Set([...Object.keys(previous.zones ?? {}), ...Object.keys(row.zones ?? {})]))
      compare("防护区域 " + zone,previous.zones?.[zone],row.zones?.[zone]);
    panel.append(table,element("small","仅比较上述栏位. — 表示无表值. 其他能力请核对原版资料栏位."));
  }

  function siegeDetails(panel, row) {
    if (!row.siege) {
      panel.append(element("small","图鉴资料不全, 无法估算单体破墙力和修墙力."));
      return;
    }
    const table = node("table","guide-compare"), head = element("tr");
    for (const label of ["单体围城能力","每回合","基础 + 加成"]) head.append(element("th",label));
    table.append(head);
    const points = n => (n / 10).toFixed(1);
    for (const [label,total,bonus] of [
      ["破墙力 · Siege Strength",row.siege.attack10,10 * (row.siegebonus || 0)],
      ["修墙力 · Siege Defense",row.siege.repair10,5 * (row.castledef || 0)]
    ]) {
      const line = element("tr");
      line.append(element("th",label),element("td",points(total)),
        element("td",points(total-bonus) + (bonus < 0 ? " − " : " + ") + points(Math.abs(bonus))));
      table.append(line);
    }
    panel.append(table,element("small","按原版单体估算. 基础值含飞行和修墙特性, 加成来自破城和守城专长. 坐骑另计, 未计装备、经验和伤势."));
  }

  function detail(tables, kind, row, panel) {
    panel.replaceChildren();
    const headline = node("h3","bar");
    headline.append(portrait(kind,row.id,row.name), element("span", row.name + "  #" + row.id));
    panel.append(headline, element("p",subtitle(row,kind)));
    if (["item","weapon","armor"].includes(kind)) equipmentComparison(panel,tables,kind,row);
    const relations = node("div","bar"), stats = node("dl","guide-grid");
    function related(category, key, prefix="") {
      if (!key || key === "0") return;
      const obj = tables[category]?.[key];
      if (!obj) return;
      relations.append(link(category,key,prefix + obj.name + " #" + key));
    }
    function add(title, value, tip="") {
      const term = element("dt",title);
      if (tip) {
        term.title = tip;
        const help = element("details");
        help.append(element("summary",title),element("small",tip));
        term.replaceChildren(help);
      }
      stats.append(term,element("dd",value));
    }
    if (kind === "unit") {
      siegeDetails(panel,row);
      relations.append(...(globalThis.WorldIntel?.chassis?.(+row.id,box) || []));
      let cost = 0, complete = !!row.rcost;
      for (const [key,value] of Object.entries(row)) {
        const field = /^wpn\d+$/.test(key) ? "weapon" : /^armor\d+$/.test(key) ? "armor" : null;
        if (!field || !+value) continue;
        const entry = tables[field][value];
        if (entry?.rcost == null || !Number.isFinite(+entry.rcost)) complete = false;
        else cost += +entry.rcost;
        related(field,value);
      }
      related("unit",row.mountmnr,"坐骑 · ");
      for (const k of row.forms || []) related("unit",k,"同名 · ");
      for (const k of row.summoned_by || []) related("spell",k,"召唤来源 · ");
      for (const [path,dist] of Object.entries(GuideFilters.distributions(row))) {
        const chance = p => p < 0.00005 ? "<0.005%" : +(100*p).toFixed(2)+"%";
        add("原版 "+path,Object.entries(dist).map(([level,p])=>path+level+" · "+chance(p)).join(" / "),
          "逐道系计算随机等级分布，同一组连点一同获得。各系概率不可相乘。不含装备和本局变动。");
      }
      for (const value of random(row)) panel.append(element("p","随机法力 · " + value));
      if (row.gold_leader != null) add("指挥官估价",row.gold_leader);
      if (row.gold_troop != null) add("士兵估价",row.gold_troop);
      if (complete && row.recruit) {
        add("装备资源合计",cost,"原版武器与护甲的 rcost 逐件相加, 未做体型修正.");
        const amount = +row.rcost + cost * (+row.ressize || 3) / 3;
        add("含装备资源估计",amount > 60000 ? 1 : Math.floor(amount),
          "原版单位基础值 " + row.rcost + " + 装备 " + cost + " × " + (+row.ressize || 3) + " / 3, 向下取整.");
      }
      if (row.recruit) panel.append(element("p","招募记录 · " + row.recruit.join(" / ")));
    } else if (kind === "item") {
      related("weapon",row.weapon);
      related("armor",row.armor);
      const cost = GuideFilters.forge(row);
      add("锻造要求",magic(row,kind).join(" + ") || "未知");
      add("基础消耗",cost ?? "未知","按 Inspector MItem 的等级费用和 itemcost 修正逐系取整. 未计锻造者加成.");
      panel.append(element("small","构造与法力为原版表值. 特殊物品不保证可锻造."));
    } else if (kind === "armor") {
      const zones = ["","头部","躯干","手臂","腿部","盾牌","全身"];
      for (const [z,v] of Object.entries(row.zones || {})) add((zones[z] || "区域 " + z) + "防护", v);
    } else if (kind === "weapon") {
      if (+row.effect_number === 2) add("基础伤害",row.raw_argument);
      related("weapon",row.secondaryeffect,"附加 · ");
      related("weapon",row.secondaryeffectalways,"附加 · ");
    } else if (kind === "spell") {
      related("spell",row.next_spell,"后续 · ");
      for (const k of row.summons || []) related("unit",k,"召唤 · ");
      if (row.nations) add("原版国家限制",row.nations.map(n=>info?.nations[n] || "#"+n).join(" / "));
      const known = GuideFilters.available(info);
      add("回合法术表",known ? "T" + info.turn + " · 国家 #" + info.nation +
        (known.has(+row.id) ? " · 已列入" : " · 未列入") : "未知",
        "按当前视角的编号匹配. 同编号可能受模组修改, 还需核对施法者和战场条件.");
    } else if (kind === "site") {
      add("地形",GuideFilters.locations(row).map(bit => GuideFilters.terrains[bit]).join(" / ") || "未标明");
      add(row.throne?"地点固有产出":"产出",GuideFilters.income(row).map(k => (GuideFilters.outputNames[k] || k) + " +" + row[k]).join(" · ") || "未标明");
      if (row.throne) {
        const bonus = ["士气","攻击","防御","魔抗","不死","精度","力量","火抗","冷抗","电抗","毒抗","恢复疲劳","气盾","动物敬畏",null,"黑暗视觉"];
        const claimed = [...paths].filter(p=>+row[p+"2"]).map(p=>p+" +"+row[p+"2"]);
        for (const [k,v] of row.claimed || []) claimed.push((bonus[k-1000] || "祝福 #"+k)+" "+(v>0?"+":"")+v);
        add("宣称后 · 宝石和祝福",claimed.join(" · ") || "未记录","按原版地点表与 6.40 王座战斗记录。其余原始栏位不据此推断生效条件。");
      }
      add("效果索引",GuideFilters.siteEffects(row).join(" · ") || "—");
      for (const [key, val] of Object.entries(row)) {
        if (/^h?(mon|com)\d+$/.test(key)) related("unit",val,key.startsWith("h") ? "本国 · " : "招募 · ");
        if (/^sum\d+$/.test(key)) related("unit",val,"召唤 · ");
      }
    }
    for (const [k, label] of Object.entries(titles)) {
      if (row[k] != null && !(row[k] === "0" && !["att","def","enc","prot"].includes(k))) add(label,row[k],help[k]);
    }
    panel.append(stats,relations);
    const raw = element("details"), list = node("dl","guide-grid");
    raw.append(element("summary","原版资料栏位"));
    for (const [key, value] of Object.entries(row)) {
      if (typeof value === "string" && !["id","name"].includes(key)) list.append(element("dt",key),element("dd",value));
    }
    raw.append(list);
    panel.append(raw);
    panel.scrollTop = 0;
  }

  async function open(kind="unit", number=null) {
    if (box?.open) return showRecord?.(kind, number);
    const current = box = dialog("万物图鉴");
    const sourceLabel = element("small","正在读取原版资料…"), refresh = action("刷新本地图鉴", async () => {
      refresh.disabled = true;
      sourceLabel.textContent = "正在校验本地资料表, 请稍候…";
      try {
        await api("refresh-guide",null,{});
        source = null;
        current.close();
        await open(kind,number);
      } catch (error) { sourceLabel.textContent = error.message; }
      finally { refresh.disabled = false; }
    });
    current.append(sourceLabel,refresh);
    refresh.title = "从本机 dom6inspector 构建并校验个人图鉴. 不更新游戏、存档或模组.";
    let guide;
    try { guide = await data(); } catch (error) { sourceLabel.textContent = error.message; return; }
    if (!current.open) return;
    const {tables,manifest} = guide;
    sourceLabel.textContent = [manifest.version ? "Inspector " + manifest.version : "随附资料",
      "原版参考. 实际属性、装备和命令以所选回合与模组为准.", ...(guide.warnings || [])].join(" · ");
    const bar = node("div","bar"), filter = element("select"), query = element("input"), path = element("select");
    const layout = node("div","guide-columns"), records = node("div","guide-results"), panel = node("section","guide-sheet");
    const count = element("small"), back = action("返回", () => showRecord(...history.pop(),false));
    const history = [];
    query.type = "search";
    query.placeholder = "编号、名称、招募国、地点或属性";
    for (const [node, text] of [[filter,"分类"],[path,"魔法路径"],[query,query.placeholder]]) node.setAttribute("aria-label",text);
    options(filter,Object.entries(kinds).map(([k,v]) => [k,v + " · " + manifest.counts[k]]));
    options(path,[["","全部系别"],...[...paths].map((key,i) => [key,key + " " + pathNames[i]])]);
    const extra = element("select");
    extra.setAttribute("aria-label","资料条件");
    const facets = node("div","bar guide-facets");
    let predicates = [];
    function makeFilters() {
      const extras = {unit:[["recruit","可招募记录"],["random","随机法力"],["holy","神圣"]],
        site:[["throne","王座"]],spell:[["ritual","仪式"]]};
      options(extra,[["","全部记录"],...(extras[kind] || [])]);
      extra.hidden = !extras[kind];
      path.hidden = ["weapon","armor"].includes(kind);
      facets.replaceChildren();
      predicates = GuideFilters.facets(kind,Object.values(tables[kind]),schools,info).map(facet => {
        const control = element("select");
        control.setAttribute("aria-label",facet.title);
        options(control,[["","全部" + facet.title],...facet.choices]);
        control.onchange = search;
        facets.append(control);
        return row => !control.value || facet.match(row,control.value);
      });
      if (kind === "spell") facets.append(element("small",GuideFilters.available(info) ?
        "T" + info.turn + " · 国家 #" + info.nation + " · 按回合法术编号核对" : "当前视角的法术表未知"));
    }
    bar.append(back,filter,query,path,extra,facets,count,refresh);
    layout.append(records,panel);
    current.append(bar,layout);
    function display(row) {
      if (number != null && number !== row.id) history.push([kind,number]);
      number = row.id;
      back.disabled = !history.length;
      detail(tables,kind,row,panel);
    }
    function search() {
      const text = query.value.toLowerCase().trim().replace(/^#/,"");
      const result = Object.values(tables[kind]).filter(row => {
        if (!GuideFilters.matches(kind,row,predicates)) return false;
        if (path.value && sitePaths[row.path] !== path.value && !magic(row,kind).some(k => k.startsWith(path.value)) &&
            !random(row).some(s => s.includes(path.value))) return false;
        if (extra.value === "random" ? !random(row).length : extra.value && (!row[extra.value] || row[extra.value] === "0")) return false;
        if (/^\d+$/.test(text)) return row.id === text;
        return !text || row.id === text || [row.name, subtitle(row,kind),row.recruit?.join(" "),row.recruits?.join(" "),
          kind==="site" && GuideFilters.siteEffects(row).join(" "), ...Object.keys(row).map(k=>titles[k] || k)]
          .join(" ").toLowerCase().includes(text);
      });
      count.textContent = result.length + " 条";
      records.replaceChildren();
      let cursor = 0;
      const more = action("显示更多", () => {
        more.remove();
        for (const row of result.slice(cursor,cursor + 60)) {
          const button = action("",() => display(row));
          button.append(portrait(kind,row.id,row.name), element("span",row.name + "  #" + row.id), element("small",subtitle(row,kind)));
          records.append(button);
        }
        cursor += 60;
        if (cursor < result.length) records.append(more);
      });
      more.click();
      records.scrollTop = 0;
      if (number != null && !result.some(r => r.id === number)) {
        if (result.length) display(result[0]);
        else panel.replaceChildren(element("p","没有匹配记录. 请调整筛选条件."));
      } else if (number != null) detail(tables,kind,tables[kind][number],panel);
    }
    showRecord = (next, key, save = true) => {
      if (save && number != null && (kind !== next || String(number) !== String(key))) history.push([kind,number]);
      kind = filter.value = next;
      number = null;
      back.disabled = !history.length;
      makeFilters();
      path.value = extra.value = query.value = "";
      search();
      const row = key == null ? Object.values(tables[kind])[0] : tables[kind][key];
      if (row) display(row);
      else panel.replaceChildren(element("p","原版资料暂缺. 请核对编号、模组与本地数据源."));
    };
    filter.onchange = () => showRecord(filter.value);
    path.onchange = extra.onchange = query.oninput = search;
    query.onkeydown = event => {
      if (event.key === "Enter") records.querySelector("button")?.click();
    };
    const manifestInfo = element("details");
    manifestInfo.append(element("summary","数据来源与校验"), element("pre",JSON.stringify(manifest,null,2)));
    current.append(manifestInfo);
    showRecord(kind,number,false);
  }
  return {open,portrait,link,action,dialog,node,data};
})();
document.addEventListener("DOMContentLoaded", () => {
  const {node,action} = FieldGuide;
  const home = node("section","guide-home"), header = node("div","bar guide-nav");
  home.id = "campaign-home";
  const find = element("input"), gamesPanel = node("div","bar guide-games"), title = element("strong","选择战役");
  find.type = "search";
  find.placeholder = "搜索存档或回合文件";
  find.setAttribute("aria-label",find.placeholder);
  const browser = node("div","guide-browser");
  const browse = action("战役首页", () => {
    browser.hidden = !browser.hidden;
    if (!browser.hidden) find.focus();
  });
  const launch = action("独立军谱", () => FieldGuide.plan());
  launch.id = "guide-independents";
  const dark = action("夜间配色", () => theme(!document.body.classList.contains("guide-dark")));
  function theme(value) {
    document.body.classList.toggle("guide-dark",value);
    dark.setAttribute("aria-pressed",String(value));
    try { localStorage.setItem("dom6.guide.night", value ? "1" : "0"); } catch {}
  }
  try { theme(localStorage.getItem("dom6.guide.night") === "1"); } catch {}
  const sky = node("section","guide-sky");
  sky.hidden = true;
  const skyBtn = action("星图", () => {
    sky.hidden = !sky.hidden;
    skyBtn.setAttribute("aria-pressed",String(!sky.hidden));
    if (!sky.hidden) paint();
  });
  header.append(browse,title,action("万物图鉴", () => FieldGuide.open()),launch,skyBtn,dark);
  const tools = node("div","bar");
  const resume = action("继续上次战役", () => {
    id("game").value = resume.dataset.game;
    chooseGame("player", games[resume.dataset.game]?.includes(resume.dataset.file) ? resume.dataset.file : undefined)
      .catch(error => status(error.message));
  });
  resume.className = "primary";
  const special = node("div","bar guide-special");
  const links = [["载入历史 .trn","archive"],["回合档案","open-library"],["历史测试","open-tests"],
    ["战前方案","open-studio"],["路径设置","settings"]];
  for (const [label, key] of links) special.append(action(label,() => id(key).click()));
  tools.append(find,resume,action("浏览全部",() => id("find-game").click()));
  browser.append(tools,gamesPanel,special);
  home.append(header,browser,sky);
  document.querySelector(".masthead").after(home);
  let selected;
  function refresh() {
    const current = turns.player ?? turns.enemy, query = find.value.toLowerCase().trim();
    document.body.classList.toggle("campaign-empty", !current);
    browse.hidden = !current;
    if (!current) browser.hidden = false;
    if (current?.id !== selected) {
      selected = current?.id;
      browser.hidden = !!current;
    }
    title.textContent = current ? (current.game || id("game").value || current.filename) + " · T" + current.turn : "选择战役";
    gamesPanel.replaceChildren();
    let recent = id("game").dataset.resume, file = "";
    try {
      const last = localStorage.getItem("dom6.game");
      if (games[last]?.length) recent = last;
      if (last === recent) file = localStorage.getItem("dom6.file") || "";
    } catch {}
    resume.hidden = !games[recent]?.length || !!query;
    resume.dataset.game = recent || "";
    resume.dataset.file = file;
    resume.textContent = "继续 · " + (recent || "");
    for (const link of special.children) link.hidden = !link.textContent.toLowerCase().includes(query);
    const list = Object.entries(games).filter(([key,files]) => [key,...files].some(text => text.toLowerCase().includes(query)))
      .sort(([a],[b]) => (b === recent) - (a === recent));
    for (const [name,files] of list.slice(0,8)) {
      const game = action(name, async () => {
        id("game").value = name;
        try { await chooseGame("player",files.find(f => f.toLowerCase().includes(query))); }
        catch (error) { status(error.message); }
      });
      game.append(element("small",(name === recent ? "上次 · " : "") + files.length + " 个回合文件"));
      game.disabled = !files.length;
      gamesPanel.append(game);
    }
    if (list.length > 8) gamesPanel.append(element("small","另有 " + (list.length - 8) + " 局, 可继续搜索."));
    if (!list.length && !special.querySelector("button:not([hidden])")) gamesPanel.append(element("small","未找到匹配的战役或入口."));
    if (!Object.keys(games).length && !query) gamesPanel.append(element("p","当前目录没有可读取的战役. 可载入历史回合或更改路径."));
  }
  find.oninput = refresh;
  find.onkeydown = event => {
    if (event.key === "Enter") (gamesPanel.querySelector("button:enabled") ?? special.querySelector("button:not([hidden])"))?.click();
  };
  const observer = new MutationObserver(refresh);
  for (const key of ["source-view","game"]) observer.observe(id(key),{childList:true});
  refresh();

  const colors = ["#ff9266","#9fd6ff","#60dbea","#e2ac7e","#e5d5fc","#bfa2ed","#8cdb98","#ef9bcd","#fc687d"];
  const names = ["火","气","水","土","星","死","自然","幻","血"];
  const pairs = names.flatMap((_,i) => names.flatMap((_,j) => j > i ? [[i,j]] : []));
  const chart = element("canvas"), thumb = element("canvas"), text = element("strong"), pins = node("div","bar");
  chart.width = 360; chart.height = 165;
  thumb.width = 224; thumb.height = 130;
  thumb.title = "当前位面 · 点击省份定位";
  chart.setAttribute("aria-label","九系法力组合装饰");
  const details = node("div","guide-sky-tools");
  let pinned = -1, pos = 0, paused = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const toggle = action(paused ? "播放" : "暂停", () => {
    paused = !paused;
    toggle.textContent = paused ? "播放" : "暂停";
  });
  names.forEach((name,i) => pins.append(action(name,() => {
    pinned = pinned === i ? -1 : i;
    pos = 0;
    paint();
  })));
  const controls = node("div","bar");
  controls.append(action("上一组",() => { pos--; paint(); }),toggle,action("下一组",() => { pos++; paint(); }));
  details.append(text,pins,controls,element("small","点击系别固定或释放. 仅作装饰, 不代表法术要求."));
  sky.append(chart,details,thumb);
  let lastPlane, lastProvince, timer;
  function paint() {
    if (sky.hidden) return;
    const available = pinned < 0 ? pairs : pairs.filter(pair => pair.includes(pinned));
    pos = (pos + available.length) % available.length;
    const [a,b] = available[pos], ctx = chart.getContext("2d");
    text.textContent = names[a] + " × " + names[b] + "  ·  " + (pos+1) + " / " + available.length;
    [...pins.children].forEach((button,k) => button.setAttribute("aria-pressed",String(k === pinned)));
    ctx.clearRect(0,0,360,165);
    for (let i=0; i<120; i++) {
      ctx.fillStyle = i % 4 ? "#b9d3ed66" : "#ffe6a6";
      ctx.fillRect(i*1531 % 359,i*i*59 % 163,1.4,1.4);
    }
    const points = names.map((_,k) => [180 + 139 * Math.sin(2*Math.PI*k/9),83 - 67 * Math.cos(2*Math.PI*k/9)]);
    for (const [i,j] of [[a,b],...pairs.filter(([i,j]) => i === a || j === b)]) {
      ctx.beginPath(); ctx.moveTo(...points[i]); ctx.lineTo(...points[j]);
      ctx.strokeStyle = i === a && j === b ? "#f2d188" : "#9abbd333"; ctx.stroke();
    }
    points.forEach(([x,y],k) => {
      ctx.fillStyle = ctx.shadowColor = colors[k]; ctx.shadowBlur = 10;
      ctx.beginPath(); ctx.arc(x,y,k === a || k === b ? 8 : 3,0,Math.PI*2); ctx.fill(); ctx.shadowBlur = 0;
    });
    thumb.hidden = !plane;
    if (plane) {
      const c = thumb.getContext("2d");
      c.drawImage(image,0,0,thumb.width,thumb.height);
      const focus = plane.anchors[province - plane.first];
      if (focus) {
        c.beginPath();
        c.arc(focus[0]*thumb.width/plane.width,focus[1]*thumb.height/plane.height,5,0,Math.PI*2);
        c.strokeStyle = "#fff5c4"; c.lineWidth = 2; c.stroke();
      }
    }
    lastPlane = plane;
    lastProvince = province;
    clearTimeout(timer);
    if (!paused) timer = setTimeout(() => { pos++; paint(); },6800);
  }
  thumb.onclick = event => {
    if (!plane) return;
    const x = Math.floor(event.offsetX * plane.width / thumb.clientWidth);
    const y = Math.floor(event.offsetY * plane.height / thumb.clientHeight);
    const target = plane.pixels[y*plane.width+x];
    if (target > 0 && target <= plane.anchors.length) {
      locateProvince(plane.first + target - 1).catch(error=>status(error.message));
      id("workspace").scrollIntoView();
    }
  };
  new MutationObserver(() => {
    if (!sky.hidden && (lastPlane !== plane || lastProvince !== province)) paint();
  }).observe(id("pick"),{childList:true});
});
