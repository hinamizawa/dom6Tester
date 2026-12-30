"use strict";

// All views work on the selected batch or battle. No stored request is sent
// back to the runner, and strings from logs and archives are always text.
const Analysis = (() => {
  const sideName = {player: "我方", enemy: "敌方"};
  const states = {alive: "同省生还", retreated: "异省生还", dead: "阵亡", lost: "下落不明",
    unknown: "战后不明", held: "留守", unmatched: "开战未确认"};
  const dialog = id("analysis-dialog"), content = id("analysis-content");
  let revision = 0;
  id("close-analysis").onclick = () => dialog.close();

  function open(title) {
    id("analysis-title").textContent = title;
    content.textContent = "正在读取战报…";
    if (!dialog.open) dialog.showModal();
    return ++revision;
  }

  function button(text, action) {
    const node = element("button", text);
    node.type = "button";
    node.onclick = action;
    return node;
  }

  function tools(...controls) {
    const bar = element("div");
    bar.className = "bar analysis-tools";
    bar.append(...controls);
    return bar;
  }

  function note(text, warning = false) {
    const p = element("p", text);
    p.className = warning ? "analysis-alert" : "hint";
    return p;
  }

  function selector(label, choices) {
    const node = element("select");
    node.setAttribute("aria-label", label);
    options(node, choices);
    return node;
  }

  function searchBox(label) {
    const input = element("input");
    input.type = "search";
    input.placeholder = label;
    input.setAttribute("aria-label", label);
    return input;
  }

  function grid(headers, rows, extra = "") {
    const frame = element("div"), table = element("table"), head = table.createTHead().insertRow();
    frame.className = "analysis-scroll " + extra;
    frame.tabIndex = 0;
    frame.append(table);
    cells(head, headers, true);
    const body = table.createTBody();
    for (const values of rows) {
      const tr = body.insertRow();
      for (const value of values) {
        const td = tr.insertCell();
        if (value instanceof Node) td.append(value);
        else td.textContent = value ?? "—";
      }
    }
    return frame;
  }

  function typical(rows, side, key) {
    const values = rows.map(r => r.sides?.[r[side]]?.[key]);
    if (!values.length || !values.every(Number.isFinite)) return "—";
    return (values.reduce((sum, n) => sum + n, 0) / values.length).toFixed(2);
  }

  function config(entry) {
    const s = entry.settings;
    const gear = edit => (edit.items || []).flatMap((v,i) =>
      v === edit.original?.[i] || (!edit.original && !v) ? [] :
      [`格${i+1} ${edit.original ? (edit.original[i] || "空")+"→" : ""}${v || "空"}`]).join(" ");
    const scored = Metrics.scoredRows(entry.rows);
    const {player, enemy, third, control} = Metrics.outcomes(scored);
    const band = Metrics.interval(player,scored.length), cost=Metrics.economy(scored);
    const warnings = scored.filter(row => row.warnings?.length);
    const pair = key => ["player", "enemy"].map(side => typical(scored, side, key)).join(" / ");
    const fields = {
      "游戏": entry.game,
      "战斗类型": FortBattle.describe(s.fort_battle),
      "世界效果": globalThis.BattleEffects?.describe(s.world_options) ?? "旧方案",
      ...FortBattle.statistics(scored),
      "状态": ({complete:"已完成", partial:"未完成", running:"进行中", failed:"失败"})[entry.status],
      "计分 / 目标": entry.mode === "prebattle" ? "战前存档" : scored.length + " / " + entry.count,
      "尝试 / 有记录": entry.attempted + " / " + entry.completed,
      "未计分原因": entry.rows.filter(r=>r.score_issue).map(r=>"#"+r.attempt+" "+r.score_issue).join("\n") || "—",
      "我方胜 / 敌方胜 / 第三方胜": scored.length ? [player, enemy, third].join(" / ") : "—",
      "我方战斗胜率": scored.length ? percent.format(player / scored.length) : "—",
      "我方胜率 · Wilson 95%": band ? band.map(n=>percent.format(n)).join(" – ") : "—",
      "场均已计金币差 · 敌损减我损": cost ? cost.net.toFixed(2) : "—",
      "已计金币交换比 · 敌损 / 我损": cost?.ratio != null ? cost.ratio.toFixed(2) : "—",
      "敌方战斗胜率": scored.length ? percent.format(enemy / scored.length) : "—",
      "第三方战斗胜率": scored.length ? percent.format(third / scored.length) : "—",
      "战后省份控制": scored.length ? Metrics.controlText(control, scored.length, s.fort_battle) : "—",
      "撤退损失与神明": Metrics.aftermathText(entry.summary) || "—",
      "警告场次": warnings.length,
      "排除 / 未核实": entry.mode === "prebattle" ? "—" : entry.failures.length + " / " + (entry.rows.length - scored.length),
      "请求详细日志": s.journal ? "是" : "否",
      "场均首发": pair("starting_units"), "场均损失": pair("lost_units"), "场均将损": pair("lost_commanders"),
      "场均金币": pair("gold_loss"), "场均未估价": pair("unpriced_losses"),
      "进攻": sideName[s.attacker], "地形": id("terrain").querySelector("option[value='" + CSS.escape(s.terrain ?? "") + "']")?.textContent ?? s.terrain,
      "省防 / 神域": (s.pd ?? "—") + " / " + (s.conditions?.dominion_nation ? "#" + s.conditions.dominion_nation + " × " : "") + (s.dominion ?? "—"),
      "人口类型": s.conditions?.poptype ?? "默认",
      "天平 (乱、懒、寒、死、厄、枯)": ["turmoil","sloth","cold","death","misfortune","drain"].map(k=>s.conditions?.[k]??"—").join(" / "),
      "命令摘要": s.orders_hash || (s.ignored_orders ? "已回退" : s.use_orders===false ? "未使用" : "—"),
      "模组": (s.mods ?? []).join(" · ") || "—",
      "模组内容": s.signature?.mods?.map(([name,hash])=>name+" "+hash).join("\n") ?? "—",
      "追加回合摘要": s.additional_sources?.map(a=>a.hash).join("\n") || "—",
      "战前方案版本": entry.plan ? entry.plan.id+" v"+entry.plan.version+" "+entry.plan.sha256 : "—"
    };
    if(s._lab){
      const {ref,plan,modHashes}=s._lab;
      fields["世界效果"]="自建战场";
      fields["战场方案版本"]=ref ? ref.id+" v"+ref.version : "草稿";
      fields["模组内容"]=Object.entries(modHashes||{}).map(([m,h])=>m+" "+h).join("\n")||"—";
      fields["道系抽取"]=!plan.sides.some(a=>a.leaders.some(c=>c.paths===null))?"全部指定":plan.pathsMode==="trial"?"每场":"每批";
      fields["战场方案摘要"]=s._lab.digest;
      fields["独立军设置"]=({player:"A 进攻",enemy:"B 防守"})[plan.independent]||"无";
      for(const [index,army] of plan.sides.entries()){
        const heading="AB"[index];
        fields[heading+" 神术 / 祝福"]=JSON.stringify([army.divine,army.pretenderPaths,army.blesses]);
        army.leaders.forEach((c,i)=>{
          const label=heading+String(i+1).padStart(2,"0");
          fields[label+" 指挥官"]="#"+c.id+" · "+(c.paths?.join("/")||"自然")+" · "+c.pos.join(",");
          fields[label+" 脚本"]=c.script.join(" → ")+" / "+c.final+" / "+(c.target||0);
          fields[label+" 装备与宝石"]=JSON.stringify([c.gear,c.gems,!!c.conservative]);
          fields[label+" 小队"]=c.squads.map(u=>"#"+u.id+" × "+u.count+" · "+u.pos.join(",")+" · 命令 "+u.order+" / 目标 "+(u.target||0)+" / 阵型 "+(u.formation||0)).join("\n")||"—";
          const rolls=scored.map(row=>row.lab_roster?.find(u=>u.key===c.key)?.paths?.join("/")).filter(Boolean);
          fields[label+" 实抽道系"]=[...new Set(rolls)].join("\n")||"—";
          const layouts=scored.map(row=>{
            const leader=row.lab_roster?.find(u=>u.key===c.key);
            if(!leader?.layout)return "未核实";
            const groups=(leader.squads||[]).map(q=>"队"+(q.slot+1)+" ("+q.x+", "+q.y+") "+(q.stance===4?"护卫":"阵型 "+q.formation));
            return ["将 ("+leader.layout.x+", "+leader.layout.y+")",...groups].join(" · ");
          });
          fields[label+" 准备后编队"]=[...new Set(layouts)].join("\n")||"—";
        });
      }
    }
    for (const side of ["player", "enemy"]) {
      const name = sideName[side], army = s[side], picks = army.picks ?? [];
      const research = Object.values(Metrics.researchLevels(s,side)).map(v=>v??"—").join(" / ");
      if(s._lab) {
        fields[name+"国家"]=entry.nations[entry[side]] ?? entry[side];
        fields[name+"来源"]="自建战场 "+(side==="player"?"A":"B");
        fields[name+"科研"]=Metrics.nativeCount(entry.summary,side)?"原生独立军, 由游戏决定":
          research;
        continue;
      }
      fields[name+"开局回合摘要"] = s._arena_plan?.turn_hashes?.[side] || "—";
      fields[name+"回合摘要"] = (side==="enemy" ? s.enemy_turn_hash || (!s.separate_enemy ? s.turn_hash : null) : s.turn_hash) || "—";
      fields[name + "国家"] = (entry.nations[entry[side]] ?? entry[side]) + " · T" + (army.turn ?? "—");
      fields[name + "继承 (经验、伤病、英雄)"] = ["xp","health","hero"].map(k=>army.inherit?.[k]===false?"关":"开").join(" / ");
      fields[name + "换装同步当前生命值"] = army.gear_hp === true ? "开" : "关";
      fields[name + "来源"] = picks.map(p => {
        if(p.kind==="custom")return "自建军 · "+(p.groups?.length??0)+" 组";
        const phase = p.kind === "battle" ? (p.phase === "after" ? "战后" : "战前") + " " + p.seed : p.kind === "own" ? "现有" : p.kind === "observed" ? "当前已知" : "侦察";
        return `T${p.turn ?? "?"} 省 ${p.province} ${phase} · ${p.copy ?? "—"} · 文件 ${p.file_index ?? (side==="enemy" ? 1 : 0)} · ${p.rosterHash || "无摘要"}`;
      }).join("\n") || "—";
      fields[name+"侦察编队"] = picks.filter(p=>p.formation).map(p=>{
        const f=p.formation;
        return [`省 ${p.province} · v${f.version} · ${f.base} + ${f.extra}`,...(f.groups??[]).map(g=>
          `${g.row} / ${g.index+1} · 将 #${g.id} × ${g.count}${g.keepTroops?" 留兵":""} · `+
          g.troops.map(t=>`${t.line+1} 兵 #${t.id} × ${t.count}`).join("，"))].join("\n");
      }).join("\n") || "—";
      fields[name + "排除"] = picks.flatMap(p => (p.excluded ?? []).map(key => p.province + "/" + key)).join(" ") || "无";
      fields[name + "出战调整"] = picks.flatMap(p => [
        ...(p.adjustments ?? []).map(edit => "#" + edit.uid + (edit.deploy ? " 单独出战" : "") +
          (edit.items ? " 装备 " + gear(edit) : "")),
        ...(Array.isArray(p.deployTroops) ? p.deployTroops : []).map(key => "加派 " + key)
      ]).join("\n") || "无";
      fields[name + "神明"] = army.pretender ? "#" + army.pretender.uid + " " + gear(army.pretender) : "未单独加入";
      fields[name + "科研"] = Metrics.nativeCount(entry.summary, side) ?
        `原生独立军 ${Metrics.nativeCount(entry.summary, side)} 场, 由游戏决定` : research;
    }
    fields["敌方假设"] = JSON.stringify(s.enemy.assumptions ?? {});
    fields["警告原因"] = [...new Set(warnings.flatMap(r => r.warnings))].join("\n") || "无";
    fields["批次编号"] = entry.batch;
    return fields;
  }

  async function groupComparison(entries, panel) {
    const groups = await api("groups",null,{});
    if (!groups.length) { panel.textContent="先在关键单位中保存追踪组。"; return; }
    const choice=selector("追踪组",groups.map((g,i)=>[i,g.name])), output=element("div");
    panel.replaceChildren(tools(choice),note("每场按同一来源身份匹配。部分成员缺失时，未观察到目标事件的场次归入未知。"),output);
    const datasets=await Promise.allSettled(entries.map(e=>api("tracking",{batch:e.batch})));
    function draw() {
      const g=groups[Number(choice.value)], keys=new Set(g.members);
      const table = entries.map((entry,i)=>{
        const data=datasets[i].value, name=entry.name||entry.batch;
        if (!data) return [name,"无可用记录"];
        const {selected,missing}=Metrics.resolveGroup(data.actors,keys);
        const matched=keys.size-missing.length;
        const [yes,no,unknown]=Metrics.conditional(entry.rows,selected,...Metrics.groupFilter(g),missing.length);
        return [name,matched+" / "+keys.size,yes[1],yes[2],no[1],no[2],unknown[1]];
      });
      const [event,spell,second,match]=Metrics.groupFilter(g), names=Object.fromEntries(Metrics.predicates);
      output.replaceChildren(note("任一成员"+names[event]+(second?"且"+names[second]:"")+
        (spell?" · "+({id:"编号",exact:"完整名称",contains:"包含"}[match])+" "+spell:"")),
        grid(["批次","匹配成员","发生","胜率","未发生","胜率","未知"],table));
    }
    choice.onchange=draw;
    draw();
  }

  async function lossComparison(entries,panel) {
    panel.textContent="正在核对各批次战损…";
    const sets=await Promise.allSettled(entries.map(e=>api("tracking",{batch:e.batch})));
    const rows=new Map(), labels=entries.map(e=>e.name||e.batch);
    const coverage=sets.map((result,i)=>{
      const data=result.value;
      if (!data) return labels[i]+" 无可用战损";
      for (const g of data.loss_groups||[]) {
        const key=[g.side,g.kind,g.leader].join("/");
        if (!rows.has(key)) rows.set(key,{name:`${sideName[g.side]} · ${g.name||""} #${g.kind} · ${g.leader?"指挥官":"士兵"}`,groups:[]});
        rows.get(key).groups[i]=g;
      }
      return labels[i]+" "+data.loss_coverage+"/"+entries[i].scored+" 场";
    });
    const search=searchBox("阵营、兵种、编号或身份"), batch=selector("排序批次",labels.map((v,i)=>[i,v]));
    const sort=selector("战损排序",[["lost","累计损失"],["rate","损失率"],["gold","已计金币"],["unpriced","未计价损失"],["wiped","全损场次"]]);
    const down=element("input"), direction=element("label"), body=element("div");
    down.type="checkbox"; down.checked=true; direction.append(down," 降序");
    function draw() {
      const value=r=>{
        const g=r.groups[batch.value];
        return sort.value==="rate" && g ? g.lost/g.start : g?.[sort.value];
      };
      const visible=[...rows.values()].filter(r=>r.name.toLowerCase().includes(search.value.trim().toLowerCase()));
      visible.sort((a,b)=>{const l=value(a),r=value(b);return l==null?Number(r!=null):r==null?-1:(l-r)*(down.checked?-1:1);});
      const headers=["阵营 · 兵种 · 身份",...labels];
      const table=visible.map(r=>[r.name,...entries.map((_,i)=>{
        const g=r.groups[i];
        return g ? `损失 ${g.lost}/${g.start} (${percent.format(g.lost/g.start)})\n全损 ${g.wiped}/${g.trials} 场\n${g.gold} 金 · 已计价 ${g.lost-g.unpriced}/${g.lost}` : "—";
      })]);
      body.replaceChildren(Metrics.download("兵种战损比较",headers,table),grid(headers,table,"cost-comparison"));
    }
    search.oninput=batch.onchange=sort.onchange=down.onchange=draw;
    panel.replaceChildren(note("可读战损 · "+coverage.join("，")+"。各格按该兵种有记录的场次累计，— 表示缺少记录。"),
      tools(search,batch,sort,direction),body);
    draw();
  }

  async function compare(batches) {
    const ticket = open("比较战斗配置");
    const results = await Promise.allSettled(batches.map(batch => api("test-batch", {batch})));
    if (ticket !== revision || !dialog.open) return;
    content.replaceChildren(note("每列单独统计. 损失和金币按我方 / 敌方排列, 总损失含指挥官, 省防另计. 黄色表示各列不同. 有警告的有效战果计入胜率."));
    const values = [], headings = ["配置"], entries=[];
    for (const [i, result] of results.entries()) {
      try {
        if (result.status !== "fulfilled") throw result.reason;
        values.push(config(result.value));
        entries.push(result.value);
        headings.push(result.value.name || batches[i]);
      } catch (error) { content.append(note(batches[i] + " · " + error.message, true)); }
    }
    if (!values.length) return;
    const rows = Metrics.comparisonRows(values);
    const frame = grid(headings, rows, "compare-grid");
    frame.firstChild.style.minWidth = (120 + values.length * 242) + "px";
    const differences = element("input"), label = element("label");
    differences.type = "checkbox";
    label.className = "bar";
    label.append(differences, " 只看差异");
    const body = frame.firstChild.tBodies[0];
    for (const [i, row] of rows.entries()) body.rows[i].classList.toggle("variant", new Set(row.slice(1)).size > 1);
    differences.onchange = () => {
      for (const row of body.rows) row.hidden = differences.checked && !row.classList.contains("variant");
    };
    const changes=rows.filter(([key,...values])=>/摘要|模组|来源|编队|出战调整|方案版本/.test(key)&&new Set(values).size>1).map(r=>r[0]);
    if (changes.length) content.append(note("输入或记录覆盖有差异 · "+changes.join("、"),true));
    const panel=element("div");
    function inspect(render) {
      const target=element("div");
      panel.replaceChildren(target);
      render(entries,target).catch(e=>{target.textContent=e.message;});
    }
    content.append(tools(label,button("布阵与命令对比",()=>inspect(OrderComparison.compare)),
      button("比较指挥官伤亡",()=>inspect(OrderComparison.casualties)),
      button("跨批比较追踪组",()=>inspect(groupComparison)),button("比较兵种战损",()=>inspect(lossComparison))),
      panel, frame, note("科研顺序为 " + Object.values(schools).join(" / ") +
      ". 请核对来源、阵营、警告和完成场数. 旧批次中未记录的值显示 —. 同时改变多个条件时不能把结果差异归因于其中一项."));
  }

  function cause(row) {
    const d = row.death;
    if (!d) return "—";
    return (d.evidence_kind === "context" ? "推定 · " : "") + (causeLabels[d.cause] ?? d.cause) +
      (d.source ? " · " + d.source : "") + " · L" + d.line;
  }

  function matchText(stats) {
    return stats ? stats.matched + "/" + stats.ordered : "—";
  }

  async function track(batch, rows, nations, itemNames) {
    const ticket = open("关键单位 · 逐场追踪");
    let data;
    try { data = await api("tracking", batch ? {batch} : {}); }
    catch (error) { if (ticket === revision) content.textContent = error.message; return; }
    if (ticket !== revision || !dialog.open) return;
    const byGame = new Map([...rows].sort((a,b) => a.attempt - b.attempt).map((r,i) => [r.game, [r,i+1]]));
    const actors = data.actors, chosen = new Set();
    const search = searchBox("姓名、兵种编号或来源 ID"), filter = selector("身份", [["commander","指挥官"],["troop","士兵"],["","全部"]]);
    const side = selector("阵营", [["","双方"],["player","我方"],["enemy","敌方"]]);
    const pin = element("input"), label = element("label"), body = element("div"), details = element("div");
    pin.type = "checkbox";
    label.className = "bar";
    label.append(pin, " 只看已选");
    content.replaceChildren(note(`本批 ${data.total} 场. 生还率以战后去向明确的参战场次为分母, 包含撤出生还. 未核对上开战身份的单位与参战后去向不明的单位分列. 缺少身份的估计兵、省防和坐骑不单独追踪.`));
    if (data.warnings.length) content.append(note(`${data.warnings.length} 场缺少可用追踪. ${data.warnings[0]}`, true));
    const groups = Metrics.groups({actors, rows, chosen, draw, pin, filter, side, search});
    content.append(tools(search, filter, side, label), groups.panel, body, details);
    if (data.loss_groups?.length) {
      const losses=element("details");
      losses.append(element("summary","按兵种和身份汇总战损"),
        grid(["阵营","兵种","身份","有记录场次","开战总数","损失","全损场次","已计金币","未计价损失"],
          data.loss_groups.map(g=>[sideName[g.side],(g.name||"")+" #"+g.kind,g.leader?"指挥官":"士兵",
            g.trials,g.start,g.lost,g.wiped,g.gold,g.unpriced])));
      content.insertBefore(losses,body);
    }
    function show(actor) {
      const trials = actor.trials.map(t => {
        const pair = byGame.get(t.game);
        const link = pair && t.index != null ? button("试验 " + t.attempt, async () => {
          dialog.close();
          await showBattle(pair[0], nations, pair[1], itemNames, batch);
          if (activeBattle?.result !== pair[0] || !activeBattle.data || id("view-timeline").disabled) return;
          await selectBattleView(true);
          id("unit-choice").value = String(t.index);
          await showUnitEvents(0);
        }) : "试验 " + t.attempt;
        return [link, t.seed, "#" + t.uid, states[t.state], matchText(t.matches),
          t.casts?.map(c => c.name).join(" · ") || "—", cause(t), t.warned ? "有" : "无"];
      });
      details.replaceChildren(element("h3", `${actor.name} · 来源 #${actor.source_uid} · 省 ${actor.province} · ${actor.digest.slice(0,12)}`),
        grid(["试验","种子","局内 ID","结果","脚本吻合","实放法术","死因记录","警告"], trials, "tracked-trials"));
      details.scrollIntoView({block:"nearest"});
    }
    function draw() {
      const q = search.value.trim().toLowerCase();
      const visible = actors.filter(a => (!side.value || a.side === side.value) && (!pin.checked || chosen.has(a)) &&
        (!filter.value || a.commander === (filter.value === "commander")) &&
        (!q || [String(a.source_uid), String(a.type_id)].includes(q) || a.name.toLowerCase().includes(q)));
      groups.update(visible);
      const stats = visible.map(a => {
        const box = element("input");
        box.type = "checkbox";
        box.checked = chosen.has(a);
        box.setAttribute("aria-label", a.name + " #" + a.source_uid);
        box.onchange = () => {
          if (box.checked) chosen.add(a);
          else chosen.delete(a);
          draw();
        };
        const count = state => a.trials.filter(t => t.state === state).length;
        const alive = count("alive"), back = count("retreated"), dead = count("dead"), known = alive + back + dead;
        const fought = a.trials.filter(t => t.index != null);
        const casts = fought.reduce((n,t) => n + t.casts.length, 0);
        const scripted = fought.filter(t => t.matches);
        const matches = scripted.reduce((n,t) => n + t.matches.matched, 0);
        const orders = scripted.reduce((n,t) => n + t.matches.ordered, 0);
        return [box, button(a.name + " #" + a.source_uid, () => show(a)), sideName[a.side],
          window.FieldGuide?.link("unit",a.type_id,"#"+a.type_id) ?? a.type_id,
          fought.length, count("held"), alive, back, dead, fought.length - known, count("unmatched"), data.total - a.trials.length,
          known ? percent.format((alive + back) / known) : "—", casts, orders ? matches + "/" + orders : "—"];
      });
      body.replaceChildren(note(`显示 ${visible.length} / ${actors.length} 人. 点姓名查看逐场施法、阵亡记录和日志. 脚本吻合为开局按顺序匹配的施法次数 / 指定次数.`),
        grid(["选","姓名 / 来源 ID","阵营","兵种","参战","留守","在场","撤出","阵亡","去向不明","未匹配","缺记录","生还率","施法","脚本吻合"], stats));
      details.replaceChildren();
    }
    search.oninput = filter.onchange = side.onchange = pin.onchange = draw;
    draw();
  }

  function combat(battle) {
    if (!battle?.data) return;
    const {combat: report, journal, participants, unlinked, analysis_warning} = battle.data;
    const panel = id("combat-details");
    id("loss-details").hidden = id("timeline-details").hidden = true;
    panel.hidden = false;
    for (const key of ["view-losses","view-timeline","view-combat"])
      id(key).setAttribute("aria-pressed", String(key === "view-combat"));
    const view = selector("分析类别", [["casts","施法与落点"],["scripts","脚本与击杀"],["attacks","攻防与伤害"],
      ["sources","伤害来源"],["efficiency","法术贡献与效率"],["attempts","准备与中断"],["accuracy","魔抗与偏靶"],
      ["network","共鸣分摊"],["summons","召唤归因估计"],
      ["circles","法阵与疲劳"],["deaths","死亡记录"],["hp","双方生命变化"],["log","主机原文"],
      ["rolls","命中与魔抗"],["journal","详细战斗日志"]]);
    const input = searchBox("单位、法术、武器或日志原文"), result = element("div");
    const level = selector("详细程度", [["0","全部层级"],...["1","2","3","4"].map(n => [n,"层级 " + n])]);
    const unit = searchBox("局内 ID");
    unit.type = "number";
    unit.min = 0;
    input.maxLength = 256;
    let ticket = 0;
    const unavailable = battle.result.available_log === false;
    const fmt = xy => xy ? xy.join(", ") : "—";
    const name = index => participants[index]?.name ?? "归属未知";
    const nation = u => battle.nations[u?.nation] ?? u?.nation ?? "—";
    const lineRef = line => unavailable || !report ? line : button("L" + line, () => {
      input.value = "";
      view.value = "log";
      draw(Math.max(0, line - report.first - 2), line);
    });
    const journalRef = line => button("J" + line, () => {
      input.value = unit.value = "";
      level.value = "0";
      view.value = "journal";
      draw(Math.max(0, line - 3), line);
    });
    function evidenceCell(evidence, link) {
      const cell = element("div");
      for (const [line, text] of evidence) cell.append(link(line), " " + text, element("br"));
      return cell.childNodes.length ? cell : "—";
    }
    async function draw(offset = 0, highlight = null) {
      const token = ++ticket;
      const q = input.value.trim().toLowerCase();
      const detailed = view.value === "journal";
      level.hidden = unit.hidden = !detailed || !journal;
      result.replaceChildren();
      if (Metrics.advanced.has(view.value)) {
        if (!journal && view.value !== "network") return result.append(note("本场没有已核对的详细日志, 可查看普通主机记录。", true));
        try {
          const data = await (battle.metrics ??= api("battle-metrics",battleRef(battle.result,battle.batch)));
          if (ticket === token && activeBattle === battle) Metrics.show(result,view.value,data,battle,q,lineRef);
        } catch (error) { if (ticket === token) result.textContent = error.message; }
        return;
      }
      function section(label, headers, rows) {
        const filtered = rows.filter(r => !q || r.some(x => String(x?.textContent ?? x ?? "").toLowerCase().includes(q)));
        result.append(element("h3", label + " · " + filtered.length));
        if (filtered.length) result.append(Metrics.download(label, headers, filtered), grid(headers, filtered));
        else result.append(note(q ? "无匹配记录" : "无可用记录"));
      }
      if (detailed || view.value === "rolls") {
        if (!journal) return result.append(note("本场未采集到可核对的详细日志. 可查阅普通主机记录, 或在下次自动结算时勾选采集详细战斗日志.", true));
        if (journal.truncated) result.append(note("日志可能已滚动, 统计仅覆盖保留片段.", true));
        if (!detailed) {
          result.append(note(`${journal.count} 条记录. 仅统计明确命中、未中和魔抗结果. 伤害取命中行的数值, 不重复累加掷骰行, 不等于净扣血. 同国伤害只计双方身份可核对的不同单位. 点编号查看原文.`));
          const show = uid => {
            input.value = "";
            unit.value = uid;
            level.value = "0";
            view.value = "journal";
            draw();
          };
          section("单位记录", ["局内 ID","国家","单位","命中","未中","造成伤害","同国伤害","承受伤害","致命命中","抵抗","未抵抗"],
            journal.units.slice().sort((a,b) => (b.damage ?? 0) - (a.damage ?? 0)).map(u =>
              [u.uid < 0 ? "—" : button("#" + u.uid, () => show(u.uid)),nation(participants[u.unit]),name(u.unit),
                ...["hits","missed","damage","friendly","received","lethal","resisted","failed"].map(k => u[k] ?? 0)]));
          return;
        }
      }
      if (view.value === "log" || detailed) {
        if (!detailed && unavailable) return result.append(note("原始日志缺失", true));
        result.textContent = "正在核对日志…";
        try {
          const params = {...battleRef(battle.result, battle.batch), q, offset};
          if (detailed) Object.assign(params, {level:level.value, uid:unit.value});
          const response = await api(detailed ? "battle-journal" : "battle-search", params);
          if (ticket !== token || activeBattle !== battle) return;
          const previous = button("上一页", () => draw(Math.max(0, offset - 150)));
          const next = button("下一页", () => draw(offset + 150));
          previous.disabled = offset === 0;
          next.disabled = offset + response.lines.length >= response.total;
          const rows = grid(detailed ? ["条目","层级","来源 ID","目标 ID","详细原文"] : ["行号","主机原文"], response.lines, "combat-log");
          if (highlight) {
            const i = response.lines.findIndex(r => r[0] === highlight);
            if (i >= 0) rows.firstChild.tBodies[0].rows[i].classList.add("selected");
          }
          const download = Metrics.logExport(detailed, params, response.total);
          result.replaceChildren(tools(previous,next,download,element("span", `${response.total ? offset + 1 : 0}–${offset + response.lines.length} / ${response.total} 行`)), rows);
          if (detailed && journal.truncated) result.prepend(note("日志可能已滚动, 仅显示保留片段.", true));
        } catch (error) { if (token === ticket) result.textContent = error.message; }
        return;
      }
      if (!report) return result.append(note("该历史战报缺少分析资料, 可查看单位日志或检索原文.", true));
      const {casts, damage, fatigue} = report;
      if (view.value === "casts") {
        const counted = new Map();
        for (const c of casts) counted.set(c.name, (counted.get(c.name) ?? 0) + 1);
        const impacts = report.impacts;
        const check = battle.data.cast_check;
        if (check) result.append(note(`按施法者编号与法术名交叉核对 · 主机归属明确 ${check.ordinary} 次, 详细记录 ${check.detailed} 次, 吻合 ${check.matched} 次.`));
        result.append(note(`实放 ${casts.length} 次, 施法者未确认 ${casts.filter(c => c.unit == null).length} 次. ${impacts.length} 次有相邻落点, 其中 ${impacts.filter(i => i.offset).length} 次偏离目标格. 偏移不等于未命中.`));
        result.append(note([...counted].map(([spell,n]) => spell + " × " + n).join(" · ")));
        section("施法", ["行号","约第几轮","国家","施法者","法术","目标格","落点"], casts.map(c =>
          [lineRef(c.line), c.round, nation(participants[c.unit]), name(c.unit), c.name + " #" + c.spell, fmt(c.target), fmt(c.landing)]));
      } else if (view.value === "scripts") {
        result.append(note("开局施法按编号和顺序与回放脚本对照. 自由施法占一格, 等待不占施法位置. 跳过的命令或 AI 恰好施放同名法术会影响估算. 击杀取两次可核对的计数之差."));
        section("指挥官", ["国家","单位","回放五格","实放顺序与原文","指定格吻合","入阵法术","击杀","阵亡原文"], participants.filter(u => u.commander).map(u => {
          const castList=element("div");
          for (const c of u.casts??[]) castList.append(element("span",c.name+" "),lineRef(c.line),element("br"));
          const roles=[...new Set((u.casts??[]).map(c=>c.name).filter(n=>/^(communion|sabbath|chorus) (master|slave)$/i.test(n)))];
          return [nation(u), u.name + " #" + u.uid, u.script?.map(s => s.name ?? (s.id ? "#" + s.id : s.marker === 0 ? "自由施法" : "—")).join(" → "),
            castList.childElementCount ? castList : "—", matchText(u.matches), roles.join("、")||"—", u.kills,
            u.death?.line ? lineRef(u.death.line) : "—"];
        }));
      } else if (view.value === "attacks") {
        section("近战出手", ["武器","次数"], Object.entries(report.weapons).sort((a,b) => b[1]-a[1]));
        section("发射记录", ["射手","次数"], Object.entries(report.shots).sort((a,b) => b[1]-a[1]));
        section("明确伤害行", ["行号","类型","目标","记录值"], damage.map(d => [lineRef(d.line),d.kind,d.target,d.amount]));
        result.append(note("出手次数不代表命中. 普通 Windows 日志没有完整伤害、友伤或魔抗检定, 不用法术参数推算实际扣血."));
      } else if (view.value === "circles") {
        section("入阵法术", ["行号","约第几轮","国家","施法者","法术"], casts.filter(c =>
          Strategy.roles({script:{slots:[{id:c.spell}]}}).size).map(c => [lineRef(c.line),c.round,nation(participants[c.unit]),name(c.unit),c.name]));
        section("疲劳记录", ["行号","单位","新增","结算后"], fatigue.map(f => [lineRef(f.line),f.name,f.amount,f.total]));
        result.append(note("本表显示已施放的法术. 自动入阵、离阵和未记录的分摊关系无法从施法次数确定."));
      } else if (view.value === "hp") {
        section("双方总生命记录", ["行号","轮次","引擎侧","当前","上限"], report.hp.map(r =>
          [lineRef(r.line),r.round,r.side === "left" ? "左" : "右",r.hp,r.max]));
        result.append(note("召唤、撤退和治疗均可能改变总生命. 左右按日志原始标签显示."));
      } else {
        let deaths;
        if (!unavailable) {
          try {
            const data = await (battle.metrics ??= api("battle-metrics",battleRef(battle.result,battle.batch)));
            if (ticket !== token || activeBattle !== battle) return;
            deaths = data.deaths;
          } catch (error) {
            if (ticket !== token || activeBattle !== battle) return;
            result.append(note("无法核对原文, 显示原有死亡记录 · " + error.message, true));
          }
        }
        if (deaths) {
          const people = new Map(), labels = {confirmed:"明确记录", inferred:"推定", unknown:"未确认"};
          for (const p of participants) people.set(p.uid, people.has(p.uid) ? null : p);
          const evidenceRows = list => list.map(d => {
            const u = people.get(d.uid);
            const phase = d.phase === "battle" ? "战斗中" : d.phase === "battle_aftermath" ? "胜负判定后" : "—";
            return [labels[d.status],phase,d.round,nation(u),(u?.name ?? "身份未核实") + " #" + d.uid,
              causeLabels[d.reason] ?? d.reason,evidenceCell(d.host,lineRef),evidenceCell(d.journal,journalRef)];
          });
          const headers = ["判定","阶段","约第几轮","国家","单位","依据","主机原文","详细日志"];
          section("开战名单中的死亡与致命命中", headers, evidenceRows(deaths.filter(d => people.get(d.uid)?.starting)));
          const other = deaths.filter(d => !people.get(d.uid)?.starting);
          if (other.length) section("其余记录 (含召唤、战场物件与未确认身份)", headers, evidenceRows(other));
          result.append(note("L 为主机原文, J 为详细日志。推定仅表示上下文吻合, 不将最后一次伤害直接认定为死因。"));
        } else {
          section("可关联死亡", ["行号","约第几轮","国家","单位","归因","证据"], participants.filter(u => u.death).map(u =>
            [lineRef(u.death.line),u.death.round,nation(u),u.name + " #" + u.uid,cause(u),u.death.evidence]));
        }
        const later = (battle.result.pretender_outcomes ?? []).filter(g => g.death_phase === "strategic_turn" && g.strategic_death);
        if (later.length) section("战略回合中的神明死亡", ["国家","神明","主机行","原文"], later.map(g =>
          [nation(g),g.name + " #" + g.uid,g.strategic_death.line,g.strategic_death.evidence]));
        result.append(note("含战斗中出现的单位. 缺少死亡行时不能据此认定生还. 请结合战损和个人追踪核对."));
      }
    }
    if (!report) view.value = journal ? "rolls" : "log";
    panel.replaceChildren(tools(view,input,level,unit), note(`种子 ${battle.result.seed} · 仅分析匹配本场的日志. 未能完整关联的事件 ${unlinked ?? "—"} 条. 点行号查看上下文.`),result);
    if (analysis_warning) panel.prepend(note(analysis_warning, true));
    let pending;
    view.onchange = () => { clearTimeout(pending); input.value = unit.value = ""; level.value = "0"; draw(); };
    level.onchange = () => draw();
    input.oninput = unit.oninput = () => { clearTimeout(pending); ++ticket; pending = setTimeout(() => draw(), 180); };
    draw();
  }

  return {track, compare, combat};
})();
