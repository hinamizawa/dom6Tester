"use strict";

// Every analysis belongs to one observer and shares the existing map camera.
globalThis.Geography = (() => {
  const M=MapAnalysis, overview=id("geo-overview"), walkbar=id("geo-walk");
  const dialog=element("dialog"), heading=element("header"), tabs=element("div"), opts=element("div");
  const panel=element("section"), message=element("p"), title=element("h2");
  let source, world, graph, layers, estimates, estimateKey, active="地图统计", overlay, version=0;
  let show=true, currentProvince, activePlane, book;
  const make=(label,run,key)=>{
    const button=element("button",label);
    button.type="button";
    if (key) button.id=key;
    on(button,"click",run);
    return button;
  };
  function choice(name,list,key) {
    const label=element("label",name+" "), input=element("select");
    input.id=key;
    options(input,list);label.append(input);opts.append(label);
    input.onchange=()=>{ updateGraph(); reset(); refreshTab(); };
    return input;
  }
  const season=choice("通路",[["open","山口河流均开放"],["observed","按已知冷热"],["winter","关山口 · 开河流"],
      ["summer","开山口 · 关河流"],["closed","两者均关闭"]],"geo-season");
  const travel=choice("范围",[["all","全图水陆"],["land","全图陆地"],["surface","地表陆地"],["water","仅水域"]],"geo-travel");
  const era=choice("估算时代",[[2,"MA"],[1,"EA"],[3,"LA"]],"geo-era");
  const strength=choice("独立军强度",Array.from({length:26},(_,i)=>[i,i]),"geo-strength");
  strength.value=5;
  dialog.id="geo-dialog";dialog.setAttribute("aria-labelledby","geo-title");
  title.id="geo-title";heading.className="bar";tabs.className="bar";opts.className="bar";
  message.setAttribute("role","status");
  heading.append(title,make("关闭",()=>dialog.close(),"geo-close"));
  const tablist=["地图统计","路线与范围","距离矩阵","交通要道","开局平衡"];
  for (const label of tablist)
    tabs.append(make(label,()=>{active=label;refreshTab();}));
  dialog.append(heading,tabs,opts,message,panel);
  document.body.append(dialog);
  const field=(label,key)=>{
    const input=element("input");
    input.id=key;input.type="number";input.min=1;input.max=65535;input.placeholder="省份编号";
    input.setAttribute("aria-label",label);
    return input;
  };
  const start=field("路线起点","geo-from"), end=field("路线终点","geo-to");
  const percent=n=>Number.isFinite(n)?(n*100).toFixed(1)+"%":"—";
  const fmt=n=>Number.isFinite(n)?Math.round(n*100)/100:"—";
  const label=n=>"#"+n+(source?.provinces[n]?.name?" "+source.provinces[n].name:"");
  const where=()=>[WorkspaceNav.campaign(source),
    "T"+source.turn,source.nations[source.nation]??source.nation].join(" · ");
  const warning=s=>{ message.textContent=s; message.hidden=!s; };
  const note=text=>{const p=element("p",text);panel.append(p);return p;};
  function bar(...items) {
    const group=element("div");group.className="bar";group.append(...items);panel.append(group);
    return group;
  }
  function table(title,columns,rows,renderCell) {
    const top=bar(element("h3",title),make("导出 CSV",()=>{
      const meta=["回合","视角编号","回合文件摘要","覆盖","通路","范围","估算时代","估算强度","地图警告"];
      const context=[source.turn,source.nation,source.turn_hash,world.partial?"部分":"已载入",
        active===tablist[0]?"全部":title==="通路比较"?"见各行":season.selectedOptions[0].text,
        active===tablist[0]?"全部":title==="通路比较"?"见各行":travel.selectedOptions[0].text,
        active===tablist[4]?era.value:"",active===tablist[4]?strength.value:"",world.warnings.join(" · ")];
      const file=M.csv([...meta,...columns],rows.map(row=>[...context,...row]));
      const anchor=element("a");
      anchor.href=URL.createObjectURL(new Blob([file],{type:"text/csv;charset=utf-8"}));
      anchor.download="Dom6-T"+source.turn+"-"+title+".csv";
      anchor.click();
      setTimeout(()=>URL.revokeObjectURL(anchor.href),1000);
    }));
    top.classList.add("geo-table-header");
    const frame=element("div"), t=element("table"), head=t.createTHead().insertRow();
    frame.className="geo-scroll";frame.tabIndex=0;
    for (const v of columns) head.append(element("th",v));
    const body=t.createTBody();
    rows.forEach((row,i)=>{
      const line=body.insertRow();
      row.forEach((v,j)=>{
        const value=renderCell?.(v,i,j)??v;
        const cell=line.insertCell();
        if (value instanceof Node) cell.append(value);
        else cell.textContent=value??"—";
      });
    });
    t.setAttribute("aria-label",title);frame.append(t);panel.append(frame);
    return [top,frame];
  }

  function statistics() {
    const zones=[["地表",p=>p.first===1],["地下",p=>p.first!==1],["合计",()=>true]];
    const totals=zones.map(([,test])=>M.counts(world,test));
    const cols=["指标",...zones.map(row=>row[0])];
    const fields=[["可用省份",r=>r.total],["陆地",r=>r.land],["水域",r=>r.water],["其中深海",r=>r.deep],
      ["已探索",r=>r.explored],["未探索或缺记录",r=>r.total-r.explored],["探索率",r=>percent(r.explored/r.total)],
      ["本视角控制",r=>r.owners.get(source.nation)??0],["已知独立军控制",r=>r.owners.get(0)??"—"],
      ["归属未明",r=>r.owners.get(null)??0],["已知要塞",r=>r.forts],["已知王座",r=>r.thrones]];
    table("省份概览",cols,fields.map(([name,f])=>[name,...totals.map(f)]));
    note("已排除 "+world.walls+" 个岩壁. 地下水域同时计入地下与水域. 已探索须有本视角可读的地形记录. 其余仅以地图底稿统计地形, 不推断当前归属. 未确认的独立军控制显示为 —.");
    if (source.planes.length>2) table("逐层统计",["位面","省份","陆地","水域","深海","已探索"],
      source.planes.map(p=>{const r=M.counts(world,t=>t.first===p.first);return [p.title,r.total,r.land,r.water,r.deep,r.explored];}));
    const owner=n=>n==null?"归属未明":nationLabel(n);
    for (const [key,name] of [["owners","城外控制"],["terrain","地形分布"]]) {
      const groups=[...totals[2][key]].sort((a,b)=>b[1]-a[1]);
      table(name,cols,groups.map(([k])=>[key==="owners"?owner(k):k,...totals.map(r=>r[key].get(k)??0)]));
    }
    note("复合地形逐项计数. 城外控制取自本回合省份记录, 可能与要塞守方不同.");
  }

  function reset() {
    overlay=null;
    walkbar.hidden=true;walkbar.replaceChildren();
    if (typeof plane!=="undefined" && plane) render();
  }
  async function focus(n) {
    if (source!==info || !world?.lands.has(n)) return;
    dialog.close();
    await locateProvince(n);
    if (info===source) id("viewport").scrollIntoView({block:"nearest"});
  }
  function showOverlay(title,colors,path=[],target) {
    const marks=new Map(colors);
    overlay={marks,path};
    walkbar.replaceChildren(element("strong",title),
      make("分析",()=>open(active)),make("清除",reset,"geo-reset"));
    if (path.length) {
      const steps=element("div");
      steps.className="geo-steps";
      for (const [i,n] of path.entries()) {
        const change=i && world.lands.get(n).first!==world.lands.get(path[i-1]).first;
        const b=make((change?"洞口 ":"")+"#"+n,()=>focus(n));
        b.title=label(n); steps.append(b);
      }
      walkbar.append(steps);
    }
    walkbar.hidden=false;dialog.close();
    render();
    if (target) return focus(target);
    id("viewport").scrollIntoView({block:"nearest"});
  }
  function route(a,b) {
    start.value=a;end.value=b;
    if (!graph.has(a) || !graph.has(b)) return warning("起点或终点不在已载入的可用范围内.");
    const path=M.walk(graph,a).route(b);
    if (!path.length) return warning("当前范围和已知连接下找不到路线. 可切换通路或位面范围.");
    return showOverlay("#"+a+" → #"+b+" · "+(path.length-1)+" 步",
      path.map((n,i)=>[n,i===0?"#60f5c3":n===b?"#ffc756":"#73dcff"]),path,a);
  }
  function routes() {
    const colors=["#60f5c3","#76d1ff","#ffcb57","#ff8e7e"];
    let report=[];
    function clearComparison() {
      for (const item of report) item.remove();
      report=[];
      warning("");
    }
    function ring(d) {
      const a=start.valueAsNumber;
      if (!graph.has(a)) return warning("当前范围中没有这个起点.");
      const marks=[...M.walk(graph,a).dist].filter(([,steps])=>steps<=d);
      return showOverlay("#"+a+" 周围 "+(marks.length-1)+" 省 · "+["绿 起点","蓝 1","金 2","红 3"].slice(0,d+1).join("　"),
        marks.map(([n,i])=>[n,colors[i]]),[],a);
    }
    function nearest(nodes) {
      const a=start.valueAsNumber, d=M.walk(graph,a).dist;
      const available=nodes.filter(n=>n!==a && d.has(n)).sort((x,y)=>d.get(x)-d.get(y) || x-y);
      if (!available.length) return warning("找不到可达的其他已知目标. 请核对起点和通路.");
      return route(a,available[0]);
    }
    function compare() {
      const a=start.valueAsNumber,b=end.valueAsNumber;
      clearComparison();
      if (!world.lands.has(a)||!world.lands.has(b)) return warning("比较前请填入可用的起点和终点.");
      const rows=[];
      for (const scope of travel.options) for (const condition of season.options) {
        const distances=M.walk(M.graph(world,condition.value,scope.value),a).dist;
        rows.push([a,b,scope.text,condition.text,distances.get(b)??"—",Math.max(0,distances.size-1)]);
      }
      report=table("通路比较",["起点","终点","范围条件","边界条件","步数","从起点可达的其他省份数"],rows,(v,i,j)=>{
        if (j!==4 || v==="—") return;
        return make(v,()=>{
          travel.selectedIndex=Math.floor(i/season.options.length);
          season.selectedIndex=i%season.options.length;
          updateGraph();
          return route(a,b);
        });
      });
      panel.querySelector(".bar").after(...report);
    }
    bar("起点",start,"终点",end,make("查找路线",()=>route(start.valueAsNumber,end.valueAsNumber),"geo-route"),
      make("比较通路",compare,"geo-compare"));
    bar(...[1,2,3].map(n=>make(n+" 省范围",()=>ring(n),"geo-radius-"+n)),
      make("最近首都",()=>nearest(world.capitals)),make("最近王座",()=>nearest(world.thrones)));
    note("每条连接算一步. 最近目标排除起点, 并列时取省份编号较小者. 比较通路可切换水陆和冷热条件, 点击步数查看路线. 定位后可点路径上的编号逐步跳转, 洞口会自动切换位面.");
    const gates=world.gates.filter(([a,b])=>graph.has(a)&&graph.has(b));
    table("跨层连接",["入口","出口","证据"],gates.map(([a,b,k])=>[a,b,k==="map"?"成对地图指令":"回合中双向相邻"]),
      (n,i,j)=>j<2 ? make(label(n),()=>route(n,gates[i][1-j])):null);
    const list=element("div");panel.append(list);
    function summarize() {
      const a=start.valueAsNumber;
      list.replaceChildren();
      if (!graph.has(a)) return;
      const {dist}=M.walk(graph,a);
      const nearby=[...new Set([...world.capitals,...world.thrones])].filter(n=>n!==a && dist.has(n))
        .sort((x,y)=>dist.get(x)-dist.get(y)||x-y);
      const head=element("h3",label(a)+" · "+graph.get(a).length+" 个相邻省 · 可到达 "+(dist.size-1)+" 省");
      const jumps=element("div");jumps.className="bar";list.append(head,jumps);
      for (const n of nearby) jumps.append(make((world.thrones.includes(n)?"♛ ":"★ ")+label(n)+" · "+dist.get(n)+" 步",()=>route(a,n)));
    }
    start.oninput=()=>{clearComparison();summarize();};
    end.oninput=clearComparison;
    summarize();
  }

  function matrices() {
    const seats=world.capitals.filter(n=>graph.has(n)), goals=world.thrones.filter(n=>graph.has(n));
    if (!seats.length && !goals.length) return note("当前范围没有已识别的首都或王座.");
    const name=n=>source.provinces[n]?.capital ? nationLabel(source.provinces[n].capital.nation)+" #"+n : label(n);
    const distances=new Map();
    for (const n of new Set([...seats,...goals])) distances.set(n,M.walk(graph,n).dist);
    for (const [title,left,right] of [["首都间距离",seats,seats],["首都至王座",seats,goals],["王座间距离",goals,goals]]) {
      if (!left.length || !right.length) { note(title+" · 缺少范围内的已知目标.");continue; }
      table(title,["起点",...right.map(name)],left.map(a=>[name(a),...right.map(b=>distances.get(a).get(b)??"—")]),
        (v,i,j)=>!j ? make(v,()=>focus(left[i])) : v && v!=="—" ? make(v,()=>route(left[i],right[j-1])) : null);
    }
    note("点步数查看最短路径. 不能从已知连接到达的目标标为 —.");
  }

  function bottlenecks() {
    const {parts,critical,bridges}=M.cuts(graph);
    note("当前范围有 "+parts+" 个连通区域, "+critical.size+" 个交通要道和 "+bridges.length+" 条唯一连接. 移除其中任一要道或唯一连接都会使连通区域增加.");
    if (critical.size) bar(make("在地图标出要道",()=>showOverlay("红圈 · 交通要道 "+critical.size+" 省",
      [...critical].map(n=>[n,"#ff8768"])),"geo-chokes"));
    if (critical.size) table("交通要道",["省份","相邻省数","相邻省份"],[...critical].sort((a,b)=>a-b).map(n=>[n,graph.get(n).length,graph.get(n).join(" · ")]),
      (n,i,j)=>!j?make(label(n),()=>focus(n)):null);
    if (bridges.length) table("唯一连接",["省份甲","省份乙"],bridges,(n,i,j)=>make(label(n),()=>route(n,bridges[i][1-j])));
    note("请在「开局平衡」核对各首都通向其他首都的独立路线数.");
  }

  async function balance(ticket) {
    const settings=source.geography.settings??{};
    const recordedEra=({1:"EA",2:"MA",3:"LA"})[settings.era]??"未知 (默认 MA)";
    note("回合设置 · 时代 "+recordedEra+" · 独立军强度 "+(settings.strength??"未知 (默认 5)")+". 估算采用上方所选值.");
    const key=[era.value,strength.value].join("/");
    if (estimateKey!==key) {
      const loading=note("正在核对独立军谱…");
      try {
        const rules=await (book??=api("independent.json"));
        if (ticket!==version || !dialog.open) return;
        estimates=M.estimates(world,source.provinces,+era.value,+strength.value,IndependentRules,rules);
        estimateKey=key;
      } catch (e) {
        book=null;
        if (ticket!==version || !dialog.open) return;
        warning("守军估算不可用. "+e.message);
        estimates=null;
      }
      loading.remove();
    }
    const {rows,fields}=M.balance(world,graph,estimates);
    if (!rows.length) return note("当前范围没有已识别的原首都, 无法分配潜在领土.");
    const contested=[...fields].filter(([,f])=>f.who.length>1);
    const unreachable=[...fields.values()].filter(f=>!f.who.length).length;
    note(rows.length+" 个已知原首都 · "+contested.length+" 个并列最近省份 · "+unreachable+" 个省份不参与分配. 缺少原首都会夸大邻国的份额.");
    if (contested.length) bar(make("标出并列省份",()=>showOverlay("金圈 · 竞争区域 "+contested.length+" 省",
      contested.map(([n])=>[n,"#ffc756"])),"geo-contested"));
    const name=n=>nationLabel(source.provinces[n].capital.nation)+" #"+n;
    table("扩张与通路",["已知原首都","直接相邻","两步内","独立路线","最近首都","最近王座","最近地下","潜在领土","两步份额","独占","安全区","王座份额"],
      rows.map(r=>[name(r.home),r.ring,r.two,rows.length>1?r.routes:"—",fmt(r.near),fmt(r.throne),fmt(r.cave),fmt(r.area),fmt(r.early),r.solo,r.safe,fmt(r.thrones)]),
      (v,i,j)=>j?null:make(v,()=>{
        const home=rows[i].home;
        return showOverlay(name(home)+" · 绿色 独占 · 金色 并列",
          [...fields].filter(([,f])=>f.who.includes(home)).map(([n,f])=>[n,f.who.length===1?"#85f4c5":"#ffc756"]),[],home);
      }));
    note("点首都查看分布. 独立路线通向任一其他首都, 中途不共用省份. 两步内不含起点. 份额含起点, 距离相同则均分. 独占指唯一最近, 安全区指领先其他已知首都至少两步或仅本国可达.");
    table("起始条件估计",["已知原首都","人口估计","资源指数","地点指数","基础守军估计","农田份额","林地及山地份额","高地点概率省份额"],
      rows.map(r=>[name(r.home),...["population","resourceEstimate","siteEstimate","guards"].map(k=>
        !estimates||k==="guards"&&r.missingEstimate?"—":fmt(r[k])),fmt(r.farm),fmt(r.industry),fmt(r.magic)]));
    note("以上按潜在领土份额累计. 人口优先取地图初始指定值, 缺失时按原始地形、面积标志和淡水估计. 资源和地点是相对指数. 守军按原版独立军谱的假定时代和强度估计基本人数, 原首都计零, 不含额外王座守卫、模组或战损. 这些估计不代表当前税收、已发现地点或现存驻军.");
    if (contested.length) table("竞争区域",["省份","最近距离","并列首都"],
      contested.map(([n,f])=>[n,f.best,f.who.map(name).join(" · ")]),(v,i,j)=>!j?make(label(v),()=>focus(v)):null);
  }

  function refreshTab() {
    const ticket=++version;
    warning("");panel.replaceChildren();
    for (const b of tabs.children) b.setAttribute("aria-pressed",String(b.textContent===active));
    opts.hidden=active===tablist[0];
    era.parentElement.hidden=strength.parentElement.hidden=active!==tablist[4];
    if (world.warnings.length) note(world.warnings.join(" · ")).classList.add("geo-warn");
    if (!opts.hidden) {
      note("按地图连接计算省距. 岩壁和不可通行边界始终排除. 按已知冷热时, 山口两端须热、河流两端须冷, 缺少读数则关闭. 省距不代表部队所需移动点或行军回合数.");
      if (active===tablist[4] || active===tablist[2]) note("只使用当前视角能确认的原首都和王座. 识别 "+world.capitals.length+" 座原首都, "+world.thrones.length+" 座王座.");
    }
    const fn=[statistics,routes,matrices,bottlenecks,()=>balance(ticket)][tablist.indexOf(active)];
    if (active===tablist[4]) fn().catch(e=>{ if (ticket===version) warning(e.message); });
    else fn();
  }

  function open(tab=tablist[0]) {
    if (!world) { status(source?.geography_warning||"请先读取地图.");return; }
    active=tab; title.textContent=where()+" · 地图分析";
    if (!dialog.open) dialog.showModal();
    refreshTab();
  }
  function updateGraph() { graph=M.graph(world,season.value,travel.value); }
  function refresh(turn) {
    if (turn!==source) {
      source=turn;version++;
      if (dialog.open) dialog.close();
      overlay=estimates=estimateKey=null;
      walkbar.hidden=true;walkbar.replaceChildren();
      end.value=start.value="";
      currentProvince=activePlane=null;
      overview.replaceChildren(); overview.hidden=true;
      world=null;
      if (turn?.geography) {
        era.value=turn.geography.settings?.era??2;
        strength.value=turn.geography.settings?.strength??5;
        season.value="open";
        travel.value="all";
        world=M.read(turn);
        updateGraph();
        layers=M.counts(world);
      }
      id("open-geography").disabled=!world;
      id("open-geography").title=turn?.geography_warning??"";
    }
    if (!world) return;
    if (currentProvince===province && activePlane===plane) return;
    currentProvince=province;activePlane=plane;
    if (province) start.value=province;
    else if (!start.value) start.value=world.capitals.find(n=>source.provinces[n].capital.nation===source.nation)??"";
    overview.hidden=!show;
    if (!show) return;
    const details=overview.querySelector("details")??element("details");
    const text=(world.partial?"部分 · ":"")+"地图统计 · "+layers.total+" 省 · 水域 "+layers.water+" · 已探索 "+percent(layers.explored/layers.total);
    const summary=element("summary",text), inside=element("div");
    inside.className="bar";
    if (plane) {
      const here=M.counts(world,p=>p.first===plane.first);
      inside.append(element("span","本层 "+here.total+" 省 · 陆地 "+here.land+" · 水域 "+here.water+" · 探索 "+here.explored));
    }
    inside.append(make("查看统计",()=>open()),make("距离矩阵",()=>open(tablist[2])),
      make("交通要道",()=>open(tablist[3])),make("开局平衡",()=>open(tablist[4])));
    details.replaceChildren(summary,inside);
    overview.replaceChildren(details,make("路线与范围",()=>open(tablist[1]),"geo-quick"));
  }
  function draw(map,projection,ctx,camera) {
    if (!overlay || source!==info) return;
    const {marks,path}=overlay;
    ctx.save();
    const visible=n=>map.anchors[n-map.first];
    for (const [n,color] of marks) {
      const a=visible(n);
      if (!a) continue;
      projection.copies(a[0]+.5,a[1]+.5,(x,y)=>{
        ctx.beginPath();ctx.arc(x,y,Math.max(5,Math.min(17,camera.scale*17)),0,Math.PI*2);
        ctx.strokeStyle="#193030";ctx.lineWidth=6;ctx.stroke();
        ctx.strokeStyle=color;ctx.lineWidth=3;ctx.stroke();
        ctx.fillStyle=color+"40";ctx.fill();
      });
    }
    if (path.length>1) {
      // The same seam copies, camera and map clipping as order arrows. Gates
      // have separate markers and clickable jumps instead of a fictitious line.
      const routes=path.slice(1).map((destination,i)=>({origin:path[i],destination,count:1}))
        .filter(r=>visible(r.origin) && visible(r.destination));
      const {clip,paths}=Marches.layout(map,camera,projection,ctx.canvas.clientWidth,ctx.canvas.clientHeight,routes);
      ctx.beginPath();ctx.rect(...clip);ctx.clip();
      for (const {x,y,ex,ey} of paths) {
        ctx.beginPath();ctx.moveTo(x,y);ctx.lineTo(ex,ey);
        ctx.strokeStyle="#0c2238";ctx.lineWidth=6;ctx.stroke();
        ctx.strokeStyle="#ffe484";ctx.lineWidth=3;ctx.stroke();
      }
    }
    ctx.restore();
  }
  function defaults(values) { show=values.map_statistics!==false; }
  on(id("open-geography"),"click",()=>open());
  return {refresh,draw,defaults,open};
})();
