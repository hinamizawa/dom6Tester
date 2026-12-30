"use strict";

(() => {
  const dialog = id("turn-library"), rows = id("library-rows"), all = id("library-all");
  const search = id("library-search"), game = id("library-game"), nation = id("library-nation");
  const favorites = id("library-favorites"), target = id("library-side"), input = id("library-import-path");
  const state = {ready: "可载入", research: "科研和战报", stored: "仅归档", damaged: "校验异常"};
  const display = {638: "6.37", 640: "6.39", 641: "6.40"};
  const order = {key: "turn", descending: true};
  const collator = new Intl.Collator("zh-CN", {numeric: true});
  const selected = new Set();
  let entries = [], visible = [], focused, archiveRoot, busy = false;

  function report(text, error = false) {
    id("library-status").textContent = text;
    id("library-status").classList.toggle("error", error);
  }

  async function perform(callback) {
    if (busy) return;
    busy = true;
    dialog.setAttribute("aria-busy", "true");
    const controls = [dialog.querySelector("header"), ...id("turn-panel").children].filter(section => section !== id("library-status"));
    const previous = document.activeElement;
    for (const section of controls) section.inert = true;
    report("");
    try {
      await callback();
    } catch (error) {
      report(error.message, true);
    } finally {
      busy = false;
      dialog.removeAttribute("aria-busy");
      for (const section of controls) section.inert = false;
      if (dialog.open && !researchDialog.open && previous?.isConnected) previous.focus({preventScroll: true});
    }
  }

  function loadable(entry) {
    return ["ready", "research"].includes(entry.status);
  }

  function turnLabel(entry) {
    return (entry.turn == null ? "—" : "T" + entry.turn) +
      (entry.revisions > 1 ? ` · 版本 ${entry.revision}/${entry.revisions}` : "");
  }

  function country(entry) {
    return entry.nation == null ? "—" : `${entry.nation_name} #${entry.nation}`;
  }

  const previewTurn = element("button", "以临时副本查看");
  previewTurn.type = "button";
  id("library-battles").after(previewTurn);
  previewTurn.onclick = () => perform(async () => {
    if (!globalThis.Studio?.viewTurn) throw new Error("临时查看工具未载入");
    await Studio.viewTurn(focused.id);
  });

  function detail(entry) {
    focused = entry;
    id("library-detail").hidden = !entry;
    if (!entry) return;
    id("library-heading").textContent = [entry.game, entry.nation_name, turnLabel(entry)].join(" · ");
    previewTurn.disabled = entry.status !== "ready";
    id("library-battles").disabled = !loadable(entry);
    const fields = id("library-fields"), identity = id("library-identity");
    fields.replaceChildren();
    identity.replaceChildren();
    function field(title, text, target = fields) {
      if (text) target.append(element("dt", title), element("dd", text));
    }
    field("原文件", entry.filename);
    field("其他名称", entry.aliases?.join("、"));
    field("首次归档", new Date(entry.captured).toLocaleString("zh-CN"));
    field("文件格式", [display[entry.version], entry.version].filter(v => v != null).join(" · ") || "未知");
    field("大小", number.format(entry.size) + " 字节");
    field("地图", entry.maps?.join("、"));
    field("Mod 顺序", entry.mods?.join(" → "));
    field("来源", entry.original, identity);
    field("备份", entry.path, identity);
    field("SHA-256", entry.sha256, identity);
    id("library-warning").textContent = entry.warning;
    id("library-favorite").checked = entry.favorite;
    id("library-note").value = entry.note;
  }

  const battles = id("turn-battles"), view = id("turn-battles-view"), filter = id("turn-battles-search");
  const list = id("turn-battles-list"), note = id("turn-battles-status");
  let reading = 0, history, mapSource;

  function gemText(values) {
    return Object.entries(values ?? {}).filter(([,v]) => v).map(([k,v]) =>
      (k === "B" ? "血奴" : k) + (v > 0 ? "+" : "") + v).join(" ") || "0";
  }

  function movements(costs) {
    const amount = counts => gemText(counts).replaceAll("+", "");
    return "可比携带量减少 " + amount(costs.decreased) + " · 增加 " + amount(costs.gained) +
      " · 净变化 " + gemText(costs.net) + " · 阵亡者战前携带 " + amount(costs.fallen) +
      " · 装备同类增减 " + costs.matched_items + " 对，去向未配对 " + costs.unresolved_items +
      " 件，新增未配对 " + costs.acquired_items + " 件";
  }

  function inventory(row, roles=[["attacker","攻"], ["defender","守"]]) {
    const box = element("details");
    box.className = "battle-inventory";
    box.append(element("summary", "本场资源 · 携带量与装备"));
    box.addEventListener("toggle", () => {
      if (!box.open || box.children.length > 1) return;
      box.append(element("small", "净变化只比较同一人的两次库存。阵亡者的战前携带量单列，两者都不能直接当作施法消耗。"));
      for (const [role, label] of roles) {
        const side = row.ledger?.[role];
        box.append(element("strong", label + " · #" + row[role]));
        if (!side) {
          box.append(element("p", "无法确认携带者"));
          continue;
        }
        box.append(element("small", "视角 #" + side.observer + (side.source ? " · " + side.source.slice(0, 8) : "") +
          (side.national ? " · 核对本国回合" : " · 本国后续名册不可用，仅核对可见的后续参战记录")));
        const units = element("details");
        units.append(element("summary", "核对参战单位 ID · 不重复计算坐骑"));
        const labels = {unknown:"后续不明", present:"本省", elsewhere:"其他省份", lost:"战损", next:"下次参战"};
        for (const [state, ids] of Object.entries(side.members ?? {}))
          units.append(element("div", labels[state] + " (" + ids.length + ") · " + ids.join(", ")));
        if (units.children.length > 1) box.append(units);
        if (side.differences?.length) {
          const diff = element("details");
          diff.append(element("summary", "名册差异 " + side.differences.length + " 组 · 不追加计入战损"),
            element("small", "比较战报与下场战前或回合末的同一单位。变形、撤退和缺少记录都可能影响核对。"));
          for (const d of side.differences) diff.append(element("div",
            "#" + d.kind + (d.commander ? " 将" : " 兵") + " · 战前 " + d.start + "，识别 " + d.seen +
            " · 战报幸存 " + d.end + "，后续找到 " + d.found + "，待核 " + d.uncertain));
          box.append(diff);
        }
        const known = side.carriers.filter(c => c.delta).length;
        const lost = side.carriers.filter(c => c.state === "lost").length;
        box.append(element("p", "指挥官已核对 " + (known + lost) + " / " + side.expected +
          (side.partial ? " · 记录不完整，未核实 " + side.unknown + " 人" : "") +
          (known ? " · 可比 " + known + " 人" : " · 无可比库存") +
          (lost ? " · 阵亡 " + lost + " 人" : "")));
        if (side.costs && (known || lost)) box.append(element("p", movements(side.costs)));
        const people = element("details");
        people.append(element("summary", "指挥官与装备去向"));
        for (const c of side.carriers) {
          const end = {lost:"战损，战前携带 ", next:"至下场战前 ", final:"至本国回合 ", unknown:"后续记录不明"}[c.state];
          people.append(element("div", "#" + c.uid + " " + c.name + " · 兵种 " + c.kind + " · " +
            end + (c.state === "unknown" ? "" : gemText(c.delta ?? c.carried))));
        }
        for (const item of side.items) {
          const line = element("div"), link = element("button", "装备 #" + item.id);
          link.type = "button";
          link.onclick = () => globalThis.FieldGuide?.open("item", item.id);
          line.append(link, " 减少 " + (item.lost.join(", ") || "—") + " · 获得 " + (item.gained.join(", ") || "—") +
            " · 可能回收 " + item.matched);
          if (side.partial && item.lost.length > item.matched) line.append(" · 其余去向不明");
          people.append(line);
        }
        if (side.carriers.length) box.append(people);
      }
    });
    return box;
  }

  globalThis.BattleCosts = {
    detail(result, ledger) {
      const roles = ["player","enemy"].map(role => [role, armies[role].label]);
      return inventory({...result, ledger:{player:ledger[result.player],enemy:ledger[result.enemy]}}, roles);
    },
    summary(target, costs) {
      target.replaceChildren();
      target.hidden = !costs || !Object.keys(costs).length;
      if (target.hidden) return;
      const block = element("details");
      block.className = "battle-inventory";
      block.append(element("summary", "双方资源 · 仅按携带量核对完整的场次计算平均值"),
        element("small", "同类装备的增减可能来自回收或转交，携带量变化不能直接当作施法消耗。"));
      for (const [role, side] of Object.entries(costs)) {
        block.append(element("p", armies[role].label + " · 完整 " + side.complete + " 场，部分 " + side.partial +
          " 场，缺失 " + side.missing + " 场" + (side.complete ? " · 场均 " + movements(side.average) : "")));
      }
      target.append(block);
    }
  };

  function transfer(row) {
    const bar = element("div"), role = element("select"), phase = element("select");
    bar.className = "bar battle-transfer";
    role.setAttribute("aria-label", "战报一方");
    phase.setAttribute("aria-label", "兵力时间");
    options(role, [["attacker", "进攻方"], ["defender", "防守方"]]);
    options(phase, [["before", "战前"], ["after", "战后"]]);
    bar.append(role, phase);
    for (const key of ["player", "enemy"]) {
      const add = element("button", "加入" + armies[key].label);
      add.type = "button";
      add.onclick = async () => {
        const libraryId = view.value, side = role.value, moment = phase.value;
        const request = reading;
        const active = () => battles.open && request === reading && libraryId === view.value && bar.isConnected;
        bar.inert = true;
        const progress = text => { if (active()) note.textContent = text; };
        try {
          if (!turns[key]) {
            const [source] = await inspectHistory([{libraryId}], progress);
            if (!active() || turns[key]) return;
            if (!source || source.map_error) throw new Error(source?.map_error ?? "无法读取该回合");
            if (!await replaceHistory(key, {libraryId}, source)) return;
          } else if (![turns[key],...historyTurns[key]].some(t => t.turn_hash === libraryId)) {
            await appendHistory(key, [{libraryId}], progress, active);
          }
          if (!active()) return;
          const source = [turns[key],...historyTurns[key]].find(t => t.turn_hash === libraryId);
          const matches = source?.reports[row.province]?.filter(r => r.copy === side && r.seq === row.seq &&
            r.seed === row.seed && r.attacker === row.attacker && r.defender === row.defender);
          if (matches?.length !== 1 || !battles.open || libraryId !== view.value)
            throw new Error("未找到该视角下相符的可复制记录。");
          const candidate = {...matches[0], title:"档案战报 " + (row.seq+1) + " · " + source.filename +
            " · " + libraryId.slice(0, 8)};
          progress("正在核对部队名单…");
          await addPick(key, candidate, source, moment, active);
          if (!active()) return;
          battles.close();
          dialog.close();
        } catch (error) { progress(error.message); }
        finally { bar.inert = false; }
      };
      bar.append(add);
    }
    return bar;
  }

  // The archive preview owns its raster. Neither research timeline changes.
  async function showBattleMap(row,libraryId) {
    const preview=element("dialog"), header=element("div"), close=element("button","关闭");
    preview.className="archive-map";
    header.className="bar";
    header.append(element("strong","历史战场 · 省 "+row.province),close);
    const message=element("p","正在核对回合与地图…");
    preview.append(header,message);
    close.onclick=()=>preview.close();
    let worker,zoom=1;
    preview.onclose=()=>{
      worker?.terminate();
      preview.remove();
    };
    document.body.append(preview);
    preview.showModal();
    try {
      const source=await api("archive",null,{libraryId,keep:keepIds()});
      if (!preview.open) return;
      if (source.turn_hash!==libraryId) throw Error("战报与归档回合不一致.");
      if (source.map_error) throw Error(source.map_error);
      const {map,x,y,title}=await locateProvince(row.province,source);
      if (!preview.open) return;
      const land=source.provinces[row.province];
      message.textContent=[title,land?.name,"T"+source.turn,source.filename,libraryId.slice(0,8),
        "种子 "+row.seed,"仅查看 · 不改变双方选择"].filter(Boolean).join(" · ");
      map.land=Atlas.landFor(map,source,false);
      const raster=element("canvas"), display=element("canvas");
      raster.width=map.width; raster.height=map.height;
      Atlas.paint(map,raster.getContext("2d"),false);
      display.width=1120; display.height=660;
      display.setAttribute("aria-label","历史地图 · 省 "+row.province);
      const ctx=display.getContext("2d"), {width:w,height:h}=display;
      function redraw(level) {
        zoom=level;
        for (const button of header.querySelectorAll("[data-zoom]"))
          button.setAttribute("aria-pressed",String(+button.dataset.zoom===zoom));
        const scale=zoom*Math.min((w-50)/map.width,(h-50)/map.height);
        const offset=(size,dim,point)=>dim*scale<=size-40 ? (size-dim*scale)/2 :
          Math.max(size-dim*scale-20,Math.min(size/2-(point+.5)*scale,20));
        const left=offset(w,map.width,x), top=offset(h,map.height,y);
        ctx.clearRect(0,0,w,h);
        ctx.setTransform(scale,0,0,scale,left,top);
        ctx.drawImage(raster,0,0);
        Atlas.borders(map,ctx,scale);
        ctx.lineWidth=4/scale;
        ctx.strokeStyle="#ffe496";
        ctx.stroke(map.paths[row.province-map.first+1]);
        ctx.resetTransform();
        ctx.beginPath();
        ctx.arc(left+(x+.5)*scale,top+(y+.5)*scale,13,0,2*Math.PI);
        ctx.lineWidth=6; ctx.strokeStyle="#332721"; ctx.stroke();
        ctx.lineWidth=3; ctx.strokeStyle="#ffda76"; ctx.stroke();
        ctx.font="bold 16px system-ui";
        ctx.textAlign="center";
        ctx.lineWidth=4;
        ctx.lineJoin="round";
        ctx.strokeStyle="#16211e";
        for (const [i,[ax,ay]] of map.anchors.entries()) {
          const num=map.first+i, selected=num===row.province;
          if (!selected && (zoom<2 || map.land[i].concealed || map.land[i].types[0]==="wall")) continue;
          const a=left+(ax+.5)*scale,b=top+(ay+.5)*scale;
          if (a<0 || b<0 || a>w || b>h) continue;
          const py=selected ? b+(b<36 ? 35 : -21) : b+5;
          ctx.fillStyle=selected ? "#ffda76" : "#fff9d9";
          ctx.strokeText(num,a,py);
          ctx.fillText(num,a,py);
        }
      }
      for (const n of [1,2,4,8]) {
        const btn=element("button",n===1?"全图":n+"×");
        btn.dataset.zoom=n;
        btn.onclick=()=>redraw(n);
        header.insertBefore(btn,close);
      }
      preview.append(display);
      redraw(1);
      if (layers.grain) {
        const simple=()=>message.append(" · 使用简图");
        try {
          worker=Atlas.illustrate(map,data=>{
            if (!preview.open) return;
            map.art=data;
            Atlas.paint(map,raster.getContext("2d"),false);
            redraw(zoom);
            display.dataset.illustrated="true";
          },simple);
        } catch { simple(); }
      }
    } catch (error) { message.textContent="无法定位 · "+error.message+" 仍可查看战报."; }
  }

  function drawBattles() {
    if (!history) return;
    list.replaceChildren();
    const query = filter.value.trim().toLowerCase();
    const name = n => (history.nations[n] ?? (n === 0 ? "独立势力" : "国家")) + " #" + n;
    function force(label, totals) {
      const column = element("div");
      column.append(element("strong", label));
      if (!totals) column.append("—");
      else column.append(`${totals.before} → ${totals.after}`,
        element("small", `指挥官 ${totals.commanders_before} → ${totals.commanders_after}`));
      return column;
    }
    const totals = new Map(), provincial = new Map();
    const empty = () => ({net:{},fallen:{},decreased:{},gained:{},matched_items:0,unresolved_items:0,
      acquired_items:0,matched:0,partial:false});
    const exact = /^#(\d+)$/.exec(query);
    for (const row of history.reports) {
      const block = element("article"), title = element("div");
      title.append(element("strong", `省 ${row.province} · ${row.assassination ? "暗杀" : "战斗"}`),
        element("small", "种子 " + row.seed));
      const attacker = name(row.attacker), defender = name(row.defender);
      if (exact ? row.province !== Number(exact[1]) :
          ![title.textContent, attacker, defender].some(s => s.toLowerCase().includes(query))) continue;
      if (!mapSource && row.province>0) {
        const jump=element("button","地图定位");
        jump.type="button";
        jump.title="查看战报所在省份, 保留双方选择";
        jump.onclick=()=>showBattleMap(row,view.value);
        title.append(jump);
      }
      block.append(title, force("攻 · " + attacker, row.attack), force("守 · " + defender, row.defense),
        force("省防", row.pd));
      block.append(inventory(row));
      if (!mapSource && !row.assassination && row.seq != null) block.append(transfer(row));
      for (const [role, side] of Object.entries(row.ledger ?? {})) {
        const nation = row[role];
        if (!totals.has(nation)) totals.set(nation, empty());
        if (!provincial.has(row.province)) provincial.set(row.province, new Map());
        const local = provincial.get(row.province);
        if (!local.has(nation)) local.set(nation, empty());
        for (const all of [totals.get(nation), local.get(nation)]) {
          all.matched += side.carriers.filter(c => c.delta || c.state==="lost").length;
          all.partial ||= side.partial;
          for (const key of ["net","fallen","decreased","gained"])
            for (const [path,n] of Object.entries(side.costs[key])) all[key][path] = (all[key][path] ?? 0) + n;
          for (const key of ["matched_items","unresolved_items","acquired_items"]) all[key]+=side.costs[key];
        }
      }
      list.append(block);
    }
    list.scrollTop = 0;
    note.textContent = history.reports.length ? `${list.childElementCount} / ${history.reports.length} 场战报` : "该视角没有可读战报";
    if (totals.size) {
      const summary = element("details");
      summary.className = "battle-inventory";
      summary.append(element("summary", query ? "筛选战报资源合计" : "本回合资源合计"));
      function addTotals(target, data) {
        for (const [nation, all] of data) target.append(element("div", name(nation) + " · " +
          (all.matched ? "已核对 " + all.matched + " 人次 · " + movements(all) : "无可比库存") +
          (all.partial ? " · 部分不明" : "")));
      }
      addTotals(summary, totals);
      for (const [num, local] of provincial) {
        const collapse = element("details");
        collapse.append(element("summary", "省 " + num + " 合计"));
        addTotals(collapse, local);
        summary.append(collapse);
      }
      list.prepend(summary);
    }
    if (history.skipped) note.textContent += ` · ${history.skipped} 条记录不完整或格式未知, 已跳过`;
    for (const [nation,n] of Object.entries(history.joined??{}))
      note.textContent += " · 合并 #" + nation + " 本国视角 " + n + " 场";
    for (const warning of history.warnings??[]) note.textContent += " · " + warning;
  }

  async function readBattles() {
    const request = ++reading;
    history = null;
    list.replaceChildren();
    note.textContent = "正在核对回合和读取战报…";
    try {
      const result = mapSource ?
        await api("turn-costs", null, {id:mapSource.id,views:loadedTurns().map(src=>src.id)}) :
        await api("library-battles", {id: view.value});
      if (request !== reading || !battles.open) return;
      history = result;
      drawBattles();
    } catch (error) {
      if (request === reading) note.textContent = error.message;
    }
  }

  id("library-battles").onclick = () => {
    mapSource = null;
    const choices = entries.filter(e => loadable(e) && e.campaign === focused.campaign);
    choices.sort((a, b) => b.turn - a.turn || a.nation - b.nation || b.revision - a.revision);
    options(view, choices.map(e => [e.id, [turnLabel(e), country(e), e.filename, e.id.slice(0, 8)].join(" · ")]));
    view.value = focused.id;
    filter.value = "";
    id("turn-battles-title").textContent = focused.game + " · 回合战报";
    battles.showModal();
    readBattles();
  };
  id("map-battle-costs").onclick = () => {
    if (!info?.id) {
      reading++;
      mapSource = null;
      filter.value = "";
      id("turn-battles-title").textContent = "战损与资源";
      note.textContent = "请先载入回合，或从回合档案查看战报。";
      options(view, []);
      list.replaceChildren();
      history = null;
      battles.showModal();
      return;
    }
    mapSource = info;
    options(view, [[info.id, "T" + info.turn + " · " + info.filename + " · " + info.turn_hash.slice(0, 8)]]);
    filter.value = province ? "#" + province : "";
    id("turn-battles-title").textContent = "战损与资源 · 清空筛选查看全回合";
    battles.showModal();
    readBattles();
  };
  id("turn-battles-close").onclick = () => battles.close();
  view.onchange = readBattles;
  filter.oninput = drawBattles;

  function chosen() {
    return selected.size ? [...selected] : focused && loadable(focused) ? [focused] : [];
  }

  function actions() {
    const count = chosen().length;
    id("library-selection").textContent = selected.size ? `已勾选 ${count} 个回合` :
      focused ? "当前 · " + turnLabel(focused) : "尚未选择";
    id("library-player").disabled = id("library-enemy").disabled = count !== 1;
    id("library-append").disabled = !count || !turns[target.value];
    id("library-compare").disabled = !count;
    const help = [];
    if (!turns[target.value] && count) help.push("追加前请先设定" + armies[target.value].label + "来源。");
    if (count === 1) help.push("更换主回合会重置该方配置。" + (id("linked").checked ? "我方主回合将同步至敌方。" : ""));
    if (count) help.push("比较科研不改变交战配置。");
    id("library-help").textContent = help.join("");
    const available = visible.filter(loadable).length;
    all.disabled = available === 0;
    all.checked = available > 0 && available === selected.size;
    all.indeterminate = selected.size > 0 && selected.size < available;
    for (const [index, row] of [...rows.rows].entries()) {
      const entry = visible[index];
      row.querySelector("button").setAttribute("aria-pressed", String(focused === entry));
      row.classList.toggle("focused", focused === entry);
      row.querySelector("input").checked = selected.has(entry);
    }
  }

  function compare(a, b) {
    const first = a[order.key], second = b[order.key];
    const missing = Number(first == null) - Number(second == null);
    const diff = typeof first === "number" ? first - second : collator.compare(first, second);
    return missing || (order.descending ? -diff : diff) || b.captured.localeCompare(a.captured);
  }

  function draw(filterChanged = false) {
    if (filterChanged) selected.clear();
    const query = search.value.trim().toLowerCase();
    visible = entries.filter(entry => (!favorites.checked || entry.favorite) &&
      (!game.value || entry.campaign === game.value) &&
      (!nation.value || String(entry.nation) === nation.value) &&
      (!query || [entry.game, country(entry), turnLabel(entry), entry.filename, ...(entry.aliases ?? []),
        entry.note, entry.sha256].some(value => String(value).toLowerCase().includes(query)))).sort(compare);
    id("library-total").textContent = `${visible.length} / ${entries.length} 个回合文件`;
    for (const button of dialog.querySelectorAll("[data-sort]")) {
      if (order.key === button.dataset.sort) {
        button.parentElement.setAttribute("aria-sort", order.descending ? "descending" : "ascending");
      } else button.parentElement.removeAttribute("aria-sort");
    }
    rows.replaceChildren();
    for (const entry of visible) {
      const row = rows.insertRow(), check = element("input"), button = element("button");
      check.type = "checkbox";
      check.disabled = !loadable(entry);
      check.setAttribute("aria-label", `${entry.game} · ${country(entry)} · ${turnLabel(entry)}`);
      check.onchange = () => {
        if (check.checked) selected.add(entry);
        else selected.delete(entry);
        detail(check.checked || !selected.size ? entry : [...selected].at(-1));
        actions();
      };
      row.insertCell().append(check);
      button.append(element("strong", (entry.favorite ? "★ " : "") + entry.game), element("small", entry.filename));
      button.title = entry.note || entry.filename;
      row.insertCell().append(button);
      row.onclick = event => {
        if (event.target === check) return;
        if (check.parentElement === event.target) return check.click();
        selected.clear();
        detail(entry);
        actions();
      };
      cells(row, [country(entry), turnLabel(entry), entry.version ?? "—"]);
      const badge = element("span", state[entry.status] ?? "未知");
      badge.className = "turn-state " + entry.status;
      badge.title = entry.warning;
      row.insertCell().append(badge);
      row.insertCell().textContent = new Date(entry.captured).toLocaleDateString("zh-CN");
    }
    const empty = id("library-empty");
    empty.hidden = visible.length > 0;
    empty.textContent = entries.length ? "没有匹配的记录，试试重置筛选。" : "尚无回合档案。请打开游戏回合，或导入历史文件。";
    if (!visible.includes(focused)) detail(visible[0]);
    actions();
  }

  function reset() {
    game.value = nation.value = search.value = "";
    favorites.checked = false;
    draw(true);
  }

  function filters(select, values, placeholder) {
    const before = select.value;
    options(select, [...values].sort((a, b) => collator.compare(a[1], b[1])), placeholder);
    if (values.has(before)) select.value = before;
  }

  function populate(data) {
    archiveRoot = data.root;
    entries = data.entries;
    const names = new Map(entries.map(e => [e.campaign, e.game]));
    const counts = new Map();
    for (const name of names.values()) counts.set(name, (counts.get(name) ?? 0) + 1);
    for (const [key, name] of names) {
      if (counts.get(name) > 1) names.set(key, name + " · " + key.split("-")[0].slice(0, 10));
    }
    filters(game, names, "全部游戏");
    filters(nation, new Map(entries.filter(e => e.nation != null).map(e => [String(e.nation), country(e)])), "全部国家");
    id("library-root").textContent = "档案目录 · " + data.root;
    const warnings = id("library-warnings");
    warnings.hidden = !data.warnings.length;
    warnings.querySelector("summary").textContent = `${data.warnings.length} 条提示`;
    warnings.querySelector("ul").replaceChildren(...data.warnings.map(text => element("li", text)));
    detail(entries.find(e => e.id === focused?.id));
    draw(true);
  }

  async function refresh(rebuild = false) {
    report(rebuild ? "正在校验档案并重建索引…" : "正在读取回合档案…");
    populate(rebuild ? await api("library-rebuild", null, {}) : await api("library"));
    report(rebuild ? "已重建索引，所有回合文件均保留。" : "");
  }

  const tabs = [id("library-turns"), id("library-tests")];
  function showTab(tests) {
    if (dialog.hasAttribute("aria-busy") || !paths) return;
    for (const [index, tab] of tabs.entries()) {
      const current = index === Number(tests);
      tab.setAttribute("aria-selected", String(current));
      tab.tabIndex = current ? 0 : -1;
      id(tab.getAttribute("aria-controls")).hidden = !current;
    }
    id("library-total").hidden = tests;
    id("test-total").hidden = !tests;
    if (!dialog.open) dialog.showModal();
    dialog.scrollTop = 0;
    tabs[Number(tests)].focus();
    if (tests) return testLibrary.refresh();
    target.value = side();
    perform(async () => {
      // A different archive may be selected in settings. Clear stale paths even if refresh fails.
      if (archiveRoot !== paths.library) {
        populate({entries: [], warnings: [], root: paths.library});
        reset();
      }
      await refresh();
    });
  }
  id("open-library").onclick = () => showTab(false);
  id("open-tests").onclick = () => showTab(true);
  tabs[0].onclick = () => showTab(false);
  tabs[1].onclick = () => showTab(true);
  id("library-tabs").onkeydown = event => {
    if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
    event.preventDefault();
    showTab(event.key === "End" || (event.key !== "Home" && event.target === tabs[0]));
  };
  dialog.addEventListener("cancel", event => { if (dialog.hasAttribute("aria-busy")) event.preventDefault(); });
  id("close-turn-library").onclick = () => dialog.close();
  id("library-refresh").onclick = () => perform(() => refresh());
  id("library-rebuild").onclick = () => perform(() => refresh(true));
  id("library-reset").onclick = reset;
  target.onchange = actions;
  search.oninput = game.onchange = nation.onchange = favorites.onchange = () => draw(true);
  for (const button of dialog.querySelectorAll("[data-sort]")) {
    button.onclick = () => {
      const key = button.dataset.sort;
      order.descending = order.key === key ? !order.descending : ["turn", "captured"].includes(key);
      order.key = key;
      draw();
      id("library-list").scrollTop = 0;
    };
  }
  all.onchange = () => {
    selected.clear();
    if (all.checked) for (const entry of visible.filter(loadable)) selected.add(entry);
    actions();
  };
  id("library-save").onclick = () => perform(async () => {
    const note = id("library-note").value.trim(), favorite = id("library-favorite").checked;
    await api("library-note", null, {id: focused.id, note, favorite});
    Object.assign(focused, {note, favorite});
    draw(true);
    report("备注和收藏已保存。");
  });

  const folderMode = () => id("library-import-kind").value === "folder";
  id("library-import-kind").onchange = () => {
    input.value = "";
    input.placeholder = folderMode() ? "粘贴旧版 *_campaign 目录或它的上级目录" : "每行粘贴一个 .trn 文件的完整路径";
    input.rows = folderMode() ? 1 : 3;
  };
  id("library-browse").onclick = () => perform(async () => {
    const result = await api("pick-path", null, {kind: folderMode() ? "folder" : "turns", initial: paths.root});
    if (result.path) input.value = result.path;
    if (result.paths?.length) input.value = result.paths.join("\n");
  });
  id("library-import").onclick = () => perform(async () => {
    const paths = input.value.split(/\r?\n/).map(p => p.trim().replace(/^"(.+)"$/, "$1")).filter(Boolean);
    if (!paths.length) throw new Error("请先选择或填写导入路径。");
    if (folderMode() && paths.length !== 1) throw new Error("一次只能导入一个目录。");
    report("正在备份并核对原始回合…");
    const data = await api("library-import", null, folderMode() ? {folder: paths[0]} : {paths});
    populate(data);
    reset();
    if (!data.warnings.length && data.imported) {
      input.value = "";
      id("library-import-tools").open = false;
    }
    report(`已处理 ${data.imported} 个回合文件，含已归档的相同内容。`);
  });

  function sources() {
    return chosen().map(entry => ({libraryId: entry.id}));
  }

  for (const key of ["player", "enemy"]) {
    id("library-" + key).onclick = () => perform(async () => {
      const files = sources();
      const [loaded] = await inspectHistory(files, report);
      if (await replaceHistory(key, files[0], loaded, true)) dialog.close();
    });
  }
  id("library-append").onclick = () => perform(async () => {
    await appendHistory(target.value, sources(), report);
    document.querySelector(`input[name="side"][value="${target.value}"]`).checked = true;
    dialog.close();
    await showSource();
  });
  id("library-compare").onclick = () => perform(async () => {
    const sourcesToCompare = await inspectHistory(sources(), report);
    const [first] = sourcesToCompare;
    if (sourcesToCompare.some(t => t.signature.campaign !== first.signature.campaign)) {
      throw new Error("请选择同一局的兼容回合进行科研比较。");
    }
    libraryResearch = sourcesToCompare;
    report("");
    openResearch(first.nation, first);
  });
})();
