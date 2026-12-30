"use strict";

// A retest is a fresh submission, never a replay of a saved command line.
// Source tokens are returned by the server for this dialog only.
const Retest = (() => {
  const strategy = typeof module === "undefined" ? Strategy : require("./strategy.js");
  const fields = (obj, keys) => Object.fromEntries(keys.filter(k => obj[k] !== undefined).map(k => [k, obj[k]]));
  const primary = p => p.kind === "own" && !p.file_index;
  // Match the order ledger and projected siege. The general roster's
  // "to/" filter also includes sneaking groups and remains available there.
  const marches = [1, 46];

  function targets(live) {
    const options = new Map();
    for (const group of live.groups) {
      for (const unit of group.units) {
        const order = unit.commander && unit.order;
        if (!order) continue;
        const key = order.destination && marches.includes(order.code) ? "to/" + order.destination :
          [31,32].includes(order.code) ? order.code + "/" + group.province : "";
        if (!key) continue;
        if (!options.has(key)) options.set(key, []);
        options.get(key).push(unit.commander);
      }
    }
    return options;
  }

  function selectTarget(group, key) {
    const [command, destination] = key.split("/");
    const groups = strategy.groups(group.units);
    if (command === "to" || command === "combined") {
      if (command === "combined" && Number(destination) === group.province) return groups.get("32/");
      return new Set(marches.flatMap(code => [...(groups.get(code + "/" + destination) ?? [])]));
    }
    if (Number(destination) !== group.province) return;
    return groups.get(command + "/");
  }

  function prepare(recipe, target = "") {
    const {settings: s, live, sources} = recipe;
    const warnings = [...recipe.warnings];
    const request = fields(s, ["terrain", "attacker", "pd", "dominion", "conditions", "fort_battle", "world_options",
      "journal", "keep_opening", "compress_replays", "count", "retention", "mode"]);
    const saved = new Map(s.player.picks.filter(primary).map(p => [p.province, p]));
    const current = new Map(live.groups.map(g => [g.province, g]));
    const useOrders = Boolean(target || s.player.pretender || saved.size);
    if (!useOrders) {
      if (s.player.picks.length) warnings.push("我方沿用历史来源，不使用主回合命令。");
      else if (s.attacker === "enemy" && s.fort_battle?.mode === "storm")
        warnings.push("我方仅由要塞自动守卫防守，不使用主回合命令。");
      else if (s.attacker === "enemy" && !s.fort_battle && s.pd > 0)
        warnings.push("我方仅由省防部队防守，不使用主回合命令。");
      else throw Error("原配置没有我方主回合现有部队。请选择最新目的省，或使用「复制配置」。");
    }
    if (target && !live.orders_hash) throw Error("无法按目的省改选，请先在游戏中保存命令。");
    if (target.startsWith("combined/")) {
      const inside = Number(target.split("/")[1]);
      request.fort_battle = {...request.fort_battle, inside:[inside]};
    }
    if (useOrders && !live.orders_hash) warnings.push((live.stale_orders ? "命令不匹配" : "未找到命令") + "，将使用回合初状态。");
    if (target) warnings.push("按最新命令替换主回合的选兵和筛选，包括其他来源省，不自动计入潜行调入的部队。追加回合、战报和单选神明仍保留。请核对改隶与手动排除。");
    if (s.order_snapshot_warning) warnings.push(s.order_snapshot_warning);

    const pickKeys = ["kind", "province", "phase", "nation", "copy", "seq", "seed", "attacker", "defender",
      "excluded", "adjustments", "formation", "groups", "deployTroops", "rosterHash", "turn", "title"];
    for (const side of ["player", "enemy"]) {
      const army = s[side];
      const next = request[side] = {
        ...fields(army, ["research", "researchEvidence", "inherit", "gear_hp"]),
        nation: army.source_nation ?? army.nation, picks: []
      };
      next.research ??= {};
      if (side === "enemy") next.assumptions = army.assumptions ?? {};
      for (const p of army.picks) {
        if (side === "player" && primary(p)) continue;
        // Even when the previous enemy and primary shared a file, the
        // enemy now binds to the verified, order-free historical token.
        const src = sources[p.file_index ?? (side === "enemy" ? 1 : 0)];
        const pick = {...fields(p, pickKeys), sourceId: src.id};
        if (p.kind !== "custom" && p.layouts?.length) pick.layouts = structuredClone(p.layouts);
        next.picks.push(pick);
      }
      if (army.pretender) {
        const old = fields(army.pretender, ["nation", "uid", "items", "original", "originalScript"]);
        if (side === "player") {
          if (!live.god || live.god.uid !== old.uid) throw Error("无法核对我方单选神明，请重新选兵。");
          const updated = strategy.refreshGear(old, live.god.equipment);
          next.pretender = {...updated.edit, originalScript:live.god.script.slots.map(s => s.id ?? s.marker)};
          if (updated.reset) warnings.push("神明装备已变，已撤销冲突的换装。");
        } else next.pretender = old;
      }
    }

    const picks = [];
    for (const p of target ? current.keys() : saved.keys()) {
      const group = current.get(p), old = saved.get(p);
      if (!group) throw Error("无法核对我方省 " + p + " 的原名单，请重新选兵。");
      const chosen = target ? selectTarget(group, target) : null;
      if (target && !chosen?.size) continue;
      const excluded = target ? group.units.filter(u => !chosen.has(u.key) &&
        !strategy.sameGod(u, request.player.pretender && live.god)).map(u => u.key) : old.excluded ?? [];
      const keys = new Set(group.units.map(u => u.key));
      if (excluded.some(key => !keys.has(key))) throw Error("省 " + p + " 原筛选中的单位已改变，请重新核对。");
      const {adjustments, reset} = strategy.refreshAdjustments(old ?? {}, group.units);
      const edits = adjustments.filter(a => !excluded.includes(a.key));
      if (reset) warnings.push("省 " + p + " 已撤销 " + reset + " 处冲突换装。");
      const pick = {...group.pick, excluded, sourceId: live.id, turn: live.turn,
        rosterHash: group.rosterHash, with_orders: Boolean(live.orders_hash)};
      if (edits.length) pick.adjustments = edits;
      // Never rebind an override to the replacement order snapshot. The
      // worker checks the saved commander and original slots before applying.
      if (old?.layouts?.length) pick.layouts = structuredClone(old.layouts);
      if (!target && old.deployTroops) pick.deployTroops = old.deployTroops;
      picks.push(pick);
    }
    if (target && !picks.length) throw Error("没有找到对应的移动命令。");
    for (const [province, old] of saved) {
      if (!old.layouts?.length) continue;
      if (!picks.some(p => p.province === province))
        warnings.push("省 " + province + " 未按新目的地入选, 未沿用其布阵调整。");
      else if (target || s.orders_hash !== live.orders_hash)
        warnings.push("省 " + province + " 的选兵或命令已重新读取, 只应用与当前编队仍匹配的布阵调整。");
    }
    if (!target) {
      // Preserve source order for merged selections and tactical tie breaks.
      request.player.picks = s.player.picks.map(p => primary(p) ? picks.shift() : request.player.picks.shift());
    } else request.player.picks.unshift(...picks);
    request.count ??= 1;
    request.retention ??= "reports_only";
    request.record_inventory = true;
    if (useOrders) request.retest_orders_hash = live.orders_hash;
    return {body:{id:live.id, enemy_id:sources[1].id, request}, warnings};
  }

  function selectionNotes(live, request, snapshot) {
    if (snapshot && "retest_orders_hash" in request && snapshot.orders_hash !== request.retest_orders_hash)
      throw Error("命令已发生变化，请重新读取。");
    // Cross-source exclusions apply by identity, not UID alone. Show the
    // merged selection computed by the same decoder used for the battle.
    const actual = snapshot && new Set(snapshot.player.units.filter(u => u.source === 0).map(u => u.uid));
    const groups = new Map(live.groups.map(g => [g.province, g.units]));
    const notes = [];
    for (const pick of request.player.picks) {
      if (pick.kind === "custom") {
        notes.push("保留自建军 · " + pick.groups.length + " 组");
        continue;
      }
      if (pick.sourceId !== live.id) {
        if (pick.excluded?.length) {
          const turn = pick.turn == null ? "" : " T" + pick.turn;
          notes.push("我方历史来源" + turn + " 省 " + pick.province + " · 保留原排除项 " + pick.excluded.join("，"));
        }
        continue;
      }
      const blocked = new Set(pick.excluded);
      const selected = groups.get(pick.province).filter(u => !blocked.has(u.key) &&
        !strategy.sameGod(u, request.player.pretender && live.god));
      const kept = actual ? selected.filter(u => actual.has(u.uid)) : selected;
      const names = kept.filter(u => u.commander).map(u => u.commander + " · " + strategy.orderLabel(u.order));
      const source = "省 " + pick.province;
      notes.push((actual ? "" : "合并前 ") + source + " · " + kept.length + " 人" +
        (names.length ? " · " + names.join("，") : ""));
      if (kept.length !== selected.length) {
        const omitted = selected.filter(u => !actual.has(u.uid)).map(u => (u.commander || u.name) + " #" + u.uid);
        notes.push("请核对其他来源的排除项或重复记录。合并后未从主回合" + source + "出战的单位有 " + omitted.join("，"));
      }
    }
    if (request.player.pretender) notes.push("单选神明 · " + live.god.commander + " #" + live.god.uid);
    // Changing the destination can remove a real captain while retaining
    // the attached custom group. Show the merger's warnings before hosting.
    for (const [side, title] of [["player","我方"],["enemy","敌方"]]) {
      for (const warning of snapshot?.[side]?.warnings ?? []) notes.push(title + " · " + warning);
    }
    return notes;
  }

  function button(text, action) {
    const b = element("button", text);
    b.type = "button";
    b.onclick = action;
    return b;
  }

  async function submit(body, status, state) {
    SessionLog.begin();
    try {
      try { await api("run", null, body); }
      catch (err) { SessionLog.failed(err); throw err; }
      SessionLog.started();
      state.active = true;
      if (state.stopped) {
        try { await api("cancel", null, {}); }
        catch (err) { status.textContent = err.message; }
      }
      let offset = 0, job, error;
      for (;;) {
        const next = await api("progress", {offset});
        offset = next.offset;
        if (next.events.length) SessionLog.progress(next.events);
        for (const event of next.events) {
          if (event.job) job = event.job.split(/[\\/]/).pop();
          if (event.message) status.textContent = event.message;
          if (event.error || event.line) error = event.error || event.line;
          if (event.cancelled) state.stopped = true;
          else if (event.exit) throw Error(error || "结算失败，请查看日志。");
        }
        if (next.done) break;
        await new Promise(resolve => setTimeout(resolve, 500));
      }
      if (!job) throw Error("没有生成测试批次。");
      return job;
    } finally {
      state.active = false;
      SessionLog.stop();
    }
  }

  async function open(batches, refresh) {
    if (running || !batches.length) throw Error("请选择历史批次并等当前测试结束。");
    const dialog = element("dialog"), list = element("section"), footer = element("footer");
    dialog.id = "retest-dialog";
    dialog.setAttribute("aria-label", "按最新命令复测");
    const state = {active:false, stopped:false};
    const message = element("span");
    message.setAttribute("role", "status");
    const close = button("关闭", () => dialog.close());
    const check = button("重新读取", () => load());
    const start = button("开始复测", () => execute());
    let seriesLog;
    const workers=element("small"), download=button("导出本系列日志",()=>seriesLog.save());
    download.hidden=workers.hidden=true;
    start.className = "primary";
    const cancel = button("停止复测", async () => {
      state.stopped = true;
      message.textContent = "正在停止复测…";
      if (state.active) {
        try { await api("cancel", null, {}); }
        catch (err) { message.textContent = err.message; }
      }
    });
    cancel.hidden = true;
    footer.className = "bar";
    footer.append(message, cancel, check, start, download, close, workers);
    dialog.append(element("h2", "按最新命令复测"),
      element("p", "按原回合内容匹配当前存档，仅重读我方主回合的命令。敌方、科研、地形和省防沿用原设置。不会更改战场草稿、原存档或旧批次。"),
      list, footer);
    document.body.append(dialog);
    const items = [];
    let loading = false, changed = false;
    function update() {
      const ready = items.filter(x => x.body);
      start.disabled = loading || !ready.length || items.some(x => x.pending);
      start.textContent = "开始可用项 (" + ready.length + "/" + batches.length + ")";
      if (!loading) message.textContent = "预计 " + ready.reduce((n, x) => n + x.body.request.count, 0) + " 场";
    }
    async function load() {
      loading = check.disabled = true;
      list.replaceChildren();
      items.length = 0;
      update();
      const keep = [keepIds()];
      for (const batch of batches) {
        if (!dialog.open) return;
        message.textContent = "正在核对 " + batch;
        const card = element("article"), line = element("p"), controls = element("div"), preview = element("div");
        controls.className = "bar";
        card.append(element("strong", batch), controls, preview, line);
        list.append(card);
        const item = {batch, controls, line};
        items.push(item);
        try {
          const recipe = await api("test-latest", null, {batch, keep:keep.join(","), live:turns.player?.id});
          const {settings:s, live} = recipe;
          keep.push(live.id, ...recipe.sources.map(src => src.id));
          const same = live.orders_hash && live.orders_hash === s.orders_hash;
          const hash = h => h ? h.slice(0, 10) : "无";
          const mode = typeof FortBattle === "undefined" ? "" : FortBattle.describe(s.fort_battle);
          controls.before(element("p", [live.game, "T" + live.turn, mode, "敌方 #" + (s.enemy.source_nation ?? s.enemy.nation),
            "省防 " + (s.pd ?? 0), "命令 " + hash(s.orders_hash) + " → " + hash(live.orders_hash),
            same ? "命令未变" : ""].filter(Boolean).join(" · ")));
          const choice = element("select"), amount = element("input"), policy = id("retention").cloneNode(true);
          policy.removeAttribute("id");
          const directions = targets(live);
          const choices = [...directions].map(([key, names]) => {
            const [command, province] = key.split("/");
            const title = command === "to" ? "前往" : command === "31" ? "强攻" : "突围";
            return [key, "按最新命令改选 · " + title + "省 " + province + " (" + names.length + " 将)"];
          });
          if (s.fort_battle?.mode === "combined" && s.attacker === "player") {
            for (const key of directions.keys()) {
              if (key.startsWith("32/") && directions.has("to/" + key.slice(3)))
                choices.push(["combined/" + key.slice(3), "突围及前往省 " + key.slice(3) + " 的援军"]);
            }
          }
          options(choice, choices, "保留原参战人员");
          amount.type = "number";
          amount.min = 1; amount.max = 500;
          amount.value = s.count ?? 1;
          policy.value = s.retention ?? "reports_only";
          const label = (title, node) => { const l = element("label",title); l.append(node); controls.append(l); };
          label("选兵", choice);
          if (s.mode === "auto") {
            label("场数", amount);
            label("多场回放", policy);
            controls.append(element("small","单场保留完整存档"));
          } else controls.append(element("span", "仅生成战前存档"));
          let revision = 0;
          async function inspect() {
            const ticket = ++revision;
            item.body = null;
            item.pending = true;
            update();
            preview.replaceChildren();
            line.className = "";
            line.textContent = "正在对照命令与布阵…";
            try {
              const {body, warnings} = prepare(recipe, choice.value);
              const comparison = element("div");
              let snapshot;
              try { snapshot = await api("order-snapshot", null, body); }
              catch (err) { warnings.push("无法对照布阵，将以实际开战为准。 " + err.message); }
              if (ticket !== revision) return;
              const notes = selectionNotes(live, body.request, snapshot);
              for (const note of [...notes, ...warnings]) preview.append(element("p", note));
              preview.append(comparison);
              try { OrderComparison.preview(comparison, s.order_snapshot, snapshot); }
              catch (err) { comparison.textContent = "布阵记录无法比较。 " + err.message; }
              body.request.count = amount.valueAsNumber || 0;
              item.body = body;
              line.textContent = "可以复测";
            } catch (err) {
              if (ticket !== revision) return;
              line.className = "error";
              line.textContent = err.message;
            } finally {
              if (ticket === revision) { item.pending = false; update(); }
            }
          }
          item.amount = amount;
          item.policy = policy;
          choice.onchange = inspect;
          amount.oninput = () => {
            if (item.body) item.body.request.count = amount.valueAsNumber || 0;
            update();
          };
          await inspect();
        } catch (err) { line.className = "error"; line.textContent = err.message; }
      }
      loading = check.disabled = false;
      update();
    }
    async function execute() {
      if (!paths.engine) { message.textContent = "请先配置游戏程序。"; return; }
      const ready = items.filter(x => x.body);
      for (const item of ready) {
        const n = item.amount.valueAsNumber;
        if (!Number.isInteger(n) || n < 1 || n > 500) {
          message.textContent = "场数应为 1–500。";
          item.amount.focus();
          return;
        }
      }
      if (running || !ready.length) return;
      state.stopped = false;
      running = close.disabled = check.disabled = start.disabled = true;
      cancel.hidden = false;
      for (const item of items) item.controls.inert = true;
      const series = "S" + Date.now().toString(36);
      seriesLog=SessionLog.series(series,workers);
      download.hidden=true;
      let completed = 0;
      try {
        for (const [index, item] of ready.entries()) {
          if (state.stopped) break;
          seriesLog.next();
          const {line, body, batch} = item;
          message.textContent = "复测 " + (index+1) + "/" + ready.length;
          body.output = paths.output;
          Object.assign(body.request, {engine:paths.engine, count:item.amount.valueAsNumber,
            retention:item.policy.value, series_key:series, retest_of:batch});
          try {
            const after = await submit(body, line, state);
            changed = true;
            const entry = await api("test-batch", {batch:after});
            const rows = Metrics.scoredRows(entry.rows), outcome = Metrics.outcomes(rows);
            line.textContent = [after, entry.mode === "auto" ?
              "计分 " + rows.length + "/" + entry.count + " · 我方胜 " + outcome.player + " · 敌方胜 " + outcome.enemy +
              " · 第三方胜 " + outcome.third + " · " + Metrics.warningTitle(entry.rows) : "战前存档"].join(" · ");
            line.append(" ", button("比较原批次与复测", () => Analysis.compare([batch,after])));
            completed++;
          } catch (err) {
            line.className = "error";
            line.textContent = err.message;
          }
        }
      } finally {
        seriesLog.finish();
        download.hidden=false;
        running = close.disabled = check.disabled = false;
        cancel.hidden = true;
        message.textContent = (state.stopped ? "已停止" : "复测结束") + " · 返回 " + completed + "/" + ready.length + " 批结果";
      }
    }
    dialog.oncancel = e => { if (close.disabled) e.preventDefault(); };
    dialog.onclose = () => {
      dialog.remove();
      if (changed) refresh();
    };
    dialog.showModal();
    await load();
  }
  return {open, targets, prepare, selectionNotes};
})();
if (typeof module !== "undefined") module.exports = Retest;
