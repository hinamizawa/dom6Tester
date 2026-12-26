"use strict";

// Recipes in Workbench stay lightweight. The studio only deals with explicitly
// retained, self-contained synthetic worlds and their descendants.
globalThis.Studio = (() => {
  const post = (op, data = {}) => api("studio", null, {...data, op});
  const dialog = element("dialog"), tree = element("div"), message = element("p");
  const selected = new Map(), expanded = new Set();
  let series = "", stop = false, version = 0, watching, pending = false;
  const size = bytes => (bytes / 1048576).toFixed(1) + " MiB";

  function button(label, action) {
    const node = element("button", label);
    node.type = "button";
    node.onclick = async () => {
      if (pending && node !== cancel) return;
      node.disabled = true;
      try { await action(); }
      catch (error) { message.textContent = error.message; }
      finally { node.disabled = false; }
    };
    return node;
  }

  function check(text, name) {
    const label = element("label"), box = element("input");
    label.className = "check";
    box.type = "checkbox";
    if (name) box.id = name;
    label.append(box, " " + text);
    return {label, box};
  }
  const keep = check("另存一份战前世界", "keep-opening");
  const compress = check("压缩保留的回放", "compress-replays");
  const storage = element("details");
  storage.id = "studio-storage";
  storage.append(element("summary", "战前方案与回放存储"), keep.label, compress.label,
    element("small", "仅保存首场通过核对的开局。不会保留战役命令，也不能还原其余场次的随机种子。"));
  id("journal-group").after(storage);
  function options(body) {
    if (body.mode === "auto") {
      body.keep_opening = keep.box.checked;
      body.compress_replays = series ? zip.box.checked : compress.box.checked;
      body.record_inventory = true;
    }
    if (series) body.series_key = series;
  }

  const launch = button("战前方案与存储", async () => {
    dialog.showModal();
    message.textContent = "读取方案和批次…";
    await refresh();
  });
  launch.id = "open-studio";
  launch.setAttribute("aria-haspopup", "dialog");
  id("open-tests").after(launch);
  dialog.id = "studio";
  dialog.setAttribute("aria-label", "战前方案与存储");
  const heading = element("div"), tools = element("div"), count = element("input");
  const runSelection = button("重测所选", () => retest([...selected.values()]));
  const cancel = button("停止系列", async () => {
    stop = true;
    if (running) await api("cancel", null, {});
  });
  const compare = button("比较本系列", async () => Analysis.compare(completed));
  let completed = [];
  cancel.hidden = compare.hidden = true;
  heading.className = tools.className = "bar";
  heading.append(element("h2", "战前方案与存储"), button("刷新", refresh), button("关闭", () => dialog.close()));
  count.id = "studio-count";
  count.type = "number";
  count.min = "1";
  count.max = "500";
  count.value = "1";
  const countLabel = element("label", "每项场数 ");
  countLabel.append(count);
  const policy = id("retention").cloneNode(true);
  policy.id = "studio-retention";
  policy.setAttribute("aria-label", "系列存档保留方式");
  const zip = check("压缩回放", "studio-compress-replays");
  function applyDefaults(defaults) {
    // This dialog is built before the main panel receives its settings.
    policy.value = defaults.retention ?? id("retention").value;
    zip.box.checked = defaults.compress_replays === true;
  }
  const logs = element("ol");
  logs.className = "studio-log";
  tools.append(countLabel, policy, zip.label, runSelection, cancel, compare,
    button("预览清理所选批次的回放", previewTrim));
  tree.className = "studio-tree";
  message.setAttribute("role", "status");
  dialog.append(heading, element("small", "勾选方案或历史批次可按统一场数重测。原局测试沿用战前竞技场，接管双方战略行动。更换兵力、地形或科研请用重新配置。"),
    tools, message, logs, tree);
  dialog.oncancel = event => { if (pending) event.preventDefault(); };
  dialog.onclose = () => clearTimeout(watching);
  document.body.append(dialog);

  function updateCount() {
    runSelection.textContent = "重测所选 (" + selected.size + ")";
  }
  function toggle(key, text, value) {
    const {label, box} = check(text);
    box.checked = selected.has(key);
    box.onchange = () => {
      if (box.checked) selected.set(key, value);
      else selected.delete(key);
      updateCount();
    };
    return label;
  }

  async function previewTrim() {
    const batches = [...selected.values()].map(item => item.batch).filter(Boolean);
    if (!batches.length) throw new Error("请先勾选需要预览的历史测试批次。");
    const info = await post("preview", {batches});
    const report = "可清理 " + info.count + " 份回放，约 " + size(info.bytes) +
      " (压缩 " + size(info.packed) + "，普通 " + size(info.bytes - info.packed) + ")" +
      "。跳过收藏 " + info.protected + " 场，无法核实 " + info.unverified +
      " 场。保留战报、方案、开局与历史回合。";
    message.textContent = report;
    if (!info.count || !confirm(report + "\n删除后无法重新播放。确定清理？")) return;
    const result = await post("trim", {batches, token: info.token});
    await refresh();
    message.textContent = "已清理 " + result.count + " 份测试回放。";
  }

  async function direct(item, settings, line) {
    running = true;
    let offset = 0, batch, failure, done = false;
    try {
      SessionLog.begin();
      try { await post("run", {...item.ref, ...settings}); }
      catch (error) { SessionLog.failed(); throw error; }
      SessionLog.started();
      while (!done) {
        const next = await api("progress", {offset});
        offset = next.offset;
        done = next.done;
        if (next.events.length) SessionLog.refresh();
        for (const event of next.events) {
          if (event.job) batch = event.job.split(/[\\/]/).pop();
          if (event.error || event.line) failure = event.error || event.line;
          if (event.message) line.textContent = item.name + " · " + event.message;
          if (event.cancelled) stop = true;
          if (event.exit && !event.cancelled) throw new Error(failure || "结算失败，请查看运行日志。");
        }
        if (!done) await new Promise(resolve => setTimeout(resolve, 500));
      }
      return batch;
    } finally { running = false; }
  }

  async function retest(items) {
    if (running || !items.length) throw new Error("请先选择要重测的项目，并等当前测试结束。");
    const n = Number(count.value);
    if (!Number.isInteger(n) || n < 1 || n > 500) throw new Error("每项场数应为 1–500");
    if (items.some(item => !item.ref) &&
        !confirm("历史配置重测会替换当前战场配置。原战役命令未归档，将使用回合初的队伍和命令。继续？")) return;
    pending = true;
    stop = false;
    completed = [];
    series = "S" + Date.now().toString(36);
    const settings = {series_key: series, count: n, retention: policy.value,
      compress_replays: zip.box.checked, journal: id("capture-journal").checked};
    cancel.hidden = false;
    compare.hidden = true;
    logs.replaceChildren();
    tree.inert = true;
    message.textContent = "系列 " + series + " · 依次测试 " + items.length + " 项";
    try {
      for (const item of items) {
        if (stop) break;
        const line = element("li", item.name + " · 准备中");
        logs.append(line);
        try {
          let batch;
          if (item.ref) batch = await direct(item, settings, line);
          else {
            const recipe = await api("test-reuse", null, {batch: item.batch, keep: keepIds()});
            Object.assign(recipe.settings, settings, {mode: "auto"});
            await reuseBatch(null, recipe);
            if (stop) break;
            batch = await run();
          }
          if (!batch) throw new Error("未完成测试，请查看运行日志。");
          const report = await api("test-batch", {batch});
          const outcome = Metrics.outcomes(report.rows);
          line.textContent = [item.name, batch, report.completed + "/" + n + " 场",
            "我方胜 " + outcome.player, "敌方胜 " + outcome.enemy, "第三方胜 " + outcome.third,
            "有警告 " + report.rows.filter(r => r.warnings?.length).length + " 场"].join(" · ");
          completed.push(batch);
        } catch (error) { line.textContent = item.name + " · " + error.message; }
      }
    } finally {
      pending = false;
      cancel.hidden = true;
      compare.hidden = completed.length < 2;
      tree.inert = false;
      const label = series;
      series = "";
      await refresh();
      message.textContent = (stop ? "已停止" : "系列结束") + " · " + label + " · 查看历史测试可打开战报";
    }
  }


  async function newPlan(op, data, initial) {
    const name = prompt("战前方案名称", initial);
    if (!name) return;
    const plan = await post(op, {...data, name});
    expanded.add(plan.source_game);
    await refresh();
    message.textContent = "已保存 " + plan.name + " · v1";
  }

  async function reconfigure(player, enemy = player) {
    const recipe = await post("rebuild", {player, enemy, keep: keepIds()});
    if (!confirm(recipe.warnings.join("\n") + "\n替换当前配置？")) return false;
    return reuseBatch(null, recipe);
  }

  async function restoreHistory(ref) {
    // A direct retest identifies a frozen arena. Its source is not a .trn.
    const {plans} = await post("list");
    const plan = plans.find(p => p.id === ref.id);
    if (!ref.sha256 || plan?.versions[ref.version - 1]?.sha256 !== ref.sha256) {
      throw new Error("原方案版本已丢失或改变。请在「战前方案与存储」中从该批次保存新方案。");
    }
    return reconfigure(ref);
  }

  function planRow(plan, all) {
    const box = element("article"), controls = element("div");
    const ref = {id: plan.id, version: plan.head};
    const versionMenu = element("select"), review = element("small");
    versionMenu.setAttribute("aria-label", plan.name + " 的版本");
    const item = {name: plan.name, ref};
    controls.className = "bar";
    controls.append(toggle(plan.id, plan.name, item));
    plan.versions.forEach((v, i) => versionMenu.add(new Option("v" + (i + 1) +
      (plan.head === i + 1 ? " · 当前" : "") + " · " + v.sha256.slice(0, 8), i + 1)));
    versionMenu.value = ref.version;
    const edit = button("游戏内编辑", async () => {
      await post("edit", ref);
      await refresh();
      message.textContent = "请在隔离的竞技场中保存命令并退出游戏。不要推进回合。";
    });
    const undo = button("撤销编辑", async () => {
      await post("undo", ref);
      await refresh();
    });
    function renderChecks() {
      ref.version = Number(versionMenu.value);
      ref.sha256 = plan.versions[ref.version - 1].sha256;
      item.name = plan.name + " v" + ref.version;
      const checks = plan.versions[ref.version - 1].checks;
      const army = c => c.units + " 人 (指挥官 " + c.commanders + ")" +
        (c.unmatched ? " · " + c.unmatched + " 条命令未核对" : "");
      const parent = plan.parent;
      const origin = parent ? (all.find(p => p.id === parent.id)?.name ?? parent.id) +
        " v" + parent.version + " → " : "";
      review.textContent = origin + "来源 " + plan.batch + " · 我方 " + army(checks.player) + " · 敌方 " +
        army(checks.enemy) + (plan.editing ? " · 游戏内编辑中" : plan.message ? " · " + plan.message : "");
      edit.disabled = plan.editing || ref.version !== plan.head;
      undo.disabled = edit.disabled || !plan.undo;
    }
    versionMenu.onchange = renderChecks;
    renderChecks();
    controls.append(versionMenu, edit, undo, button("建立分支", () => newPlan("fork", ref, item.name + " 分支")),
      button("原局测试", () => retest([item])));
    box.append(controls, review);
    const opponent = element("select");
    opponent.setAttribute("aria-label", "重新配置时的敌方来源");
    opponent.add(new Option("敌方沿用此版本", ""));
    const refs = [];
    for (const other of all) {
      other.versions.forEach((v, i) => {
        refs.push({id: other.id, version: i + 1});
        opponent.add(new Option("敌方取自 " + other.name + " v" + (i + 1), refs.length));
      });
    }
    const rebuild = button("重新配置", async () => {
      const enemy = refs[Number(opponent.value) - 1] || ref;
      if (await reconfigure(ref, enemy)) dialog.close();
    });
    controls.append(opponent, rebuild);
    return box;
  }

  function batchRow(batch, plans) {
    const box = element("div"), ref = batch.plan;
    box.className = "bar studio-batch";
    const name = batch.name || batch.batch;
    const origin = ref ? (plans.find(p => p.id === ref.id)?.name ?? ref.id) + " v" + ref.version + " → " : "";
    const title = (batch.favorite ? "★ " : "") + origin + name + " · " +
      (batch.mode === "prebattle" ? "战前存档" : batch.completed + "/" + batch.count + " 场") +
      (batch.series ? " · " + batch.series : "");
    const label = toggle(batch.batch, title, {name, batch: batch.batch, ref});
    label.querySelector("input").disabled = batch.status === "running";
    const when = new Date(batch.time * 1000).toLocaleDateString("zh-CN");
    box.append(label, element("small", when + " · 保留 " + batch.retained + " · " + size(batch.size)));
    if (batch.can_recover && batch.status !== "running") {
      box.append(button("保存为战前方案", () => newPlan("create", {batch: batch.batch}, name)));
    }
    return box;
  }

  async function refresh() {
    clearTimeout(watching);
    const ticket = ++version;
    const [{plans, warnings}, data] = await Promise.all([post("list"), api("tests")]);
    if (ticket !== version) return;
    selected.clear();
    updateCount();
    tree.replaceChildren();
    const groups = new Map();
    function group(game, turn) {
      if (!groups.has(game)) groups.set(game, new Map());
      const turns = groups.get(game);
      if (!turns.has(turn)) turns.set(turn, []);
      return turns.get(turn);
    }
    for (const plan of plans) group(plan.source_game, plan.settings.player.turn).push(planRow(plan, plans));
    for (const batch of data.entries) group(batch.game, batch.turn).push(batchRow(batch, plans));
    for (const [game, turns] of groups) {
      const fold = element("details");
      fold.append(element("summary", game + " · " + turns.size + " 个回合"));
      fold.open = expanded.has(game) || !tree.childElementCount;
      fold.ontoggle = () => { if (fold.open) expanded.add(game); else expanded.delete(game); };
      for (const [turn, nodes] of [...turns].sort((a,b) => b[0] - a[0])) {
        fold.append(element("h3", "回合 " + (turn ?? "未知")), ...nodes);
      }
      tree.append(fold);
    }
    message.textContent = [plans.length + " 个方案 · " + data.entries.length + " 批测试 · 共 " +
      size(data.entries.reduce((total, row) => total + row.size, 0)) + " (仅批次)",
      !plans.length ? "先生成战前存档，或勾选另存战前世界后测试，再从批次保存方案。" : "",
      ...warnings, ...data.warnings].filter(Boolean).join(" ");
    if (plans.some(p => p.editing)) {
      const poll = async () => {
        if (!dialog.open) return;
        try {
          if (!pending && !(await post("list")).plans.some(p => p.editing)) return await refresh();
          watching = setTimeout(poll, 1800);
        } catch (error) { message.textContent = error.message; }
      };
      watching = setTimeout(poll, 1800);
    }
  }

  return {options, applyDefaults, restoreHistory, viewTurn: libraryId => post("view", {libraryId})};
})();
