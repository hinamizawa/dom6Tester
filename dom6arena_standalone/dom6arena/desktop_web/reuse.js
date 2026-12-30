"use strict";

// Build a complete draft using fresh archive tokens. A failed read, validation
// or cancelled confirmation leaves the two active armies untouched.
const reuseBatch = (() => {
  function requireValue(valid, message) {
    if (!valid) throw new Error(message);
  }

  const integer = (value, min, max) => Number.isInteger(value) && value >= min && value <= max;
  const option = (key, value) => [...id(key).options].some(o => o.value === value);

  function assumptions(saved, army) {
    const {gems = "recorded", custom, counts = {}, extra = []} = saved ?? {};
    requireValue(option("enemy-gems", gems), "敌方法师宝石设置无效");
    if (gems === "custom") {
      requireValue(Array.isArray(custom) && custom.length === 9 && custom.every(n => integer(n, 0, 40)) &&
        custom.reduce((a, b) => a + b, 0) <= 40, "敌方自定义宝石数量无效");
    }
    requireValue(counts && typeof counts === "object" && !Array.isArray(counts) && Array.isArray(extra),
      "历史敌军人数设置无效");
    let total = 0;
    for (const [province, rows] of Object.entries(counts)) {
      const scout = army.picks.find(p => p.kind === "scout" && String(p.province) === province);
      const source = scout && army.sources.find(t => t.id === scout.sourceId);
      const units = source?.scout_counts[province];
      requireValue(units && rows && typeof rows === "object" && !Array.isArray(rows),
        "无法核实省 " + province + " 的侦察来源");
      for (const [key, n] of Object.entries(rows)) {
        requireValue(units.some(u => u.editable && String(u.id) === key) && integer(n, 0, 5000),
          "无法核实省 " + province + " 的侦察单位或人数");
        total += n;
      }
    }
    const added = new Set();
    for (const {id, count} of extra) {
      requireValue(army.picks.length && !added.has(id) && army.main.troop_types.some(t => t.id === id) &&
        integer(count, 1, 5000), "无法核实额外士兵的兵种或数量");
      added.add(id);
      total += count;
    }
    requireValue(total <= 5000, "调整后的敌军人数超过 5000");
    requireValue(gems === "recorded" || army.picks.length || army.god, "仅省防时不能设置敌军宝石");
    return {gems, custom, counts, extra, infer_commanders: saved?.infer_commanders};
  }

  function equipment(record, edit, warnings) {
    requireValue(record?.commander && record.uid === edit.uid && Number.isInteger(edit.uid), "历史指挥官身份已失效");
    if (edit.items === undefined) return edit;
    const gear = record.equipment;
    requireValue(gear && Array.isArray(edit.items) && Array.isArray(edit.original) &&
      edit.items.length === gear.items.length && edit.original.length === gear.items.length &&
      edit.original.every(v => integer(v, -32768, 32767)) &&
      edit.items.every((value, i) => value === edit.original[i] || integer(value, 0, 32767)),
      "无法用归档回合核实 " + record.commander + " 的原装备");
    const update = Strategy.refreshGear(edit, gear);
    if (update.reset) warnings.push(record.commander + " 的 " + update.reset + " 处换装与归档回合冲突，已保留归档装备。");
    return update.edit;
  }

  async function preparePick(side, nation, source, saved, hadOrders, warnings) {
    const {kind, province, phase = "before", copy, excluded = [], adjustments = []} = saved;
    requireValue(saved.nation === nation && (saved.turn == null || source.turn === saved.turn), "部队国家或来源回合不匹配");
    requireValue(Array.isArray(excluded) && Array.isArray(adjustments),
      "省 " + province + " 的历史筛选或装备记录无效");
    const pick = {kind, province, phase, copy, nation, excluded, turn: source.turn, sourceId: source.id};
    if (kind === "custom") {
      pick.groups = structuredClone(saved.groups);
      pick.title = "自建军";
    } else if (kind === "battle") {
      const report = source.reports[province]?.find(r => r.seq === saved.seq && r.seed === saved.seed &&
        r.copy === copy && r.nation === nation);
      requireValue(report, "省 " + province + " 找不到同一份战报");
      Object.assign(pick, report);
      pick.title = "战报 " + (report.seq + 1) + " · " + source.nations[nation] +
        (copy === "attacker" ? "（攻）" : "（守）");
    } else if (kind === "observed") {
      pick.title = "当前已知 · " + source.nations[nation] + " (可能不全)";
    } else if (kind === "scout") {
      if (saved.formation) {
        // Restore the complete draft before checking the roster fingerprint.
        pick.formation = structuredClone(saved.formation);
        pick.title = saved.title || "推测独立军 · " + saved.formation.base;
      } else {
        pick.title = "侦察估计 · " + source.nations[nation];
      }
    }
    // Keep the original record IDs. A changed order or squad assignment
    // must fail the backend layout check rather than acquire a new target.
    if (kind !== "custom" && saved.layouts?.length) {
      pick.layouts = structuredClone(saved.layouts);
      if (hadOrders) warnings.push("省 " + province + " 的原布阵使用过命令, 只应用与归档编队仍匹配的调整。");
    }
    // Original order-based fingerprints were checked against the stored
    // hashes by the server. The archived turn gets a new, order-free roster.
    if (saved.rosterHash && !hadOrders) pick.rosterHash = saved.rosterHash;
    const {units, rosterHash} = await api("roster", null, {id: source.id, side, pick});
    requireValue(units.length && excluded.every(key => units.some(row => row.key === key)),
      "省 " + province + " 的历史名单无法核实");
    const edited = new Set(), applied = [];
    // Older saves may have separate deployment flags. Only equipment edits
    // need restoring now. Exclusions already describe the intended roster.
    for (const {deploy, ...change} of adjustments) {
      if (change.items === undefined) continue;
      requireValue(!edited.has(change.key), "同一指挥官有多份调整");
      const edit = equipment(units.find(u => u.key === change.key), change, warnings);
      if (edit.items) applied.push(edit);
      edited.add(change.key);
    }
    if (applied.length) pick.adjustments = applied;
    return {...pick, units, rosterHash};
  }

  async function prepareArmy(side, settings, files, preview, warnings) {
    const saved = settings[side], primary = side === "player" ? 0 : 1;
    const main = files[primary], sources = [main], picks = [];
    const {research = {}} = saved;
    let pretender = saved.pretender;
    const nation = saved.source_nation ?? saved.nation;
    requireValue(Number.isInteger(nation) && files.some(file => file.nations[nation]) && Array.isArray(saved.picks) &&
      (saved.turn == null || saved.turn === main.turn),
      armies[side].label + "的国家或部队设置无效");
    requireValue(research && typeof research === "object" && !Array.isArray(research), "无法读取旧版科研设置");
    for (const [key, value] of Object.entries(research)) {
      requireValue(schoolKeys.includes(key) && integer(value, 0, 9), "无法恢复历史科研等级");
    }
    let god = null;
    if (pretender) {
      requireValue(pretender.nation === nation, "历史神明所属国家不匹配");
      const result = await api("pretender", null, {id: main.id, side, nation});
      requireValue(result.god, result.reason || "主回合中找不到历史神明");
      god = result.god;
      const {deploy, ...choice} = pretender;
      pretender = equipment(god, choice, warnings);
      preview.pretenders[side] = {...pretender};
      // Pending orders are never archived. Validate against the newly read
      // historical script on the next preview/run, like a restored roster.
      if (side === "player" && (settings.orders_hash || settings.recheck_orders)) delete preview.pretenders[side].originalScript;
    }
    for (const item of saved.picks) {
      const index = item.file_index ?? primary;
      const source = files[index];
      requireValue(Number.isInteger(index) && source, "找不到历史部队来源");
      if (!sources.includes(source)) sources.push(source);
      const ordered = side === "player" && source === main && item.kind === "own" &&
        (settings.orders_hash || settings.recheck_orders);
      picks.push(await preparePick(side, nation, source, item, ordered, warnings));
    }
    const removed = pruneAdjustments(picks, god, false);
    if (removed) warnings.push(`${armies[side].label}有 ${removed} 项换装对应的单位已被排除或合并, 已跳过这些调整。`);
    requireValue(god || picks.some(p => p.excluded.length < p.units.length) ||
      (side !== settings.attacker && (settings.fort_battle?.mode === "storm" || settings.pd > 0)) ||
      (side === "enemy" && (saved.assumptions?.extra?.length || Object.keys(saved.assumptions?.counts ?? {}).length)),
      armies[side].label + "缺少可用的参战单位");
    preview[side] = picks.map(({units, ...pick}) => pick);
    return {nation, main, sources, picks, research, god, pretender};
  }

  function confirmDraft(draft, warnings, settings) {
    const dialog = element("dialog");
    dialog.id = "reuse-confirm";
    dialog.setAttribute("aria-labelledby", "reuse-heading");
    const title = element("h2", "将历史配置载入战场？");
    title.id = "reuse-heading";
    dialog.append(title);
    for (const side of ["player", "enemy"]) {
      const {main, sources, nation, picks, god} = draft[side];
      const units = [picks.length + " 个部队来源", god?.commander].filter(Boolean).join(" · ");
      dialog.append(element("p", [armies[side].label, sources.find(s => s.nations[nation])?.nations[nation] ?? nation, "T" + main.turn, units].join(" · ")));
    }
    const terrain = [...id("terrain").options].find(o => o.value === settings.terrain).text;
    if (settings.fort_battle) dialog.append(element("p", FortBattle.describe(settings.fort_battle)));
    const mode = settings.mode === "prebattle" ? "战前存档" : (settings.count ?? 1) + " 场测试";
    dialog.append(element("p", [terrain, armies[settings.attacker].label + "进攻",
      dominionLabel(settings.dominion ?? 0), "省防 " + (settings.pd ?? 0), mode].join(" · ")));
    dialog.append(element("p", "将替换当前双方配置。只使用历史回合，不读取命令或改动原件，不会自动生成测试。"));
    const loss = replacementLoss(["player","enemy"]);
    if (loss) dialog.append(element("p",loss));
    for (const text of new Set(warnings)) dialog.append(element("p", text));
    const buttons = element("div"), cancel = element("button", "取消"), apply = element("button", "载入配置");
    buttons.className = "bar";
    cancel.id = "reuse-cancel";
    apply.id = "reuse-apply";
    apply.className = "primary";
    buttons.append(cancel, apply);
    dialog.append(buttons);
    document.body.append(dialog);
    return new Promise(resolve => {
      cancel.onclick = () => dialog.close();
      apply.onclick = () => dialog.close("apply");
      dialog.onclose = () => {
        dialog.remove();
        resolve(dialog.returnValue === "apply");
      };
      dialog.showModal();
    });
  }

  function loadArmy(side, draft) {
    const {main, sources, picks, nation, god, pretender, research} = draft;
    ++turnLoad[side];
    archives[side] = {libraryId: main.turn_hash};
    sourceControl(side, "game").value = "";
    const select = sourceControl(side, "turn");
    options(select, [[main.filename, "历史 · " + main.filename]]);
    select.disabled = true;
    setSource(side, main);
    historyTurns[side] = sources.slice(1);
    selections[side] = picks;
    const panel = armies[side];
    updateNationList(side, nation);
    fillResearch(panel);
    for (const [key, input] of Object.entries(panel.inputs)) {
      if (key in research) input.value = research[key];
    }
    syncResearch(panel);
    if (god) panel.pretender.restore(main, pretender, god);
  }

  return async (batch, recipe = null) => {
    requireValue(!running, "请先完成或取消当前测试");
    const {settings, sources, warnings = []} = recipe ?? await api("test-reuse", null, {batch, keep: keepIds()});
    Workbench.terrainOption(settings.terrain);
    const fort = settings.fort_battle ? FortBattle.settings(settings.fort_battle) : null;
    const {attacker, terrain, pd = 0, dominion = 0, count = 1, mode, retention = "all"} = settings;
    requireValue(option("attacker", attacker) && option("terrain", terrain) && option("retention", retention) &&
      integer(dominion, -10, 10) && integer(pd, 0, 125) && integer(count, 1, 500) &&
      (mode === "auto" || mode === "prebattle" && count === 1), "历史战场或结算设置无效");
    requireValue(sources.length >= 2 && sources.every(s => s.archive && !s.map_error && s.planes.length),
      "回合档案缺少地图或 Mod，无法恢复战斗配置");
    requireValue(settings.player.nation !== settings.enemy.nation, "双方须为不同国家");
    // JSON may have multiple entries referring to the same archive token.
    const files = sources.map(source => sources.find(s => s.id === source.id));
    const preview = {id: files[0].id, enemy_id: files[1].id, attacker, pretenders: {}};
    const draft = {};
    try {
      for (const side of ["player", "enemy"]) {
        draft[side] = await prepareArmy(side, settings, files, preview, warnings);
      }
      await api("preview", null, preview);
    } catch (error) {
      if (settings.orders_hash) throw new Error("原批次使用过未归档的 .2h 命令，无法按原设置载入。 " + error.message);
      throw error;
    }
    const enemy = assumptions(settings.enemy.assumptions, draft.enemy);
    await loadReplayResearch([...new Set(files)]);
    const prepared = await fetchPlane(files[0].id, 0);
    if (!replayResearch.checked && [settings.player, settings.enemy].some(s => s.researchEvidence?.source === "replay")) {
      warnings.push("原配置使用过回放科研。将沿用已保存的等级，读取回放科研仍关闭。");
    }
    if (settings.dominion === undefined) warnings.push("旧批次未固定战场神域，本次载入设为中立。");
    if (!recipe && !await confirmDraft(draft, warnings, settings)) return false;

    id("linked").checked = id("enemy-row").hidden = files[0] === files[1];
    document.querySelector('input[name="side"][value="player"]').checked = true;
    id("terrain").value = terrain;
    id("attacker").value = attacker;
    id("pd").value = pd;
    setDominion(dominion);
    id("mode").value = count > 1 ? "batch" : mode;
    id("count").value = count;
    id("retention").value = retention;
    id("capture-journal").checked = Boolean(settings.journal);
    id("count-group").hidden = id("retention-group").hidden = count === 1;
    retentionHint();
    loadArmy("player", draft.player);
    loadArmy("enemy", draft.enemy);
    Workbench.restore(settings);
    FortBattle.restore(fort);
    globalThis.BattleEffects?.restore(settings.world_options);
    battleOptions.restore(enemy);
    await showSource({prepared});
    status("历史配置已载入，尚未生成测试。请先核对双方设置并预览布阵。" +
      (settings.orders_hash ? " 原命令未归档，请重新核对站位、编队、脚本和装备。" : "") +
      (recipe ? warnings.join(" ") : ""));
    return true;
  };
})();
