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
  const fog=id("layer-relief")?.value;
  layers.relief=fog==="mist" || fog==="clear";
  layers.mist=fog==="mist";
  for (const item of document.querySelectorAll("[data-layer]")) item.hidden = !layers[item.dataset.layer];
}
updateLayers();
on(layerMenu, "change", event => {
  updateLayers();
  if (!plane) return;
  if (event.target.id === "map-wrap") {
    refreshLegend();
    fit();
    return;
  }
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

// Drawing, inverse mapping and outlines use the same axes. At fit scale
// "map" shows just one world, but "repeat" keeps the continuous canvas.
function mapProjection(map, camera, width, height, mode) {
  const {scale,x,y}=camera, targets=[];
  const sx=map.width*scale, sy=map.height*scale;
  const repeatX=mode==="repeat" || (mode==="map" && map.wrap?.[0] && sx>width+.001);
  const repeatY=mode==="repeat" || (mode==="map" && map.wrap?.[1] && sy>height+.001);
  function copies(ax,ay,draw) {
    const px=ax*scale+x, py=ay*scale+y;
    const left=repeatX ? mapModulo(px+80,sx)-80 : px;
    const top=repeatY ? mapModulo(py+80,sy)-80 : py;
    for (let j=top;j<height+80;j+=repeatY ? sy : Infinity)
      for (let i=left;i<width+80;i+=repeatX ? sx : Infinity)
        if (i>=-80 && j>=-80) draw(i,j);
  }
  function overlay(num,left,top,w,h,kind) {
    if (left+w>0 && top+h>0 && left<width && top<height)
      targets.push({num,left,top,w,h,kind});
  }
  function hit(px,py) {
    for (let i=targets.length-1;i>=0;i--) {
      const t=targets[i];
      if (px>=t.left && py>=t.top && px<t.left+t.w && py<t.top+t.h) return t;
    }
    let a=Math.floor((px-x)/scale), b=Math.floor((py-y)/scale);
    if (repeatX) a=mapModulo(a,map.width);
    if (repeatY) b=mapModulo(b,map.height);
    if (a<0 || b<0 || a>=map.width || b>=map.height) return null;
    const local=map.pixels[b*map.width+a];
    return local && local<=map.anchors.length ? {num:map.first+local-1} : null;
  }
  return {repeatX,repeatY,copies,overlay,hit,
    pattern:repeatX ? (repeatY ? "repeat" : "repeat-x") : (repeatY ? "repeat-y" : "no-repeat")};
}

function provinceAt(x, y) {
  if (!plane) return null;
  const frame=plane.projection ?? mapProjection(plane,view,canvas.clientWidth,canvas.clientHeight,id("map-wrap").value || "repeat");
  return frame.hit(x,y)?.num ?? null;
}

function mapHit(...args) {
  plane?.projection?.overlay(...args);
}

// One asynchronous lookup for form submissions, landmarks, overview and
// historical battles. A preview never replaces the active map or army.
async function locateProvince(target, archive=null) {
  const source=archive ?? info;
  if (!source) return;
  const index=source.planes.findIndex(entry=>entry.first<=target && target<=entry.last);
  if (!archive) {
    const input=id("province-id");
    input.setCustomValidity("");
    input.value=target;
    if (index<0) {
      input.setCustomValidity("本局没有这个省份编号");
      input.reportValidity();
      return;
    }
    if (!plane || Number(id("planes").value)!==index) {
      id("planes").value=index;
      // A newer jump may finish on the very same plane before this one.
      const loaded=await readPlane({destination:target});
      if (!loaded || loaded!==plane || Number(input.value)!==target) return;
    }
    if (info!==source || !plane || Number(id("planes").value)!==index) return;
  }
  if (index<0) throw Error("该战报没有可定位的地图省份.");
  const map=archive ? await fetchPlane(source.id,index) : plane;
  const [x,y,terrain]=map.anchors[target-map.first];
  if (terrain[0]==="wall") throw Error("该编号对应地下岩壁, 无可选省份.");
  if (archive) return {map,x,y,title:source.planes[index].title};
  province=target;
  view.scale=Math.max(view.scale,.8);
  view.x=canvas.clientWidth/2-(x+.5)*view.scale;
  view.y=canvas.clientHeight/2-(y+.5)*view.scale;
  refreshProvince();
  render();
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
  if (!plane?.projection?.hit(x,y)?.kind && globalThis.TurnOrders?.tooltip(x,y,mapTip)) return;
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
    plane.projection.overlay(num,left-r-1,y-r-1,2*r+2,2*r+2,"force");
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
    plane.projection.overlay(num,left-2,y-6,12,12,"report");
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
