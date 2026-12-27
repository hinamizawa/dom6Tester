"use strict";

// The register and its statistics use source levels only. Drafts belong to
// one side, main turn and nation, even when both sides share the same file.
const schoolKeys = Object.keys(schools);
const replayResearch = id("replay-research");
const fallbackResearch = Object.fromEntries(schoolKeys.map(key => [key, 8]));

function researchRecord(source, nation) {
  const name = source.nations[nation] ?? "国家 " + nation;
  const profile = source.research[nation];
  if (profile && (profile.source === "turn" || replayResearch.checked)) {
    const replay = profile.replay;
    const origin = replay ? "战斗回放" : "国家存档";
    const details = [origin, profile.file];
    if (replay) {
      details.push("回放 " + replay.number);
      if (replay.province) details.push("省 " + replay.province);
    }
    const sum = schoolKeys.reduce((n, k) => n + profile.levels[k], 0);
    return {nation, name, profile, origin, details: details.join(" · "), sum, ...profile.levels};
  }
  const conflict = source.research_conflicts.includes(nation);
  const origin = conflict ? "记录冲突" : replayResearch.checked ? "暂无记录" : "无国家存档";
  return {nation, name, origin, details: origin, conflict, sum: null};
}

// Use a single dated observation for all seven schools. The comparison
// table still shows each original file, including conflicting rehosts.
function armyResearch(panel, nation = Number(panel.nation.value)) {
  const main = turns[panel.side];
  if (!main || !panel.nation.value) return null;
  if (nation === 0) return {source: main, levels: fallbackResearch,
    row: {independent: true, origin: "独立军", details: "原生独立军施法由游戏决定, 七系等级仅用于占位国。"}};
  const sources = [main, ...historyTurns[panel.side]];
  if (id("linked").checked && turns.player === turns.enemy) {
    sources.push(...historyTurns[panel.side === "player" ? "enemy" : "player"]);
  }
  const latest = Math.max(...sources.map(t => t.turn));
  const current = sources.filter(t => t.turn === latest);
  // A separately loaded national file can fill the same turn. A different
  // opponent turn must never move this side's research timeline.
  for (const other of loadedTurns()) {
    if (other.turn === latest && !current.includes(other) &&
        other.signature.campaign === main.signature.campaign &&
        JSON.stringify(other.signature) === JSON.stringify(main.signature)) current.push(other);
  }
  const evidence = current.map(t => ({t, profile:t.research[nation] ?? t.partial_research?.[nation]}));
  const national = evidence.filter(r=>r.profile?.source === "turn");
  const candidates = national.length ? national : evidence.filter(r=>replayResearch.checked && r.profile?.source === "replay");
  const source = candidates[0]?.t ?? current[0];
  const agreed = {};
  const levels = candidates[0]?.profile.levels ?? {};
  for (const k of schoolKeys) if (Number.isInteger(levels[k]) &&
    candidates.every(r => r.profile.levels[k] === levels[k])) agreed[k] = levels[k];
  if (Object.keys(agreed).length === schoolKeys.length && source.research[nation]) {
    return {source, row: researchRecord(source, nation), levels};
  }
  const conflict = candidates.length > 0 || current.some(t => t.research_conflicts.includes(nation));
  const origin = conflict ? "科研记录冲突" : "无可用科研记录";
  const count = Object.keys(agreed).length;
  return {source, levels: {...fallbackResearch, ...agreed}, agreed, row: {conflict, origin, ...agreed,
    details: origin + `。保留 ${count} 系一致记录, 其余按 8 级模拟, 可手动调整。`}};
}

function researchEvidence(panel, basis = armyResearch(panel)) {
  if (!basis) return null;
  const {source, row: {profile, conflict}, levels} = basis;
  const nation = Number(panel.nation.value);
  const corrected = schoolKeys.filter(k => !panel.inputs[k].validity.valid);
  const changed = schoolKeys.filter(k => !corrected.includes(k) &&
    panel.inputs[k].value !== String(levels[k]) && (profile || panel.inputs[k].value !== ""));
  return {turn: source.turn, nation, source: profile?.source ?? null, file: profile?.file,
    sha256: profile?.sha256, replay: profile?.replay, original: profile?.levels ?? basis.agreed, changed,
    status: basis.row.independent ? "independent" : profile ? "known" : conflict ? "conflict" : "missing",
    fallback: profile ? undefined : 8, corrected};
}

function setupResearch(panel) {
  panel.drafts = new Map();
  panel.warning = panel.source.closest("fieldset").querySelector(".research-warning");
  const title = panel.source.parentElement;
  panel.restore = element("button", "还原");
  panel.restore.className = "restore-research";
  panel.compare = element("button", "科研对比");
  panel.compare.className = "research-compare";
  panel.compare.setAttribute("aria-haspopup", "dialog");
  title.append(panel.restore, panel.compare);
  panel.restore.onclick = () => {
    panel.drafts.delete(panel.nation.value);
    updateResearch(panel);
  };
  panel.compare.onclick = () => openResearch(Number(panel.nation.value), armyResearch(panel)?.source);
  title.closest("fieldset").querySelector(".research").addEventListener("input", event => syncResearch(panel, event.target));
  updateResearch(panel);
}

function updateResearch(panel) {
  const source = turns[panel.side], nation = panel.nation.value;
  if (panel.draftSource !== source?.id) {
    panel.drafts.clear();
    panel.draftSource = source?.id;
  }
  const basis = armyResearch(panel);
  const levels = basis?.levels;
  const draft = panel.drafts.get(nation);
  for (const [key, input] of Object.entries(panel.inputs)) {
    input.value = draft?.[key] ?? levels?.[key] ?? "";
  }
  panel.compare.disabled = !basis?.source.participants.includes(Number(nation));
  syncResearch(panel, null);
}

function syncResearch(panel, touched = "all") {
  const nation = panel.nation.value;
  const basis = armyResearch(panel);
  const {source, row} = basis ?? {};
  const {changed: changes = [], corrected = []} = researchEvidence(panel, basis) ?? {};
  const draft = panel.drafts.get(nation) ?? {};
  for (const [key, input] of Object.entries(panel.inputs)) {
    const changed = changes.includes(key);
    input.classList.toggle("edited", changed);
    // A refreshed baseline may coincide with a previous manual value. Only
    // user input changes the draft, so disabling replay lookup is reversible.
    if (touched === input || touched === "all") {
      if (changed) draft[key] = input.value;
      else delete draft[key];
    }
    const base = row ? `${row.origin} · ${schools[key]} ${row[key] ?? 8} 级。` : "";
    input.title = base + "可输入 0–9，留空使用" + (row?.profile ? "测试局默认值" : "8 级");
  }
  if (Object.keys(draft).length) panel.drafts.set(nation, draft);
  else panel.drafts.delete(nation);
  panel.restore.disabled = !panel.drafts.has(nation);
  panel.restore.textContent = "还原";
  panel.restore.title = "恢复来源等级及未确认项的模拟值";
  panel.source.title = row ? `T${source.turn} · ${row.details}` : "";
  panel.source.textContent = (row ? `T${source.turn} · ${row.origin}` : "留空用默认值") +
    (changes.length ? ` · 已改 ${changes.length} 项` : "");
  const warnings = [];
  if (row?.independent) {
    warnings.push("自动结算时, 无额外省防的独立守军按原生独立军参战, 施法由游戏决定。战前存档、独立军进攻、额外国家省防、敌方神域或手改科研时使用占位国, 可能改变编队。");
  } else if (row && !row.profile) {
    warnings.push(row.details +
      (changes.length ? "手动修改的项目按输入值结算。" : "可手动调整。"));
  }
  for (const key of corrected) warnings.push(`${schools[key]}输入无效，按 ${basis.levels[key]} 级模拟。`);
  panel.warning.hidden = !warnings.length;
  panel.warning.textContent = warnings.length ?
    `${row?.independent && !corrected.length ? "说明" : "警告"}：${source.nations[nation] ?? nation} T${source.turn} ${warnings.join(" ")}` : "";
}

// An archive comparison is temporary and leaves both armies and their drafts intact.
let libraryResearch = [];

function researchSources() {
  if (libraryResearch.length) {
    return libraryResearch.map(source => ({source,
      label: `回合档案 · T${source.turn} · ${source.filename} · ${source.turn_hash.slice(0, 6)}`}));
  }
  return loadedTurns().map(source => {
    const side = source === turns.player || historyTurns.player.includes(source) ? "player" : "enemy";
    const owner = source === turns.player && source === turns.enemy ? "双方" : armies[side].label;
    const role = owner + (source === turns[side] ? "主回合" : "历史");
    return {source, label: `${role} · T${source.turn} · ${source.filename} · ${source.turn_hash.slice(0, 6)}`};
  });
}

function researchStats(rows, key) {
  const levels = rows.map(row => row[key]).filter(Number.isInteger);
  return {
    mean: levels.length ? levels.reduce((a, b) => a + b, 0) / levels.length : null,
    best: levels.length ? Math.max(...levels) : null,
    rank: value => 1 + levels.filter(n => n > value).length,
    tied: value => levels.filter(n => n === value).length > 1
  };
}

const researchDialog = element("dialog");
researchDialog.id = "research-dialog";
researchDialog.setAttribute("aria-labelledby", "research-heading");
// Static markup only. Save names and all other source data are text nodes.
researchDialog.innerHTML = `
  <header class="bar battle-header">
    <h2 id="research-heading">诸国科研</h2>
    <span id="research-coverage"></span>
    <button id="close-research" type="button">关闭</button>
  </header>
  <div class="bar research-tools">
    <label>查看来源 <select id="research-turn"></select></label>
    <label>科研视图 <select id="research-view"><option value="levels">学派等级</option><option value="queue">研究队列</option></select></label>
    <label>科研难度 <select id="research-difficulty" autocomplete="off" title="仅用于估算科研点数, 不修改存档或测试设置">
      <option value="">不换算点数</option>
      <option value="0">极易 (首级 20)</option>
      <option value="1">容易 (首级 25)</option>
      <option value="2">标准 (首级 50)</option>
      <option value="3">困难 (首级 100)</option>
      <option value="4">极难 (首级 200)</option>
    </select><small id="difficulty-source"></small></label>
    <input type="search" id="research-search" aria-label="搜索国家或编号" placeholder="搜索国家或编号" autocomplete="off">
    <div class="bar" id="research-shortcuts"></div>
  </div>
  <div class="research-body">
    <section aria-label="各国七系科研">
      <div id="research-scroll" tabindex="0" aria-label="国家列表">
        <table id="research-table">
          <caption class="sr-only">各国已完成的学派等级，点击列名排序，选择一行查看详情</caption>
          <thead><tr id="research-columns"></tr></thead>
          <tbody id="research-rows"></tbody>
        </table>
        <p id="research-empty" hidden>没有匹配的国家 <button id="clear-research-search">显示全部</button></p>
      </div>
      <p class="research-note" id="research-key"></p>
    </section>
    <section class="research-detail" aria-label="选中国家的科研">
      <h3 id="research-country"></h3>
      <div id="research-source"></div>
      <label>对照 <select id="research-rival"></select></label>
      <div id="research-comparison"></div>
      <table class="school-table">
        <thead><tr><th>学派</th><th>等级</th><th id="research-progress">进度</th><th>均值</th><th>排名</th><th>对照</th><th>差值</th></tr></thead>
        <tbody id="research-bars"></tbody>
      </table>
      <p class="research-note" id="research-basis"></p>
    </section>
  </div>
  <section id="research-history" hidden>
    <h3>历次科研 <span id="research-history-name"></span></h3>
    <div class="history-scroll"><table><thead><tr></tr></thead><tbody></tbody></table></div>
    <label>比较基准 <select id="research-base"></select></label>
    <p class="research-note">括号内为与所选基准相比的变化。同回合的不同文件分别列出，记录冲突时不推算增量。</p>
    <p class="research-note" id="research-estimate" hidden>下排为各系新增点数. 七系齐全时按实际回合间隔求平均, 仅估算这段时间的进度. 缺失、冲突、进度回退或达到 9 级时不估算该系和总量.</p>
  </section>
  <div class="bar research-foot">
    <label><input id="research-use-replays" type="checkbox" autocomplete="off" checked> 读取回放科研</label>
    <small>优先使用国家存档，其次使用同回合的回放科研。可能含未参战国家的情报，请遵守多人局约定。无可靠记录时测试默认七系 8 级。</small>
    <span id="research-error" role="alert"></span>
  </div>`;
document.body.append(researchDialog);

const researchOrder = {key: "nation", descending: false};
const difficulty = id("research-difficulty");
const researchView = id("research-view"), researchBase = id("research-base");
let researchSource, researchFocus, researchRows, schoolStats;

const difficultyChoices = new WeakMap();
let researchRequest = 0;
function queueText(profile, queue = profile?.queue) {
  if (!profile) return "—";
  if (profile.queue_conflict) return "记录冲突";
  if (!Array.isArray(queue)) return "未知";
  if (!queue.length) return "空队列";
  const levels = {...profile.levels};
  return queue.map(key => schools[key] + (++levels[key])).join(" → ");
}

function researchQueue(row) {
  const cell = element("td"), profile = row.profile;
  cell.className = "research-queue";
  const next = queueText(profile);
  const pending = row.nation === researchSource.nation && researchSource === turns.player &&
    !researchSource.archive ? researchSource.pendingQueue : null;
  cell.append(element("div", (Array.isArray(pending?.queue) ? "回合初 · " : "") + next));
  if (Array.isArray(pending?.queue)) {
    const current = queueText(profile, pending.queue);
    cell.append(element("small", current === next ? "命令未改变队列" : "命令 · " + current));
    cell.title = "命令 " + pending.digest.slice(0, 10);
  } else if (pending?.stale || pending?.unknown) cell.append(element("small", "命令无法核实"));
  return cell;
}

function queuePlan(row) {
  const profile=row.profile;
  const pending=row.nation===researchSource.nation && researchSource===turns.player &&
    !researchSource.archive ? researchSource.pendingQueue : null;
  const edited=Array.isArray(pending?.queue);
  const targets=ResearchPoints.targets(profile,edited?pending.queue:profile?.queue,
    difficulty.value===""?null:Number(difficulty.value),schools);
  return {...targets, queueOrigin:edited?"当前命令":row.origin,
    queueState:targets?"空队列":profile?.queue_conflict?"记录冲突":"未知"};
}

async function researchExtras(source) {
  const request = ++researchRequest;
  delete source.pendingQueue;
  const pending = source === turns.player && !source.archive && !libraryResearch.length ?
    api("pending-queue", null, {id:source.id}).catch(() => ({unknown:true})) : null;
  const [archive, queue] = await Promise.all([globalThis.TurnIntel?.history(source), pending]);
  if (request !== researchRequest || source !== researchSource || !researchDialog.open) return;
  source.pendingQueue = queue;
  source.archiveProfiles = archive?.profiles ?? [];
  if (archive?.warnings?.length) id("research-error").textContent = archive.warnings.join(" · ");
  const top = id("research-scroll").scrollTop;
  drawResearchRows(false);
  id("research-scroll").scrollTop = top;
  selectResearch(researchFocus);
}

function openResearch(nation, source = info) {
  const sources = researchSources();
  if (!sources.length) return;
  const next = sources.find(t => t.source.id === source?.id)?.source ?? sources[0].source;
  const auto = Number.isInteger(next.difficulty);
  difficulty.value = difficultyChoices.get(next) ?? (auto ? String(next.difficulty) : "");
  id("difficulty-source").textContent = difficultyChoices.has(next) ? "手动选择" : auto ? "回合设置" : "未识别";
  researchExtras(next);
  researchSource = next;
  researchBase.value = "";
  makeResearchColumns();
  options(id("research-turn"), sources.map(t => [t.source.id, t.label]));
  id("research-turn").value = researchSource.id;
  id("research-search").value = "";
  id("research-error").textContent = replayResearch.checked ? researchSource.researchWarning ?? "" : "";
  researchRows = researchSource.participants.map(n => researchRecord(researchSource, n));
  schoolStats = Object.fromEntries(schoolKeys.map(key => [key, researchStats(researchRows, key)]));
  const known = researchRows.filter(r => r.profile).length;
  id("research-coverage").textContent = `${known} / ${researchRows.length} 国有记录`;
  id("research-shortcuts").replaceChildren();
  if (!libraryResearch.length) for (const [key, panel] of Object.entries(armies)) {
    const n = Number(panel.nation.value), t = armyResearch(panel)?.source;
    if (!t?.participants.includes(n)) continue;
    const shortcut = element("button", panel.label + " · " + (t.nations[n] ?? n));
    shortcut.title = `转到${panel.label}科研来源 T${t.turn}`;
    shortcut.onclick = () => openResearch(n, t);
    id("research-shortcuts").append(shortcut);
  }
  if (!researchDialog.open) researchDialog.showModal();
  researchDialog.scrollTop = 0;
  selectResearch(researchSource.participants.includes(nation) ? nation : researchSource.nation, true);
  drawResearchRows(true);
}

function refreshResearch() {
  const sources = researchSources();
  id("open-research").disabled = !sources.length;
  if (!researchDialog.open) return;
  if (!sources.length) researchDialog.close();
  else openResearch(researchFocus, researchSource);
}

function makeResearchColumns() {
  const queue = researchView.value==="queue";
  const columns=queue ? {nation:"国家",next:"下一目标",remaining:"还需点数",later:"后续目标",queueOrigin:"队列来源"} :
    {nation:"国家", ...schools, sum:"等级和"};
  id("research-table").dataset.mode=researchView.value;
  id("research-key").textContent=queue ?
    "队列优先显示已匹配的我方当前命令。还需点数按下一目标与所选难度估算。点列名排序。" :
    "金色为该系最高非零等级，— 表示未知。等级和仅合计已完成的等级。";
  if (!Object.hasOwn(columns,researchOrder.key)) Object.assign(researchOrder,{key:"nation",descending:false});
  id("research-columns").replaceChildren();
  for (const [key, text] of Object.entries(columns)) {
    const th = element("th"), button = element("button", text);
    th.scope = "col";
    th.dataset.key = key;
    button.title = "按" + (key === "nation" ? "国家编号" : text) + "排序";
    button.onclick = () => {
      researchOrder.descending = researchOrder.key === key ? !researchOrder.descending : key !== "nation";
      researchOrder.key = key;
      drawResearchRows(false);
    };
    th.append(button);
    id("research-columns").append(th);
  }
  if (!queue) id("research-columns").append(element("th", "科研队列 · 下一项在前"));
  const historyHead = id("research-history").querySelector("thead tr");
  historyHead.replaceChildren();
  for (const heading of ["来源", ...Object.values(schools), "等级和"]) historyHead.append(element("th", heading));
  historyHead.append(element("th", "七系新增"), element("th", "点 / 回合"));
}

function drawResearchRows(locate) {
  const {key, descending} = researchOrder;
  for (const th of id("research-columns").children) {
    if (th.dataset.key === key) th.setAttribute("aria-sort", descending ? "descending" : "ascending");
    else th.removeAttribute("aria-sort");
  }
  const filter = id("research-search").value.trim().toLowerCase();
  const visible = researchRows.filter(row => (row.name + " #" + row.nation).toLowerCase().includes(filter));
  const queue=researchView.value==="queue";
  const plans=queue ? new Map(visible.map(r=>[r,queuePlan(r)])) : null;
  const value=r=>queue && key!=="nation"?plans.get(r)[key]:r[key];
  visible.sort((a, b) => {
    const l=value(a),r=value(b);
    if (l==null || r==null) return Number(l==null)-Number(r==null) || a.nation-b.nation;
    const delta=typeof l==="string" ? l.localeCompare(r,"zh-CN",{numeric:true}) : l-r;
    return (descending?-delta:delta) || a.nation-b.nation;
  });
  const rows = id("research-rows");
  rows.replaceChildren();
  id("research-empty").hidden = visible.length > 0;
  for (const row of visible) {
    const tr = element("tr"), th = element("th"), button = element("button");
    th.scope = "row";
    tr.dataset.nation = row.nation;
    tr.onclick = () => selectResearch(row.nation);
    const flag = nationFlag(row.nation);
    if (flag) button.append(flag.cloneNode());
    button.append(element("span", row.name), element("small", "#" + row.nation));
    if (row.conflict) button.append(element("small", "冲突"));
    button.title = row.name + " · " + row.details;
    th.append(button);
    tr.append(th);
    if (queue) {
      const plan=plans.get(row), later=element("td",plan.later||"—");
      later.className="research-queue";
      const origin=element("td",plan.queueOrigin);
      if (plan.queueOrigin==="当前命令") origin.title="回合初 · "+queueText(row.profile);
      tr.append(element("td",plan.next??plan.queueState),element("td",plan.remaining??"—"),later,origin);
      rows.append(tr);
      continue;
    }
    for (const k of schoolKeys) {
      const level = row[k], td = element("td"), cell = element("span", level ?? "—");
      if (level != null) {
        cell.style.setProperty("--level", level);
        if (level > 0 && level === schoolStats[k].best) cell.className = "highest";
      }
      td.title = [row.name, schools[k], level == null ? row.origin : level + " 级 · " + row.origin].join(" · ");
      td.append(cell);
      tr.append(td);
    }
    tr.append(element("td", row.sum ?? "—"), researchQueue(row));
    rows.append(tr);
  }
  highlightResearch();
  const frame = id("research-scroll"), active = rows.querySelector(".focused");
  frame.scrollTop = 0;
  if (locate && active && active.getBoundingClientRect().bottom > frame.getBoundingClientRect().bottom) {
    frame.scrollTop = active.getBoundingClientRect().top - frame.getBoundingClientRect().top - frame.clientHeight / 2;
  }
}

function highlightResearch() {
  for (const tr of id("research-rows").rows) {
    const active = Number(tr.dataset.nation) === researchFocus;
    tr.classList.toggle("focused", active);
    tr.querySelector("button").setAttribute("aria-pressed", String(active));
  }
}

function deltaCell(value, base) {
  const cell = element("td", "—");
  if (value == null || base == null) return cell;
  const delta = value - base;
  cell.textContent = delta > 0 ? "+" + delta : String(delta);
  if (delta) cell.className = delta > 0 ? "higher" : "lower";
  return cell;
}

function selectResearch(nation, reset = false) {
  researchFocus = nation;
  highlightResearch();
  const row = researchRecord(researchSource, nation);
  const entries = researchSources().filter(({source}) => source === researchSource ||
    source.signature?.campaign && source.signature.campaign === researchSource.signature?.campaign);
  id("research-country").textContent = row.name + " · #" + nation;
  id("research-source").textContent = `T${researchSource.turn} · ${row.details}`;
  const rival = id("research-rival"), previous = rival.value;
  const opposite = nation === Number(armies.player.nation.value) ? armies.enemy : armies.player;
  const other = libraryResearch.find(source => source !== researchSource);
  const defaultChoice = other ? other.id + ":" + other.nation : armyResearch(opposite)?.source.id + ":" + opposite.nation.value;
  options(rival, [], "仅查看排名");
  for (const {source, label} of entries) {
    const group = element("optgroup");
    group.label = label;
    for (const n of source.participants) {
      if (n === nation && source === researchSource) continue;
      group.append(new Option(`${source.nations[n] ?? n} #${n} · T${source.turn}`, source.id + ":" + n));
    }
    if (group.children.length) rival.append(group);
  }
  rival.value = reset ? defaultChoice : previous;
  if (rival.selectedIndex < 0) rival.value = defaultChoice;
  if (rival.selectedIndex < 0) rival.selectedIndex = 0;
  drawComparison();
  const history = entries.slice(), seen = new Set(entries.map(t => t.source.turn_hash));
  for (const old of researchSource.archiveProfiles ?? []) {
    if (old.nation !== nation || old.turn >= researchSource.turn || seen.has(old.turn_hash)) continue;
    seen.add(old.turn_hash);
    history.push({label:"档案 · T" + old.turn + " · " + old.turn_hash.slice(0, 7),
      source:{...old, research_conflicts:[], participants:[], nations:researchSource.nations,
              research:{[nation]:old.profile}}});
  }
  drawResearchHistory(history, row);
}

function drawComparison() {
  const row = researchRecord(researchSource, researchFocus);
  const convert = difficulty.value !== "";
  id("research-progress").textContent = convert ? "进度 / 还需" : "进度";
  const [token, nation] = id("research-rival").value.split(":");
  const source = researchSources().find(t => t.source.id === token)?.source;
  const other = source && researchRecord(source, Number(nation));
  id("research-comparison").textContent = other ? `T${source.turn} · ${other.details}` : "";
  const bars = id("research-bars");
  bars.replaceChildren();
  for (const key of schoolKeys) {
    const stat = schoolStats[key], value = row[key], line = element("tr");
    const label = element("th", schools[key]), track = element("div"), fill = element("i");
    track.className = "school-track";
    track.setAttribute("aria-hidden", "true");
    fill.style.width = (value ?? 0) / 9 * 100 + "%";
    track.append(fill);
    if (stat.mean != null) {
      const marker = element("b");
      marker.style.left = stat.mean / 9 * 100 + "%";
      track.append(marker);
    }
    label.append(track);
    const rank = value == null ? "—" : (stat.tied(value) ? "并列 " : "") + stat.rank(value);
    const points = row.profile?.points?.[key] ?? "—";
    const remaining = convert ? ResearchPoints.school(row.profile, key, Number(difficulty.value))?.remaining : null;
    line.append(label, element("td", value ?? "—"), element("td", convert ? `${points} / ${remaining ?? "—"}` : points),
      element("td", stat.mean?.toFixed(1) ?? "—"),
      element("td", rank), element("td", other?.[key] ?? "—"), deltaCell(value, other?.[key]));
    bars.append(line);
  }
  id("research-basis").textContent = "进度为当前等级之后已积累的科研点，未知或有分歧时显示 —。均值、排名与差值只按已完成等级计算。";
  if (convert) id("research-basis").textContent += " 还需点数按所选难度估算, 不改变测试设置.";
}

function drawResearchHistory(entries, row) {
  const history = id("research-history");
  const body = history.querySelector("tbody");
  body.replaceChildren();
  history.hidden = entries.length < 2;
  if (history.hidden) return;
  id("research-history-name").textContent = row.name;
  const convert = difficulty.value !== "";
  id("research-estimate").hidden = !convert;
  for (const th of history.querySelectorAll("thead th:nth-last-child(-n+2)")) th.hidden = !convert;
  const byTurn = new Map();
  for (const {source, label} of entries) {
    if (!byTurn.has(source.turn)) byTurn.set(source.turn, []);
    byTurn.get(source.turn).push({source, label, record: researchRecord(source, row.nation)});
  }
  const turnsSeen=[...byTurn.keys()].sort((a,b)=>a-b);
  const selected=researchBase.value;
  options(researchBase,turnsSeen.slice(0,-1).filter(t=>byTurn.get(t).some(v=>v.record.profile))
    .map(t=>[t,"固定 T"+t]),"上一已知回合");
  if ([...researchBase.options].some(o=>o.value===selected)) researchBase.value=selected;
  researchBase.disabled=researchBase.options.length===1;
  const fixed=researchBase.value==="" ? null : Number(researchBase.value);
  let previous = null;
  for (const turn of turnsSeen) {
    const views = byTurn.get(turn);
    const known = views.map(v => v.record).filter(r => r.profile);
    // Different rehosts can share the same turn. Suppress both incoming and
    // outgoing changes when the records disagree, without hiding either.
    const conflict = views.some(v => v.record.conflict) ||
      known.some(r => schoolKeys.some(k => r[k] !== known[0][k]));
    const disputed = schoolKeys.filter(k =>
      new Set(known.map(r => r.profile.points?.[k]).filter(Number.isInteger)).size > 1);
    const warning = conflict ? " · 同回合等级冲突" :
      disputed.length ? " · 进度冲突 (" + disputed.map(k => schools[k]).join("、") + ")" : "";
    if (conflict) previous = null;
    const observations=turnsSeen.filter(t=>t>=(previous?.turn??turn)&&t<=turn)
      .flatMap(t=>byTurn.get(t).map(v=>v.source.difficulty));
    const schedule=ResearchPoints.schedule(observations,Number(difficulty.value),difficultyChoices.has(researchSource));
    const profiles=known.map(r=>r.profile);
    const snapshot=values=>ResearchPoints.snapshot(values,schoolKeys,schedule.price);
    const change = convert && previous && schedule.price!=null ?
      ResearchPoints.change(snapshot(previous.profiles),snapshot(profiles),turn-previous.turn) : null;
    for (const {source, label, record} of views) {
      const tr = element("tr"), th = element("th"), button = element("button", label);
      button.onclick = () => openResearch(row.nation, source);
      button.disabled = !source.participants.includes(row.nation);
      const rate=["极易","容易","标准","困难","极难"][source.difficulty]??"未知";
      th.append(button, element("small", record.details + " · 难度 "+rate + (record.profile ? warning : "")));
      if (schedule.warning && (convert || observations.some(Number.isInteger)))
        th.append(element("small",schedule.warning));
      if (turn===fixed) tr.classList.add("research-baseline");
      tr.append(th);
      if (source === researchSource) tr.classList.add("focused");
      for (const key of [...schoolKeys, "sum"]) {
        const cell = element("td", record[key] ?? "—");
        if (previous && record.profile && previous.record[key] !== record[key]) {
          const delta = deltaCell(record[key], previous.record[key]);
          const note = element("small", " (" + delta.textContent + ")");
          note.className = delta.className;
          cell.append(note);
        }
        if (convert && key !== "sum") {
          const gain = record.profile && change?.gains[key];
          cell.append(element("small", gain == null ? "—" : "+" + number.format(gain)));
        }
        tr.append(cell);
      }
      if (convert) {
        const total = element("td", "—"), average = element("td", "—");
        if (record.profile && change?.total != null) {
          total.textContent = "+" + number.format(change.total);
          total.append(element("small", `T${previous.turn} → T${turn}`));
          average.textContent = number.format(change.average);
        }
        tr.append(total, average);
      }
      body.append(tr);
    }
    if (!conflict && known.length && (fixed==null||turn===fixed)) previous = {turn, record:known[0], profiles};
  }
}

async function toggleResearch(event) {
  const inside = id("research-use-replays");
  inside.checked = replayResearch.checked = event.target.checked;
  inside.disabled = replayResearch.disabled = true;
  let error = "";
  try {
    if (replayResearch.checked) {
      await loadReplayResearch();
      error = researchSources().map(t => t.source.researchWarning).filter(Boolean).join(" · ");
      if (error) status(error);
    }
  } catch (failure) {
    inside.checked = replayResearch.checked = false;
    error = failure.message;
    status(error);
  } finally {
    if (!replayResearch.checked) restoreTurnResearch();
    inside.disabled = replayResearch.disabled = false;
    for (const panel of Object.values(armies)) updateResearch(panel);
    refreshResearch();
    id("research-error").textContent = error;
  }
}

for (const panel of Object.values(armies)) setupResearch(panel);
makeResearchColumns();
refreshResearch();
replayResearch.onchange = id("research-use-replays").onchange = toggleResearch;
id("open-research").onclick = () => openResearch();
id("close-research").onclick = () => researchDialog.close();
researchDialog.addEventListener("close", () => {
  libraryResearch = [];
  refreshResearch();
});
id("research-turn").onchange = event => openResearch(researchFocus, researchSources().find(t => t.source.id === event.target.value)?.source);
id("research-rival").onchange = drawComparison;
researchView.onchange = () => { makeResearchColumns();drawResearchRows(true); };
researchBase.onchange = () => selectResearch(researchFocus);
difficulty.onchange = () => {
  difficultyChoices.set(researchSource, difficulty.value);
  id("difficulty-source").textContent = "手动选择";
  drawResearchRows(false);
  selectResearch(researchFocus);
};
id("research-search").oninput = () => drawResearchRows(false);
id("research-search").onkeydown = event => {
  if (event.key === "Enter") id("research-rows").querySelector("button")?.click();
};
id("clear-research-search").onclick = () => {
  id("research-search").value = "";
  drawResearchRows(true);
  id("research-search").focus();
};
