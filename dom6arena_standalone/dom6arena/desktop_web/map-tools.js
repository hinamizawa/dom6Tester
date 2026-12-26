"use strict";

// The selectors stay authoritative. Searching should not replace a chosen
// source or discard its roster until the player picks a different file.
const library = id("game-library");
let librarySide;
function drawLibrary() {
  const list = id("campaigns");
  const query = id("filter-games").value.trim().toLowerCase();
  list.replaceChildren();
  let count = 0;
  for (const [name, files] of Object.entries(games)) {
    const all = name.toLowerCase().includes(query);
    const matches = all ? files : files.filter(file => file.toLowerCase().includes(query));
    if (!matches.length) continue;
    count++;
    const section = element("section");
    section.append(element("strong", name));
    for (const file of matches) {
      const button = element("button", file);
      button.type = "button";
      button.setAttribute("aria-label", name + " · " + file);
      const game = sourceControl(librarySide, "game"), turn = sourceControl(librarySide, "turn");
      const current = game.value === name && turn.value === file;
      if (current) button.setAttribute("aria-current", "true");
      on(button, "click", () => {
        library.close();
        if (current) return;
        game.value = name;
        return chooseGame(librarySide, file);
      });
      section.append(button);
    }
    list.append(section);
  }
  id("library-count").textContent = count ? `匹配 ${count} 局 · 选择回合文件载入` : "未找到匹配的存档";
}
for (const key of Object.keys(armies)) {
  on(sourceControl(key, "find-game"), "click", () => {
    librarySide = key;
    id("library-title").textContent = armies[key].label + " · 查找存档";
    id("filter-games").value = "";
    drawLibrary();
    library.showModal();
    id("filter-games").focus();
  });
}
on(id("filter-games"), "input", drawLibrary);
on(id("filter-games"), "keydown", event => {
  if (event.key === "Enter" && !event.isComposing) id("campaigns").querySelector("button")?.click();
});
on(id("close-library"), "click", () => library.close());

const layerMenu = id("map-layers");
const layers = {};
function updateLayers() {
  for (const input of layerMenu.querySelectorAll("input")) layers[input.id.slice(6)] = input.checked;
  for (const item of document.querySelectorAll("[data-layer]")) item.hidden = !layers[item.dataset.layer];
}
updateLayers();
on(layerMenu, "change", event => {
  updateLayers();
  if (!plane) return;
  if (["layer-relief", "layer-grain"].includes(event.target.id)) {
    Atlas.prepare(plane);
    paintPlane();
    if (province != null) id("province").textContent = describeProvince(province);
  }
  if (["layer-flags", "layer-relief", "layer-grain"].includes(event.target.id)) refreshLegend();
  render();
});
document.addEventListener("pointerdown", event => {
  if (!layerMenu.contains(event.target)) layerMenu.open = false;
});
layerMenu.addEventListener("keydown", event => {
  if (event.key === "Escape") {
    layerMenu.open = false;
    layerMenu.querySelector("summary").focus();
  }
});

function mapModulo(value, period) {
  const remainder = value % period;
  return remainder < 0 ? remainder + period : remainder;
}

function provinceAt(x, y) {
  if (!plane) return null;
  x = mapModulo(Math.floor((x - view.x) / view.scale), plane.width);
  y = mapModulo(Math.floor((y - view.y) / view.scale), plane.height);
  const local = plane.pixels[y * plane.width + x];
  return local && local <= plane.anchors.length ? plane.first + local - 1 : null;
}

function describeProvince(num) {
  const p = info.provinces[num] ?? {}, types = plane.anchors[num - plane.first][2];
  const concealed = (p.hidden || !info.provinces[num]) && types[0] !== "wall";
  const terrain = concealed && !layers.relief ? "未探索" :
    ((concealed ? "原始地形 · " : "") + (concealed ? types : p.terrain?.split("+") ?? types)
      .map(kind => plane.terrain[kind]?.[0] ?? kind).join("、"));
  const owner = p.owner != null ? nationLabel(p.owner) : unknownOwner[0];
  return `${num} ${p.name ?? ""} · ${terrain}` + (types[0] === "wall" ? "" : " · " + owner);
}

const mapTip = id("map-tip");
canvas.addEventListener("pointerleave", () => { mapTip.hidden = true; });
function showIntel(x, y) {
  const num = provinceAt(x, y);
  if (!num) {
    mapTip.hidden = true;
    return;
  }
  if (mapTip.hidden || mapTip.dataset.province !== String(num)) {
    mapTip.dataset.province = num;
    const p = info.provinces[num] ?? {};
    mapTip.replaceChildren(element("strong", describeProvince(num)));
    globalThis.TurnIntel?.tooltip(mapTip, p, num);
    if (p.own_units) mapTip.append(element("div", `${nationLabel(info.nation)} · 现有军队 ${p.own_units}`));
    for (const [owner, count] of Object.entries(p.observed ?? {})) {
      mapTip.append(element("div", `${nationLabel(Number(owner))} · 当前已知 ${count} (可能不全)`));
    }
    if (p.scout) mapTip.append(element("div", p.scout === true ? "侦察估计 · 数量未知" : "侦察估计 · 约 " + p.scout));
    const reports = info.reports[num] ?? [];
    for (const report of reports.slice(0, 6)) {
      const role = report.copy === "attacker" ? "攻" : "守";
      mapTip.append(element("div", `战报 ${report.seq + 1} · ${role} · ${nationLabel(report.nation)} · ${report.counts.join(" → ")}`));
    }
    if (reports.length > 6) mapTip.append(element("div", "点选省份查看全部记录"));
    if (!p.own_units && !p.observed && !p.scout && !reports.length) mapTip.append(element("div", "暂无军队情报"));
    mapTip.hidden = false;
  }
  const left = x + 16 + mapTip.offsetWidth < canvas.clientWidth ? x + 16 : x - mapTip.offsetWidth - 16;
  mapTip.style.left = Math.max(4, left) + "px";
  mapTip.style.top = Math.max(4, Math.min(y + 14, canvas.clientHeight - mapTip.offsetHeight - 5)) + "px";
}

// Solid circles are observed troops, rings are estimates. A diamond marks
// battle reports independently of whether this province still has an army.
function drawForces(x, y, num) {
  const p = info.provinces[num];
  const report = layers.report && info.reports[num]?.length;
  const size = view.scale < .16 ? .68 : 1;
  const radius = n => !n ? 0 : (n === true ? 6 : n >= 100 ? 9 : n >= 50 ? 7 : n >= 10 ? 5 : 3.5) * size;
  const observed = Object.values(p?.observed ?? {}).reduce((a, b) => a + b, 0);
  const own = radius(layers.own && ((p?.own_units ?? 0) + observed)), scout = radius(layers.scout && p?.scout);
  if (!(own || scout || report)) return;
  let left = x - own - scout - (own && scout ? 1.5 : 0) - (report ? 5 : 0);
  context.save();
  for (const [r, solid] of [[own, true], [scout, false]]) {
    if (!r) continue;
    left += r;
    context.beginPath();
    context.arc(left, y, r, 0, Math.PI * 2);
    context.strokeStyle = "#101c21";
    context.lineWidth = 3;
    context.stroke();
    context.fillStyle = solid ? "#65ecdc" : "#263931";
    context.fill();
    if (!solid) {
      context.strokeStyle = "#ffd478";
      context.lineWidth = 1.7;
      context.stroke();
      if (p.scout === true) {
        context.font = "bold 9px system-ui";
        context.fillStyle = "#ffd478";
        context.fillText("?", left, y);
      }
    }
    left += r + 3;
  }
  if (report) {
    context.translate(left + 4, y);
    context.rotate(Math.PI / 4);
    context.fillStyle = "#fff1cb";
    context.strokeStyle = "#48351f";
    context.lineWidth = 1.5;
    context.fillRect(-3.5, -3.5, 7, 7);
    context.strokeRect(-3.5, -3.5, 7, 7);
  }
  context.restore();
}
