"use strict";

const id = name => document.getElementById(name);
const canvas = id("map");
const context = canvas.getContext("2d");
const image = document.createElement("canvas");
const imageContext = image.getContext("2d");
const schools = { conj: "召唤", alt: "变化", evo: "塑能", cons: "构造", enc: "附魔", thau: "奇术", blood: "血系" };
const countryPalette = ["#bf576e", "#648ccd", "#e4b959", "#439787", "#9a70ba", "#c8753c",
  "#8bb955", "#ba93d2", "#5b6baf", "#dd91ac", "#7c7836", "#72adcf", "#a66852", "#d27ec3",
  "#506f4f", "#aa972e", "#845ca2", "#8fc3a1"];
const styles = getComputedStyle(document.documentElement);
const selectionColors = Object.fromEntries(["player", "enemy"].map(side =>
  [side, styles.getPropertyValue(`--${side}-mark`).trim()]));
const unknownOwner = ["归属未确认", "#aeb6b7"];
const armies = {};
const selections = { player: [], enemy: [] };
let games = {}, info, plane, province, choices = [], running = false;
let ownerColors = new Map();
let flagNations = new Set();
const flagImages = new Map();
const turns = { player: null, enemy: null };
const historyTurns = { player: [], enemy: [] };
const viewing = { player: null, enemy: null };
let appending = false;
const archives = { player: null, enemy: null };
const turnLoad = { player: 0, enemy: 0 };
let planeLoad = 0, archiveSide;
let view = { x: 0, y: 0, scale: 1 };
let pointer = null;
let activeBattle = null, eventOffset = 0, timelineLoad = 0;
const pathKeys = ["root", "engine", "output", "library"];
const pathButtons = [...document.querySelectorAll("[data-pick]")];
let paths, defaultRoot, pickedGame = "", pathBusy = false;
const number = new Intl.NumberFormat("zh-CN");
const percent = new Intl.NumberFormat("zh-CN", {style: "percent", maximumFractionDigits: 2});

function element(tag, text) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  return node;
}

function status(text) {
  id("status").textContent = text;
}

function showEmpty(text) {
  id("empty").textContent = text;
  id("empty").hidden = false;
}

function options(select, values, placeholder) {
  select.replaceChildren();
  if (placeholder !== undefined) select.add(new Option(placeholder, ""));
  for (const [value, title] of values) select.add(new Option(title, value));
}

async function api(path, args = null, body = null) {
  const url = new URL(path, location.href);
  if (args) url.search = new URLSearchParams(args).toString();
  const response = await fetch(url, body === null ? {} : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body)
  });
  if (!response.ok) {
    const failure=await response.json();
    throw Object.assign(new Error(failure.error), {diagnostic:failure.diagnostic});
  }
  return path === "plane" ? response.arrayBuffer() : response.json();
}

function on(node, name, callback) {
  node.addEventListener(name, event => {
    Promise.resolve().then(() => callback(event)).catch(error => status(error.message));
  });
}

for (const [side, label] of [["player", "我方"], ["enemy", "敌方"]]) {
  const field = id("army").content.firstElementChild.cloneNode(true);
  field.classList.add(side);
  const flag = element("img");
  flag.className = "army-flag";
  flag.alt = "";
  flag.hidden = true;
  const stamp = element("span");
  stamp.className = "turn-label";
  const role = element("span");
  role.className = "army-role";
  field.querySelector("legend").append(flag, label, role, stamp);
  const nation = field.querySelector(".nation");
  const list = field.querySelector(".picks");
  const custom = element("button", "＋ 自建军");
  custom.className = "custom-open";
  list.before(custom);
  on(custom, "click", () => CustomUnits.open(side));
  const inputs = {};
  for (const [name, title] of Object.entries(schools)) {
    const labelNode = element("label", title);
    const input = element("input");
    input.type = "number";
    input.min = 0;
    input.max = 9;
    input.setAttribute("aria-label", label + title);
    labelNode.append(input);
    field.querySelector(".research").append(labelNode);
    inputs[name] = input;
  }
  armies[side] = { side, nation, list, custom, inputs, label, stamp, role, source: field.querySelector(".research-source"),
    pretender: setupPretender(side, label, field) };
  on(nation, "change", () => {
    const prior = armies[side].pretender.request();
    if (prior && Number(nation.value) !== prior.nation &&
        !confirm(label + "切换国家会移除单独选择的神明和换装。继续？")) {
      nation.value = prior.nation;
      return;
    }
    fillResearch(armies[side]);
    refreshProvince();
  });
  const check = element("button", "核对脚本");
  field.querySelector(".all-six").before(check);
  on(check,"click",()=>ScriptCheck.preview(armies[side]));
  on(field.querySelector(".all-six"), "click", () => {
    for (const input of Object.values(inputs)) input.value = 6;
    syncResearch(armies[side]);
  });
  id("armies").append(field);
}

const battleOptions = setupBattleOptions();

function fillResearch(panel) {
  const info = turns[panel.side];
  const flag = panel.nation.closest("fieldset").querySelector(".army-flag");
  flag.hidden = !info || !flagNations.has(Number(panel.nation.value));
  if (!flag.hidden) flag.src = "flags/" + Number(panel.nation.value) + ".png";
  updateResearch(panel);
}

// Preserve the national-file view, including its coverage and conflicts.
// Enabling or disabling replays never reloads an army or discards a pick.
const nationalResearch = new WeakMap();

function restoreTurnResearch() {
  for (const source of [...loadedTurns(), ...libraryResearch]) {
    if (nationalResearch.has(source)) {
      Object.assign(source, nationalResearch.get(source));
      nationalResearch.delete(source);
    }
  }
}

async function loadReplayResearch(sources = [...loadedTurns(), ...libraryResearch]) {
  for (const source of sources) {
    if (!id("replay-research").checked || nationalResearch.has(source)) continue;
    let result;
    try {
      result = await api("research", null, {id: source.id});
      delete source.researchWarning;
    } catch (error) {
      // An optional lookup must not discard a usable national file.
      source.researchWarning = `T${source.turn} 回放科研读取失败，继续使用国家记录。 ${error.message}`;
      continue;
    }
    if (!id("replay-research").checked || nationalResearch.has(source)) continue;
    const {research, participants, research_conflicts, partial_research} = source;
    nationalResearch.set(source, {research, participants, research_conflicts, partial_research});
    Object.assign(source, result);
  }
}

function clearMap(message) {
  pointer = null;
  plane = null;
  province = null;
  id("planes").disabled = true;
  id("province-id").disabled = id("locate").disabled = true;
  id("province-id").value = "";
  id("province-id").setCustomValidity("");
  id("fit").disabled = true;
  id("map-view").disabled = true;
  id("map-key").hidden = true;
  render();
  showEmpty(message);
}

const sourceControl = (key, name) => id((key === "enemy" ? "enemy-" : "") + name);

function sourceIds() {
  return { id: turns.player.id, enemy_id: turns.enemy.id };
}

function loadedTurns() {
  return [...new Set([...Object.values(turns), ...historyTurns.player, ...historyTurns.enemy].filter(Boolean))];
}

function keepIds() {
  return loadedTurns().map(t => t.id).join(",");
}

function archiveStatus(source) {
  return source.archived ? "已备份" : source.archived === null ? "测试局" : "";
}

function pickInfo(pick) {
  return loadedTurns().find(t => t.id === pick.sourceId);
}

// Either side can now use the displayed map. Do not keep dangling picks
// when removing the other side's historical turn or replacing its main file.
function pruneMissingSources() {
  for (const key of Object.keys(selections)) {
    if (selections[key].some(p => !pickInfo(p))) selections[key] = selections[key].filter(pickInfo);
  }
}

// The backend reconstructs rosters from verified sources, so submit only the selection.
function selectedPicks(key, picks = selections[key]) {
  const god = armies[key].pretender.selected;
  return picks.map(({units, ...pick}) => {
    // An independently selected god takes precedence over a source filter.
    // Keep the underlying filter intact if the user later unticks the god.
    if (god) {
      const copy = units.find(unit => Strategy.sameGod(unit, god));
      if (copy) pick.excluded = pick.excluded.filter(k => k !== copy.key);
    }
    return pick;
  });
}

function updateNationList(key, value = armies[key].nation.value) {
  const select = armies[key].nation, main = turns[key];
  // Named selections can include a report from the other side's map.
  const sources = main ? [main, ...historyTurns[key], ...selections[key].map(pickInfo)] : [];
  const names = Object.assign({}, ...sources.map(source => source?.nations));
  const entries = Object.entries(names)
    .map(([n, name]) => [n, n === "0" ? "0 · 独立军 (Independents)" : n + " · " + name]);
  options(select, entries, "选择国家");
  select.value = value;
  if (select.selectedIndex < 0) select.selectedIndex = 0;
}

function setSource(key, loaded) {
  turns[key] = loaded;
  viewing[key] = loaded;
  historyTurns[key] = [];
  selections[key] = [];
  pruneMissingSources();
  const panel = armies[key];
  updateNationList(key, loaded && (key === "player" ||
    (!id("linked").checked && loaded.nation !== turns.player?.nation)) ? String(loaded.nation) : "");
  fillResearch(panel);
}

async function showSource({prepared} = {}) {
  const key = side(), active = viewing[key];
  const choices = [turns[key], ...historyTurns[key]].filter(Boolean);
  options(id("source-view"), choices.map((t, i) => [t.id,
    (i ? "历史" : "主回合") + " · T" + t.turn + " · " + t.filename + " · " + t.turn_hash.slice(0, 6)]));
  id("source-view").value = active?.id ?? "";
  globalThis.WorldIntel?.view(active);
  id("source-view").disabled = choices.length < 2;
  id("append-turn").disabled = !turns[key];
  id("drop-turn").hidden = !active || active === turns[key];
  id("view-turn").textContent = active ?
    [armies[key].label, "第 " + active.turn + " 回合", archiveStatus(active)].filter(Boolean).join(" · ") : "";
  for (const panel of Object.values(armies)) {
    updateNationList(panel.side);
    fillResearch(panel);
  }
  refreshResearch();
  if (info === active && plane) {
    globalThis.TurnOrders?.switchView();
    refreshProvince();
    render();
    return;
  }
  ++planeLoad;
  info = active;
  globalThis.TurnOrders?.switchView();
  clearMap(info ? "正在绘制地图…" : "请先选择" + armies[side()].label + "来源");
  refreshProvince();
  if (!info) return;
  if (info.map_error) {
    showEmpty(info.map_error + " 仍可查看「诸国科研」和「存档管理」中的回合战报.");
    return;
  }
  ownerColors = countryColors(info.provinces);
  options(id("planes"), info.planes.map((p, index) => [index, p.title]));
  id("planes").disabled = false;
  await readPlane({prepared});
}

let showCampaignHome = true, scriptWarnings = true;
async function readGames(preferred, nextPaths = paths) {
  const loadedGames = await api("games", { root: nextPaths.root });
  paths = nextPaths;
  games = loadedGames;
  const names = Object.keys(games);
  for (const key of Object.keys(turns)) {
    ++turnLoad[key];
    archives[key] = null;
    setSource(key, null);
    const game = sourceControl(key, "game");
    options(game, names.map(name => [name, name]), names.length ? "选择存档" : "未找到存档");
    options(sourceControl(key, "turn"), [], "选择回合");
    game.disabled = !names.length;
    sourceControl(key, "find-game").disabled = !names.length;
    sourceControl(key, "turn").disabled = true;
  }
  id("linked").checked = true;
  id("enemy-row").hidden = true;
  info = null;
  await showSource();
  clearMap(names.length ? `已找到 ${names.length} 局存档，请从顶部选择。` :
    "此目录下没有找到存档。可在「路径设置」中选择存档目录。");
  refreshArmies();
  refreshProvince();
  status(`在 ${paths.root} 找到 ${names.length} 局存档`);
  id("game").dataset.resume = names.includes(preferred) ? preferred : "";
  if (!showCampaignHome && (names.includes(preferred) || names.length === 1)) {
    id("game").value = names.includes(preferred) ? preferred : names[0];
    await chooseGame("player");
  }
}

function replacementLoss(keys, removed = null) {
  const kept = new Set(Object.keys(turns).filter(k => !keys.includes(k))
    .flatMap(k => [turns[k], ...historyTurns[k].filter(t => k !== removed?.key || t !== removed.turn)])
    .filter(Boolean).map(t => t.id));
  const loss = Object.keys(turns).map(k => {
    const count = selections[k].filter(p => keys.includes(k) || !kept.has(p.sourceId)).length;
    const god = keys.includes(k) && armies[k].pretender.selected;
    return count || god ? armies[k].label + " · " + count + " 组" + (god ? "及单选神明" : "") : "";
  }).filter(Boolean);
  return loss.length ? "将清除以下选择及其筛选、脚本和换装。\n" + loss.join("\n") : "";
}

function confirmReplacement(keys, removed = null) {
  const loss = replacementLoss(keys, removed);
  return !loss || confirm(loss+"\n继续？");
}

const liveSelectors = new WeakMap();
function restoreSelectors(key) {
  const source = turns[key], archived = archives[key] && source;
  const saved = liveSelectors.get(source);
  sourceControl(key, "game").value = saved?.game || "";
  const select = sourceControl(key, "turn");
  if (archived) options(select, [[source.filename, "历史 · " + source.filename]]);
  else {
    const files = games[saved?.game] || [];
    options(select, files.map(f => [f,f]), files.length ? undefined : "选择回合");
    if (saved) select.value = saved.turn;
  }
  select.disabled = !!archived || !saved;
}

function chooseGame(key, filename) {
  const files = games[sourceControl(key, "game").value] ?? [];
  const select = sourceControl(key, "turn");
  options(select, files.map(name => [name, name]), files.length ? undefined : "选择回合");
  if (filename) select.value = filename;
  select.disabled = !files.length;
  return readTurn(key, null, null);
}

async function readTurn(key, inspected = null, archive = archives[key], focus = false) {
  const request = ++turnLoad[key];
  const game = archive ? "" : sourceControl(key, "game").value, turn = sourceControl(key, "turn").value;
  const cancel = () => { restoreSelectors(key); status("已保留原回合和部队"); return false; };
  if (!archive && (!game || !turn)) return cancel();
  status("正在读取" + armies[key].label + "回合…");
  try {
    const keep = keepIds();
    const loaded = inspected ?? (archive ? await api("archive", null, { ...archive, keep }) :
      await api("inspect", { root: paths.root, game, turn, keep }));
    if (request !== turnLoad[key]) return false;
    await loadReplayResearch([loaded]);
    const prepared = loaded.map_error ? null : await fetchPlane(loaded.id, 0);
    if (request !== turnLoad[key]) return false;
    const linked = key === "player" && id("linked").checked;
    const keys = linked ? ["player","enemy"] : [key];
    if (loaded.map_error && replacementLoss(keys))
      throw Error(loaded.map_error + " 已保留原回合。可从存档管理查看战报。");
    if (!confirmReplacement(keys)) return cancel();
    if (key === "enemy") id("linked").checked = id("enemy-row").hidden = false;
    if (focus) document.querySelector('input[name="side"][value="' + key + '"]').checked = true;
    if (!archive) liveSelectors.set(loaded, {game,turn});
    if (!archive && key === "player") {
      localStorage.setItem("dom6.game", game);
      localStorage.setItem("dom6.file", turn);
    }
    for (const target of keys) {
      if (target !== key) ++turnLoad[target];
      archives[target] = archive;
      setSource(target, loaded);
      restoreSelectors(target);
    }
    refreshArmies();
    await showSource({prepared: viewing[side()] === loaded ? prepared : undefined});
    if (request === turnLoad[key]) {
      status(`${armies[key].label} · ${game || loaded.filename} · 第 ${loaded.turn} 回合 · ${loaded.nations[loaded.nation] ?? loaded.nation}` +
        (archiveStatus(loaded) ? " · " + archiveStatus(loaded) : "") +
        (loaded.map_error ? " · 缺少地图或 Mod, 无法取兵" : "") +
        (loaded.researchWarning ? " · " + loaded.researchWarning : ""));
      return true;
    }
  } catch (error) {
    if (request === turnLoad[key]) {
      restoreSelectors(key);
      if (!plane) showEmpty(error.message);
      status(error.message);
    }
  }
}

async function fetchPlane(turn, index) {
  const bytes = await api("plane", {id: turn, index, relief: 1});
  const length = new DataView(bytes).getUint32(0, true);
  const metadata = JSON.parse(new TextDecoder().decode(new Uint8Array(bytes, 4, length)));
  const source = new DataView(bytes, 4 + length);
  const pixels = new Uint16Array(metadata.width * metadata.height);
  if (source.byteLength !== pixels.length * (metadata.relief ? 4 : 2)) throw new Error("地图像素数据不完整");
  for (let i = 0; i < pixels.length; i++) pixels[i] = source.getUint16(i * 2, true);
  const heights = new Int16Array(pixels.length);
  if (metadata.relief) for (let i = 0; i < pixels.length; i++) heights[i] = source.getInt16(pixels.byteLength + i * 2, true);
  return {...metadata, pixels, heights};
}

async function readPlane({prepared, destination} = {}) {
  if (!info) return;
  const request = ++planeLoad, source = info;
  const current = () => request === planeLoad && info === source;
  pointer = null;
  plane = null;
  province = null;
  id("province-id").value = destination ?? "";
  id("province-id").setCustomValidity("");
  id("map-key").hidden = true;
  id("map-view").disabled = true;
  id("fit").disabled = true;
  render();
  refreshProvince();
  showEmpty("正在绘制地图…");
  let map = prepared;
  try {
    map ??= await fetchPlane(source.id, id("planes").value);
  } catch (error) {
    if (!current()) return;
    showEmpty(error.message);
    throw error;
  }
  if (!current()) return;
  plane = map;
  plane.flags = flagAnchors(plane);
  Atlas.prepare(plane);
  id("empty").hidden = true;
  id("fit").disabled = false;
  id("province-id").disabled = id("locate").disabled = false;
  id("map-view").disabled = false;
  refreshProvince();
  refreshLegend();
  paintPlane();
  fit();
  return map;
}

function rgb(color) {
  const value = parseInt(color.slice(1), 16);
  return [(value >> 16) & 255, (value >> 8) & 255, value & 255];
}

function countryColors(provinces) {
  const owners = [...new Set(Object.values(provinces).map(p => p.owner).filter(n => n != null))]
    .sort((a, b) => a - b);
  const used = new Set([...countryPalette, unknownOwner[1], ...Object.values(selectionColors)]);
  let index = 0;
  return new Map(owners.map((owner, i) => {
    const palette = info?.flag_colors?.[owner]?.color;
    let color = palette ? "#" + palette.map(n => n.toString(16).padStart(2, "0")).join("") : countryPalette[i];
    if (!color) {
      do {
        const hue = Math.round(index * 137.508) % 360;
        const lightness = [44, 56, 68, 78][index % 4];
        imageContext.fillStyle = `hsl(${hue}, 49%, ${lightness}%)`;
        color = imageContext.fillStyle;
        index++;
      } while (used.has(color));
      used.add(color);
    }
    return [owner, color];
  }));
}

function ownerAt(global) {
  return info.provinces[global]?.owner;
}

function paintByOwner() {
  return id("map-view").value === "owners";
}

function nationFlag(nation) {
  if (!flagNations.has(nation)) return null;
  if (!flagImages.has(nation)) {
    const icon = new Image();
    icon.className = "map-flag";
    icon.alt = "";
    icon.addEventListener("load", render, { once: true });
    icon.src = `flags/${nation}.png`;
    flagImages.set(nation, icon);
  }
  return flagImages.get(nation);
}

function flagAnchors(map) {
  const territories = new Map();
  for (const [index, anchor] of map.anchors.entries()) {
    const owner = ownerAt(map.first + index);
    if (!owner || anchor[2][0] === "wall") continue;
    if (!territories.has(owner)) territories.set(owner, []);
    territories.get(owner).push(anchor);
  }
  return [...territories].sort((a, b) => b[1].length - a[1].length).map(([owner, anchors]) => {
    const center = anchors.reduce(([x, y], [ax, ay]) => [x + ax, y + ay], [0, 0])
      .map(sum => sum / anchors.length);
    const distance = ([x, y]) => (x - center[0]) ** 2 + (y - center[1]) ** 2;
    const closest = anchors.reduce((best, anchor) => distance(anchor) < distance(best) ? anchor : best);
    return [owner, closest, map.first+map.anchors.indexOf(closest)];
  });
}

function refreshLegend() {
  const covered = new Set(plane.flags.map(([owner])=>owner));
  for (const p of Object.values(info.provinces)) if (p.fort?.owner) covered.add(p.fort.owner);
  const equipped = [...covered].filter(n=>flagNations.has(n)).length;
  id("flag-coverage").textContent = "本地旗帜 " + flagNations.size + " 面 · 已识别归属 " + equipped + "/" + covered.size +
    " 有图, 缺图时显示国家编号.";
  const axes = ["不环绕","横向环绕","纵向环绕","四向环绕"][(plane.wrap?.[0]?1:0)+(plane.wrap?.[1]?2:0)];
  id("wrap-note").textContent = "位面设置 · " + axes + ". 遵循地图时适合窗口只显示一份. 平铺不代表行军路线.";
  const legend = id("map-legend");
  legend.replaceChildren();
  const terrainOnPlane = new Set(plane.anchors.map(([, , types], i) => {
    const p = info.provinces[plane.first + i];
    if (types[0] === "wall") return "wall";
    if (!p || p.hidden) return layers.relief ? types[0] : "fog";
    return p.terrain?.split("+") ?? types;
  }).flat());
  let entries;
  if (paintByOwner()) {
    const owners = new Set();
    for (const [index, [, , types]] of plane.anchors.entries()) {
      if (types[0] !== "wall") owners.add(ownerAt(plane.first + index));
    }
    entries = [...ownerColors].filter(([owner]) => owners.has(owner))
      .map(([owner, color]) => [nationLabel(owner), color, owner]);
    if ([...owners].some(owner => owner == null)) entries.push(unknownOwner);
    if (terrainOnPlane.has("wall")) entries.push(plane.terrain.wall);
  } else {
    entries = Object.entries(plane.terrain).filter(([kind]) => terrainOnPlane.has(kind))
      .map(([kind, [label, color]]) => [label, color ?? "#538fa3", null, kind]);
  }
  if (terrainOnPlane.has("fog")) entries.push(["未探索", "#313e42"]);
  for (const [label, color, owner, kind] of entries) {
    const item = element("li"), swatch = element("span");
    swatch.className = "map-swatch";
    swatch.style.backgroundColor = color;
    if (kind && layers.grain) swatch.dataset.terrain = kind;
    item.append(swatch);
    const flag = layers.flags && nationFlag(owner);
    if (flag) item.append(flag);
    if (owner && info.participants.includes(owner)) {
      const button = element("button", label);
      button.type = "button";
      button.className = "legend-research";
      button.title = "查看" + label + "的科研";
      on(button, "click", () => openResearch(owner, info));
      item.append(button);
    } else item.append(label);
    legend.append(item);
  }
  id("map-key").hidden = false;
}

function selectedProvinces() {
  const selected = new Map();
  if (!layers.selected) return selected;
  for (const [side, picks] of Object.entries(selections)) {
    const god = armies[side].pretender.selected;
    for (const {province} of god ? [...picks, god] : picks) {
      if (!province) continue;
      if (!selected.has(province)) selected.set(province, []);
      if (!selected.get(province).includes(side)) selected.get(province).push(side);
    }
  }
  return selected;
}

function paintPlane() {
  if (!plane) return;
  image.width = plane.width;
  image.height = plane.height;
  Atlas.paint(plane, imageContext, paintByOwner());
  plane.patterns = new Map();
}

function fit() {
  if (!plane) return;
  const { clientWidth: w, clientHeight: h } = canvas;
  if (!w || !h) return;
  const scale = Math.min(w / plane.width, h / plane.height);
  view = { scale, x: (w - plane.width * scale) / 2, y: (h - plane.height * scale) / 2 };
  render();
}

function render() {
  mapTip.hidden = true;
  Atlas.visible(Boolean(plane));
  const w = canvas.clientWidth, h = canvas.clientHeight, ratio = window.devicePixelRatio || 1;
  canvas.width = Math.round(w * ratio);
  canvas.height = Math.round(h * ratio);
  context.setTransform(ratio, 0, 0, ratio, 0, 0);
  if (!plane) return;
  context.imageSmoothingEnabled = view.scale * ratio < 1;
  context.imageSmoothingQuality = "high";
  // Repeat the raster in map coordinates. Draw markers in CSS pixels so
  // the labels stay legible and can straddle the edges of a copy.
  context.save();
  context.translate(view.x, view.y);
  context.scale(view.scale, view.scale);
  const projection = plane.projection = mapProjection(plane, view, w, h, id("map-wrap").value);
  const {pattern, copies} = projection;
  if (!plane.patterns.has(pattern)) plane.patterns.set(pattern,context.createPattern(image,pattern));
  context.fillStyle = plane.patterns.get(pattern);
  context.fillRect(-view.x / view.scale, -view.y / view.scale, w / view.scale, h / view.scale);
  const markers = selectedProvinces();
  Atlas.highlight(markers,w,h);
  context.restore();
  globalThis.TurnOrders?.drawMap(context,plane,view,w,h);
  globalThis.Geography?.draw(plane,projection,context,view);
  if (paintByOwner() && layers.flags && !layers.banners) {
    const drawn = [];
    for (const [nation, [ax, ay], num] of plane.flags) {
      const icon = nationFlag(nation);
      copies(ax, ay, (x, anchorY) => {
        const y = anchorY - 19;
        if (drawn.some(([fx, fy]) => Math.abs(fx - x) < 27 && Math.abs(fy - y) < 22)) return;
        drawn.push([x, y]);
        if (!icon?.naturalWidth) {
          context.save();
          context.fillStyle="#172429";
          context.fillRect(x-14,y-9,28,18);
          context.font="bold 12px system-ui";
          context.textAlign="center";
          context.fillStyle="#ffedbb";
          context.fillText(String(nation),x,y+4);
          context.restore();
          projection.overlay(num,x-14,y-9,28,18,"flag");
          return;
        }
        const scale = Math.min(23 / icon.naturalWidth, 17 / icon.naturalHeight);
        const width = icon.naturalWidth * scale, height = icon.naturalHeight * scale;
        context.fillStyle = "#172429";
        context.fillRect(x - width / 2 - 2, y - height/2 - 2, width + 4, height + 4);
        context.drawImage(icon, x - width / 2, y-height/2, width, height);
        projection.overlay(num,x-width/2-2,y-height/2-2,width+4,height+4,"flag");
      });
    }
  }
  context.font = "600 12px system-ui";
  context.textAlign = "center";
  context.textBaseline = "middle";
  for (let i = 0; i < plane.anchors.length; i++) {
    const global = plane.first + i;
    const anchor = plane.anchors[i];
    const sides = markers.get(global);
    const wall = plane.land[i].types[0] === "wall";
    const numbered = global === province || sides || (layers.ids && view.scale >= .43 && !wall);
    copies(anchor[0] + .5, anchor[1] + .5, (x, y) => {
      if (!wall) {
        drawForces(x, y + (numbered ? 18 : 0), global);
        globalThis.TurnIntel?.marker(x, y, global, numbered);
      }
      if (!numbered) return;
      const label = String(global);
      projection.overlay(global,x-context.measureText(label).width/2-4,y-8,context.measureText(label).width+8,16,"caption");
      if (!sides && global !== province) {
        context.lineJoin="round";
        context.lineWidth=3;
        context.strokeStyle="#16211ed9";
        context.strokeText(label,x,y);
        context.fillStyle="#fff7dc";
        context.fillText(label,x,y);
        return;
      }
      const width = context.measureText(label).width + 8;
      context.fillStyle = global===province ? "#62381a" : "#172429";
      context.beginPath();
      context.roundRect(x-width/2,y-9,width,18,5);
      context.fill();
      if (global===province) {
        context.lineWidth=1.6;
        context.strokeStyle="#ffe19c";
        context.stroke();
      }
      if (sides) {
        for (const [index, side] of sides.entries()) {
          context.fillStyle = selectionColors[side];
          context.fillRect(x - width / 2 + index * width / sides.length, y + 7, width / sides.length, 2);
        }
      }
      context.fillStyle = sides?.length === 1 ? selectionColors[sides[0]] : "#fff";
      context.fillText(label, x, y);
    });
  }
}

function nationLabel(nation) {
  if (nation === 0) return "独立军";
  return `${nation} · ${info?.nations[nation] ?? "未知"}`;
}

function side() {
  return document.querySelector('input[name="side"]:checked').value;
}

function refreshProvince() {
  choices = [];
  globalThis.TurnOrders?.refreshProvince();
  globalThis.Geography?.refresh(info);
  globalThis.WorkspaceNav?.refresh(info);
  globalThis.TurnIntel?.refresh();
  if (province === null || !info || !plane) {
    id("province").textContent = "点选地图上的省份";
    options(id("pick"), [], "请先点选省份");
  } else {
    const p = info.provinces[province] ?? {};
    id("province").textContent = describeProvince(province);
    if (p.own_units) {
      choices.push({ kind: "own", province, nation: info.nation, copy: "own", title: `现有军队 · ${p.own_units} 单位` });
    }
    for (const [owner, count] of Object.entries(p.observed ?? {})) {
      const nation = Number(owner);
      choices.push({kind:"observed", province, nation, copy:"observed",
        title:`当前已知 · ${nationLabel(nation)} · ${count} 单位 (可能不全)`});
    }
    for (const pick of info.reports[province] ?? []) {
      const name = nationLabel(pick.nation), role = pick.copy === "attacker" ? "攻" : "守";
      choices.push({ ...pick, title: `战报 ${pick.seq + 1} · ${name}（${role}，${pick.counts.join(" → ")}）` });
    }
    if (p.scout) {
      const count = typeof p.scout === "number" ? `约 ${p.scout} 单位` : "数量未知";
      // Scout reports describe troops, not allegiance. Offer independents
      // even before a nation is selected, without claiming unknown ownership.
      const candidates = new Set();
      for (const key of ["enemy", "player"]) {
        const value = armies[key].nation.value;
        if (value) candidates.add(Number(value));
      }
      candidates.add(p.owner ?? 0);
      for (const nation of candidates) {
        if (nation === info.nation) continue;
        const assumed = nation !== p.owner ? "按" + nationLabel(nation) + "模拟" : nationLabel(nation);
        choices.push({ kind: "scout", province, nation, copy: "scout", title: `侦察估计 · ${count} · ${assumed}` });
      }
    }
    globalThis.TurnIntel?.merge(choices);
    options(id("pick"), choices.map((pick, i) => [i, pick.title]), choices.length ? undefined : "没有可用部队记录");
  }
  id("pick").disabled = !choices.length;
  refreshPhase();
}

let addingPick = false;
function refreshPhase() {
  const choice = choices[Number(id("pick").value)];
  id("phase").disabled = choice?.kind !== "battle";
  globalThis.TurnIntel?.sourceBadge(choice);
  for (const key of ["player", "enemy"]) {
    const button = id("add-" + key);
    button.disabled = addingPick || !choice || !turns[key] || Boolean(turns[key].map_error);
  }
}

let refreshingOrders = false;
const rosterVersions = new WeakMap();
function orderPicks() {
  return selections.player.filter(p => p.kind === "own" && p.sourceId === turns.player?.id);
}

async function refreshOrders() {
  const primary = turns.player, picks = orderPicks(), panel = armies.player;
  if (running || refreshingOrders || !primary || primary.archive) return;
  const original = () => JSON.stringify([selectedPicks("player"), panel.nation.value, panel.pretender.request()]);
  const before = original(), follow = id("follow-orders").checked;
  const updateGod = Number(panel.nation.value) === primary.nation;
  refreshingOrders = true;
  globalThis.TurnOrders?.invalidate(primary);
  refreshArmies();
  status("正在读取我方主回合命令…");
  try {
    const payload = selectedPicks("player").filter(p => p.kind === "own" && p.sourceId === primary.id);
    const data = await api("refresh-orders", null, {id:primary.id, picks:payload, ledger:true});
    if (turns.player !== primary || before !== original() || running || id("roster-dialog").open ||
        id("gear-dialog").open || picks.some((p, i) => p !== orderPicks()[i]))
      return status("刷新期间选择有变化, 已保留原名单, 请重新刷新");
    const changes = picks.map((p, i) => Strategy.reconcile(p, data.groups[i], follow && !!data.orders_hash));
    for (const [i, {updated}] of changes.entries()) {
      updated.turnStartFallback = !data.orders_hash && (picks[i].with_orders || picks[i].turnStartFallback);
      updated.with_orders = !!data.orders_hash;
      rosterVersions.set(updated, data.orders_hash || null);
    }
    const replacement = new Map(changes.map((item, i) => [picks[i], item.updated]));
    const next = Strategy.refreshedPicks(selections.player, replacement);
    let reset = changes.reduce((n, item) => n + item.reset, 0);
    if (updateGod) reset += panel.pretender.updateOrders(data.god, data.reason);
    if (updateGod && data.god) rosterVersions.set(data.god, data.orders_hash || null);
    selections.player = next;
    const pruned = pruneAdjustments(next, panel.pretender.selected, false);
    globalThis.TurnOrders?.apply(primary, data.ledger);
    const transfers = changes.reduce((n, item) => n + item.transfers, 0);
    status([data.orders_hash ? "已刷新我方 .2h · " + data.orders_hash.slice(0, 10) :
      (data.stale_orders ? "命令不匹配" : "未找到命令") + ", 已回退到 .trn 回合初记录",
      `${picks.length} 个省 · ${transfers} 名士兵改隶`,
      reset ? `原装备已变化, 已撤销 ${reset} 处换装, 请复核` : "",
      pruned ? `已清除 ${pruned} 处不再适用的装备调整` : ""].filter(Boolean).join(" · "));
  } finally {
    refreshingOrders = false;
    globalThis.TurnOrders?.finish(primary);
    refreshArmies();
  }
}
on(id("refresh-orders"), "click", refreshOrders);

function refreshArmies() {
  window.workbench?.refresh();
  for (const [side, panel] of Object.entries(armies)) {
    panel.role.textContent = id("attacker").value === side ? "进攻" : "防守";
    const info = turns[side];
    panel.stamp.textContent = info ? `第 ${info.turn} 回合${info.archive ? " · 历史" : ""} · ${info.filename}` : "";
    panel.stamp.title = info?.filename ?? "";
    panel.nation.disabled = !info;
    if (!info) {
      panel.nation.value = "";
      fillResearch(panel);
    }
    panel.list.replaceChildren();
    const picks = selections[side];
    panel.custom.disabled = !info || !!info.map_error || !panel.nation.value;
    panel.custom.textContent = picks.some(p=>p.kind === "custom") ? "编辑自建军" : "＋ 自建军";
    panel.pretender.refresh(info?.map_error ? null : info, panel.nation.value);
    pruneAdjustments(picks, panel.pretender.selected);
    const counts = panel.list.parentElement.querySelector(".circle-counts");
    const members = Strategy.projected(picks, rosterSelection(picks).known, panel.pretender.selected);
    if (panel.pretender.selected) members.push([panel.pretender.selected, panel.pretender.request()]);
    const forecast = Strategy.totals(members);
    globalThis.WorkspaceNav?.summarize(panel,picks,members);
    counts.hidden = !forecast;
    counts.textContent = forecast ? "预计出战 · " + forecast : "";
    const note = panel.list.nextElementSibling;
    const all = picks.flatMap(p => p.units);
    const ids = all.map(Strategy.identity).filter(uid => uid != null);
    const duplicates = ids.length - new Set(ids).size;
    const removed = new Set();
    for (const p of picks) {
      for (const key of p.excluded) removed.add(Strategy.identity(p.units.find(u => u.key === key)) ?? picks.indexOf(p) + "/" + key);
    }
    note.hidden = picks.length < 2;
    note.textContent = `合并重复 ${duplicates} 条 · 排除 ${removed.size} 个 · 来源保留 ${all.length - duplicates - removed.size} 个（不含手动调数）。相同 ID、兵种和身份取新回合。无 ID 的单位单独计数。`;
    for (const pick of picks) {
      const phase = pick.kind === "battle" ? (pick.phase === "before" ? " · 战前" : " · 战后") : "";
      const item = element("li");
      const removed = pick.excluded.length ? ` · 已移除 ${pick.excluded.length}` : "";
      const title = pick.kind === "own" ? `现有军队 · ${pick.units.length} 个可选` : pick.title;
      const edited = pick.adjustments?.length ? ` · 已调整 ${pick.adjustments.length} 人` : "";
      const source = pick.kind === "custom" ? `自建军 · ${pick.units.length} 人` : `T${pick.turn} · 省 ${pick.province} · ${title}`;
      item.append(element("span", source + phase + removed + edited));
      const edit = element("button", "筛选");
      on(edit, "click", () => editRoster(side, pick));
      item.append(edit);
      const remove = element("button", "移除");
      on(remove, "click", () => {
        selections[side] = selections[side].filter(candidate => candidate !== pick);
        refreshArmies();
      });
      item.append(remove);
      panel.list.append(item);
    }
  }
  battleOptions.refresh(turns.enemy);
  globalThis.FortBattle?.refresh();
  globalThis.BattleEffects?.refresh();
  const ready = turns.player && turns.enemy && !turns.player.map_error && !turns.enemy.map_error;
  id("preview").disabled = !ready || !Object.values(armies).some(a => selections[a.side].length || a.pretender.selected);
  id("refresh-orders").disabled = refreshingOrders || running || !turns.player || turns.player.archive ||
    turns.player.map_error != null;
  id("start").disabled = running || refreshingOrders || !ready || !battleOptions.hasForce("player") || !battleOptions.hasForce("enemy");
  render();
}

async function addPick(key, candidate = null, source = info, phase = id("phase").value, active = () => true) {
  const picks = selections[key];
  let choice = candidate ?? choices[Number(id("pick").value)];
  if (!choice || addingPick || (!candidate && id("add-" + key).disabled)) return;
  const explicit = Boolean(candidate || choice.viewId);
  if (choice.viewId) {
    source = loadedTurns().find(t => t.id === choice.viewId);
    choice = {...choice};
    delete choice.viewId;
  }
  if (!source || !turns[key] || turns[key].map_error) throw new Error("请先载入该方主回合和地图。");
  if (armies[key].pretender.selected && Number(armies[key].nation.value) !== choice.nation) {
    throw new Error("所选部队与已加入的神明不属于同一国家，请先取消神明参战");
  }
  if (selections[key].some(p => p.nation !== choice.nation)) throw new Error("同一方的部队须来自同一国家");
  if (!explicit && choice.kind === "battle") {
    addingPick = true;
    try { ({source, choice} = await Workbench.preferred(source, choice, key)); }
    finally { addingPick = false; }
    if (selections[key] !== picks) return;
  }
  const previous = picks.find(p => choice.kind === "battle" ?
    Workbench.sameReport(p, choice) && p.turn === source.turn && p.phase === phase :
    p.province === choice.province && p.kind === choice.kind &&
    (choice.kind === "scout" || p.sourceId === source.id));
  if (previous && !choice.formation && (previous.sourceId === source.id || choice.kind === "own" ||
      (!explicit && choice.kind === "battle" && source.nation !== choice.nation))) {
    status("已合并同一来源, 现有筛选保持不变。");
    return;
  }
  if (choice.kind === "battle" && phase === "after" && !choice.counts[1]) {
    throw new Error("本方在该战报中没有战后存活部队");
  }
  const pick = { ...choice, phase, sourceId: source.id, turn: source.turn, excluded: [] };
  let changedOrders = false;
  addingPick = true;
  refreshPhase();
  if (!candidate) status("正在核对部队名单…");
  try {
    const {units, rosterHash, stale_orders, with_orders, orders_hash} = await api("roster", null,
      { id: source.id, primaryId: turns[key].id, side: key, pick });
    if (!active() || picks !== selections[key] || !pickInfo(pick)) return;
    if (previous && !picks.includes(previous)) return;
    if (!units.length) throw new Error("选定来源没有可复制的单位");
    if (picks.some(p => p.nation !== pick.nation)) throw new Error("同一方的部队须来自同一国家");
    const excluded = new Set(picks.flatMap(p => p.units.filter(u => u.uid != null && p.excluded.includes(u.key)).map(Strategy.identity)));
    pick.units = units;
    pick.rosterHash = rosterHash;
    pick.with_orders = with_orders;
    rosterVersions.set(pick, orders_hash || null);
    changedOrders = key === "player" && source === turns.player && !source.archive &&
      pick.kind === "own" && globalThis.TurnOrders?.hasChanged(source, orders_hash, stale_orders);
    pick.excluded = units.filter(u => u.uid != null && excluded.has(Strategy.identity(u))).map(u => u.key);
    let reset = 0;
    if (previous) {
      const preserve = choice.formation ? {...previous, units:previous.units.filter(u => u.uid != null)} : previous;
      reset = Workbench.keepChanges(preserve, pick);
      picks.splice(picks.indexOf(previous), 1, pick);
    } else picks.push(pick);
    status((previous ? "同一来源只计一次, 已切换视角或日期, 请复核筛选。 " : "") +
      (reset ? `已跳过与新来源冲突的 ${reset} 项换装, 保留来源装备。 ` : "") +
      `${armies[key].label}已加入第 ${pick.turn} 回合省 ${pick.province} 的部队 · ${source.filename}` +
      (stale_orders ? "。已忽略不匹配或无法核实的 .2h，使用 .trn 回合初命令。" : "，点击「筛选」可查看脚本、伤病、装备或调整出战名单"));
  } finally {
    addingPick = false;
    refreshPhase();
  }
  const panel = armies[key];
  if (panel.nation.value !== String(choice.nation)) {
    updateNationList(key, choice.nation);
    fillResearch(panel);
  }
  refreshArmies();
  // The player may have saved new orders after the map opened.
  if (changedOrders) await refreshOrders();
}

canvas.addEventListener("pointerdown", event => {
  if (!plane || event.button !== 0) return;
  mapTip.hidden = true;
  canvas.setPointerCapture(event.pointerId);
  pointer = { x: event.offsetX, y: event.offsetY, viewX: view.x, viewY: view.y, moved: false };
});
canvas.addEventListener("pointermove", event => {
  if (!pointer) {
    if (event.pointerType !== "touch") showIntel(event.offsetX, event.offsetY);
    return;
  }
  const dx = event.offsetX - pointer.x, dy = event.offsetY - pointer.y;
  if (Math.abs(dx) + Math.abs(dy) > 4) pointer.moved = true;
  if (pointer.moved) {
    view.x = pointer.viewX + dx;
    view.y = pointer.viewY + dy;
    render();
  }
});
canvas.addEventListener("pointerup", event => {
  if (pointer && !pointer.moved && plane) {
    const hit = plane.projection?.hit(event.offsetX, event.offsetY);
    if (!hit?.kind && globalThis.TurnOrders?.selectRoute(event.offsetX,event.offsetY)) {
      pointer = null;
      return;
    }
    const target = hit?.num;
    if (target && plane.anchors[target-plane.first][2][0] !== "wall") {
      province = target;
      refreshProvince();
      if (hit.kind === "site" || hit.kind === "person") document.querySelector(".province-intel").open = true;
      render();
    }
  }
  pointer = null;
});
canvas.addEventListener("pointercancel", () => { pointer = null; });
canvas.addEventListener("wheel", event => {
  if (!plane) return;
  event.preventDefault();
  Atlas.zoom(event.deltaY > 0 ? .86 : 1.16, event.offsetX, event.offsetY);
}, { passive: false });

function request(mode = id("mode").value) {
  const body = { engine: paths.engine, terrain: id("terrain").value,
    attacker: id("attacker").value, mode: mode === "prebattle" ? mode : "auto",
    retention: mode === "batch" ? id("retention").value : "all",
    journal: mode !== "prebattle" && id("capture-journal").checked,
    count: mode === "batch" ? Number(id("count").value) : 1 };
  if (!body.engine) throw new Error("请在路径设置中填写 Dominions 6 游戏程序");
  if (!Number.isInteger(body.count) || body.count < 1 || body.count > 500) throw new Error("场数须为 1–500");
  const fort = FortBattle.request();
  const effects = globalThis.BattleEffects?.request();
  if (effects) body.world_options = effects;
  if (fort) {
    if (body.mode === "prebattle") throw Error("要塞战请使用自动或批量结算. 战前存档仅适用于野战.");
    body.fort_battle = fort;
  }
  body.pd = fort ? 0 : battleOptions.pd();
  const assumptions = battleOptions.assumptions();
  for (const [side, panel] of Object.entries(armies)) {
    const nation = Number(panel.nation.value);
    if (!battleOptions.hasForce(side) || selections[side].some(pick => pick.nation !== nation)) {
      throw new Error(`${panel.label}缺少与所选国家一致的部队`);
    }
    const research = {}, evidence = researchEvidence(panel);
    for (const [school, input] of Object.entries(panel.inputs)) {
      if (evidence.corrected.includes(school) || (!input.value && evidence.fallback)) {
        research[school] = evidence.original?.[school] ?? evidence.fallback;
      } else if (input.value) research[school] = Number(input.value);
    }
    const pretender = panel.pretender.request();
    const additional = side === "enemy" && (assumptions.extra.length || Object.keys(assumptions.counts).length);
    if (!pretender && !((body.pd || fort?.mode === "storm") && side !== body.attacker) && !additional &&
        selections[side].length && !selections[side].some(pick => pick.excluded.length < pick.units.length)) {
      throw new Error(panel.label + "已移除全部单位，请重新筛选或移除部队来源");
    }
    body[side] = { nation, picks: selectedPicks(side), research, researchEvidence: evidence };
    if (pretender) body[side].pretender = pretender;
  }
  if (body.player.nation === body.enemy.nation) throw new Error("双方须选择不同的国家");
  body.dominion = battleOptions.dominion();
  body.enemy.assumptions = assumptions;
  Workbench.apply(body);
  globalThis.Studio?.options(body);
  return body;
}

function drawMessages(panel, title, messages) {
  panel.hidden = !messages.length;
  if (panel.hidden) panel.open = false;
  panel.querySelector("summary").textContent = title;
  panel.querySelector("ul").replaceChildren(...messages.map(text => element("li", text)));
}

on(id("show-result-stats"), "change", event => {
  id("reports").classList.toggle("show-stats", event.target.checked);
});

function drawResults(rows, nations, itemNames, batch = "") {
  FortBattle.summary(rows);
  const track = id("track-units");
  track.disabled = !rows.some(row => row.sides);
  track.onclick = () => Analysis.track(batch, rows, nations, itemNames);
  const body = id("results");
  body.replaceChildren();
  const warnings = new Map();
  for (const [index, result] of [...rows].sort((a, b) => a.attempt - b.attempt).entries()) {
    const tr = element("tr");
    const loss = side => {
      const totals = result.sides?.[result[side]];
      return totals ? `${totals.lost_units ?? "—"} / ${totals.lost_commanders ?? "—"}` : "—";
    };
    const gold = result.sides ? ["player", "enemy"].map(side => {
      const totals = result.sides[result[side]];
      if (totals?.gold_loss == null) return "—";
      return number.format(totals.gold_loss) + (totals.unpriced_losses ? `（${totals.unpriced_losses} 未计价）` : "");
    }).join(" / ") : "—";
    const pd = result.pd;
    const pdLoss = pd?.starting_troops !== undefined ? `${pd.lost_troops ?? "—"} / ${pd.lost_commanders ?? "—"}` : "—";
    for (const value of [index + 1, Metrics.resultLabel(result), Metrics.landLabel(result, nations),
      loss("player"), loss("enemy"), pdLoss, gold,
      result.seed ?? "—"]) {
      tr.append(element("td", value));
    }
    tr.cells[1].title = Metrics.winnerName(result, nations);
    FortBattle.annotate(tr, result, nations);
    const extra = result.native_retreat_losses;
    if (extra?.units || extra?.mount_bodies) {
      tr.cells[result.enemy === 0 ? 4 : 3].append(element("small",
        `撤退另损 ${extra.units} / ${extra.commanders}` + (extra.mount_bodies ? ` · 坐骑 ${extra.mount_bodies}` : "")));
    }
    const hasDetails = result.sides && (result.available_detail !== false || result.retained);
    if (result.warnings?.length) {
      tr.cells[1].append(element("small", "有警告"));
      for (const message of result.warnings) {
        if (!warnings.has(message)) warnings.set(message, []);
        warnings.get(message).push(index + 1);
      }
    }
    const cell = element("td");
    const open = element("button", "在游戏中打开");
    on(open, "click", async () => {
      status("正在调用 Dominions 6…");
      await api("open", null, battleRef(result, batch));
      status("已在游戏中打开测试存档");
    });
    const actions = element("div");
    actions.className = "result-actions";
    if (hasDetails) {
      const details = element("button", result.available_detail === false ? "从回放读取详情" : "战斗详情");
      on(details, "click", () => showBattle(result, nations, index + 1, itemNames, batch));
      actions.append(details);
    } else if (result.available_log) {
      const link = element("a", "下载日志");
      link.href = battleLogURL(result, batch);
      actions.append(link);
    }
    if (result.retained === false) {
      actions.append(element("span", result.mode === "prebattle" ? "存档不可用" : "仅战报"));
    } else {
      actions.append(open);
      if (result.mode === "prebattle") {
        const copy = element("button", "导出战前存档");
        copy.className = "export-prebattle";
        copy.setAttribute("aria-haspopup", "dialog");
        copy.onclick = () => testLibrary.openExport(result, batch);
        actions.append(copy);
      }
      if (result.retention_reasons?.length) {
        open.disabled = running && result.retention_reasons.includes("候选战例");
        const label = element("small", result.retention_reasons.join(" · "));
        label.className = "retention-reason";
        actions.append(label);
      }
    }
    if (result.favorite) actions.append(element("span", "★ 已收藏"));
    if (result.warning) actions.append(element("small", result.warning));
    cell.append(actions);
    tr.append(cell);
    body.append(tr);
  }
  const title = Metrics.warningTitle(rows);
  const messages = Array.from(warnings, ([message, trials]) => {
    const label = trials.length === rows.length && rows.length > 1 ? `全部 ${rows.length} 场` :
      trials.length <= 6 ? `第 ${trials.join("、")} 场` : `第 ${trials.slice(0, 3).join("、")} 等 ${trials.length} 场`;
    return label + " · " + message;
  });
  const notes = [...new Set(rows.flatMap(row => row.source_notes ?? []))];
  drawMessages(id("batch-source-notes"), `来源与估算说明 · ${notes.length} 条`, notes);
  drawMessages(id("batch-warnings"), title + "。查看原因", messages);
}

function cells(row, values, heading = false) {
  for (const value of values) {
    const cell = element(heading ? "th" : "td", value);
    if (heading) cell.scope = "col";
    row.append(cell);
  }
}

function drawFailures(failures) {
  const panel = id("batch-failures");
  panel.hidden = !failures?.length;
  if (panel.hidden) panel.open = false;
  panel.querySelector("summary").textContent = `已排除 ${failures.length} 次试跑，不计入统计。查看原因`;
  panel.querySelector("ul").replaceChildren(...failures.map(f =>
    element("li", `试跑 ${f.attempt} · ${f.error}`)));
}

function drawBatchSummary(summary, request, nations, completed) {
  id("batch-summary-title").textContent = `批量汇总 · 已完成 ${completed} / ${request.count} 场`;
  const table = id("batch-averages");
  table.replaceChildren();
  for (const side of ["player", "enemy"]) {
    const nation = Metrics.nativeCount(summary, side) ? 0 : request[side].nation;
    const totals = summary.average_losses?.[nation];
    const wins = summary[side + "_wins"] ?? summary.wins[nation] ?? 0;
    const row = table.insertRow();
    const name = element("th", `${armies[side].label} · ${nations[nation] ?? nation}`);
    name.scope = "row";
    row.append(name);
    cells(row, [wins, percent.format(wins / completed),
      totals?.gold_loss == null ? "—" : number.format(totals.gold_loss),
      totals?.lost_commanders == null ? "—" : number.format(totals.lost_commanders)]);
  }
  const third = summary.third_party_wins ?? Object.entries(summary.wins)
    .filter(([n]) => ![request.player.nation, request.enemy.nation].includes(Number(n)))
    .reduce((sum, [, count]) => sum + count, 0);
  const other = table.insertRow();
  const label = element("th", "第三方");
  label.scope = "row";
  other.append(label);
  cells(other, [third, percent.format(third / completed), "—", "—"]);
  id("batch-control").textContent = Metrics.controlText(summary.control, completed, request.fort_battle);
  const aftermath = id("batch-aftermath");
  aftermath.textContent = Metrics.aftermathText(summary);
  aftermath.hidden = !aftermath.textContent;
  BattleCosts.summary(id("batch-resources"), summary.resource_costs);
  id("batch-summary").hidden = false;
}

function showLossTables(battle) {
  const container = id("loss-tables");
  container.replaceChildren();
  for (const side of ["player", "enemy"]) {
    const nation = battle.result[side], totals = battle.result.sides?.[nation] ?? {};
    const wrapper = element("div"), table = element("table");
    wrapper.className = "loss-table";
    const summary = (Number.isFinite(totals.gold_loss) ? `估计 ${number.format(totals.gold_loss)} 金` : "金币损失未知") +
      (totals.unpriced_losses ? ` · ${totals.unpriced_losses} 未计价` : "");
    table.createCaption().textContent = `${armies[side].label} · ${battle.nations[nation] ?? nation} · ${summary}`;
    const extra = nation === 0 ? battle.data.native_retreat_losses ?? battle.result.native_retreat_losses : null;
    cells(table.createTHead().insertRow(), ["单位类型", "战前", "战斗结束", "战斗损失",
      ...(extra ? ["撤退另损"] : []), "估计单价", "估计金币损失"], true);
    const body = table.createTBody();
    for (const unit of battle.data.losses?.[nation] ?? []) {
      const tr = body.insertRow(), label = tr.insertCell();
      label.append(unit.name, element("small", unit.commander ? "指挥官" : "士兵"));
      cells(tr, [unit.before, unit.after, unit.lost < 0 ? `增加 ${-unit.lost}` : unit.lost,
        ...(extra ? [extra.types.find(x => x.type === unit.type && x.commander === unit.commander)?.count ?? 0] : []),
        unit.unit_gold == null ? "未计价" : number.format(unit.unit_gold),
        unit.lost <= 0 ? "—" : unit.gold_loss == null ? "未计价" : number.format(unit.gold_loss)]);
    }
    wrapper.append(table);
    if (extra) {
      const total = extra.reconciled && Number.isFinite(totals.lost_units) && Number.isFinite(totals.lost_commanders)
        ? `合计损失 ${totals.lost_units + extra.units} 人, 其中指挥官 ${totals.lost_commanders + extra.commanders} 人`
        : "逐人记录与战报尚未核对一致, 分列显示";
      wrapper.append(element("p", `撤退另损 ${extra.units - extra.commanders} 兵、${extra.commanders} 将 · ${total}` +
        (extra.mount_bodies ? ` · 另损坐骑 ${extra.mount_bodies}` : "")));
    }
    for (const god of battle.data.pretender_outcomes ?? battle.result.pretender_outcomes ?? []) {
      if (god.nation === nation) wrapper.append(element("p", god.name + " · " + Metrics.godText(god, battle.result.winner)));
    }
    const leaders = battle.result.participants?.[side];
    if (leaders?.length) wrapper.append(gearReport(leaders, battle.itemNames));
    container.append(wrapper);
  }
  const fort = battle.result.fort_battle;
  if (fort?.guards?.troops_by_type || fort?.guards?.commanders_by_type) {
    const table = element("table"), names = new Map((battle.data.participants ?? []).filter(p => p.starting)
      .map(p => [p.type_id,p.type]));
    table.createCaption().textContent = (battle.nations[fort.holder] ?? "#" + fort.holder) + " · 要塞自动守卫 (单独统计)";
    cells(table.createTHead().insertRow(), ["守卫兵种", "身份", "战前", "战斗结束", "战斗损失"], true);
    const body = table.createTBody();
    for (const [key, role] of [["troops_by_type","士兵"], ["commanders_by_type","指挥官"]]) {
      for (const unit of fort.guards[key] ?? []) {
        const row = body.insertRow();
        const label = (names.get(unit.id) ?? "") + " #" + unit.id;
        row.insertCell().append(window.FieldGuide?.link("unit", unit.id, label) ?? label);
        cells(row, [role, unit.start, unit.start - unit.lost, unit.lost]);
      }
    }
    id("pd-details").append(table);
  }
  const pd = battle.result.pd;
  if (pd?.level && pd.troops && pd.commanders) {
    const table = element("table");
    table.createCaption().textContent = `${battle.nations[pd.defender]} · 测试地图省防 ${pd.level}（单独统计）`;
    cells(table.createTHead().insertRow(), ["省防单位", "战前", "战后", "损失"], true);
    const body = table.createTBody();
    for (const unit of [...pd.commanders, ...pd.troops]) {
      const label = unit.name + (pd.commanders.includes(unit) ? " · 指挥官" : "");
      cells(body.insertRow(), [label, unit.start, unit.end, unit.lost]);
    }
    id("pd-details").append(table);
  }
}

const eventLabels = {
  spell: "施法", target: "目标", attack: "近战", damage: "伤害记录", death: "死亡",
  fatigue: "疲劳", retreat: "撤退", effect: "状态", gems: "宝石", kills: "击杀计数", log: "日志"
};
const causeLabels = {
  fatigue: "疲劳伤害", melee: "近战", spell: "法术", delayed_impact: "延迟伤害",
  retreat_loss: "撤退损失", cold: "寒冷", fire: "火焰", poison: "毒素", shock: "电击",
  acid: "酸蚀", explicit: "日志明确记录", unknown: "死因未确认"
};

function battleRef(result, batch) {
  return batch ? {batch, game: result.game} : {game: result.game};
}

function battleLogURL(result, batch) {
  const url = new URL("battle-log", location.href);
  url.search = new URLSearchParams(battleRef(result, batch));
  return url.href;
}

async function showBattle(result, nations, index, itemNames, batch = "") {
  const battle = { result, nations, itemNames, batch, data: null };
  activeBattle = battle;
  id("battle-title").textContent = `第 ${index} 场 · ${Metrics.winnerName(result, nations)} 胜 · ${Metrics.landLabel(result, nations)}`;
  const warnings = result.warnings || [];
  drawMessages(id("battle-source-notes"), "本场来源与估算说明", result.source_notes ?? []);
  drawMessages(id("battle-warnings"), result.score_issue ? "本场有警告，未计入统计。查看原因" : "本场有警告，已计入统计。查看原因", warnings);
  id("battle-warnings").open = warnings.length === 1;
  id("download-log").hidden = result.available_log === false;
  id("download-log").href = battleLogURL(result, batch);
  id("loss-tables").replaceChildren(element("p", "正在读取战斗详情…"));
  id("battle-resources").replaceChildren();
  id("pd-details").replaceChildren();
  if (result.fort_battle) id("pd-details").append(element("p", FortBattle.describeTrial(result, nations)));
  if (result.world_effects) id("pd-details").append(element("p", BattleEffects.trial(result.world_effects)));
  id("view-timeline").disabled = true;
  id("view-combat").disabled = true;
  id("combat-details").replaceChildren();
  selectBattleView(false);
  if (!id("battle-dialog").open) id("battle-dialog").showModal();
  try {
    battle.data = await api("battle-detail", battleRef(result, batch));
    if (activeBattle !== battle) return;
    showLossTables(battle);
    if (battle.data.resource_ledger)
      id("battle-resources").append(BattleCosts.detail(result, battle.data.resource_ledger));
    id("unit-search").value = "";
    id("unit-filter").value = "all";
    id("log-explanation").textContent = battle.data.log_matched ?
      "按单位 ID、指挥官编号或唯一名称关联日志。归属无法确认的事件可在原始日志中查看。" :
      "本场回放种子未能与主机日志对应，可查看原始日志。";
    if (result.available_log === false) id("log-explanation").textContent = "未找到关联的主机日志。";
    id("view-timeline").disabled = result.available_log === false;
    id("view-combat").disabled = !battle.data.combat && !battle.data.journal && result.available_log === false;
  } catch (error) {
    if (activeBattle === battle) id("loss-tables").replaceChildren(element("p", error.message));
  }
}

async function selectBattleView(timeline) {
  id("view-combat").setAttribute("aria-pressed", "false");
  id("combat-details").hidden = true;
  id("view-losses").setAttribute("aria-pressed", String(!timeline));
  id("view-timeline").setAttribute("aria-pressed", String(timeline));
  id("loss-details").hidden = timeline;
  id("timeline-details").hidden = !timeline;
  if (timeline) await filterParticipants();
}

async function filterParticipants() {
  const battle = activeBattle;
  if (!battle?.data) return;
  const select = id("unit-choice"), previous = select.value;
  const search = id("unit-search").value.trim().toLocaleLowerCase();
  const filter = id("unit-filter").value;
  const matches = battle.data.participants.filter(unit => {
    if (filter === "commanders" && !unit.commander) return false;
    if (filter === "troops" && unit.commander !== false) return false;
    if (filter === "deaths" && !unit.death) return false;
    return `${unit.name} ${unit.type} #${unit.uid}`.toLocaleLowerCase().includes(search);
  });
  matches.sort((a, b) => Number(Boolean(b.commander)) - Number(Boolean(a.commander)) ||
    a.name.localeCompare(b.name) || a.uid - b.uid);
  options(select, matches.map(unit => [unit.id,
    `${unit.name} #${unit.uid} · ${battle.nations[unit.nation] ?? "归属未确认"}${unit.death ? " · 死亡" : ""}`]),
  matches.length ? undefined : "没有符合条件的单位");
  if (matches.some(unit => String(unit.id) === previous)) select.value = previous;
  select.disabled = !matches.length;
  await showUnitEvents(0);
}

async function showUnitEvents(offset) {
  const request = ++timelineLoad, battle = activeBattle;
  if (!battle?.data) return;
  const value = id("unit-choice").value;
  const unit = value === "" ? null : battle.data.participants[Number(value)];
  const table = id("unit-events"), outcome = id("unit-outcome");
  table.replaceChildren();
  outcome.replaceChildren();
  id("earlier-events").disabled = true;
  id("later-events").disabled = true;
  id("event-count").textContent = "";
  if (!unit) return;
  if (unit.death) {
    const death = unit.death;
    const prefix = (death.phase === "battle_aftermath" ? "胜负判定后 · " : "") +
      (death.evidence_kind === "context" ? "推定" : "死亡记录");
    outcome.append(element("p", `${prefix} · ${causeLabels[death.cause] ?? death.cause}` +
      (death.source ? ` · ${death.source}` : "") + ` · 日志第 ${death.line} 行`));
    if (death.evidence) {
      const evidence = element("p", `第 ${death.evidence_line} 行 · ${death.evidence}`);
      evidence.className = "hint";
      outcome.append(evidence);
    }
  } else {
    outcome.append(element("p", unit.starting ? "战前名单中有此单位 · 日志里没有它的死亡记录" : "战斗中出现的单位"));
  }
  if (!unit.event_count) {
    id("event-count").textContent = "没有可关联的日志事件";
    return;
  }
  eventOffset = offset;
  id("event-count").textContent = "正在读取日志…";
  const page = await api("battle-events", { ...battleRef(battle.result, battle.batch), unit: unit.id, offset });
  if (request !== timelineLoad || activeBattle !== battle) return;
  for (const event of page.events) {
    cells(table.insertRow(), [event.line, event.round, eventLabels[event.kind] ?? event.kind, event.text]);
  }
  id("earlier-events").disabled = offset === 0;
  id("later-events").disabled = offset + page.events.length >= page.total;
  id("event-count").textContent = `第 ${offset + 1}–${offset + page.events.length} 条，共 ${page.total} 条`;
}

async function run(modeOverride) {
  if (running) return;
  if (orderPicks().length || armies.player.pretender.selected) await refreshOrders();
  if (running) return;
  const mode = modeOverride === "prebattle" ? modeOverride : id("mode").value;
  const advisory = scriptWarnings ? await ScriptCheck.warnings().catch(() => "脚本资料暂缺，请核对法术条件") : "";
  if (running) return;
  const body = request(mode);
  const nations = Object.assign({}, ...loadedTurns().map(source => source.nations));
  const itemNames = new Map(turns.player.catalog.map(item => [item.id, item.name]));
  const turnSummary = key => {
    const {picks, pretender} = body[key];
    const sources = new Set(picks.map(p => "T" + p.turn));
    if (!sources.size || pretender) sources.add("T" + turns[key].turn);
    const edited = picks.reduce((n, p) => n + (p.adjustments?.length || 0), 0) + (pretender?.items ? 1 : 0);
    return [...sources].join(" + ") + (pretender ? " · 神明参战" : "") + (edited ? ` · 调整 ${edited} 人` : "");
  };
  let settings = [`我方 ${turnSummary("player")} · 敌方 ${turnSummary("enemy")}`,
    body.conditions.dominion_nation ? "神域 #" + body.conditions.dominion_nation + " × " + body.dominion : dominionLabel(body.dominion),
    body.terrain + " · " + (body.fort_battle ? FortBattle.describe(body.fort_battle) : "测试省防 " + body.pd),
    id("assumption-summary").textContent,
    advisory,
    mode === "batch" && body.count > 1 ? id("retention").selectedOptions[0].text : ""].filter(Boolean).join(" · ");
  running = true;
  id("start").disabled = true;
  const rows = [];
  let offset = 0, error = "", done = false, job = "";
  const failures = [];
  try {
    status(body.mode === "auto" ? "正在核对进攻方编队…" : "正在启动测试…");
    const submission = { ...sourceIds(), request: body, output: paths.output };
    if (advisory) {
      id("run-settings").textContent = settings;
      status("按原脚本继续 · " + advisory);
    }
    SessionLog.begin();
    try { await api("run", null, submission); }
    catch (error) { SessionLog.failed(error); throw error; }
    SessionLog.started();
    id("run-settings").textContent = settings;
    id("cancel").disabled = false;
    id("batch-summary").hidden = true;
    id("loss-chart").hidden = true;
    id("chart-trial").value = 1;
    drawFailures(failures);
    drawResults([], nations, itemNames);
    while (!done) {
      const next = await api("progress", { offset });
      if (next.events.length || next.done) SessionLog.progress(next.events);
      offset = next.offset;
      done = next.done;
      let summary;
      for (const event of next.events) {
        if (event.message) status(event.message);
        if (event.ignored_orders) {
          settings += " · 已忽略 .2h，使用 .trn 回合初命令";
          id("run-settings").textContent = settings;
        }
        if (event.failure) {
          failures.push(event.failure);
          drawFailures(failures);
        }
        if (event.job) job = event.job;
        if (event.error || event.line) error = event.error || event.line;
        if (event.result) {
          for (const side of ["player", "enemy"]) {
            if (body[side].nation === 0) nations[event.result[side]] = event.result[side] === 0 ? "独立军" : "独立军 (占位国)";
          }
          rows.push(event.result);
          if (event.retention) {
            // A later result can supersede a temporary candidate from any worker.
            for (const row of rows) {
              row.retention_reasons = event.retention[row.attempt] ?? [];
              row.retained = row.retention_reasons.length > 0;
            }
          }
          const a = event.result.assumptions;
          const deployed = a?.deployed_mages === undefined ? "" : `（出战 ${a.deployed_mages}）`;
          const mages = a?.gem_values ? ` · 已调整 ${a.mage_count} 名法师${deployed}` : "";
          const held = event.result.held ? ` · 进攻方留守 ${event.result.held} 个单位` : "";
          id("run-settings").textContent = settings + mages + held;
          summary = event.summary;
        }
        if (event.done) {
          const label = job.split(/[\\/]/).pop();
          const {player, enemy, third} = Metrics.outcomes(rows);
          status(body.mode === "prebattle" ? `战前存档已生成 · ${label}` :
            mode === "auto" && rows.length === 1 ? Metrics.resultLabel(rows[0]) :
            `${rows.length} 场完成 · 我方胜 ${player} · 敌方胜 ${enemy} · 第三方胜 ${third} · ` +
            (event.excluded ? `共试跑 ${event.attempts} 次 · 已排除 ${event.excluded} 次 · ` : "") +
            `保留 ${rows.filter(row => row.retained).length} 个存档 · ${label}`);
        }
        if (event.cancelled) { Workbench.stop(); status("已取消，已完成的战报和选定存档已保留"); }
        else if (event.exit) status(error || "生成失败");
      }
      if (next.events.some(event => event.result)) drawResults(rows, nations, itemNames);
      if (mode === "batch" && summary?.wins && rows.length) {
        drawBatchSummary(summary, { ...body, player: {nation: rows[0].player}, enemy: {nation: rows[0].enemy} }, nations, rows.length);
        if (rows.every(Metrics.chartReady)) showChart(rows, nations);
        else id("loss-chart").hidden = true;
      }
      if (!done) await new Promise(resolve => setTimeout(resolve, 500));
    }
    if (mode === "auto" && rows.length === 1 && !Workbench.queued()) id("reports").scrollIntoView({block:"nearest"});
    return rows.length ? job.split(/[\\/]/).pop() : null;
  } finally {
    running = false;
    SessionLog.stop();
    if (done && rows.some(row => row.retention_reasons?.includes("候选战例"))) drawResults(rows, nations, itemNames);
    id("cancel").disabled = true;
    refreshArmies();
  }
}

for (const key of Object.keys(turns)) {
  on(sourceControl(key, "game"), "change", () => chooseGame(key));
  on(sourceControl(key, "turn"), "change", () => readTurn(key));
  on(sourceControl(key, "reload"), "click", () => readTurn(key));
  on(sourceControl(key, "archive"), "click", () => {
    appending = false;
    archiveSide = key;
    id("archive-title").textContent = armies[key].label + "历史回合";
    id("archive-path").rows = 1;
    id("archive-path").placeholder = "粘贴一个 .trn 文件完整路径，替换主回合";
    id("archive-path").value = archives[key]?.path ?? "";
    id("archive-dialog").showModal();
  });
}
on(id("append-turn"), "click", () => {
  archiveSide = side();
  appending = true;
  id("archive-title").textContent = armies[archiveSide].label + "追加回合 · 保留已选部队";
  id("archive-path").rows = 4;
  id("archive-path").placeholder = "可多选文件，或每行粘贴一个 .trn 文件完整路径";
  id("archive-path").value = "";
  id("archive-dialog").showModal();
});
on(id("source-view"), "change", () => {
  const key = side();
  viewing[key] = [turns[key], ...historyTurns[key]].find(t => t.id === id("source-view").value);
  return showSource();
});
on(id("drop-turn"), "click", () => {
  const key = side();
  if (!confirmReplacement([], {key,turn:info})) return;
  historyTurns[key] = historyTurns[key].filter(t => t !== info);
  pruneMissingSources();
  viewing[key] = turns[key];
  refreshArmies();
  return showSource();
});
on(id("archive-path"), "input", () => id("archive-path").setCustomValidity(""));
on(id("browse-turn"), "click", async () => {
  const input = id("archive-path");
  const selected = await api("pick-path", null, { kind: appending ? "turns" : "turn",
    initial: input.value.split("\n")[0] || paths.root });
  if (selected.paths?.length) input.value = selected.paths.join("\n");
  if (selected.path) input.value = selected.path;
  input.setCustomValidity("");
});
on(id("close-archive"), "click", () => id("archive-dialog").close());
on(id("load-archive"), "click", async () => {
  const path = id("archive-path").value.trim();
  if (!path) return id("archive-path").focus();
  const files = path.split(/\r?\n/).map(p => p.trim()).filter(Boolean);
  if (!appending && files.length > 1) {
    id("archive-path").setCustomValidity("主回合只能选一个文件。请在地图上方用「追加回合」载入多个文件。");
    id("archive-path").reportValidity();
    return;
  }
  id("archive-dialog").close();
  if (appending) return appendHistory(archiveSide, files.map(path => ({path})));
  return replaceHistory(archiveSide, {path});
});

function replaceHistory(key, source, inspected = null, focus = false) {
  return readTurn(key, inspected, source, focus);
}

async function inspectHistory(files, progress = status) {
  const loaded = new Map(), errors = [];
  for (const [index, file] of files.entries()) {
    progress(`正在载入历史回合 ${index + 1} / ${files.length}…`);
    // Keep temporary inspection tokens alive until the entire selection is validated.
    const keep = [keepIds(), ...[...loaded.values()].map(t => t.id)].join(",");
    try {
      const source = await api("archive", null, {...file, keep});
      loaded.set(source.turn_hash, source);
    } catch (error) {
      // Still attempt backup for later files, even if this format is unsupported.
      errors.push(error.message);
    }
  }
  if (errors.length) throw new Error(`未载入本组回合，${errors.length} 个文件出错。` + errors.join(" · "));
  const sources = [...loaded.values()];
  await loadReplayResearch(sources);
  return sources;
}

async function appendHistory(key, files, progress, active = () => true) {
  const main = turns[key];
  if (!main) throw new Error("请先选择" + armies[key].label + "主回合。");
  const sources = await inspectHistory(files, progress);
  if (!active()) return;
  if (main !== turns[key]) throw new Error("主回合已切换，未追加文件。");
  const existing = new Set([main, ...historyTurns[key]].map(t => t.turn_hash));
  for (const loaded of sources) {
    if (main.signature.campaign !== loaded.signature.campaign ||
        (!main.map_error && !loaded.map_error && JSON.stringify(main.signature) !== JSON.stringify(loaded.signature))) {
      throw new Error(loaded.filename + " 的游戏、地图或模组与主回合不匹配，未追加文件");
    }
  }
  const added = sources.filter(t => !existing.has(t.turn_hash));
  if (!added.length) return status("所选回合均已载入。请从「取兵回合」切换。");
  historyTurns[key].push(...added);
  viewing[key] = added[0];
  await showSource();
  status([`${armies[key].label}追加了 ${added.length} 个回合，已更新科研。缺少地图或 Mod 的回合无法取兵`,
    ...added.map(t => t.researchWarning).filter(Boolean)].join(" · "));
}
on(id("linked"), "change", async () => {
  const linked = id("linked").checked;
  if (linked && turns.enemy !== turns.player && !confirmReplacement(["enemy"])) {
    id("linked").checked = false;
    return;
  }
  id("enemy-row").hidden = linked;
  ++turnLoad.enemy;
  if (linked) {
    if (turns.enemy !== turns.player) setSource("enemy", turns.player);
  } else {
    // Pin the current observation until the player selects a different one.
    archives.enemy = archives.player;
    id("enemy-game").value = id("game").value;
    options(id("enemy-turn"), [...id("turn").options].map(o => [o.value, o.text]));
    id("enemy-turn").value = id("turn").value;
    id("enemy-turn").disabled = id("turn").disabled;
  }
  refreshArmies();
  await showSource();
});
on(id("planes"), "change", readPlane);
on(id("map-view"), "change", () => {
  if (!plane) return;
  refreshLegend();
  paintPlane();
  render();
});
on(id("fit"), "click", fit);
id("province-search").addEventListener("submit", async event => {
  event.preventDefault();
  try {
    await locateProvince(Number(id("province-id").value));
  } catch (error) {
    status(error.message);
  }
});
id("province-id").addEventListener("input", event => event.target.setCustomValidity(""));
on(id("pick"), "change", refreshPhase);
for (const item of document.querySelectorAll('input[name="side"]')) on(item, "change", showSource);
for (const key of ["player", "enemy"]) on(id("add-" + key), "click", () => addPick(key));
function retentionHint() {
  id("journal-group").hidden = id("mode").value === "prebattle";
  globalThis.Studio?.remind();
  const hints = {
    typical: "我方、敌方、第三方各选一场接近该组中位战损的战例, 另保留最佳和最差战果。相同场次合并。",
    representative: "各胜方只保留首场通过验证的存档。",
    reports_only: "不保留可回放存档，无法只凭种子恢复。",
    all: "保留每场可回放存档，所需空间随场数增加。"
  };
  id("retention-hint").textContent = Number(id("count").value) === 1 ?
    "单场始终保留完整存档、战报和日志。" : hints[id("retention").value] + "每场均保留战报和日志。";
}
on(id("count"), "input", retentionHint);
on(id("retention"), "change", retentionHint);
on(id("mode"), "change", () => {
  id("count-group").hidden = id("retention-group").hidden = id("mode").value !== "batch";
  retentionHint();
  refreshArmies();
});
on(id("start"), "click", run);
on(id("close-battle"), "click", () => id("battle-dialog").close());
on(id("battle-dialog"), "close", () => { activeBattle = null; });
on(id("view-losses"), "click", () => selectBattleView(false));
on(id("view-timeline"), "click", () => selectBattleView(true));
on(id("view-combat"), "click", () => Analysis.combat(activeBattle));
on(id("unit-search"), "input", filterParticipants);
on(id("unit-filter"), "change", filterParticipants);
on(id("unit-choice"), "change", () => showUnitEvents(0));
on(id("earlier-events"), "click", () => showUnitEvents(Math.max(0, eventOffset - 100)));
on(id("later-events"), "click", () => showUnitEvents(eventOffset + 100));
on(id("cancel"), "click", () => api("cancel", null, {}));
function pathStatus(message) {
  id("path-status").textContent = message;
  id("path-status").hidden = !message;
}

function setPathBusy(busy) {
  pathBusy = busy;
  for (const button of [...pathButtons, id("apply-paths"), id("close-paths"), id("default-root")]) {
    button.disabled = busy;
  }
  for (const key of pathKeys) id(key).readOnly = busy;
}

function openPathSettings() {
  for (const key of pathKeys) id(key).value = paths[key];
  pickedGame = "";
  pathStatus("");
  id("path-dialog").showModal();
}
on(id("settings"), "click", openPathSettings);
id("path-dialog").addEventListener("cancel", event => {
  if (pathBusy) event.preventDefault();
});
for (const button of pathButtons) {
  on(button, "click", async () => {
    const kind = button.dataset.pick;
    setPathBusy(true);
    pathStatus("请在系统选择窗口中选择。");
    try {
      const selected = await api("pick-path", null, { kind, initial: id(kind).value });
      if (selected.path !== null) {
        id(kind).value = selected.path;
        if (kind === "root") pickedGame = selected.preferred;
      }
      pathStatus("");
    } catch (error) {
      pathStatus(error.message);
    } finally {
      setPathBusy(false);
      button.focus();
    }
  });
}
on(id("root"), "input", () => { pickedGame = ""; });
on(id("default-root"), "click", () => {
  id("root").value = defaultRoot;
  pickedGame = "";
  pathStatus("");
});
on(id("close-paths"), "click", () => id("path-dialog").close());
on(id("apply-paths"), "click", async () => {
  const next = Object.fromEntries(pathKeys.map(key => [key, id(key).value.trim()]));
  next.root ||= defaultRoot;
  next.output ||= paths.output;
  if (!next.library) return pathStatus("请填写回合档案目录，原始回合需要自动备份。");
  setPathBusy(true);
  pathStatus("");
  try {
    const previousGame = id("game").value;
    if ((["root","engine","library"].some(k => next[k] !== paths[k]) ||
        (pickedGame && pickedGame !== previousGame)) && !confirmReplacement(["player","enemy"])) return;
    const saved = await api("settings", null, { ...next, preferred: pickedGame || previousGame,
      close_tabs: id("close-tabs").checked ? "on" : "off" });
    const selected = Object.fromEntries(pathKeys.map(key => [key, saved[key]]));
    if (selected.root !== paths.root || selected.engine !== paths.engine || selected.library !== paths.library ||
        saved.preferred !== previousGame) {
      await readGames(saved.preferred, selected);
    } else {
      paths = selected;
    }
    id("path-dialog").close();
  } catch (error) {
    pathStatus(error.message);
  } finally {
    setPathBusy(false);
  }
});
on(id("quit"), "click", async () => {
  await api("quit", null, {});
  id("quit").disabled = true;
  status("Dom6Tester 已退出，可以关闭此窗口。");
});

document.addEventListener("DOMContentLoaded", () => api("settings").then(settings => {
  id("close-tabs").checked = settings.close_tabs === "on";
  const defaults = settings.web_defaults ?? {};
  scriptWarnings = defaults.script_warnings !== false;
  Atlas.defaults(defaults);
  globalThis.TurnOrders?.defaults(defaults);
  globalThis.Geography?.defaults(defaults);
  globalThis.WorkspaceNav?.defaults(defaults);
  Siege.defaults(defaults);
  FortBattle.init(settings.fort_types, defaults.storm_retreat);
  globalThis.BattleEffects?.init(defaults);
  showCampaignHome = !settings.requested_game && defaults.campaign_home !== false;
  id("research-view").value = defaults.research_view || "levels";
  if (defaults.retention) id("retention").value = defaults.retention;
  id("capture-journal").checked = defaults.journal === true;
  id("keep-opening").checked = defaults.keep_opening === true;
  id("compress-replays").checked = defaults.compress_replays === true;
  Studio.applyDefaults(defaults);
  id("field-source").value = defaults.battlefield ?? "auto";
  for (const s of ["player","enemy"]) for (const k of ["xp","health","hero"])
    id(s+"-"+k).checked = defaults[s]?.[k] !== false;
  for (const s of ["player","enemy"]) id(s+"-gear-hp").checked = defaults[s]?.gear_hp === true;
  retentionHint();
  new ResizeObserver(Atlas.resize).observe(id("viewport"));
  document.documentElement.classList.toggle("local-forest", Boolean(settings.forest));
  flagNations = new Set(settings.flags);
  paths = Object.fromEntries(pathKeys.map(key => [key, settings[key]]));
  defaultRoot = settings.default_root;
  id("browse-turn").hidden = !settings.native_picker;
  id("library-browse").hidden = !settings.native_picker;
  id("open-library").disabled = false;
  for (const button of pathButtons) button.hidden = !settings.native_picker;
  id("settings").disabled = false;
  if (settings.setup_required) {
    openPathSettings();
    pathStatus("请确认存档目录和 Dominions 6 游戏程序的位置。");
  }
  return readGames(settings.preferred || localStorage.getItem("dom6.game"));
}).catch(error => {
  options(id("game"), [], "未载入存档");
  showEmpty(error.message);
  status(error.message);
}));
