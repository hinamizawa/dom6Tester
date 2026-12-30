"use strict";

// Historical reports carry their own batch key. Loading one never replaces the running worker.
const testLibrary = (() => {
  const dialog = id("turn-library"), panel = id("test-panel"), rows = id("test-rows");
  const search = id("test-search"), campaign = id("test-campaign"), mode = id("test-mode");
  const date = id("test-date"), favorites = id("test-favorites"), target = id("test-target");
  const states = {complete: "已完成", partial: "未完成", failed: "失败", running: "进行中"};
  const modes = {prebattle: "战前存档", batch: "批量结算", auto: "自动结算"};
  let entries = [], selected, detail, output, loadId = 0;
  const comparing = new Set();
  function updateComparison() {
    id("compare-tests").textContent = `比较配置 (${comparing.size})`;
    id("compare-tests").disabled = comparing.size < 2;
    id("retest-selected").textContent = "按最新命令复测 (" + comparing.size + ")";
    id("retest-selected").disabled = running || !comparing.size || entries.some(e=>e.design && comparing.has(e.batch));
    id("clear-tests").hidden = !comparing.size;
  }

  function report(message, error = false) {
    id("test-status").textContent = message;
    id("test-status").classList.toggle("error", error);
  }

  async function perform(callback) {
    if (dialog.hasAttribute("aria-busy")) return;
    const previous = document.activeElement;
    const controls = [dialog.querySelector("header"), ...panel.children].filter(n => n !== id("test-status"));
    dialog.setAttribute("aria-busy", "true");
    for (const node of controls) node.inert = true;
    report("");
    try {
      await callback();
    } catch (error) {
      report(error.message, true);
    } finally {
      dialog.removeAttribute("aria-busy");
      for (const node of controls) node.inert = false;
      if (dialog.open && previous?.isConnected) previous.focus({preventScroll: true});
    }
  }

  function size(bytes) {
    if (!Number.isFinite(bytes)) return "—";
    if (bytes < 1024) return bytes + " B";
    return bytes < 1048576 ? Math.ceil(bytes / 1024) + " KiB" : (bytes / 1048576).toFixed(1) + " MiB";
  }

  function day(entry) {
    const d = new Date(entry.time * 1000);
    return [d.getFullYear(), ...[d.getMonth() + 1, d.getDate()].map(i => String(i).padStart(2, "0"))].join("-");
  }

  function sideName(entry, side) {
    const turn = side === "player" ? entry.turn : entry.enemy_turn ?? entry.turn;
    const nation = entry[side];
    return (entry.nations[nation] ?? nation ?? "未知") + (turn == null ? "" : " · T" + turn);
  }

  function modeOf(entry) {
    return entry.mode === "auto" && entry.count > 1 ? "batch" : entry.mode;
  }

  function rate(entry) {
    return entry.mode === "auto" && entry.scored ? percent.format(entry.wins / entry.scored) : "—";
  }

  function fields(node, pairs) {
    node.replaceChildren();
    for (const [key, value] of pairs) {
      if (value != null && value !== "") node.append(element("dt", key), element("dd", value));
    }
  }

  function choice(control, value) {
    return [...id(control).options].find(opt => opt.value === value)?.textContent ?? value;
  }

  function showSettings(entry) {
    const settings = entry.settings;
    const lines = [
      ["批次", entry.batch],
      ["生成日期", new Date(entry.time * 1000).toLocaleString("zh-CN")],
      ["战场", [choice("terrain", settings.terrain), settings.attacker && choice("attacker", settings.attacker) + "进攻",
        dominionLabel(settings.dominion), settings.pd != null ? "省防 " + settings.pd : ""].filter(Boolean).join(" · ")],
      ["战斗类型", FortBattle.describe(settings.fort_battle)],
      ["世界效果", entry.design ? "自建战场" : globalThis.BattleEffects?.describe(settings.world_options) ?? "旧方案"],
      ["存档策略", choice("retention", settings.retention) || "旧版记录"],
      ["Mod 顺序", Array.isArray(settings.mods) ? settings.mods.join(" → ") : settings.mods]
    ];
    for (const side of ["player", "enemy"]) {
      const army = settings[side], label = armies[side].label;
      const levels = Object.entries(Metrics.researchLevels(settings, side))
        .filter(([, value]) => value != null).map(([key, value]) => schools[key] + value);
      const sources = Array.isArray(army.picks) ? army.picks.map(p => p.title ||
        (p.kind==="custom" ? (entry.design ? "自建战场" : "自建军") : p.province != null ? "省份 " + p.province : p.kind)) : [];
      if (army.pretender) sources.push("神明 #" + army.pretender.uid);
      const evidence = army.researchEvidence;
      const origin = evidence?.source === "turn" ? "国家存档" : evidence?.source === "replay" ? "战斗回放" :
        evidence?.fallback === 8 ? "模拟默认" : "";
      const basis = origin ? `T${evidence.turn} · ${origin} · ` : "";
      lines.push([label, sideName(entry, side)], [label + "来源", sources.join("、")],
        [label + "科研", Metrics.nativeCount(entry.summary, side) ?
          `原生独立军 ${Metrics.nativeCount(entry.summary, side)} 场, 由游戏决定` : basis + (levels.join(" ") || "测试局默认")]);
    }
    fields(id("test-fields"), lines);
    // Preserve the original case parameters, including less common settings and source hashes.
    id("test-request").textContent = JSON.stringify(settings, null, 2);
  }

  function trial() {
    return detail?.rows.find(row => row.game === target.value);
  }

  function showTarget() {
    const current = trial();
    id("test-labels").hidden = !!current;
    id("test-mark").textContent = current ? "收藏此存档" : "收藏批次";
    id("test-save").textContent = current ? "保存收藏" : "保存名称、备注及收藏";
    id("test-favorite").checked = (current ?? detail).favorite;
    const standalone = detail.mode === "prebattle" && detail.rows.some(r => r.retained);
    id("test-actions").hidden = !current && !standalone;
    id("test-export").hidden = !standalone;
    id("test-save").disabled = detail.status === "running";
  }

  function display(entry, game) {
    detail = entry;
    const isRunning = entry.status === "running";
    id("test-heading").textContent = entry.name || entry.game;
    id("test-subtitle").textContent = [
      sideName(entry, "player") + " 对 " + sideName(entry, "enemy"),
      modes[modeOf(entry)], states[entry.status], rate(entry) === "—" ? "" : "我方战斗胜率 " + rate(entry),
      entry.summary?.third_party_wins ? "第三方胜 " + entry.summary.third_party_wins + " 场" : "",
      entry.mode === "auto" ? "尝试 " + entry.attempted + " 场，计分 " + entry.scored + " 场" : "",
      entry.mode === "auto" && entry.scored ? Metrics.controlText(entry.summary?.control, entry.scored, entry.settings?.fort_battle) : "",
      entry.retained + " 份存档", entry.can_recover ? "可恢复开局" : "", size(entry.size)
    ].filter(Boolean).join(" · ");
    showSettings(entry);
    const incomplete = entry.rows.filter(r => r.mode === "auto" && (!r.available_detail || !r.available_log));
    const warned = entry.rows.filter(r => r.warnings?.length).length;
    id("test-warning").textContent = [
      isRunning ? "批次仍在运行，完成后请刷新。" : running ? "当前有测试在运行，完成后再查看历史战报或复制配置。" : "",
      entry.failures?.length ? `已排除 ${entry.failures.length} 次试跑。最近一次：${entry.failures.at(-1).error}` : "",
      warned ? Metrics.warningTitle(entry.rows) + "。点击「查看战报」了解详情。" : "",
      incomplete.length ? `${incomplete.length} 场缺少战斗详情或日志，可查看现存记录。` : "",
      ...entry.warnings, ...new Set(entry.rows.map(r => r.warning).filter(Boolean))
    ].filter(Boolean).join(" ");
    id("test-reports").disabled = running || isRunning || !entry.rows.length;
    id("test-reuse").disabled = running || isRunning;
    id("retest-current").disabled = running || isRunning || Boolean(entry.plan || entry.design);
    id("retest-current").title = entry.plan ? "请从战前方案与存储重测" : "";
    id("retest-compare-previous").hidden = isRunning || !entries.some(e => e.batch === entry.settings?.retest_of);
    id("test-reuse").textContent = entry.design ? "在自建战场中打开" : entry.plan ? "从战前方案重新配置" : "复制配置";
    id("test-name").value = entry.name;
    id("test-note").value = entry.note;
    id("test-settings").open = false;
    id("test-settings").querySelector("details").open = false;
    options(target, entry.rows.flatMap((row, i) => {
      if (!row.retained) return [];
      const label = row.mode === "prebattle" ? "战前存档" :
        `第 ${i+1} 场 · ${Metrics.winnerName(row, entry.nations)} 胜 · ${Metrics.landLabel(row, entry.nations)}`;
      return [[row.game, (row.favorite ? "★ " : "") + [label, ...(row.retention_reasons ?? [])].join(" · ")]];
    }), entry.favorite ? "★ 整个批次" : "整个批次");
    if (entry.rows.some(r => r.game === game && r.retained)) target.value = game;
    showTarget();
    id("test-open").disabled = id("test-export").disabled = isRunning;
    id("test-detail").hidden = false;
    id("test-detail").scrollTop = 0;
  }

  async function select(entry, game) {
    const ticket = ++loadId;
    selected = entry?.batch;
    detail = null;
    id("test-detail").hidden = true;
    for (const button of rows.querySelectorAll("button")) {
      const active = button.value === selected;
      button.setAttribute("aria-pressed", String(active));
      button.closest("tr").classList.toggle("focused", active);
    }
    report(entry ? "正在读取测试记录…" : "");
    if (!entry) return;
    try {
      const data = await api("test-batch", {batch: selected});
      if (ticket !== loadId) return;
      report("");
      display(data, game);
    } catch (error) {
      if (ticket === loadId) report(error.message, true);
    }
  }

  async function draw(game) {
    const query = search.value.trim().toLowerCase();
    const visible = entries.filter(entry => (!campaign.value || entry.game === campaign.value) &&
      (!mode.value || modeOf(entry) === mode.value) && (!date.value || day(entry) === date.value) &&
      (!favorites.checked || entry.favorite || entry.starred.length) &&
      (!query || [entry.name, entry.note, entry.game, entry.batch, day(entry), entry.player, entry.enemy,
        sideName(entry, "player"), sideName(entry, "enemy")].some(v => String(v).toLowerCase().includes(query))));
    id("test-total").textContent = `${visible.length} / ${entries.length} 批测试`;
    rows.replaceChildren();
    for (const entry of visible) {
      const row = rows.insertRow(), button = element("button");
      button.value = entry.batch;
      const title = (entry.favorite || entry.starred.length ? "★ " : "") + (entry.name || entry.game);
      button.title = [title, entry.batch, entry.note].filter(Boolean).join("\n");
      button.append(element("strong", title), element("small", day(entry) + " · " + modes[modeOf(entry)]));
      const cell = row.insertCell(), box = element("input");
      box.type = "checkbox";
      box.className = "compare-choice";
      box.checked = comparing.has(entry.batch);
      box.setAttribute("aria-label", "比较 " + entry.batch);
      box.onclick = event => event.stopPropagation();
      box.onchange = () => {
        if (box.checked) comparing.add(entry.batch);
        else comparing.delete(entry.batch);
        updateComparison();
      };
      cell.append(box, button);
      const sides = row.insertCell();
      for (const key of ["player", "enemy"]) {
        const name = element(key === "player" ? "span" : "small", sideName(entry, key));
        name.className = "test-side";
        sides.append(name);
      }
      const count = row.insertCell();
      count.append(`${entry.completed} / ${entry.count}`);
      if (entry.mode === "auto" && entry.attempted !== entry.scored)
        count.append(element("small", `尝试 ${entry.attempted}，计分 ${entry.scored}`));
      if (entry.status !== "complete") {
        const badge = element("small", states[entry.status] ?? entry.status);
        badge.className = "turn-state " + (entry.status === "failed" ? "damaged" : "research");
        count.append(element("br"), badge);
      }
      cells(row, [rate(entry), entry.retained + (entry.can_recover ? " · 可恢复开局" : ""), size(entry.size)]);
      row.onclick = () => select(entry);
    }
    id("test-empty").hidden = !!visible.length;
    id("test-empty").textContent = entries.length ? "没有匹配的记录，请调整筛选条件。" : "此目录尚无测试记录。";
    await select(visible.find(e => e.batch === selected) ?? visible[0], game);
  }

  function reset() {
    campaign.value = mode.value = date.value = search.value = "";
    favorites.checked = false;
  }

  async function load(game) {
    ++loadId;
    if (output !== paths.output) {
      reset();
      comparing.clear();
      selected = null;
    }
    detail = null;
    entries = [];
    id("test-detail").hidden = id("test-warnings").hidden = id("test-empty").hidden = true;
    rows.replaceChildren();
    id("test-total").textContent = "";
    id("test-root").textContent = "测试目录 · " + paths.output;
    report("正在查找历史测试…");
    const data = await api("tests");
    output = data.root;
    entries = data.entries.sort((a, b) => b.time - a.time);
    const batches = new Set(entries.map(e => e.batch));
    for (const batch of comparing) if (!batches.has(batch)) comparing.delete(batch);
    updateComparison();
    const before = campaign.value;
    const names = [...new Set(entries.map(entry => entry.game))].sort((a,b) => a.localeCompare(b));
    options(campaign, names.map(label => [label, label]), "全部游戏");
    if (names.includes(before)) campaign.value = before;
    const warnings = id("test-warnings");
    warnings.hidden = !data.warnings.length;
    warnings.querySelector("summary").textContent = `${data.warnings.length} 条提示`;
    warnings.querySelector("ul").replaceChildren(...data.warnings.map(text => element("li", text)));
    await draw(game);
  }

  function refresh() {
    return perform(() => load());
  }

  function showReports() {
    if (running || !detail) return;
    const {batch, name, game, rows, settings, nations, summary, completed, count} = detail;
    SessionLog.history(batch);
    const itemNames = new Map(Object.entries(detail.item_names ?? {}).map(([key, label]) => [Number(key), label]));
    id("run-settings").textContent = [name || game, batch, sideName(detail, "player") + " 对 " + sideName(detail, "enemy"),
      states[detail.status], `${completed} / ${count} 场`,
      detail.mode === "auto" ? `尝试 ${detail.attempted}，计分 ${detail.scored}` : ""].filter(Boolean).join(" · ");
    id("batch-summary").hidden = id("loss-chart").hidden = true;
    id("chart-trial").value = 1;
    drawFailures(detail.failures || []);
    drawResults(rows, nations, itemNames, batch);
    const scored = rows.filter(r => !r.score_issue);
    for (const [index, row] of rows.entries()) {
      if (row.score_issue) id("results").rows[index].cells[1].append(element("small", "未计分 · " + row.score_issue));
    }
    if (detail.scored && summary?.wins) {
      drawBatchSummary(summary, settings, nations, detail.scored);
    }
    if (scored.length > 1 && scored.length === rows.length &&
        scored.every(Metrics.chartReady)) showChart(scored, nations);
    dialog.close();
    id("reports").scrollIntoView();
    status(`已载入 ${name || batch} 的历史战报，当前战斗配置保持不变。`);
  }

  id("test-refresh").onclick = refresh;
  id("clear-tests").onclick = () => {
    comparing.clear();
    for (const box of rows.querySelectorAll(".compare-choice")) box.checked = false;
    updateComparison();
  };
  id("compare-tests").onclick = () => Analysis.compare([...comparing]);
  id("retest-current").onclick = () => perform(() => Retest.open([detail.batch], refresh));
  id("retest-compare-previous").onclick = () => Analysis.compare([detail.settings.retest_of, detail.batch]);
  id("retest-selected").onclick = () => perform(() => Retest.open([...comparing], refresh));
  id("test-reset").onclick = () => { reset(); draw(); };
  search.oninput = campaign.onchange = mode.onchange = date.onchange = favorites.onchange = () => draw();
  target.onchange = showTarget;
  id("test-reports").onclick = () => perform(showReports);
  id("test-reuse").onclick = () => perform(async () => {
    if (running || !detail) return;
    if (detail.design) {
      window.open("arena-design?batch="+encodeURIComponent(detail.batch),"_blank","noopener");
      return;
    }
    report(detail.plan ? "正在核对战前方案版本…" : "正在核对双方历史回合与部队…");
    if (await (detail.plan ? Studio.restoreHistory(detail.plan) : reuseBatch(detail.batch))) {
      dialog.close();
      id("workspace").scrollIntoView();
    }
    report("");
  });
  id("test-save").onclick = () => perform(async () => {
    const row = trial();
    const request = {batch: detail.batch, favorite: id("test-favorite").checked};
    if (row) request.game = row.game;
    else Object.assign(request, {name: id("test-name").value.trim(), note: id("test-note").value.trim()});
    await api("test-note", null, request);
    await load(row?.game);
    report(row ? "已保存所选存档的收藏状态。" : "已保存批次名称、备注和收藏状态。");
  });
  id("test-open").onclick = () => perform(async () => {
    const row = trial() ?? detail.rows.find(r => r.retained);
    report("正在调用 Dominions 6…");
    await api("open", null, battleRef(row, detail.batch));
    report("已在游戏中打开测试存档。");
  });
  id("test-export").onclick = () => openExport(trial() ?? detail.rows.find(r => r.retained), detail.batch);

  const exportDialog = id("test-export-dialog"), form = id("test-export-form");
  const locationMode = id("test-export-mode"), path = id("test-export-path"), name = id("test-export-name");
  const confirm = id("test-export-confirm"), preview = id("test-export-check"), browse = id("test-export-browse");
  const message = id("test-export-status"), close = id("test-export-close");
  let source, plan;

  function invalidate() {
    plan = null;
    preview.hidden = confirm.disabled = true;
    const main = locationMode.value === "game";
    id("test-export-folder").hidden = path.disabled = main;
    path.required = !main;
    message.textContent = "";
    message.classList.remove("error");
  }

  function openExport(row, batch) {
    source = battleRef(row, batch);
    id("test-export-source").textContent = "原测试局 · " + row.game;
    form.reset();
    name.value = row.game.slice(0, 35) + "_copy";
    browse.hidden = !pathButtons.some(button => !button.hidden);
    invalidate();
    exportDialog.showModal();
    name.select();
  }

  async function busy(text, operation) {
    if (form.inert) return;
    form.inert = close.disabled = true;
    message.classList.remove("error");
    message.textContent = text;
    try {
      await operation();
    } catch (error) {
      plan = null;
      confirm.disabled = true;
      message.classList.add("error");
      message.textContent = error.message;
    } finally {
      form.inert = close.disabled = false;
    }
  }

  function destination() {
    const main = locationMode.value === "game";
    return {...source, name: name.value, destination: main ? "" : path.value.trim(), main};
  }

  form.oninput = form.onchange = invalidate;
  close.onclick = () => exportDialog.close();
  exportDialog.oncancel = event => { if (form.inert) event.preventDefault(); };
  browse.onclick = () => busy("请在系统窗口中选择目录。", async () => {
    const result = await api("pick-path", null, {kind: "destination", initial: path.value});
    if (result.path) path.value = result.path;
    invalidate();
  });
  form.onsubmit = event => {
    event.preventDefault();
    invalidate();
    busy("正在核对原测试局、地图及目标目录…", async () => {
      const request = destination();
      if (!request.main && !request.destination) throw new Error("请选择独立用户数据目录。");
      const data = await api("test-plan", null, request);
      fields(id("test-export-fields"), [
        ["目标存档", data.path], ["新增大小", size(data.size)], ["回合文件", data.turns.join("、")],
        ["地图", data.maps.join("、")], ["测试局命令", data.orders?.join("、")],
        ["跳过的命令", data.skipped_orders?.join("、")], ["Mod 顺序", data.mods.join(" → ") || "无"]
      ]);
      id("test-export-files").textContent = `Mod 文件 · 新增 ${data.missing.length} 个，沿用 ${data.existing.length} 个`;
      id("test-export-mods").replaceChildren(
        ...data.missing.map(file => element("li", "新增 · " + file)),
        ...data.existing.map(file => element("li", "沿用 · " + file)));
      id("test-export-conflicts").replaceChildren(...data.conflicts.map(text => element("li", text)));
      preview.hidden = false;
      if (data.conflicts.length) throw new Error("发现冲突，未创建副本。请检查下方提示。");
      plan = {...request, fingerprint: data.fingerprint};
      confirm.disabled = false;
      message.textContent = request.main ? "请确认将副本和缺少的 Mod 写入游戏默认目录。" :
        "请核对目标位置和新增文件，确认后才会写入。";
    });
  };
  confirm.onclick = () => busy("正在创建并校验独立副本…", async () => {
    if (!plan) throw new Error("请先预览导出。");
    const current = destination();
    if (Object.keys(current).some(key => plan[key] !== current[key])) throw new Error("导出设置已变更，请重新预览。");
    const result = await api("test-export", null, plan);
    invalidate();
    message.textContent = "已创建独立战前存档 · " + result.path;
  });

  if (typeof BroadcastChannel!=="undefined" && typeof window!=="undefined") {
    const channel=new BroadcastChannel("dom6-"+location.pathname.split("/")[1]);
    channel.onmessage=({data})=>{
      if (data?.type!=="lab-reports" || !/^Arena\d{6}_[a-z0-9_]{8}$/.test(data.batch) || running) return;
      perform(async()=>{
        await select({batch:data.batch});
        if(detail?.design && detail.batch===data.batch) showReports();
      });
    };
  }
  return {refresh, openExport};
})();
