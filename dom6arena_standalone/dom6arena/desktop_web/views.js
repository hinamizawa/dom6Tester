"use strict";

// Both plots keep their numerical data in ordinary keyboard-accessible controls.
function drawing(canvas) {
  const width = canvas.clientWidth, height = canvas.clientHeight;
  const ratio = window.devicePixelRatio || 1;
  canvas.width = Math.round(width * ratio);
  canvas.height = Math.round(height * ratio);
  const ctx = canvas.getContext("2d");
  ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
  return {ctx, width, height};
}

const chart = { rows: [], names: [] };
function showChart(rows, nations) {
  chart.rows = rows.filter(row => row.sides).slice().sort((a,b) => a.attempt - b.attempt);
  if (!chart.rows.length) return;
  chart.names = ["player","enemy"].map(side => nations[chart.rows[0][side]] ?? side);
  id("chart-legend").replaceChildren(...chart.names.map(name => element("span",name)));
  id("chart-trial").max = chart.rows.length;
  id("loss-chart").hidden = false;
  paintChart();
}

function chartGeometry(width, height) {
  return {left: 56, right: width - 28, top: 16, bottom: height - 30};
}
function paintChart() {
  if (!chart.rows.length || id("loss-chart").hidden) return;
  const {ctx, width, height} = drawing(id("chart-plot"));
  const {left, right, top, bottom} = chartGeometry(width, height);
  const metric = id("chart-metric").value;
  const values = ["player","enemy"].map(side => chart.rows.map(row => row.sides[row[side]][metric]));
  const all = values.flat(), min = Math.min(0, ...all), max = Math.max(0, ...all);
  const interval = Math.max(1,(max-min)/4);
  const magnitude = 10 ** Math.floor(Math.log10(interval));
  const step = [1,2,5,10].find(x => x*magnitude >= interval) * magnitude;
  const lo = Math.floor(min/step)*step, hi = Math.max(lo+step,Math.ceil(max/step)*step);
  const x = i => values[0].length === 1 ? (left+right)/2 : left + i*(right-left)/(values[0].length-1);
  const y = v => bottom - (bottom-top)*(v-lo)/(hi-lo);
  ctx.font = "12px system-ui"; ctx.textBaseline = "middle";
  for (let tick=lo; tick<=hi; tick+=step) {
    ctx.strokeStyle="#d6cfba"; ctx.beginPath(); ctx.moveTo(left,y(tick)); ctx.lineTo(right,y(tick)); ctx.stroke();
    ctx.fillStyle="#555e50"; ctx.textAlign="right"; ctx.fillText(number.format(tick),left-7,y(tick));
  }
  const n = chart.rows.length, index = Math.min(n-1,Number(id("chart-trial").value)-1);
  const ticks = Math.max(2, Math.min(n,10,Math.floor((right-left)/90)));
  ctx.textAlign="center";
  for (const i of new Set(Array.from({length:ticks},(_,k)=>Math.round((n-1)*k/(ticks-1))))) {
    ctx.fillText('第 '+(i+1)+' 场',x(i),bottom+16);
  }
  ctx.strokeStyle="#8b836c"; ctx.beginPath(); ctx.moveTo(x(index),top); ctx.lineTo(x(index),bottom); ctx.stroke();
  values.forEach((series,side) => {
    const color = side ? "#9b4a36" : "#295f58";
    const wash = ctx.createLinearGradient(0,top,0,bottom);
    wash.addColorStop(0,color+"29");
    wash.addColorStop(1,color+"00");
    ctx.fillStyle = wash;
    ctx.beginPath();
    ctx.moveTo(x(0),bottom);
    series.forEach((v,i)=>ctx.lineTo(x(i),y(v)));
    ctx.lineTo(x(series.length-1),bottom);
    ctx.closePath();
    ctx.fill();
    ctx.strokeStyle = ctx.fillStyle = color;
    ctx.lineJoin = "round";
    ctx.lineWidth=2.4; ctx.setLineDash(side ? [6,4] : []);
    ctx.beginPath(); series.forEach((v,i)=>i ? ctx.lineTo(x(i),y(v)) : ctx.moveTo(x(i),y(v))); ctx.stroke();
    ctx.setLineDash([]);
    if (series.length <= 55) series.forEach((v,i)=>ctx.fillRect(x(i)-1.5,y(v)-1.5,3,3));
    ctx.beginPath(); ctx.arc(x(index),y(series[index]),side?3:5,0,2*Math.PI); ctx.fill();
  });
  id("chart-values").textContent = '第 '+(index+1)+' 场　'+chart.names.map((name,s)=>name+' '+number.format(values[s][index])).join('　/　');
}
on(id("chart-metric"),"change",paintChart);
on(id("chart-trial"),"input",paintChart);
function probeChart(event) {
  const rect = id("chart-plot").getBoundingClientRect();
  const {left,right} = chartGeometry(rect.width,rect.height);
  const fraction = Math.min(1,Math.max(0,(event.clientX-rect.left-left)/(right-left)));
  const trial = 1 + Math.round(fraction*(chart.rows.length-1));
  if (Number(id("chart-trial").value) === trial) return;
  id("chart-trial").value = trial;
  paintChart();
}
on(id("chart-plot"),"pointerdown",probeChart);
on(id("chart-plot"),"pointermove",event => {
  if (event.pointerType === "mouse") probeChart(event);
});
new ResizeObserver(paintChart).observe(id("chart-plot"));

let formationVersion = 0, locations = [], allLocations = [];
const armyColor = { player: "#80dbcd", enemy: "#efa78e" };
function positionName(group) {
  return group.label + ' · ('+group.x+', '+group.y+') · '+group.marks.length+' 支';
}
async function openFormation() {
  if (!info) return;
  const version = ++formationVersion;
  if (!id("formation-dialog").open) Workbench.resetUndo();
  const attacker = id("attacker").value, defender = attacker === "player" ? "enemy" : "player";
  const order = [attacker,defender];
  const pretenders = {};
  for (const side of order) {
    const pretender = armies[side].pretender.request();
    if (pretender) pretenders[side] = pretender;
  }
  const payload = { ...sourceIds(), attacker, player: selectedPicks("player"), enemy: selectedPicks("enemy"), pretenders };
  const names = order.map(side => {
    const nation = armies[side].nation.value;
    return (turns[side].nations[nation] ?? armies[side].label) + " · T" + turns[side].turn;
  });
  id("formation-view").hidden = true;
  id("formation-status").textContent = "正在读取编队命令…";
  if (!id("formation-dialog").open) id("formation-dialog").showModal();
  try {
    const data = await api("preview",null,payload);
    if (version !== formationVersion) return;
    const notes = [], groups = new Map();
    notes.push(dominionLabel(battleOptions.dominion()));
    if (battleOptions.pd()) notes.push("防守方省防 " + battleOptions.pd() + "，仅在结算时生成");
    if (battleOptions.assumptions().extra?.length) notes.push("额外部队由测试局分配，原始布阵未显示");
    if (data.stale_orders) notes.push("已忽略不匹配或无法核实的 .2h，使用 .trn 回合初命令。要使用新命令，请在游戏中保存后重新读取。");
    for (const [i,side] of order.entries()) {
      const label = names[i];
      id(i ? "right-army" : "left-army").textContent = i ? '← 防守 · '+label : label+' · 进攻 →';
      if (!data[side].length && !(i && battleOptions.pd())) notes.push(label+'尚未加入部队');
      for (const source of data[side]) {
        const prefix = 'T'+source.turn+' · 省 '+source.province+'　';
        if (source.scout) notes.push(prefix+'侦察估计，站位未知');
        if (source.unknown) notes.push(prefix+source.unknown+' 个单位缺少布阵记录');
        if (source.held) notes.push(prefix+source.held+' 个单位无有效编队，自动进攻时留守');
        if (source.unplaced) notes.push(prefix+source.unplaced+' 个单位无小队站位，由引擎部署');
        for (const mark of source.marks) {
          const key = [side,mark.x,mark.y].join('/');
          if (!groups.has(key)) groups.set(key,{side,label,right:i===1,x:mark.x,y:mark.y,marks:[]});
          groups.get(key).marks.push({...mark, side, pick:source.pick, turn:source.turn,
            name: source.pretender ? "神明 " + mark.name : mark.name});
        }
      }
    }
    allLocations = [...groups.values()];
    id("field-only").checked = id("mode").value !== "prebattle";
    id("formation-notes").textContent = notes.join('。');
    id("formation-status").textContent = "按源存档的指挥官和小队中心绘制。战场地形、单位体型和引擎避让会影响实际落点。";
    id("formation-view").hidden = false;
    filterFormation();
  } catch (error) {
    if (version === formationVersion) id("formation-status").textContent = error.message;
  }
}
function filterFormation() {
  locations = allLocations.map(g => ({...g, marks: g.marks.filter(m => !id("field-only").checked || !m.held)}))
    .filter(g => g.marks.length);
  for (const [index, heading] of ["left-army","right-army"].entries()) {
    const count = locations.filter(g => g.right === Boolean(index))
      .reduce((total,g) => total + g.marks.reduce((n,mark) => n+mark.count,0), 0);
    const node = id(heading);
    node.querySelector("small")?.remove();
    node.append(element("small", "已定位 " + number.format(count) + " 个单位"));
  }
  options(id("formation-choice"),locations.map((g,i)=>[i,positionName(g)]),locations.length ? undefined : "无已知站位");
  id("formation-choice").disabled = !locations.length;
  paintFormation();
}
function paintFormation(updateDetails = true) {
  if (!id("formation-dialog").open || id("formation-view").hidden) return;
  const {ctx,width,height} = drawing(id("formation-plot"));
  // Both camps use the same scale; the defender's front points left.
  const extent = Math.max(15,...locations.flatMap(g => [Math.abs(g.x),Math.abs(g.y)]));
  const scale = Math.min((width/4-15)/extent,(height/2-15)/extent);
  ctx.lineWidth = 1; ctx.strokeStyle = "#496153";
  for (const middle of [width/4,3*width/4]) {
    ctx.beginPath();
    for (let tick=-extent; tick<=extent; tick++) {
      if (tick%5 !== 0) continue;
      ctx.moveTo(middle+tick*scale,height/2-extent*scale); ctx.lineTo(middle+tick*scale,height/2+extent*scale);
      ctx.moveTo(middle-extent*scale,height/2+tick*scale); ctx.lineTo(middle+extent*scale,height/2+tick*scale);
    }
    ctx.stroke();
  }
  ctx.strokeStyle="#b8aa79"; ctx.setLineDash([5,5]); ctx.beginPath();
  ctx.moveTo(width/2,0); ctx.lineTo(width/2,height); ctx.stroke(); ctx.setLineDash([]);
  const selected = id("formation-choice").selectedIndex;
  locations.forEach((g,i) => {
    const x = width*(g.right ? .75 : .25) + (g.right ? -g.x : g.x)*scale;
    const y = height/2 + g.y*scale;
    g.screen = [x,y];
    ctx.fillStyle=armyColor[g.side]; ctx.strokeStyle=ctx.fillStyle;
    if (g.marks.some(mark=>mark.kind==="squad")) ctx.fillRect(x-3.5,y-3.5,7,7);
    else { ctx.beginPath(); ctx.arc(x,y,4,0,2*Math.PI); ctx.fill(); }
    if (g.marks.length>1) { ctx.beginPath(); ctx.arc(x,y,6,0,2*Math.PI); ctx.stroke(); }
    if (i===selected) { ctx.strokeStyle="#fff4cc"; ctx.beginPath(); ctx.arc(x,y,9,0,2*Math.PI); ctx.stroke(); }
  });
  // A disclosure can change the dialog's scrollbar and resize the canvas.
  // Redraw the plot without replacing the expanded script or keyboard focus.
  if (!updateDetails) return;
  const details = locations[selected]?.marks ?? [];
  id("formation-detail").replaceChildren(...details.map(m => {
    const title = m.kind==="commander" ? "指挥官 " : "第 "+(m.slot+1)+" 小队 · ";
    const troops = Object.entries(m.units).map(([name,n])=>name+" × "+n).join("，");
    const row = element("li","省 "+m.province+" · "+title+m.name+(m.held ? "（自动进攻时留守）" : "")+"　"+troops);
    if (m.kind === "commander") row.append(battleScript(m.script, m.turn));
    Workbench.editMark(row, m);
    return row;
  }));
}
on(id("formation-plot"),"pointerdown",event => {
  const box = id("formation-plot").getBoundingClientRect();
  const x = event.clientX-box.left, y = event.clientY-box.top;
  let nearest = -1, distance = 15;
  locations.forEach((g,i)=>{
    const d = Math.hypot(g.screen[0]-x,g.screen[1]-y);
    if (d<distance) { distance=d; nearest=i; }
  });
  if (nearest>=0) { id("formation-choice").selectedIndex=nearest; paintFormation(); }
});
on(id("preview"),"click",openFormation);
on(id("close-formation"),"click",()=>id("formation-dialog").close());
on(id("formation-dialog"),"close",()=>{
  if (!id("formation-dialog").open) { ++formationVersion; locations=[]; allLocations=[]; }
});
on(id("field-only"),"change",filterFormation);
on(id("formation-choice"),"change",paintFormation);
new ResizeObserver(() => paintFormation(false)).observe(id("formation-plot"));
