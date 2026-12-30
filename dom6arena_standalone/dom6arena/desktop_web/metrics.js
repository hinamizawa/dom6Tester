"use strict";

const Metrics = (() => {
  // Campaign requests use short keys. Standalone batches store full school
  // names, with the ordered design as a fallback for older reports.
  function researchLevels(settings, side) {
    const profile = settings[side]?.research ?? {};
    const design = settings._lab?.plan?.sides?.[side === "player" ? 0 : 1]?.research;
    const keys = ["conj", "alt", "evo", "cons", "enc", "thau", "blood"];
    const names = ["conjuration", "alteration", "evocation", "construction", "enchantment", "thaumaturgy", "blood"];
    return Object.fromEntries(keys.map((key,i)=>[key,profile[key] ?? profile[names[i]] ?? design?.[i]]));
  }
  function sideName(nation, names) {
    if (nation === 0) return "独立军 #0";
    if (nation > 0 && nation < 5) return "特殊怪物 #" + nation;
    return names[nation] ?? "#" + nation;
  }

  const validNation = n => Number.isInteger(n) && n >= 0 && n < 500;
  function scoredRows(rows) {
    const seen = new Map(), conflicts = new Set();
    for (const row of rows) {
      if (row.mode==="prebattle" || row.score_issue || !validNation(row.winner) ||
          !Number.isInteger(row.seed) || row.seed<0 || row.seed>=2**32) continue;
      const first = seen.get(row.seed);
      if (!first) seen.set(row.seed,row);
      else if (["player","enemy","province","winner"].some(key=>row[key]!==first[key])) conflicts.add(row.seed);
    }
    return [...seen.values()].filter(row=>!conflicts.has(row.seed));
  }
  function warningTitle(rows) {
    if (rows[0]?.mode==="prebattle") return "战前存档已生成，有警告";
    const warned=rows.filter(r=>r.warnings?.length);
    const included=scoredRows(rows).filter(r=>r.warnings?.length).length;
    return warned.length+" 场有警告，"+(included===warned.length?"已计入统计":"其中 "+included+" 场计入统计");
  }
  const chartReady = row => ["player","enemy"].every(side=>
    ["gold_loss","lost_units","lost_commanders"].every(k=>Number.isFinite(row.sides?.[row[side]]?.[k])));
  function resultLabel(row) {
    if (row.mode === "prebattle") return "战前存档";
    if (!validNation(row.winner)) return "未知";
    if (row.winner === row.player) return "我方胜";
    if (row.winner === row.enemy) return "敌方胜";
    return "第三方胜";
  }
  function winnerName(row, names) {
    if (row.mode === "prebattle") return "战前存档";
    if (!validNation(row.winner)) return "未知";
    const third = row.winner !== row.player && row.winner !== row.enemy;
    return (third ? "第三方 · " : "") + sideName(row.winner, names);
  }

  function landLabel(row, names) {
    if (row.mode === "prebattle") return "—";
    if (row.fort_battle) return validNation(row.province_owner) ? "城外控制 · " + sideName(row.province_owner, names) : "城外归属未知";
    if (!validNation(row.province_owner)) return "归属未知";
    const action = {attacker:"进攻方占领", defender:"防守方守住", third_party:"其他势力控制"};
    return (action[row.control] ?? "战后控制") + " · " + sideName(row.province_owner, names);
  }

  function outcomes(rows) {
    const control = {attacker:0, defender:0, third_party:0, unknown:0};
    let player = 0, enemy = 0, third = 0;
    for (const row of rows) {
      if (row.score_issue || !validNation(row.winner)) continue;
      if (row.winner === row.player) player++;
      else if (row.winner === row.enemy) enemy++;
      else third++;
      const key = validNation(row.province_owner) && Object.hasOwn(control, row.control) ? row.control : "unknown";
      control[key]++;
    }
    return {player, enemy, third, control};
  }

  function comparisonRows(values) {
    return [...new Set(values.flatMap(value => Object.keys(value)))].map(key =>
      [key, ...values.map(value => value[key] ?? "—")]);
  }

  function controlText(counts, total, fort) {
    const known = total - (counts?.unknown ?? (counts ? 0 : total));
    if (!known) return fort ? "城外归属未知" : "战后省份归属未知";
    const part = n => (n ?? 0) + "/" + known + " (" + pct(n ?? 0, known) + ")";
    return [(fort ? "进攻方控制城外 " : "进攻方占领 ") + part(counts.attacker),
      (fort ? "防守方控制城外 " : "防守方守住 ") + part(counts.defender),
      counts.third_party && "其他势力控制 " + part(counts.third_party),
      counts.unknown && "归属未知 " + counts.unknown + " 场"].filter(Boolean).join(" · ");
  }

  function nativeCount(summary, side) {
    if (side && side !== (summary?.native_side ?? "enemy")) return 0;
    return summary?.native_battles ?? summary?.native_defenses ?? 0;
  }

  function aftermathText(summary) {
    const extra = summary?.native_retreat_losses, god = summary?.attacking_pretenders;
    const lines = [];
    if (extra?.reported) {
      lines.push(`独立军撤退另损 ${extra.units - extra.commanders} 兵、${extra.commanders} 将` +
        (extra.mount_bodies ? `、${extra.mount_bodies} 坐骑` : "") +
        ` (涉及 ${extra.affected} 场, 有记录 ${extra.reported}/${nativeCount(summary)} 场)`);
    } else if (nativeCount(summary)) {
      lines.push("独立军撤退损失未核实");
    }
    if (god) {
      const known = god.battles - god.unresolved;
      lines.push("进攻神明存活并占领 " + (known ? god.captured_alive + "/" + known : "—") +
        (god.unresolved ? ` (另有 ${god.unresolved} 场未核实)` : "") +
        ` · 阵亡 ${god.deaths} 场 (其中获胜仍阵亡 ${god.victory_deaths} 场)`);
    }
    return lines.join(" · ");
  }

  function godText(god, winner) {
    const status = {dead:"阵亡", alive:"存活", retreated:"撤退生还", unknown:"生死未核实"};
    let text = status[god.state] ?? status.unknown;
    if (god.state === "dead" && god.nation === winner) text = "获胜仍阵亡";
    if (god.death_phase === "battle_aftermath") text += " (胜负判定后)";
    if (god.death_phase === "strategic_turn") text += " (战略回合中)";
    if (god.captured_alive) text += "并占领";
    return (god.attacker ? "进攻" : "防守") + "神明" + text;
  }

  const advanced = new Set(["sources","efficiency","attempts","accuracy","network","summons"]);
  const names = {weapon:"武器",ranged:"远程",spell:"法术",effect:"附加效果",dot:"持续伤害",field:"战场",other:"独立记录",counter:"反击"};
  const value = x => String(x?.textContent ?? x ?? "—");
  const pct = (n,d) => d ? (100*n/d).toFixed(1)+"%" : "—";
  function control(tag, text) {
    const node = element(tag,text);
    if (tag === "div") node.className = "metric-controls";
    return node;
  }
  function button(label,fn) {
    const node = element("button",label);
    node.type = "button";
    on(node,"click",fn);
    return node;
  }
  function select(label, entries) {
    const node = element("select");
    node.setAttribute("aria-label",label);
    options(node,entries);
    return node;
  }
  function tsv(headers, rows) {
    const safe = v => {
      const s = value(v).replace(/[\t\r\n]+/g, " ");
      return typeof v === "string" && /^\s*[=+@-]/.test(s) ? "'"+s : s;
    };
    return [headers,...rows].map(row => row.map(safe).join("\t")).join("\r\n");
  }
  function exportRows(title,headers,rows) {
    const a = element("a");
    a.href = URL.createObjectURL(new Blob(["\ufeff",tsv(headers,rows)], {type:"text/tab-separated-values;charset=utf-8"}));
    a.download = title.replace(/[^\w\u4e00-\u9fff-]+/g,"-")+".tsv";
    a.click();
    setTimeout(()=>URL.revokeObjectURL(a.href),30000);
  }
  function download(title,headers,rows) {
    return button("导出 TSV · "+rows.length,()=>exportRows(title,headers,rows));
  }
  function logExport(detailed, params, total) {
    const b = button("导出筛选日志 TSV",async () => {
      b.disabled = true;
      try {
        const rows = [];
        while (rows.length < total) {
          const page = await api(detailed ? "battle-journal":"battle-search",{...params,offset:rows.length});
          if (page.total !== total || !page.lines.length) throw Error("日志已改变, 请刷新");
          rows.push(...page.lines);
        }
        exportRows(params.game+"-log",detailed ? ["条目","层级","来源","目标","原文"]:["行号","原文"],rows);
      } finally { b.disabled = false; }
    });
    return b;
  }
  function table(root,title,headers,rows,query="") {
    const selected = query ? rows.filter(r => r.some(v=>value(v).toLowerCase().includes(query))) : rows;
    const box = element("div"), t = element("table"), head = t.createTHead().insertRow();
    box.className = "metric-table";
    for (const text of headers) head.append(element("th",text));
    const body = t.createTBody();
    for (const r of selected.slice(0,500)) {
      const tr = body.insertRow();
      for (const x of r) tr.insertCell().append(x instanceof Node ? x : value(x));
    }
    root.append(element("h3",title+" · "+selected.length+(selected.length>500?" (显示前 500 行)":"")));
    if (selected.length) { box.append(t); root.append(download(title,headers,selected),box); }
    else root.append(element("p","无匹配记录。"));
  }
  function index(data,people,estimate) {
    const units = new Map(), reused = new Set(data.reused);
    for (const u of people) if (!reused.has(u.uid)) units.set(u.uid,{...u,label:u.name+" #"+u.uid,nation:u.nation??"?",hp:0});
    if (estimate) for (const hint of data.magic.summons) for (const uid of hint.ids) {
      const u = units.get(uid);
      if (u && u.nation === "?") u.nation = hint.nation;
    }
    const events = data.events.map(e => {
      const src = units.get(e.a), dst = units.get(e.b);
      const relation = reused.has(e.a) || reused.has(e.b) ? "unknown" : CombatMetrics.direction(e,src,dst);
      if (src) src.hp += e.hp || 0;
      return {...e,side:src?.nation??"?",relation,enemy:relation==="enemy"?e.hp:0,
        friendly:relation==="ally"?e.hp:0, uncertainDamage:relation==="unknown"?e.hp:0};
    });
    return {units,data:{...data,events},estimate};
  }
  function damage(s,mode,events) {
    const map = new Map();
    for (const e of events) {
      if (e.cast || (e.hp == null && e.fatigue == null && e.poison == null)) continue;
      const [key,label] = CombatMetrics.damageGroup(s,e,mode);
      if (!map.has(key)) map.set(key,[mode==="source"?(names[e.kind]??e.kind)+" · "+label:label,0,0,0,0,0,0,0,0,0,0]);
      const r = map.get(key);
      r[1]++; r[2]+=e.hp||0;
      r[{enemy:3,ally:4,self:5,unknown:6}[e.relation]]+=e.hp||0;
      r[7]+=e.fatigue||0; r[8]+=e.poison||0; r[9]+=Number(!!e.kill); r[10]+=Number(!!e.type_estimate);
    }
    return [...map.values()].sort((a,b)=>b[2]-a[2]);
  }
  function fatigueSeries(data) {
    const groups = new Map(), reused = new Set(data.reused);
    for (const d of data.magic.drains) {
      for (const f of d.shares) {
        if (f.uid == null || reused.has(f.uid) || !Number.isFinite(f.after) || !Number.isInteger(f.line)) continue;
        if (!groups.has(f.uid)) groups.set(f.uid,[]);
        groups.get(f.uid).push({...f,spell:d.name,master:d.master,line:f.line + data.first - 1});
      }
    }
    for (const points of groups.values()) points.sort((a,b)=>a.line-b.line);
    return groups;
  }
  function fatigueGraph(box,data,name,lineRef,filters) {
    const groups= fatigueSeries(data);
    if (!groups.size) return;
    const items = Array.from(groups,([uid,points])=>[uid,name(uid)+" · "+points.length+" 次"]);
    const member = select("共鸣成员",items), chart = element("div"), readout=element("p");
    if (groups.has(filters.member)) member.value=String(filters.member);
    const wrap=element("div");
    wrap.className="fatigue-scroll";
    chart.className="fatigue-graph";
    wrap.append(chart);
    readout.setAttribute("aria-live","polite");
    box.append(element("h3","分摊后的疲劳"),member,readout,wrap,
      element("small","横轴按该成员的主机记录顺序排列。只显示已关联的分摊, 点选标记查看原文。"));
    function plot() {
      const samples = groups.get(filters.member=Number(member.value));
      const width=Math.max(520,samples.length*24 + 76), height=180;
      const ymax = samples.reduce((peak,x)=>Math.max(peak,x.after),200);
      const y = n=>height-16-(height-32)*n/ymax;
      const x = i=>46 + (width-66)*i/Math.max(1,samples.length-1);
      const svg = tag=>document.createElementNS("http://www.w3.org/2000/svg",tag);
      const canvas=svg("svg");
      canvas.setAttribute("width",width);
      canvas.setAttribute("height",height);
      canvas.setAttribute("aria-hidden","true");
      chart.replaceChildren(canvas);
      chart.style.width=width+"px";
      for (const n of [0,100,200]) {
        const guide=svg("path"), label=svg("text");
        guide.setAttribute("d",`M34,${y(n)} H${width-5}`);
        label.setAttribute("x",1);
        label.setAttribute("y",y(n)+4);
        label.textContent=n;
        canvas.append(guide,label);
      }
      const path=svg("polyline");
      path.setAttribute("points",samples.map((s,i)=>x(i)+","+y(s.after)).join(" "));
      canvas.append(path);
      samples.forEach((s,i)=>{
        const summary = `第 ${i+1} 次 · ${name(s.master)} · ${s.spell} · +${s.gain} → ${s.after} · L${s.line}` +
          (s.method==="order" ? " · 按顺序推定" : "");
        const point=lineRef(s.line);
        if (!(point instanceof Node)) return;
        point.title=summary;
        point.setAttribute("aria-label",summary);
        point.className="fatigue-sample";
        point.style.left=x(i)+"px";
        point.style.top=y(s.after)+"px";
        point.onfocus=point.onmouseenter=()=>{readout.textContent=summary;};
        chart.append(point);
        if (!i) readout.textContent=summary;
      });
      wrap.scrollLeft=0;
    }
    member.onchange=plot;
    plot();
  }
  function show(root,view,data,battle,q,lineRef) {
    const c = control("div"), box = element("div"), group = select("分组",CombatMetrics.groups[view]??[]);
    const nations = select("来源国家",[["","双方"],...[battle.result.player,battle.result.enemy].map(n=>[n,battle.nations[n]??n]),["?","未知"]]);
    const est = element("input"), label = element("label","估计召唤归属");
    est.type = "checkbox"; label.prepend(est);
    const filters = ((battle.metricChoices ??= {})[view] ??= {});
    group.value = filters.mode ?? group.value;
    nations.value = filters.nation ?? "";
    est.checked = !!filters.estimate;
    if (group.options.length) c.append(group);
    if (view !== "network") c.append(nations);
    if (["sources","efficiency","summons"].includes(view)) c.append(label);
    root.append(c,box);
    function render() {
      box.replaceChildren();
      Object.assign(filters,{mode:group.value,nation:nations.value,estimate:est.checked});
      const s = index(data,battle.data.participants,est.checked), mode=group.value, m=data.magic;
      const name = uid=>s.units.get(uid)?.label ?? (uid>=0 ? "#"+uid+" (?)" : "未知");
      const side = uid=>!nations.value || String(s.units.get(uid)?.nation??"?")===nations.value;
      const events = s.data.events.filter(e=>side(e.a));
      const add = (title,heads,rows)=>table(box,title,heads,rows,q);
      box.append(element("small", `详细记录 ${data.count} 条 · 未解析伤害 ${data.unparsed.length} · 身份冲突 ${data.reused.length}。伤害按明确记录累计, 掷骰不重复计入。`));
      if (data.truncated || !m.matched) box.append(element("p",view==="network" ?
        "未采集完整详细日志或施法序列不一致。仅按已核对的主机施法行匹配分摊, 反噬和加入记录可能不全。" :
        "日志截断或两份施法序列不一致。无法核实的脚本、落点与召唤归属不计。"));
      if (view==="sources") {
        add("伤害来源",["名称","记录","伤害","敌伤","友伤","自身","阵营未知","疲劳","毒量","致命","类型推定"],
          damage(s,mode,events));
      } else if (view==="efficiency") {
        const groups = CombatMetrics.efficiency(s,mode,nations.value);
        add("法术贡献与脚本执行",["名称","施放","准备","原定完成","改施","中断","未定","脚本吻合","完成率","缺施","敌伤","敌伤/次","友伤","伤害归属未知","疲劳","检定","击穿率","弱化","偏靶率","召唤伤害估计"],
          groups.map(g=>[g.label,g.casts,g.prepared,g.completed,g.changed,g.interrupted,g.uncertain,m.matched?g.scriptLabel:null,
            g.scriptRate==null?null:g.scriptRate+"%",m.matched&&g.planned?g.missing:null,g.enemy,g.average,g.friendly,g.unknown,g.fatigue,
            g.checks,pct(g.passed,g.checks),g.reduced,pct(g.off,g.impacts),g.summonHp]));
        add("脚本逐项核对",["施法者","位置","预定法术","结果","详细记录","主机原文"],m.scripts.filter(u=>side(u.uid)).flatMap(u=>
          u.orders.map(o=>[name(u.uid),o.slot,o.name,o.hit==null?"未匹配":o.spell?"吻合":"自由格已用",
            o.hit==null?null:o.hit+1,o.line==null?null:lineRef(data.first+o.line-1)])));
        add("已施放入阵法术 (同名只列一次)",["施法者","法术"],m.scripts.filter(u=>side(u.uid)&&u.roles?.length)
          .map(u=>[name(u.uid),u.roles.join("、")]));
      } else if (view==="attempts") {
        add("施法准备",["施法者","预定","结果","实际","开始条目","结束条目"],m.attempts.filter(a=>side(a.a))
          .map(a=>[name(a.a),a.name,CombatMetrics.results[a.result],a.actual,a.i+1,a.end==null?null:a.end+1]));
      } else if (view==="accuracy") {
        const grouped = new Map();
        for (const e of events) if (e.impacts || CombatMetrics.rolls(e).length) {
          if (!grouped.has(e.name)) grouped.set(e.name,[]);
          grouped.get(e.name).push(e);
        }
        add("魔抗与落点",["来源","检定","未抵抗","抵抗","弱化","未抵抗率","落点","偏靶","偏靶率"],
          [...grouped].map(([n,entries])=>{
            const a=CombatMetrics.spellStats(entries);
            return [n,a.checks,a.passed,a.checks-a.passed-a.reduced,a.reduced,pct(a.passed,a.checks),a.impacts,a.off,pct(a.off,a.impacts)];
          }));
        add("落点明细",["施法者","法术","瞄准","落点","横偏","纵偏","主机行"],events.flatMap(e=>
          (e.impacts??[]).map(([x,y,l])=>[name(e.a),e.name,e.aim.join(","),[x,y].join(","),x-e.aim[0],y-e.aim[1],l+data.first-1])));
      } else if (view==="network") {
        const net=CombatMetrics.network(s);
        box.append(element("p",`未识别成员 ${m.unresolved} · 不完整分摊 ${m.incomplete} · 未匹配分摊 ${m.skipped} · 未匹配疲劳行 ${m.unread}。峰值仅取分摊后有记录的疲劳。`));
        if (mode==="matrix") {
          const masters=[...new Set(net.edges.map(e=>e.master))], slaves=[...new Set(net.edges.map(e=>e.slave))];
          add("分摊疲劳矩阵",["主人 / 奴隶",...slaves.map(name)],masters.map(a=>[name(a),...slaves.map(b=>net.byPair.get(a+"/"+b)?.received??null)]));
        } else {
          const cols=CombatMetrics.columns[mode].slice();
          if (mode==="members") cols.push(["hot","≥100"]);
          cols.push(["over","≥200"]);
          const rows=mode==="links"?net.edges:net.nodes;
          add("共鸣成员与联系",cols.map(x=>x[1]),rows.map(r=>{
            const list=mode==="links"?r.transfers:r.personal;
            return cols.map(([k])=>k==="over"?list.filter(x=>x.f.after>=200).length:r[k]);
          }));
        }
        fatigueGraph(box,data,name,lineRef,filters);
        add("逐次分摊",["主人","法术","成员","增加","分摊后","匹配","主机行"],m.drains.flatMap(d=>
          d.shares.map(f=>[name(d.master),d.name,f.uid==null?f.name:name(f.uid),f.gain,f.after,f.method,lineRef(f.line+data.first-1)])));
      } else {
        box.append(element("p","仅估计单一法术与阵营。排除开战已有同类、首现过早、来源冲突和无法确认的记录。不会把召唤伤害计作法术直接伤害。"));
        add("潜在召唤来源",["法术","国家","召唤种类","出现数量","局内 ID","估计伤害"],m.summons.filter(h=>!nations.value||String(h.nation)===nations.value)
          .map(h=>[h.spell,battle.nations[h.nation],h.kind,h.ids.length,h.ids.join(", "),est.checked?h.ids.reduce((n,i)=>n+(s.units.get(i)?.hp??0),0):null]));
      }
    }
    group.onchange = nations.onchange = est.onchange = render;
    render();
  }

  const actorKey = a=>[a.side,a.digest,a.source_nation,a.source_uid,a.type_id,Number(a.commander)].join("/");
  const predicates = [["dead","阵亡"],["fought","参战"],["cast","施法"],["script","指定格全部吻合"],
    ["circle","施放入阵法术"],["retreated","撤退"]];
  function groupFilter(g) {
    return [g.event || (g.spell ? "cast" : "fought"), (g.spell || "").trim().toLowerCase(), g.second || "", g.match || "contains"];
  }
  function resolveGroup(actors,members) {
    const keys=new Set(members);
    const selected=actors.filter(a=>keys.has(actorKey(a)));
    for (const a of selected) keys.delete(actorKey(a));
    return {selected, missing:[...keys]};
  }
  function happened(t, event, spell, match="contains") {
    if (!t || t.state==="unmatched") return null;
    if (event==="fought") return t.index != null ? true : t.state==="held" ? false : null;
    if (t.index == null) return null;
    if (event==="dead") return ["alive","retreated","dead"].includes(t.state) ? t.state==="dead" : null;
    if (event==="script") return t.matches?.ordered && t.casts_known ? t.matches.matched === t.matches.ordered : null;
    if (event==="retreated") return ["alive","retreated","dead"].includes(t.state) ? t.state==="retreated" : null;
    const query = (spell || "").trim().toLowerCase();
    if (event==="cast" && match==="id" && !/^#?\d+$/.test(query)) return null;
    const found = t.casts?.some(c=>{
      if (event==="circle") return /^(communion|sabbath|chorus) (master|slave)$/i.test(c.name);
      if (match==="id") return c.spell === Number(query.replace(/^#/,""));
      if (!query) return true;
      return match==="exact" ? c.name.toLowerCase()===query : c.name.toLowerCase().includes(query);
    });
    if (!found && event==="cast" && match==="id" && t.casts?.some(c=>c.spell==null)) return null;
    return found ? true : t.casts_known ? false : null;
  }
  function interval(wins,n) {
    if (!n || wins<0 || wins>n) return null;
    const z = 1.95996398454, p=wins/n, d=1+z*z/n;
    const c=(p+z*z/(2*n))/d, h=z*Math.sqrt(p*(1-p)/n+z*z/(4*n*n))/d;
    return [wins===0 ? 0 : c-h, wins===n ? 1 : c+h];
  }
  function economy(rows) {
    if (!rows.length) return null;
    let left=0,right=0;
    for (const row of rows) {
      const a=row.sides?.[row.player]?.gold_loss,b=row.sides?.[row.enemy]?.gold_loss;
      if (![a,b].every(Number.isFinite)) return null;
      left+=a; right+=b;
    }
    return {net:(right-left)/rows.length,ratio:left ? right/left : null};
  }
  function both(a,b) {
    if (a===false || b===false) return false;
    return a===true && b===true ? true : null;
  }
  function conditional(rows,chosen,event,spell,second="",match="contains",missing=0) {
    const bins=[[],[],[]];
    const observations = [...chosen].map(a=>new Map(a.trials.map(t=>[t.game,t])));
    for (const row of scoredRows(rows)) {
      const flags=observations.map(map=>map.get(row.game)).map(t=>{
        if (t?.seed!==row.seed) return null;
        const first=happened(t,event,spell,match);
        return second ? both(first,happened(t,second,spell,match)) : first;
      });
      bins[flags.includes(true)?0:!missing && flags.length && flags.every(x=>x===false)?1:2].push(row);
    }
    return bins.map((entries,i)=>{
      const average = (s,k)=>{
        const v=entries.map(r=>r.sides?.[r[s]]?.[k]);
        if (!v.length || !v.every(Number.isFinite)) return null;
        return +(v.reduce((a,b)=>a+b,0)/v.length).toFixed(2);
      };
      return [["发生","未发生","未知"][i],entries.length,pct(entries.filter(r=>r.winner===r.player).length,entries.length),
        ...["player","enemy"].flatMap(s=>["lost_units","lost_commanders","gold_loss","unpriced_losses"].map(k=>average(s,k)))];
    });
  }
  const stars = new Set();
  function star(side,pick,unit) {
    const key=actorKey({side,digest:pickInfo(pick).turn_hash,source_nation:pick.nation,
      source_uid:unit.uid,type_id:unit.id,commander:Boolean(unit.commander)});
    const b=button("",()=>{ if (stars.has(key)) stars.delete(key); else stars.add(key); paint(); });
    function paint() {
      b.textContent=stars.has(key)?"★":"☆";
      b.setAttribute("aria-pressed",stars.has(key));
      b.setAttribute("aria-label","追踪 "+unit.name+" #"+unit.uid);
      b.title="本页自动选中相同回合、阵营和身份的关键单位";
    }
    paint();
    return b;
  }
  function curve(output,rows,chosen) {
    const counts=new Map();
    for (const a of chosen) for (const t of a.trials) {
      if (t.index==null || !["alive","retreated","dead"].includes(t.state)) continue;
      const key=t.game+"/"+t.seed, v=counts.get(key)||[0,0];
      v[0]+=Number(t.state!=="dead"); v[1]++;
      counts.set(key,v);
    }
    const series=scoredRows(rows).sort((a,b)=>a.attempt-b.attempt);
    const points=[];
    let alive=0, known=0;
    for (const [i,r] of series.entries()) {
      const [a,n]=counts.get(r.game+"/"+r.seed)||[0,0];
      alive+=a; known+=n;
      if (known) points.push([i+1,alive/known]);
    }
    if (!known) return;
    const canvas=element("canvas");
    canvas.width=720; canvas.height=108;
    canvas.style.cssText="display:block;width:100%;max-width:720px;background:#16342f;border-radius:5px";
    const label="累计生还率 (含撤退) · "+pct(alive,known)+" · 已核对 "+known+" 人次 · "+series.length+" 场";
    canvas.setAttribute("aria-label",label);
    const ctx=canvas.getContext("2d");
    ctx.fillStyle="#f5edcd";ctx.font="12px sans-serif";
    for (const n of [0,.5,1]) {
      ctx.fillText(n*100+"%",4,100-92*n);
      ctx.fillRect(42,97-89*n,664,0.5);
    }
    ctx.lineWidth=2;ctx.strokeStyle=ctx.fillStyle="#edc976";
    ctx.beginPath();
    for (const [x,y] of points) {
      const px=42+663*x/series.length, py=97-89*y;
      ctx.lineTo(px,py);ctx.fillRect(px-1,py-1,3,3);
    }
    ctx.stroke();
    output.append(element("small",label),canvas);
  }
  function groups({actors,rows,chosen,draw,pin,filter,side,search}) {
    for (const actor of actors) if (stars.has(actorKey(actor))) chosen.add(actor);
    const panel=element("div"), bar=control("div"), actions=control("div"), output=element("div");
    const title=element("input"), saved=select("已存追踪组",[]), spell=element("input");
    title.placeholder="追踪组名称"; spell.placeholder="法术名 (留空为任意)";
    let library=[], visible=[], missing=[];
    const event=select("条件事件",predicates);
    const second=select("附加条件",[["","无附加条件"],...predicates.map(([k,v])=>[k,"且"+v])]);
    const match=select("法术匹配",[["contains","名称包含"],["exact","完整名称"],["id","法术编号"]]);
    const update = list=>{
      visible = list;
      output.replaceChildren();
      match.hidden = spell.hidden = event.value!=="cast" && second.value!=="cast";
      spell.placeholder=match.value==="id"?"法术编号，如 #659":"法术名 (留空为任意)";
      if (!chosen.size && !missing.length) return;
      if (missing.length) output.append(element("p",`本批匹配 ${chosen.size} / ${chosen.size+missing.length} 人。未观察到事件时计为未知。`));
      table(output,"任一选中单位 · "+(chosen.size+missing.length)+" 人 · 条件分组 (平均损失, 非因果效应)",
        ["事件","场次","我方胜率",...["我方","敌方"].flatMap(s=>["总损失","指挥官","已计金币","未计价"].map(k=>s+k))],
        conditional(rows,chosen,event.value,spell.value,second.value,match.value,missing.length));
      curve(output,rows,chosen);
    };
    function install(items) {
      library = items;
      options(saved,items.map((g,i)=>[i,g.name]),"选择已存组");
    }
    function choose(list,absent=[]) {
      missing=absent;
      chosen.clear();
      list.forEach(a=>chosen.add(a));
      pin.checked=true; filter.value=side.value=search.value="";
      draw();
    }
    function expand() {
      const members = [...chosen];
      choose(actors.filter(a=>members.some(m=>a.side===m.side && a.digest===m.digest && a.pick===m.pick &&
        (a===m || (m.commander ? a.source_leader===m.source_uid :
          m.source_leader!=null && a.source_leader===m.source_leader && a.source_slot===m.source_slot)))));
    }
    bar.append(title,button("保存追踪组",async()=>install(await api("groups",null,{
      name:title.value,members:[...[...chosen].map(actorKey),...missing],spell:spell.hidden?"":spell.value,
      event:event.value,second:second.value,match:match.value}))),saved,
      button("载入组",()=>{
        const g=library[saved.value];
        if (!g) return;
        [event.value,spell.value,second.value,match.value]=groupFilter(g);
        const resolved=resolveGroup(actors,g.members);
        choose(resolved.selected,resolved.missing);
      }));
    actions.append(button("选中筛选结果",()=>choose(visible)),button("扩展为所属小队或所率部队",expand),
      button("清空",()=>{chosen.clear(); missing=[]; pin.checked=false; draw();}),event,second,match,spell,
      button("追踪 TSV",()=>exportRows("追踪",["来源","名字","试验","种子","结果","施法"],visible.flatMap(a=>
        a.trials.map(t=>[actorKey(a),a.name,t.attempt,t.seed,t.state,t.casts?.map(c=>c.name).join(", ")])))));
    spell.oninput=event.onchange=second.onchange=match.onchange=()=>update(visible);
    api("groups",null,{}).then(install).catch(e=>status(e.message));
    panel.append(bar,actions,output);
    return {panel,update};
  }
  return {researchLevels,fatigueSeries,nativeCount,scoredRows,warningTitle,chartReady,interval,economy,actorKey,star,validNation,resultLabel,winnerName,landLabel,outcomes,controlText,comparisonRows,aftermathText,godText,advanced,show,damage,index,tsv,happened,conditional,groups,download,logExport,groupFilter,resolveGroup,predicates};
})();
if (typeof module !== "undefined") module.exports = Metrics;
