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
  const reminder = element("small");
  reminder.id = "opening-reminder";
  function remind() {
    if (keep.box.disabled) {
      reminder.textContent = "要塞战可保存配置方案和选定回放, 不另存战前世界.";
      return;
    }
    reminder.textContent = id("mode").value === "prebattle" ? "生成可编辑的战前存档." :
      keep.box.checked ? "将另存首个已核对开局, 可在历史测试中恢复方案." :
        "当前未另存开局. 如需从战报恢复战前方案, 请展开存储设置勾选另存.";
  }
  keep.box.onchange = remind;
  const compress = check("压缩保留的回放", "compress-replays");
  const storage = element("details");
  storage.id = "studio-storage";
  storage.append(element("summary", "战前方案与回放存储"), keep.label, compress.label,
    element("small", "仅保存首场通过核对的开局。不会保留战役命令，也不能还原其余场次的随机种子。"));
  id("journal-group").after(storage, reminder);
  const create = element("button", "创建战前方案");
  create.id = "create-opening";
  create.type = "button";
  create.onclick = async () => {
    if (running || pending) return;
    create.disabled = true;
    try {
      request("prebattle");
      const sources = sourceIds();
      const estimate = await post("estimate", sources);
      const label = "T" + turns.player.turn + " · " + armies.player.nation.value + " 对 " + armies.enemy.nation.value;
      const name = prompt("方案名称 (最多 80 字) · " + label + "\n将保留战前批次和独立版本 v1. 主来源文件 " +
        size(estimate.inputs) + ", 预计需约 " + size(estimate.estimate) + ", 可用 " + size(estimate.free) +
        ". 追加来源、模组资源与压缩率可改变实际大小.", label)?.trim();
      if (!name) return;
      if (name.length > 80) throw new Error("方案名称过长, 请缩短到 80 字以内.");
      if (sources.id !== turns.player?.id || sources.enemy_id !== turns.enemy?.id) throw new Error("来源已更改, 请重试.");
      const batch = await run("prebattle");
      if (!batch) return;
      const plan = await post("create", {batch,name});
      expanded.add(plan.settings.campaign_id || batch);
      dialog.showModal();
      await refresh();
      message.textContent = plan.name + " · v1 · " + plan.versions[0].sha256.slice(0,10) + " · 来源 " + batch;
      status(message.textContent);
    } catch (error) { status(error.message); }
    finally { create.disabled = false; }
  };
  id("start").after(create);
  function options(body) {
    if (body.mode === "auto") {
      body.keep_opening = !body.fort_battle && keep.box.checked;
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
  const runSelection = button("检查并重测", () => checkSeries([...selected.values()]));
  const picks = element("div");
  picks.className = "bar studio-picks";
  const launchSeries = button("开始可用项", () => retest(ready));
  let ready = [];
  launchSeries.hidden = true;
  const previewLog = element("ol");
  previewLog.className = "studio-log";
  const cancel = button("停止系列", async () => {
    stop = true;
    if (running) await api("cancel", null, {});
  });
  const compare = button("比较本系列", async () => Analysis.compare(completed));
  const workers=element("small");
  let seriesLog;
  const download=button("导出本系列日志",()=>seriesLog.save());
  download.hidden=workers.hidden=true;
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
  tools.append(countLabel, policy, zip.label, runSelection, cancel, compare, download,
    button("预览清理所选批次的回放", previewTrim));
  tree.className = "studio-tree";
  message.setAttribute("role", "status");
  dialog.append(heading, element("small", "勾选方案或历史批次可按统一场数重测。原局测试沿用战前竞技场，接管双方战略行动。更换兵力、地形或科研请用重新配置。"),
    tools, picks, message, previewLog, launchSeries, workers, logs, tree);
  dialog.oncancel = event => { if (pending) event.preventDefault(); };
  dialog.onclose = () => clearTimeout(watching);
  document.body.append(dialog);

  let checkRevision = 0;
  function updateCount() {
    ++checkRevision;
    runSelection.textContent = "检查并重测 (" + selected.size + ")";
    ready = [];
    launchSeries.hidden = true;
    previewLog.replaceChildren();
    picks.replaceChildren();
    for (const [key,item] of selected) {
      picks.append(button(item.name + " ×", async () => {
        selected.delete(key);
        await refresh();
      }));
    }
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
    ready = [];
    ++checkRevision;
    launchSeries.hidden = true;
    previewLog.replaceChildren(...info.batches.map(b => element("li", b.batch + " · " + b.count + " 份 · " +
      size(b.bytes) + " · 收藏 " + b.protected + " · 无法核实 " + b.unverified)));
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
      catch (error) { SessionLog.failed(error); throw error; }
      SessionLog.started();
      while (!done) {
        const next = await api("progress", {offset});
        offset = next.offset;
        done = next.done;
        if (next.events.length) SessionLog.progress(next.events);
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
    } finally { SessionLog.stop(); running = false; }
  }

  async function checkSeries(items) {
    if (running || !items.length) throw new Error("请先选择要重测的项目, 并等当前测试结束.");
    const snapshot = structuredClone(items);
    message.textContent = "逐项核对版本、回合、地图及模组…";
    launchSeries.hidden = true;
    previewLog.replaceChildren();
    const ticket = ++checkRevision;
    const checks = await post("preflight", {items:snapshot});
    if (checkRevision !== ticket) return;
    ready = snapshot.filter((item,i) => {
      const {ready,notes} = checks[i];
      previewLog.append(element("li",[item.name,ready ? "可用" : "需补齐",...notes].join(" · ")));
      return ready;
    });
    message.textContent = "可用 " + ready.length + " / " + snapshot.length + " 项. 开始时将再次核对来源.";
    launchSeries.textContent = "开始可用项 (" + ready.length + ")";
    launchSeries.hidden = !ready.length;
  }

  async function retest(items) {
    if (running || !items.length) throw new Error("请先选择要重测的项目，并等当前测试结束。");
    const n = Number(count.value);
    if (!Number.isInteger(n) || n < 1 || n > 500) throw new Error("每项场数应为 1–500");
    if (items.some(item => !item.ref) &&
        !confirm("历史配置重测会替换当前战场配置。原战役命令未归档，将使用回合初的队伍和命令。\n"+
          replacementLoss(["player","enemy"])+"\n继续？")) return;
    pending = true;
    launchSeries.hidden = true;
    stop = false;
    completed = [];
    series = "S" + Date.now().toString(36);
    seriesLog=SessionLog.series(series,workers);
    download.hidden=true;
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
        seriesLog.next();
        const line = element("li", item.name + " · 准备中");
        logs.append(line);
        try {
          let batch;
          if (item.ref) batch = await direct(item, settings, line);
          else {
            const recipe = await api("test-reuse", null, {batch: item.batch, keep: keepIds()});
            Object.assign(recipe.settings, settings, {mode: "auto"});
            if (!await reuseBatch(null, recipe)) break;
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
      seriesLog.finish();
      download.hidden=false;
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
    expanded.add(plan.settings.campaign_id || plan.batch);
    if (plan.parent) expanded.add(plan.parent.id);
    await refresh();
    message.textContent = "已保存 " + plan.name + " · v1";
  }

  async function reconfigure(player, enemy = player) {
    const recipe = await post("rebuild", {player, enemy, keep: keepIds()});
    if (!confirm([...recipe.warnings,replacementLoss(["player","enemy"]),"替换当前配置？"].filter(Boolean).join("\n"))) return false;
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

  function planRow(plan, all, batches) {
    const box = element("article"), controls = element("div");
    box.id="studio-"+plan.id;
    const metadata=element("details"), links=element("details");
    const tags=element("input"), name=element("input"), notes=element("textarea");
    metadata.append(element("summary","方案信息 · "+(plan.tags||[]).join(" / ")));
    for (const [title,input,value,limit] of [["名称",name,plan.name,80],["标签，用逗号隔开",tags,(plan.tags||[]).join(", "),680],
      ["备注",notes,plan.notes||"",4000]]) {
      const label=element("label",title);
      input.value=value; input.maxLength=limit;
      label.append(input); metadata.append(label);
    }
    metadata.append(button("保存方案信息",async()=>{
      const result=await post("annotate",{id:plan.id,version:plan.head,sha256:plan.versions[plan.head-1].sha256,
        revision:plan.revision||0,name:name.value,notes:notes.value,tags:tags.value.split(/[,，]/).map(t=>t.trim()).filter(Boolean)});
      for (const v of selected.values()) if (!v.batch && v.ref?.id===plan.id) v.name=result.name+" v"+v.ref.version;
      await refresh();
    }));
    const ref = {id: plan.id, version: plan.head};
    const versionMenu = element("select"), review = element("small");
    versionMenu.setAttribute("aria-label", plan.name + " 的版本");
    const item = {name: plan.name, ref};
    controls.className = "bar";
    const chosen = check(plan.name);
    controls.append(chosen.label);
    const key = () => plan.id + ":" + ref.version;
    chosen.box.onchange = () => {
      if (chosen.box.checked) selected.set(key(), structuredClone(item));
      else selected.delete(key());
      updateCount();
    };
    plan.versions.forEach((v, i) => versionMenu.add(new Option("v" + (i + 1) +
      (plan.head === i + 1 ? " · 当前" : "") + " · " + v.sha256.slice(0, 8), i + 1)));
    const saved = [...selected.values()].find(x => !x.batch && x.ref?.id === plan.id);
    versionMenu.value = saved && plan.versions[saved.ref.version - 1] ? saved.ref.version : ref.version;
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
      chosen.box.checked = selected.get(key())?.ref.sha256 === ref.sha256;
      const checks = plan.versions[ref.version - 1].checks;
      const army = c => c.units == null || c.commanders == null ? "兵力未知" :
        c.units + " 人 (指挥官 " + c.commanders + ")" +
        (c.unmatched ? " · " + c.unmatched + " 条命令未核对" : "");
      const parent = plan.parent;
      const origin = parent ? (all.find(p => p.id === parent.id)?.name ?? parent.id) +
        " v" + parent.version + " → " : "";
      review.textContent = origin + "来源 " + plan.batch + " · 我方 " + army(checks.player) + " · 敌方 " +
        army(checks.enemy) + (plan.editing ? " · 游戏内编辑中" : plan.message ? " · " + plan.message : "");
      edit.disabled = plan.editing || ref.version !== plan.head;
      undo.disabled = edit.disabled || !plan.undo;
      const same=r=>r?.id===plan.id && r.version===ref.version && r.sha256===ref.sha256;
      const targets=[];
      const uses=(row,sources,label,key)=>{
        const sides=["player","enemy"].filter(s=>Array.isArray(sources?.[s]) && sources[s].some(same)).map(s=>s==="player"?"我方":"敌方");
        if (sides.length) targets.push([label+" · "+sides.join(" + ")+"取兵 · "+row,key]);
      };
      for (const p of all) {
        if (same(p.parent)) targets.push(["直接分支 · "+p.name,p.id]);
        uses(p.name,p.settings.plan_sources,"衍生方案",p.id);
      }
      for (const b of batches) {
        const title=[b.name,b.batch].filter(Boolean).join(" · ");
        if (same(b.plan)) targets.push(["原局测试 · "+title,b.batch]);
        uses(title,b.plan_sources,"重建测试",b.batch);
      }
      links.replaceChildren(element("summary","v"+ref.version+" 引用 · "+targets.length));
      for (const [title,key] of targets) links.append(button(title,()=>{
        const target=id("studio-"+key);
        if (!target) return;
        for (let p=target.parentElement;p;p=p.parentElement) if (p.tagName==="DETAILS") p.open=true;
        target.scrollIntoView({block:"center"});
        target.querySelector("input")?.focus({preventScroll:true});
      }));
    }
    versionMenu.onchange = renderChecks;
    renderChecks();
    controls.append(versionMenu, edit, undo, button("建立分支", () => newPlan("fork", ref, item.name + " 分支")),
      button("原局测试", () => checkSeries([item])));
    box.append(controls, review, metadata, links);
    const opponent = element("select");
    opponent.setAttribute("aria-label", "重新配置时的敌方来源");
    opponent.add(new Option("敌方沿用此版本", ""));
    const refs = [];
    for (const other of all) {
      other.versions.forEach((v, i) => {
        refs.push({id: other.id, version: i + 1, sha256: v.sha256});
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
    box.id="studio-"+batch.batch;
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
      box.append(element("small", "可恢复开局"));
      box.append(button("保存为战前方案", () => newPlan("create", {batch: batch.batch}, name)));
    }
    return box;
  }

  async function refresh() {
    clearTimeout(watching);
    const ticket = ++version;
    const [{plans, warnings}, data] = await Promise.all([post("list"), api("tests")]);
    if (ticket !== version) return;
    updateCount();
    tree.replaceChildren();
    const groups = new Map(), byId = new Map(plans.map(plan => [plan.id,plan]));
    for (const {ref, name} of selected.values()) {
      if (ref && byId.get(ref.id)?.versions[ref.version - 1]?.sha256 !== ref.sha256) {
        warnings.push(name + " 已更改或移除。请核对已选版本。");
      }
    }
    const children = new Map(), seen = new Set();
    const identity = plan => plan.settings.campaign_id || plan.batch;
    function group(key, game, turn) {
      if (!groups.has(key)) groups.set(key, {game, turns:new Map()});
      const {turns} = groups.get(key);
      if (!turns.has(turn)) turns.set(turn, []);
      return turns.get(turn);
    }
    function branch(plan) {
      const node = planRow(plan,plans,data.entries);
      seen.add(plan.id);
      const forks = children.get(plan.id) ?? [];
      if (forks.length) {
        const fold = element("details");
        fold.className = "studio-branches";
        fold.append(element("summary",forks.length + " 个分支"));
        fold.open = expanded.has(plan.id) || forks.some(p => [...selected.values()].some(x => x.ref?.id === p.id));
        fold.ontoggle = () => { if (fold.open) expanded.add(plan.id); else expanded.delete(plan.id); };
        for (const child of forks) if (!seen.has(child.id)) fold.append(branch(child));
        node.append(fold);
      }
      return node;
    }
    const roots = [];
    for (const plan of plans) {
      const parent = byId.get(plan.parent?.id);
      if (!parent || identity(parent) !== identity(plan) ||
          parent.versions[plan.parent.version - 1]?.sha256 !== plan.parent.sha256) roots.push(plan);
      else {
        if (!children.has(parent.id)) children.set(parent.id,[]);
        children.get(parent.id).push(plan);
      }
    }
    // Keep orphans and damaged cycles visible without following an edge twice.
    for (const plan of [...roots,...plans]) if (!seen.has(plan.id)) {
      group(identity(plan),plan.source_game,plan.settings.player.turn).push(branch(plan));
    }
    const histories=new Map();
    for (const batch of data.entries) {
      if (typeof batch.series!=="string" || !/^[a-zA-Z0-9_-]{1,64}$/.test(batch.series)) continue;
      if(!histories.has(batch.series)) histories.set(batch.series,[]);
      histories.get(batch.series).push(batch);
    }
    for (const batch of data.entries) {
      const origin = byId.get(batch.plan?.id);
      const node=batchRow(batch,plans), history=histories.get(batch.series);
      if (history && history[0]===batch) {
        const runs=history.slice().sort((a,b)=>a.time-b.time).map(b=>b.batch);
        node.append(button("导出历史系列日志 · "+runs.length+" 批",()=>SessionLog.series(batch.series,null,runs).save()));
      }
      group(batch.campaign_id || (origin && identity(origin)) || batch.batch,batch.game,batch.turn).push(node);
    }
    for (const [key, {game,turns}] of groups) {
      const fold = element("details");
      fold.append(element("summary", game + " · " + (key.startsWith("Arena") ? "独立记录 " + key : key.slice(0,8)) +
        " · " + turns.size + " 个回合"));
      fold.open = expanded.has(key) || !tree.childElementCount;
      fold.ontoggle = () => { if (fold.open) expanded.add(key); else expanded.delete(key); };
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

  return {options, remind, applyDefaults, restoreHistory, viewTurn: libraryId => post("view", {libraryId})};
})();
