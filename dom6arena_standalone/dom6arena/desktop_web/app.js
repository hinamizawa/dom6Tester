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
let turnLoad = 0, planeLoad = 0;
let view = { x: 0, y: 0, scale: 1 };
let pointer = null;
let activeBattle = null, eventOffset = 0, timelineLoad = 0;
const pathKeys = ["root", "engine", "output"];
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
  if (!response.ok) throw new Error((await response.json()).error);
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
  field.querySelector("legend").append(flag, label);
  const nation = field.querySelector(".nation");
  const list = field.querySelector(".picks");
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
  armies[side] = { nation, list, inputs, label, source: field.querySelector(".research-source") };
  on(nation, "change", () => {
    fillResearch(armies[side]);
    refreshProvince();
  });
  on(field.querySelector(".all-six"), "click", () => {
    for (const input of Object.values(inputs)) input.value = 6;
  });
  id("armies").append(field);
}

function fillResearch(panel) {
  const flag = panel.nation.closest("fieldset").querySelector(".army-flag");
  flag.hidden = !info || !flagNations.has(Number(panel.nation.value));
  if (!flag.hidden) flag.src = "flags/" + Number(panel.nation.value) + ".png";
  const profile = info?.research?.[panel.nation.value];
  for (const [school, input] of Object.entries(panel.inputs)) {
    input.value = profile?.levels[school] ?? "";
  }
  panel.source.textContent = profile ? `已从 ${profile.file} 预填` :
    panel.nation.value && info ? "本回合暂无该国科研，留空用测试局默认值" : "留空用测试局默认值";
}

function clearMap(message) {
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

async function readGames(preferred, nextPaths = paths) {
  const loadedGames = await api("games", { root: nextPaths.root });
  paths = nextPaths;
  ++turnLoad;
  info = null;
  selections.player = [];
  selections.enemy = [];
  games = loadedGames;
  const names = Object.keys(games);
  options(id("game"), names.map(name => [name, name]), names.length ? `选择存档（${names.length} 局）` : "未找到存档");
  options(id("turn"), [], "选择回合");
  id("game").disabled = !names.length;
  id("turn").disabled = true;
  clearMap(names.length ? `已找到 ${names.length} 局存档，请从顶部选择。` :
    "此目录下没有找到存档。可在「路径设置」中选择存档目录。");
  refreshArmies();
  refreshProvince();
  status(`在 ${paths.root} 找到 ${names.length} 局存档`);
  if (names.includes(preferred) || names.length === 1) {
    id("game").value = names.includes(preferred) ? preferred : names[0];
    await chooseGame();
  }
}

async function chooseGame() {
  const game = id("game").value;
  const turns = games[game] ?? [];
  options(id("turn"), turns.map(name => [name, name]), turns.length ? undefined : "选择回合");
  id("turn").disabled = !turns.length;
  await readTurn();
}

async function readTurn() {
  const request = ++turnLoad;
  const game = id("game").value, turn = id("turn").value;
  info = null;
  selections.player = [];
  selections.enemy = [];
  clearMap(game && turn ? "正在读取省份地图…" : "从顶部选择一局保存的游戏。");
  refreshArmies();
  refreshProvince();
  if (!game || !turn) return;
  try {
    const loaded = await api("inspect", { root: paths.root, game, turn });
    if (request !== turnLoad) return;
    info = loaded;
    ownerColors = countryColors(loaded.provinces);
    localStorage.setItem("dom6.game", game);
    const nations = Object.entries(info.nations).map(([id, name]) => [id, `${id} · ${name}`]);
    for (const [side, panel] of Object.entries(armies)) {
      options(panel.nation, nations, "选择国家");
      panel.nation.value = side === "player" ? String(info.nation) : "";
      panel.nation.disabled = false;
      fillResearch(panel);
    }
    options(id("planes"), info.planes.map((p, index) => [index, p.title]));
    id("planes").disabled = false;
    await readPlane();
    if (request === turnLoad) status(`${game} · 第 ${info.turn} 回合 · ${nationLabel(info.nation)}`);
  } catch (error) {
    if (request === turnLoad) {
      showEmpty(error.message);
      status(error.message);
    }
  }
}

async function readPlane() {
  if (!info) return;
  const request = ++planeLoad, turn = info.id;
  plane = null;
  province = null;
  id("map-key").hidden = true;
  id("map-view").disabled = true;
  id("fit").disabled = true;
  render();
  refreshProvince();
  showEmpty("正在绘制地图…");
  const bytes = await api("plane", { id: turn, index: id("planes").value });
  if (request !== planeLoad || info?.id !== turn) return;
  const length = new DataView(bytes).getUint32(0, true);
  const metadata = JSON.parse(new TextDecoder().decode(new Uint8Array(bytes, 4, length)));
  const source = new DataView(bytes, 4 + length);
  const pixels = new Uint16Array(metadata.width * metadata.height);
  if (source.byteLength !== pixels.length * 2) throw new Error("地图像素数据不完整");
  for (let i = 0; i < pixels.length; i++) pixels[i] = source.getUint16(i * 2, true);
  plane = { ...metadata, pixels };
  plane.flags = flagAnchors(plane);
  id("empty").hidden = true;
  id("fit").disabled = false;
  id("province-id").disabled = id("locate").disabled = false;
  id("map-view").disabled = false;
  refreshProvince();
  refreshLegend();
  paintPlane();
  fit();
}

function rgb(color) {
  const value = parseInt(color.slice(1), 16);
  return [(value >> 16) & 255, (value >> 8) & 255, value & 255];
}

function countryColors(provinces) {
  const owners = [...new Set(Object.values(provinces).map(p => p.owner).filter(Boolean))]
    .sort((a, b) => a - b);
  const used = new Set([...countryPalette, unknownOwner[1], ...Object.values(selectionColors)]);
  let index = 0;
  return new Map(owners.map((owner, i) => {
    let color = countryPalette[i];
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
    if (!flagNations.has(owner) || anchor[2][0] === "wall") continue;
    if (!territories.has(owner)) territories.set(owner, []);
    territories.get(owner).push(anchor);
  }
  return [...territories].sort((a, b) => b[1].length - a[1].length).map(([owner, anchors]) => {
    const center = anchors.reduce(([x, y], [ax, ay]) => [x + ax, y + ay], [0, 0])
      .map(sum => sum / anchors.length);
    const distance = ([x, y]) => (x - center[0]) ** 2 + (y - center[1]) ** 2;
    const closest = anchors.reduce((best, anchor) => distance(anchor) < distance(best) ? anchor : best);
    return [owner, closest];
  });
}

function refreshLegend() {
  const legend = id("map-legend");
  legend.replaceChildren();
  const terrainOnPlane = new Set(plane.anchors.map(([, , types]) => types[0]));
  let entries;
  if (paintByOwner()) {
    const owners = new Set();
    for (const [index, [, , types]] of plane.anchors.entries()) {
      if (types[0] !== "wall") owners.add(ownerAt(plane.first + index));
    }
    entries = [...ownerColors].filter(([owner]) => owners.has(owner))
      .map(([owner, color]) => [nationLabel(owner), color, owner]);
    if ([...owners].some(owner => !owner)) entries.push(unknownOwner);
    if (terrainOnPlane.has("wall")) entries.push(plane.terrain.wall);
  } else {
    entries = Object.entries(plane.terrain).filter(([kind]) => terrainOnPlane.has(kind))
      .map(([, entry]) => entry);
  }
  for (const [label, color, owner] of entries) {
    const item = element("li"), swatch = element("span");
    swatch.className = "map-swatch";
    swatch.style.backgroundColor = color;
    item.append(swatch);
    const flag = nationFlag(owner);
    if (flag) item.append(flag);
    item.append(label);
    legend.append(item);
  }
  id("map-key").hidden = false;
}

function selectedProvinces() {
  const selected = new Map();
  for (const [side, picks] of Object.entries(selections)) {
    for (const {province} of picks) {
      if (!selected.has(province)) selected.set(province, []);
      selected.get(province).push(side);
    }
  }
  return selected;
}

function paintPlane() {
  if (!plane) return;
  image.width = plane.width;
  image.height = plane.height;
  const paint = imageContext.createImageData(plane.width, plane.height);
  const selected = selectedProvinces();
  const byOwner = paintByOwner();
  const colors = [rgb("#26343b")], walls = [false], outlines = [null];
  for (const [index, [, , types]] of plane.anchors.entries()) {
    const global = plane.first + index;
    const kind = types[0], wall = kind === "wall";
    walls.push(wall);
    colors.push(rgb(byOwner && !wall ? ownerColors.get(ownerAt(global)) ?? unknownOwner[1] :
      plane.terrain[kind][1]));
    outlines.push(selected.get(global)?.map(side => rgb(selectionColors[side])));
  }
  const pixels = plane.pixels, width = plane.width, bytes = paint.data;
  const border = rgb("#48555b");
  for (let i = 0; i < pixels.length; i++) {
    const p = pixels[i], x = i % width;
    const left = x >= 2 ? pixels[i - 2] : 0;
    const above = i >= width * 2 ? pixels[i - width * 2] : 0;
    const edge = p && ((left !== p && !(walls[p] && walls[left])) ||
      (above !== p && !(walls[p] && walls[above])));
    const outline = outlines[p];
    const selectedEdge = outline && (edge || x + 2 >= width || i + width * 2 >= pixels.length ||
      pixels[i + 2] !== p || pixels[i + width * 2] !== p);
    const color = selectedEdge ? outline[Math.floor((x + Math.floor(i / width)) / 8) % outline.length] :
      edge ? border : (colors[p] ?? colors[0]);
    bytes[4 * i] = color[0];
    bytes[4 * i + 1] = color[1];
    bytes[4 * i + 2] = color[2];
    bytes[4 * i + 3] = 255;
  }
  imageContext.putImageData(paint, 0, 0);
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
  const w = canvas.clientWidth, h = canvas.clientHeight, ratio = window.devicePixelRatio || 1;
  canvas.width = Math.round(w * ratio);
  canvas.height = Math.round(h * ratio);
  context.setTransform(ratio, 0, 0, ratio, 0, 0);
  if (!plane) return;
  context.imageSmoothingEnabled = view.scale * ratio < 1;
  context.imageSmoothingQuality = "high";
  context.drawImage(image, view.x, view.y, plane.width * view.scale, plane.height * view.scale);
  if (paintByOwner()) {
    const drawn = [];
    for (const [nation, [ax, ay]] of plane.flags) {
      const icon = nationFlag(nation);
      if (!icon?.naturalWidth) continue;
      const x = ax * view.scale + view.x, y = ay * view.scale + view.y - 19;
      if (x < 0 || y < 0 || x > w || y > h ||
          drawn.some(([fx, fy]) => Math.abs(fx - x) < 27 && Math.abs(fy - y) < 22)) continue;
      const scale = Math.min(23 / icon.naturalWidth, 17 / icon.naturalHeight);
      const width = icon.naturalWidth * scale, height = icon.naturalHeight * scale;
      context.fillStyle = "#172429";
      context.fillRect(x - width / 2 - 2, y - 2, width + 4, height + 4);
      context.drawImage(icon, x - width / 2, y, width, height);
      drawn.push([x, y]);
    }
  }
  context.font = "600 12px system-ui";
  context.textAlign = "center";
  context.textBaseline = "middle";
  const markers = selectedProvinces();
  for (let i = 0; i < plane.anchors.length; i++) {
    const global = plane.first + i;
    const anchor = plane.anchors[i];
    const sides = markers.get(global);
    if ((view.scale < .47 || anchor[2][0] === "wall") && global !== province && !sides) continue;
    const x = (anchor[0] + .5) * view.scale + view.x, y = (anchor[1] + .5) * view.scale + view.y;
    if (x < 0 || y < 0 || x > w || y > h) continue;
    const label = String(global);
    const width = context.measureText(label).width + 8;
    context.fillStyle = "#172429";
    context.fillRect(x - width / 2, y - 8, width, 16);
    if (sides) {
      for (const [index, side] of sides.entries()) {
        context.fillStyle = selectionColors[side];
        context.fillRect(x - width / 2 + index * width / sides.length, y + 7, width / sides.length, 2);
      }
    }
    context.fillStyle = sides?.length === 1 ? selectionColors[sides[0]] : "#fff";
    context.fillText(label, x, y);
  }
}

function nationLabel(nation) {
  return `${nation} · ${info?.nations[nation] ?? "未知"}`;
}

function side() {
  return document.querySelector('input[name="side"]:checked').value;
}

function refreshProvince() {
  choices = [];
  if (province === null || !info || !plane) {
    id("province").textContent = "点选地图上的省份";
    options(id("pick"), [], "请先点选省份");
  } else {
    const p = info.provinces[province] ?? {};
    const types = plane.anchors[province - plane.first][2];
    const terrain = types.map(kind => plane.terrain[kind][0]).join("、");
    const owner = p.owner ? nationLabel(p.owner) : unknownOwner[0];
    id("province").textContent = `${province} ${p.name ?? ""} · ${terrain}${types[0] === "wall" ? "" : ` · ${owner}`}`;
    if (p.own_units) {
      choices.push({ kind: "own", province, nation: info.nation, copy: "own", title: `现有军队 · ${p.own_units} 单位` });
    }
    for (const pick of info.reports[province] ?? []) {
      const name = nationLabel(pick.nation), role = pick.copy === "attacker" ? "攻" : "守";
      choices.push({ ...pick, title: `战报 ${pick.seq + 1} · ${name}（${role}，${pick.counts.join(" → ")}）` });
    }
    const chosen = Number(armies[side()].nation.value) || p.owner;
    if (p.scout && chosen && chosen !== info.nation) {
      const count = typeof p.scout === "number" ? `约 ${p.scout} 单位` : "数量未知";
      choices.push({ kind: "scout", province, nation: chosen, copy: "scout", title: `侦察估计 · ${count}` });
    }
    options(id("pick"), choices.map((pick, i) => [i, pick.title]), choices.length ? undefined : "没有可用部队记录");
  }
  id("pick").disabled = !choices.length;
  id("add").disabled = !choices.length;
  id("add").textContent = "加入" + armies[side()].label;
  refreshPhase();
}

function refreshPhase() {
  id("phase").disabled = choices[Number(id("pick").value)]?.kind !== "battle";
}

function refreshArmies() {
  for (const [side, panel] of Object.entries(armies)) {
    panel.nation.disabled = !info;
    if (!info) {
      panel.nation.value = "";
      fillResearch(panel);
    }
    panel.list.replaceChildren();
    const picks = selections[side];
    for (const pick of picks) {
      const phase = pick.kind === "battle" ? (pick.phase === "before" ? " · 战前" : " · 战后") : "";
      const item = element("li");
      item.append(element("span", `省 ${pick.province} · ${pick.title}${phase}`));
      const remove = element("button", "移除");
      on(remove, "click", () => {
        selections[side] = selections[side].filter(candidate => candidate !== pick);
        refreshArmies();
      });
      item.append(remove);
      panel.list.append(item);
    }
  }
  id("preview").disabled = !info || !(selections.player.length || selections.enemy.length);
  id("start").disabled = running || !info || !selections.player.length || !selections.enemy.length;
  if (plane) paintPlane();
  render();
}

function addPick() {
  const key = side();
  const choice = choices[Number(id("pick").value)];
  if (!choice) return;
  if (selections[key].some(p => p.nation !== choice.nation)) throw new Error("同一方的部队须来自同一国家");
  if (selections[key].some(p => p.province === choice.province)) throw new Error("这一方已经选择了该省份");
  const phase = id("phase").value;
  if (choice.kind === "battle" && phase === "after" && !choice.counts[1]) {
    throw new Error("本方在该战报中没有战后存活部队");
  }
  selections[key].push({ ...choice, phase });
  const panel = armies[key];
  if (Number(panel.nation.value) !== choice.nation) {
    panel.nation.value = choice.nation;
    fillResearch(panel);
  }
  refreshArmies();
}

canvas.addEventListener("pointerdown", event => {
  if (!plane || event.button !== 0) return;
  canvas.setPointerCapture(event.pointerId);
  pointer = { x: event.offsetX, y: event.offsetY, viewX: view.x, viewY: view.y, moved: false };
});
canvas.addEventListener("pointermove", event => {
  if (!pointer) return;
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
    const x = Math.floor((event.offsetX - view.x) / view.scale);
    const y = Math.floor((event.offsetY - view.y) / view.scale);
    if (x >= 0 && y >= 0 && x < plane.width && y < plane.height) {
      const local = plane.pixels[y * plane.width + x];
      if (local > 0 && local <= plane.anchors.length) {
        province = plane.first + local - 1;
        refreshProvince();
        render();
      }
    }
  }
  pointer = null;
});
canvas.addEventListener("pointercancel", () => { pointer = null; });
canvas.addEventListener("wheel", event => {
  if (!plane) return;
  event.preventDefault();
  const target = Math.max(.05, Math.min(4, view.scale * (event.deltaY > 0 ? .86 : 1.16)));
  const ratio = target / view.scale;
  view.x = event.offsetX - (event.offsetX - view.x) * ratio;
  view.y = event.offsetY - (event.offsetY - view.y) * ratio;
  view.scale = target;
  render();
}, { passive: false });
new ResizeObserver(() => plane ? fit() : render()).observe(id("viewport"));

function request() {
  const mode = id("mode").value;
  const body = { engine: paths.engine, terrain: id("terrain").value,
    attacker: id("attacker").value, mode: mode === "prebattle" ? mode : "auto",
    retention: mode === "batch" ? id("retention").value : "all",
    count: mode === "batch" ? Number(id("count").value) : 1 };
  if (!body.engine) throw new Error("请在路径设置中填写 Dominions 6 游戏程序");
  if (!Number.isInteger(body.count) || body.count < 1 || body.count > 500) throw new Error("场数须为 1–500");
  for (const [side, panel] of Object.entries(armies)) {
    const nation = Number(panel.nation.value);
    if (!selections[side].length || selections[side].some(pick => pick.nation !== nation)) {
      throw new Error(`${panel.label}缺少与所选国家一致的部队`);
    }
    const research = {};
    for (const [school, input] of Object.entries(panel.inputs)) {
      if (!input.value) continue;
      const level = Number(input.value);
      if (!Number.isInteger(level) || level < 0 || level > 9) throw new Error("科研等级须为 0–9");
      research[school] = level;
    }
    body[side] = { nation, picks: selections[side], research };
  }
  if (body.player.nation === body.enemy.nation) throw new Error("双方须选择不同的国家");
  return body;
}

function drawResults(rows, nations) {
  const body = id("results");
  body.replaceChildren();
  for (const [index, result] of [...rows].sort((a, b) => a.attempt - b.attempt).entries()) {
    const tr = element("tr");
    const loss = side => {
      const totals = result.sides?.[result[side]];
      return totals ? `${totals.lost_units} / ${totals.lost_commanders}` : "—";
    };
    const gold = result.sides ? ["player", "enemy"].map(side => {
      const totals = result.sides[result[side]];
      return number.format(totals.gold_loss) + (totals.unpriced_losses ? `（${totals.unpriced_losses} 未计价）` : "");
    }).join(" / ") : "—";
    for (const value of [index + 1, nations[result.winner] ?? "战前存档", loss("player"), loss("enemy"), gold,
      result.seed ?? "—"]) {
      tr.append(element("td", value));
    }
    const cell = element("td");
    const open = element("button", "在游戏中打开");
    on(open, "click", async () => {
      status("正在调用 Dominions 6…");
      await api("open", null, { game: result.game });
      status("已在游戏中打开测试存档");
    });
    const actions = element("div");
    actions.className = "result-actions";
    if (result.sides) {
      const details = element("button", "战斗详情");
      on(details, "click", () => showBattle(result, nations, index + 1));
      actions.append(details);
    }
    actions.append(result.retained === false ? element("span", "仅战报") : open);
    cell.append(actions);
    tr.append(cell);
    body.append(tr);
  }
}

function cells(row, values, heading = false) {
  for (const value of values) {
    const cell = element(heading ? "th" : "td", value);
    if (heading) cell.scope = "col";
    row.append(cell);
  }
}

function drawBatchSummary(summary, request, nations, completed) {
  id("batch-summary-title").textContent = `批量汇总 · 已完成 ${completed} / ${request.count} 场`;
  const table = id("batch-averages");
  table.replaceChildren();
  for (const side of ["player", "enemy"]) {
    const nation = request[side].nation;
    const totals = summary.average_losses[nation], wins = summary.wins[nation] ?? 0;
    const row = table.insertRow();
    const name = element("th", `${armies[side].label} · ${nations[nation] ?? nation}`);
    name.scope = "row";
    row.append(name);
    cells(row, [wins, completed - wins, percent.format(wins / completed),
      number.format(totals.gold_loss), number.format(totals.lost_commanders)]);
  }
  id("batch-summary").hidden = false;
}

function showLossTables(battle) {
  const container = id("loss-tables");
  container.replaceChildren();
  for (const side of ["player", "enemy"]) {
    const nation = battle.result[side], totals = battle.result.sides[nation];
    const wrapper = element("div"), table = element("table");
    wrapper.className = "loss-table";
    const summary = `估计 ${number.format(totals.gold_loss)} 金` +
      (totals.unpriced_losses ? ` · ${totals.unpriced_losses} 未计价` : "");
    table.createCaption().textContent = `${armies[side].label} · ${battle.nations[nation] ?? nation} · ${summary}`;
    cells(table.createTHead().insertRow(), ["单位类型", "战前", "战后", "损失", "估计单价", "估计金币损失"], true);
    const body = table.createTBody();
    for (const unit of battle.data.losses[nation]) {
      const tr = body.insertRow(), label = tr.insertCell();
      label.append(unit.name, element("small", unit.commander ? "指挥官" : "士兵"));
      cells(tr, [unit.before, unit.after, unit.lost < 0 ? `增加 ${-unit.lost}` : unit.lost,
        unit.unit_gold === null ? "未计价" : number.format(unit.unit_gold),
        unit.lost <= 0 ? "—" : unit.gold_loss === null ? "未计价" : number.format(unit.gold_loss)]);
    }
    wrapper.append(table);
    container.append(wrapper);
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

async function showBattle(result, nations, index) {
  const battle = { result, nations, data: null };
  activeBattle = battle;
  id("battle-title").textContent = `第 ${index} 场 · ${nations[result.winner] ?? result.winner} 胜`;
  const url = new URL("battle-log", location.href);
  url.searchParams.set("game", result.game);
  id("download-log").href = url.href;
  id("loss-tables").replaceChildren(element("p", "正在读取战斗详情…"));
  id("view-timeline").disabled = true;
  selectBattleView(false);
  if (!id("battle-dialog").open) id("battle-dialog").showModal();
  try {
    battle.data = await api("battle-detail", { game: result.game });
    if (activeBattle !== battle) return;
    showLossTables(battle);
    id("unit-search").value = "";
    id("unit-filter").value = "all";
    id("log-explanation").textContent = battle.data.log_matched ?
      "按单位 ID、指挥官编号或唯一名称关联日志。归属无法确认的事件可在原始日志中查看。" :
      "本场回放种子未能与主机日志对应，可查看原始日志。";
    id("view-timeline").disabled = false;
  } catch (error) {
    if (activeBattle === battle) id("loss-tables").replaceChildren(element("p", error.message));
  }
}

async function selectBattleView(timeline) {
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
    const prefix = death.evidence_kind === "context" ? "推定" : "死亡记录";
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
  const page = await api("battle-events", { game: battle.result.game, unit: unit.id, offset });
  if (request !== timelineLoad || activeBattle !== battle) return;
  for (const event of page.events) {
    cells(table.insertRow(), [event.line, event.round, eventLabels[event.kind] ?? event.kind, event.text]);
  }
  id("earlier-events").disabled = offset === 0;
  id("later-events").disabled = offset + page.events.length >= page.total;
  id("event-count").textContent = `第 ${offset + 1}–${offset + page.events.length} 条，共 ${page.total} 条`;
}

async function run() {
  if (running) return;
  const body = request();
  const mode = id("mode").value;
  const nations = { ...info.nations };
  running = true;
  id("start").disabled = true;
  const rows = [];
  let offset = 0, error = "", done = false, job = "";
  try {
    status("正在启动测试…");
    await api("run", null, { id: info.id, request: body, output: paths.output });
    id("cancel").disabled = false;
    id("batch-summary").hidden = true;
    id("loss-chart").hidden = true;
    id("chart-trial").value = 1;
    drawResults([], nations);
    while (!done) {
      const next = await api("progress", { offset });
      offset = next.offset;
      done = next.done;
      let summary;
      for (const event of next.events) {
        if (event.message) status(event.message);
        if (event.job) job = event.job;
        if (event.error || event.line) error = event.error || event.line;
        if (event.result) {
          rows.push(event.result);
          summary = event.summary;
        }
        if (event.done) {
          const label = job.split(/[\\/]/).pop();
          const wins = rows.filter(row => row.winner === row.player).length;
          status(body.mode === "prebattle" ? `战前存档已生成 · ${label}` :
            `${rows.length} 场完成 · 我方胜 ${wins} · 敌方胜 ${rows.length - wins} · 保留 ${rows.filter(row => row.retained).length} 个存档 · ${label}`);
        }
        if (event.cancelled) status("已取消，已完成的战报和选定存档已保留");
        else if (event.exit) status(error || "生成失败");
      }
      if (next.events.some(event => event.result)) drawResults(rows, nations);
      if (mode === "batch" && summary?.average_losses) {
        drawBatchSummary(summary, body, nations, rows.length);
        showChart(rows, nations);
      }
      if (!done) await new Promise(resolve => setTimeout(resolve, 500));
    }
    if (mode === "auto" && rows.length === 1) await showBattle(rows[0], nations, 1);
  } finally {
    running = false;
    id("cancel").disabled = true;
    refreshArmies();
  }
}

on(id("game"), "change", chooseGame);
on(id("turn"), "change", readTurn);
on(id("reload"), "click", () => id("game").value ? readTurn() : paths && readGames(""));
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
  if (!info) return;
  const input = id("province-id"), target = Number(input.value);
  const index = info.planes.findIndex(entry => entry.first <= target && target <= entry.last);
  if (index < 0) {
    input.setCustomValidity("本局没有这个省份编号");
    input.reportValidity();
    return;
  }
  const turn = info.id;
  try {
    if (Number(id("planes").value) !== index) {
      id("planes").value = index;
      await readPlane();
    }
    if (info?.id !== turn || !plane || Number(id("planes").value) !== index) return;
    const [x, y] = plane.anchors[target - plane.first];
    province = target;
    view.scale = Math.max(view.scale, .55);
    view.x = canvas.clientWidth / 2 - (x + .5) * view.scale;
    view.y = canvas.clientHeight / 2 - (y + .5) * view.scale;
    refreshProvince();
    render();
  } catch (error) {
    status(error.message);
  }
});
id("province-id").addEventListener("input", event => event.target.setCustomValidity(""));
on(id("pick"), "change", refreshPhase);
for (const item of document.querySelectorAll('input[name="side"]')) on(item, "change", refreshProvince);
on(id("add"), "click", addPick);
on(id("mode"), "change", () => {
  id("count-group").hidden = id("retention-group").hidden = id("mode").value !== "batch";
});
on(id("start"), "click", run);
on(id("close-battle"), "click", () => id("battle-dialog").close());
on(id("battle-dialog"), "close", () => { activeBattle = null; });
on(id("view-losses"), "click", () => selectBattleView(false));
on(id("view-timeline"), "click", () => selectBattleView(true));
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
  setPathBusy(true);
  pathStatus("");
  try {
    const previousGame = id("game").value;
    const saved = await api("settings", null, { ...next, preferred: pickedGame || previousGame });
    const selected = Object.fromEntries(pathKeys.map(key => [key, saved[key]]));
    if (selected.root !== paths.root || selected.engine !== paths.engine || saved.preferred !== previousGame) {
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

api("settings").then(settings => {
  document.documentElement.classList.toggle("local-forest", Boolean(settings.forest));
  flagNations = new Set(settings.flags);
  paths = Object.fromEntries(pathKeys.map(key => [key, settings[key]]));
  defaultRoot = settings.default_root;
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
});
