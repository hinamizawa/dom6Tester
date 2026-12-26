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
  let reading = 0, history;

  function gemText(values) {
    return Object.entries(values ?? {}).filter(([,v]) => v).map(([k,v]) =>
      (k === "B" ? "血奴" : k) + (v > 0 ? "+" : "") + v).join(" ") || "0";
  }

  function inventory(row) {
    const box = element("details");
    box.className = "battle-inventory";
    box.append(element("summary", "本场资源 · 携带量与装备"));
    box.addEventListener("toggle", () => {
      if (!box.open || box.children.length > 1) return;
      box.append(element("small", "只比较同一个体的净变化。不能据此确定施法消耗，装备按同型匹配。"));
      for (const [role, label] of [["attacker","攻"], ["defender","守"]]) {
        const side = row.ledger?.[role];
        box.append(element("strong", label + " · #" + row[role]));
        if (!side || (!row[role === "attacker" ? "attack" : "defense"] && !side.carriers.length)) {
          box.append(element("p", "无法确认携带者"));
          continue;
        }
        const units = element("details");
        units.append(element("summary", "核对参战单位 ID · 不重复计算坐骑"));
        const labels = {unknown:"后续不明", present:"本省", elsewhere:"其他省份", lost:"战损", next:"下次参战"};
        for (const [state, ids] of Object.entries(side.members ?? {}))
          units.append(element("div", labels[state] + " (" + ids.length + ") · " + ids.join(", ")));
        if (units.children.length > 1) box.append(units);
        const known = side.carriers.some(c => c.delta);
        box.append(element("p", (known ? "已匹配净变化 " + gemText(side.net) : "无可比库存") +
          (side.partial ? " · 记录不完整，未核实 " + side.unknown + " 人" : "")));
        for (const c of side.carriers) {
          const end = {lost:"战损，战前携带 ", next:"至下场战前 ", final:"至本国回合 ", unknown:"后续记录不明"}[c.state];
          box.append(element("div", "#" + c.uid + " " + c.name + " · 兵种 " + c.kind + " · " +
            end + (c.state === "unknown" ? "" : gemText(c.delta ?? c.carried))));
        }
        for (const item of side.items) {
          const line = element("div"), link = element("button", "装备 #" + item.id);
          link.type = "button";
          link.onclick = () => globalThis.FieldGuide?.open("item", item.id);
          line.append(link, " 减少 " + (item.lost.join(", ") || "—") + " · 获得 " + (item.gained.join(", ") || "—") +
            " · 可能回收 " + item.matched);
          box.append(line);
        }
      }
    });
    return box;
  }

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
        bar.inert = true;
        const progress = text => { note.textContent = text; };
        try {
          if (!turns[key]) {
            const [source] = await inspectHistory([{libraryId}], progress);
            if (!source || source.map_error) throw new Error(source?.map_error ?? "无法读取该回合");
            if (key === "enemy") {
              id("linked").checked = false;
              id("enemy-row").hidden = false;
            }
            await replaceHistory(key, {libraryId}, source);
          } else if (![turns[key],...historyTurns[key]].some(t => t.turn_hash === libraryId)) {
            await appendHistory(key, [{libraryId}], progress);
          }
          const source = [turns[key],...historyTurns[key]].find(t => t.turn_hash === libraryId);
          const matches = source?.reports[row.province]?.filter(r => r.copy === side && r.seq === row.seq &&
            r.seed === row.seed && r.attacker === row.attacker && r.defender === row.defender);
          if (matches?.length !== 1 || !battles.open || libraryId !== view.value)
            throw new Error("未找到该视角下相符的可复制记录。");
          const candidate = {...matches[0], title:"档案战报 " + (row.seq+1) + " · " + source.filename +
            " · " + libraryId.slice(0, 8)};
          await addPick(key, candidate, source, moment);
          battles.close();
          dialog.close();
        } catch (error) { progress(error.message); }
        finally { bar.inert = false; }
      };
      bar.append(add);
    }
    return bar;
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
    for (const row of history.reports) {
      const block = element("article"), title = element("div");
      title.append(element("strong", `省 ${row.province} · ${row.assassination ? "暗杀" : "战斗"}`),
        element("small", "种子 " + row.seed));
      const attacker = name(row.attacker), defender = name(row.defender);
      if (![title.textContent, attacker, defender].some(s => s.toLowerCase().includes(query))) continue;
      block.append(title, force("攻 · " + attacker, row.attack), force("守 · " + defender, row.defense),
        force("省防", row.pd));
      block.append(inventory(row));
      if (!row.assassination && row.seq != null) block.append(transfer(row));
      for (const [role, side] of Object.entries(row.ledger ?? {})) {
        const nation = row[role];
        if (!totals.has(nation)) totals.set(nation, {net:{}, matched:0, partial:false});
        if (!provincial.has(row.province)) provincial.set(row.province, new Map());
        const local = provincial.get(row.province);
        if (!local.has(nation)) local.set(nation, {net:{}, matched:0, partial:false});
        for (const all of [totals.get(nation), local.get(nation)]) {
          all.matched += side.carriers.filter(c => c.delta).length;
          all.partial ||= side.partial;
          for (const [path,n] of Object.entries(side.net)) all.net[path] = (all.net[path] ?? 0) + n;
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
          (all.matched ? "已匹配 " + all.matched + " 人次 · 净变化 " + gemText(all.net) : "无可比库存") +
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
  }

  async function readBattles() {
    const request = ++reading;
    history = null;
    list.replaceChildren();
    note.textContent = "正在核对回合和读取战报…";
    try {
      const result = await api("library-battles", {id: view.value});
      if (request !== reading || !battles.open) return;
      history = result;
      drawBattles();
    } catch (error) {
      if (request === reading) note.textContent = error.message;
    }
  }

  id("library-battles").onclick = () => {
    const choices = entries.filter(e => loadable(e) && e.campaign === focused.campaign);
    choices.sort((a, b) => b.turn - a.turn || a.nation - b.nation || b.revision - a.revision);
    options(view, choices.map(e => [e.id, [turnLabel(e), country(e), e.filename, e.id.slice(0, 8)].join(" · ")]));
    view.value = focused.id;
    filter.value = "";
    id("turn-battles-title").textContent = focused.game + " · 回合战报";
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
      if (key === "enemy") {
        id("linked").checked = false;
        id("enemy-row").hidden = false;
      }
      document.querySelector(`input[name="side"][value="${key}"]`).checked = true;
      dialog.close();
      await replaceHistory(key, files[0], loaded);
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
