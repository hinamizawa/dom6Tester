// Explicit, per-observer access to extended information. Never persist this view in a plan.
const WorldDisplay = (() => {
  // These two interpretations come from the reference viewer. Retain the
  // signed Windows counter and expose uncertainty in both filters and cells.
  const labels={unknown:"无可读记录",yearning:"-98 · 疑似 Yearning",zero:"0 · 计数为零",cap:"125 · 可能封顶"};
  const state=v=>v==null?"unknown":v===-98?"yearning":v===125?"cap":v===0?"zero":"positive";
  const count=v=>labels[state(v)] ?? String(v);
  function ranking(data) {
    const rows=Object.values(data.countries).map(c=>({
      nation:c.id, points:c.scores.find(row=>row[0]===data.turn)?.[9] ?? null,
      claims:data.thrones.filter(t=>t.claimant===c.id)
    })).sort((a,b)=>(b.points??-1)-(a.points??-1)||a.nation-b.nation);
    rows.forEach((r,i)=>{
      if (r.points!=null) r.rank=i && rows[i-1].points===r.points ? rows[i-1].rank : i+1;
    });
    return rows;
  }
  const layers={2:"神祇",3:"英雄",6:"在雇佣兵",7:"全球施法者"};
  function markers(data,selected) {
    const map=new Map();
    function add(page,p,extra) {
      if (!selected.has(page) || !p?.province || p.dead || p.uid==null) return;
      if (!map.has(p.province)) map.set(p.province,[]);
      map.get(p.province).push({page,p,extra});
    }
    for (const c of Object.values(data.countries)) add(2,c.god);
    for (const p of data.heroes) add(3,p);
    for (const m of data.mercenaries)
      if (m.employer>0 && m.employer===m.captain?.nation) add(6,m.captain,m.name);
    for (const g of data.globals) if (g.caster?.nation===g.nation) add(7,g.caster,g.name||"#"+g.spell);
    return map;
  }
  return {labels,state,count,ranking,layers,markers};
})();
if (typeof module!=="undefined") module.exports=WorldDisplay;
else globalThis.WorldIntel = (() => {
  const dialog = element("dialog"), open = id("open-world");
  dialog.id = "world-dialog";
  dialog.setAttribute("aria-labelledby","world-title");
  document.body.append(dialog);
  const node = (type, text, cls) => {
    const e = element(type, text);
    if (cls) e.className=cls;
    return e;
  };
  const button = (label, click) => {
    const b = element("button",label);
    b.type="button";
    b.onclick=async () => {
      try { await click(); } catch(error) { notice.textContent=error.message; }
    };
    return b;
  };
  const tabs=["国力","外交","神祇与先知","英雄榜","王座","神器与装备","佣兵","全球结界"];
  const metrics=["省份","要塞","月收入","宝石收入","血奴收入","科研分","神域","军力","飞升点","国库"];
  const colors=["#036a67","#b45526","#475ad1","#9a3776","#4d772c","#624344"];
  const title=node("h2","世界情报"), header=node("div",null,"wi-head"), pages=node("div",null,"wi-tabs");
  title.id="world-title";
  const content=node("div",null,"wi-content"), tools=node("div",null,"wi-tools"), notice=node("div",null,"wi-note");
  notice.setAttribute("role","status");
  const search=element("input"), filter=element("select"), metric=element("select"), inventory=element("select");
  search.type="search"; search.placeholder="搜索国家、人物或记录"; search.setAttribute("aria-label",search.placeholder);
  filter.setAttribute("aria-label","筛选国家"); metric.setAttribute("aria-label","对比指标");
  options(metric,metrics.map((m,i)=>[i,m]));
  inventory.setAttribute("aria-label","物品记录状态");
  options(inventory,[["artifact","仅神器"],["positive","正计数 (含 125)"],...Object.entries(WorldDisplay.labels)],"所有物品记录");
  header.append(title,button("关闭",()=>dialog.close()));
  dialog.append(header,pages,tools,notice,content);
  let src=null, data=null, selected=[], page=0, revision=0;
  const profiles=new Map();
  let pins=new Map(), mapping=false, sourceKey="";
  const identity=s=>s?[s.id,s.turn_hash,s.turn,s.nation].join("/"):"";
  const fmt = v=>v==null?"—":String(v);
  const nation = n=>n===0?"独立军":n>0?(data.names[n] || src.nations[n] || "国家")+" #"+n:"—";
  const claimant = n=>n===0?"未宣称":nation(n);
  const unit = n=>data.units[n] || "兵种 #"+n;
  const item = n=>data.catalogue[n]?.name || src.catalog?.find(r=>r.id===n)?.name || "物品 #"+n;
  const countries = ()=>Object.values(data.countries);
  const matches = (...ids)=>filter.value==="" || ids.includes(Number(filter.value));
  const location = n=>{
    if (!n || n<0 || n===65535) return "—";
    if (!src.provinces?.[n] && !src.planes?.some(p=>p.first<=n && n<=p.last)) return "#"+n;
    return button("#"+n,async ()=>{
      if (src!==info) throw Error("地图视角已更换, 请重开情报.");
      dialog.close();
      await locateProvince(n);
    });
  };
  const line = (...parts)=>{
    const root=element("div");
    for (const p of parts) if (p!=null && p!=="") root.append(p,document.createTextNode(" "));
    return root;
  };
  function table(head,rows) {
    const box=node("div",null,"wi-table"), t=element("table"), tr=t.createTHead().insertRow();
    head.forEach(h=>tr.append(element("th",h)));
    const body=t.createTBody();
    for(const values of rows) {
      const row=body.insertRow();
      for (const v of values) row.insertCell().append(v instanceof Node?v:fmt(v));
      row.hidden=!row.textContent.toLowerCase().includes(search.value.trim().toLowerCase());
    }
    if (![...body.rows].some(r=>!r.hidden)) {
      const cell=body.insertRow().insertCell();
      cell.colSpan=head.length; cell.textContent="此视角与筛选下没有可核实的记录";
    }
    box.append(t); content.append(box);
  }
  const series=(c,i)=>i===9?data.history.rows.map(r=>[r.turn,r.countries[c.id]?.[0]??null]):
    c.scores.map(row=>[row[0],row[i+1]]);
  function replayMoney(entries){
    if(!entries.length) return "—";
    const amounts=new Set(entries.map(r=>r[1]));
    const details=element("details");
    details.append(element("summary",[...amounts].join(" / ")+" 金 · "+entries.length+" 份"),
      line(...entries.map(([i,v])=>"战 "+i+" · "+v+" 金")));
    return details;
  }
  function chart() {
    const bars=node("div",null,"wi-legend"), add=element("select");
    add.setAttribute("aria-label","加入国力对比");
    options(add,countries().filter(c=>!selected.includes(c.id)).map(c=>[c.id,nation(c.id)]),"加入对比 · 最多六国");
    add.disabled=selected.length>=6;
    add.onchange=()=>{if(add.value && selected.length<6) selected.push(Number(add.value)); render();};
    bars.append(add);
    const idx=Number(metric.value);
    const points=selected.map(n=>series(data.countries[n],idx).filter(([t,v])=>v!=null));
    const values=points.flat().map(q=>q[1]), max=Math.max(1,...values), end=data.turn;
    const start=Math.min(end-1,...points.flat().map(q=>q[0]));
    const svg=document.createElementNS("http://www.w3.org/2000/svg","svg");
    svg.setAttribute("viewBox","0 0 940 204");
    svg.setAttribute("aria-label",metrics[idx]+" · 实线仅连接相邻回合");
    svg.setAttribute("role","img"); svg.classList.add("wi-chart");
    function draw(tag,props,label,at=svg){
      const e=document.createElementNS(svg.namespaceURI,tag);
      for(const [k,v] of Object.entries(props))e.setAttribute(k,v);
      if(label!=null)e.textContent=label;
      at.append(e); return e;
    }
    const x=t=>68+837*(t-start)/(end-start), y=v=>167-143*v/max;
    for(const v of new Set([0,Math.round(max/2),max])){
      draw("path",{d:"M68 "+y(v)+"H906",stroke:"#d6e2de"});
      draw("text",{x:58,y:y(v)+4,"text-anchor":"end"},v.toLocaleString());
    }
    for(const t of new Set(Array.from({length:Math.min(7,end-start+1)},(_,i)=>
      start+Math.round(i*(end-start)/Math.min(6,end-start))))) draw("text",{x:x(t),y:191,"text-anchor":"middle"},"T"+t);
    selected.forEach((n,j)=>{
      const key=button(nation(n)+" ×",()=>{selected.splice(j,1);render();});
      key.style.borderLeft="5px solid "+colors[j]; bars.append(key);
      let prev;
      for (const [t,v] of points[j]) {
        if (prev && t===prev[0]+1) draw("path",{d:"M"+x(prev[0])+" "+y(prev[1])+"L"+x(t)+" "+y(v),
          fill:"none",stroke:colors[j],"stroke-width":2});
        const dot=draw("circle",{cx:x(t),cy:y(v),r:points[j].length>80?2.5:3.8,fill:colors[j]});
        draw("title",{},nation(n)+" · T"+t+" · "+v,dot); prev=[t,v];
      }
    });
    if (!values.length) draw("text",{x:470,y:85,"text-anchor":"middle"},"此视角暂无所选指标");
    content.append(bars,svg);
    content.append(node("small","仅连相邻回合. 国库取同一视角的回合初快照. 其他指标来自当前回合内的历史统计, 隐藏值留空."));
    const visible=countries().filter(c=>matches(c.id));
    table(["国家","首都","状态",...metrics,"科研等级","战斗时金币"],visible.map(c=>[
      button(nation(c.id),()=>{filter.value=String(c.id);select(2);}),location(c.capital),
      c.status<0?"已灭亡":"存续",...metrics.map((m,i)=>series(c,i).find(r=>r[0]===end)?.[1]),
      src.research?.[c.id]?.levels?Object.values(src.research[c.id].levels).join(" / "):"—",
      replayMoney(c.replayGold)]));
  }
  function diplomacy(){
    const rows=[];
    let last=new Map();
    function relation(a,b) {
      if(a===b && a<0) return a===-99?"共奉同神":a<-10?"互不侵犯 "+(-10-a)+" 回合":"解约倒计时 "+(-a)+" 回合";
      return "记录值 "+fmt(a)+" / "+fmt(b);
    }
    for(const view of data.history.rows){
      if(view.warnings.some(w=>w.includes("外交") || w.includes("国力统计"))) continue;
      const now=new Map(view.relations.map(([a,b,f,r])=>[a+"-"+b,relation(f,r)]));
      for(const key of new Set([...last.keys(),...now.keys()])){
        const [a,b]=key.split("-").map(Number);
        if(matches(a,b) && (view.turn===data.turn || now.get(key)!==last.get(key)))
          rows.push(["T"+view.turn,nation(a),nation(b),now.get(key) || "无记录",last.get(key)]);
      }
      last=now;
    }
    table(["回合","甲方","乙方","关系 · 甲→乙 / 乙→甲","前一份可用记录"],rows.reverse());
  }
  const paths=(a=[],keys="FAWESDNGBH")=>a.map((v,i)=>v?keys[i]+v:"").filter(Boolean).join(" ")||"—";
  const changesByField={province:"省份",hp:"HP",dead:"死亡标记",deaths:"死亡次数",reform:"重塑记录",
    xp:"经验",kills:"击杀",melee:"近战击杀",paths:"魔法",gems:"宝石",equipment:"装备",injuries:"伤病",
    hero:"英雄能力",orders:"脚本",stance:"常驻命令",target:"目标",xy:"站位",rank:"排名"};
  function value(k,v){
    if(k==="province") return location(v);
    if(k==="paths" || k==="gems") return paths(v);
    if(k==="equipment") return v.map(item).join(", ")||"无";
    if(k==="dead") return v?"有":"无";
    return Array.isArray(v) ? v.join(" / ")||"无" : fmt(v);
  }
  function profile(p){
    if (!p?.type) return "未确认";
    const d=element("details");
    profiles.set(p,d);
    d.append(element("summary",(p.name||unit(p.type))+" · #"+p.uid),
      line(unit(p.type),"HP "+fmt(p.hp),"经验 "+p.xp,"击杀 "+p.kills),
      line("魔法",paths(p.paths),"宝石",paths(p.gems)),line("装备",p.equipment.map(item).join("、")||"—"),
      line("伤病",p.injuries.join("、")||"—"),line("脚本编号",p.orders.join(" / "),"站位",p.xy.join(", ")),
      line("常驻命令与目标",p.stance+" / "+p.target,"英雄能力",p.hero.join(" / ")));
    d.append(FieldGuide.link("unit",p.type,"查看原版形态 #"+p.type));
    const log=p.timeline;
    if (log) {
      d.append(line("连续记录 T"+log.first+" – T"+data.turn,
        log.location && "最近位置 T"+log.location[0],log.location && location(log.location[1])));
      // Long campaigns can have hundreds of changes. Materialize only an
      // expanded portrait and keep the table responsive when filtering.
      d.addEventListener("toggle",()=>{
        if (!d.open || profiles.get(p)!==d) return;
        for (const [turn,fields] of [...log.changes].reverse()) {
          d.append(element("strong","T"+(turn-1)+" → T"+turn));
          for (const [k,[a,b]] of Object.entries(fields))
            d.append(line(changesByField[k]||k, value(k,a),"→",value(k,b)));
        }
      },{once:true});
    }
    return d;
  }
  async function importGod(c,boost,preview) {
    const source=src, panel=armies.enemy, record=c.god, token=revision;
    const valid=()=>token===revision && source===src && source===turns.enemy && !running && dialog.open &&
      c.id!==Number(armies.player.nation.value) && selections.enemy.every(p=>p.nation===c.id) &&
      (!panel.pretender.selected || panel.pretender.selected.uid===record.uid);
    if (!valid()) throw Error("请先选择匹配的敌方主回合与国家. 已保留原有部队和神祇.");
    const {god,reason}=await api("pretender",null,{id:source.id,side:"enemy",nation:c.id});
    if (!valid() || !god || god.uid!==record.uid || god.id!==record.type)
      throw Error(reason || "神祇身份已变化, 请重新载入.");
    if (![...panel.nation.options].some(o=>o.value===String(c.id))) throw Error("该国不在当前可选名单中.");
    if (!panel.pretender.selected && selections.enemy.some(p=>p.units.some(u=>Strategy.sameGod(u,god) && !p.excluded.includes(u.key))) &&
        !confirm("部队中已包含这位神祇。改用主回合记录并保留其他部队？取消可保留原记录。")) return;
    if (Number(panel.nation.value)!==c.id) {
      panel.nation.value=String(c.id);
      fillResearch(panel);
    }
    if (!panel.pretender.selected) panel.pretender.restore(source,{nation:c.id},god);
    if (boost) {
      for(const field of Object.values(panel.inputs))field.value=Math.max(8,Number(field.value)||0);
      syncResearch(panel);
    }
    refreshProvince(); refreshArmies(); dialog.close();
    status("已加入敌方神祇 "+record.name+(boost?" · 假设敌方各系科研至少 8 级":" · 保留所选国家科研设置"));
    if (preview) await ScriptCheck.preview(panel,panel.pretender.selected);
  }
  function gods(){
    const boost=element("input"); boost.type="checkbox";
    const label=element("label");label.append(boost," 假设导入后敌方每系科研至少 8 级 (仅模拟)");
    const preview=element("input"), second=element("label");
    preview.type="checkbox"; second.append(preview," 导入后按神祇脚本预览各学派缺口");
    preview.onchange=()=>{if(preview.checked) boost.checked=false;};
    boost.onchange=()=>{if(boost.checked) preview.checked=false;};
    content.append(second,label);
    const states={"-1":"死亡",0:"苏醒",1:"沉睡",2:"囚禁"};
    table(["国家","神祇","状态","位置","先知","先知位置","召回进度","加入假想敌"],countries().filter(c=>matches(c.id)).map(c=>{
      const reason=c.blocked || (src!==turns.enemy?"请选择敌方主回合":c.id===Number(armies.player.nation.value)?"当前我方":null);
      return [nation(c.id),profile(c.god),states[c.state],location(c.god?.province),profile(c.prophet),
        location(c.prophet?.province),c.prayers,reason||button("导入敌神",()=>importGod(c,boost.checked,preview.checked))];
    }));
  }
  function standings(){
    const target=data.required>0?data.required:null;
    content.append(node("p","飞升目标 "+fmt(target)+" · 已确认王座 "+data.thrones.length+
      " · 排名按本回合国力表. 右列仅列可核实的宣称, 未知分数不参与排名."));
    table(["排名","国家","飞升点","距目标","已核实的宣称"],WorldDisplay.ranking(data).filter(r=>matches(r.nation)).map(r=>{
      let progress=fmt(r.points),remaining=null;
      if (target && r.points!=null){
        const bar=element("progress");
        bar.max=target;bar.value=r.points;
        bar.setAttribute("aria-label",nation(r.nation)+" 飞升进度");
        progress=line(bar,r.points+" / "+target);
        remaining=Math.max(0,target-r.points);
      }
      return [r.rank,button(nation(r.nation),()=>{filter.value=String(r.nation);select(4);}),progress,remaining,
        r.claims.length?line(...r.claims.map(t=>line(location(t.province),t.name,fmt(t.level)+" 点"))):"—"];
    }));
  }
  function itemMatch(id) {
    const v=data.items[id];
    return inventory.value==="" || (inventory.value==="artifact"?data.catalogue[id]?.artifact:
      inventory.value==="positive"?v>0:inventory.value===WorldDisplay.state(v));
  }
  function others(){
    if(page===3) table(["排名","英雄","国家","位置","状态","经验","击杀","英雄能力 · 编号 / 数值","伤病","装备"],
      data.heroes.filter(p=>matches(p.nation)).map(p=>[p.rank,profile(p),nation(p.nation),location(p.province),
        p.dead?"死亡":p.hp?"在场":"未确认",p.xp,p.kills,p.hero?.join(" / "),p.injuries?.join("、")||"—",p.equipment?.map(item).join("、")||"—"]));
    if(page===4){
      standings();
      table(["王座","地点","等级 / 点数","省份控制","要塞控制","宣称者","围城"],
        data.thrones.filter(t=>matches(t.owner,t.claimant,t.fort)).map(t=>[t.name,location(t.province),t.level,
          nation(t.owner),nation(t.fort),claimant(t.claimant),t.siege?"围城中":"—"]));
    }
    if(page===5) table(["物品","类型","编号","本回合计数","已确认在场持有者"],Object.values(data.catalogue)
      .filter(r=>itemMatch(r.id) && (filter.value==="" || r.holders.some(p=>matches(p.nation))))
      .sort((a,b)=>Number(b.artifact)-Number(a.artifact) || a.id-b.id)
      .map(r=>[r.name,(r.artifact?"神器 · ":"")+r.slot,r.id,WorldDisplay.count(data.items[r.id]),
        r.holders.length?line(...r.holders.map(p=>line(nation(p.nation),p.name,"#"+p.uid,"×"+p.count,location(p.province)))):"—"]));
    if(page===6) table(["佣兵团","雇主","报价 / 金","剩余回合","首领","位置","可核实兵员","坐骑"],
      data.mercenaries.filter(m=>matches(m.employer)).map(m=>{
        const counts=v=>Object.entries(v||{}).map(([k,n])=>unit(k)+" × "+n).join("、")||"—";
        return [m.name,nation(m.employer),m.price,m.turns,profile(m.captain),location(m.captain?.province),counts(m.troops),counts(m.mounts)];
      }));
    if(page===7) {
      content.append(node("p","仅显示本视角可确认的施法者和己方维持强度. 战斗设置可按主回合选择结界."));
      table(["全球结界","所属国","施法者","施法者当前位置","来源省份","强度","战斗继承"],data.globals.filter(g=>matches(g.nation))
        .map(g=>[(g.name||"结界")+" #"+g.spell,nation(g.nation),profile(g.caster),location(g.caster?.province),location(g.origin),g.strength,g.combat?"可带入":"—"]));
    }
  }
  function changes(){
    if(page<2 || data.history.rows.length<2) return;
    const rows=[], views=data.history.rows;
    const keys={2:"countries",3:"heroes",4:"thrones",5:"items",6:"mercenaries",7:"globals"};
    if(!keys[page] || (page===5 && filter.value!=="")) return;
    for(let i=1;i<views.length;i++){
      const prev=views[i-1], cur=views[i], k=keys[page];
      if(cur.turn!==prev.turn+1 || ((prev.warnings.length || cur.warnings.length) && page!==2)) continue;
      const a=prev[k], b=cur[k], notes=[];
      if(page===2) {
        for(const n of Object.keys(b)) if(matches(Number(n)) && a[n]){
          if(a[n][2]!=null && b[n][2]!=null && a[n][2]!==b[n][2])notes.push(nation(n)+" 神祇状态变化");
          if(a[n][3]!==b[n][3])notes.push(nation(n)+" 先知记录变化");
        }
      } else if(page===4) {
        for(const n of Object.keys(b)) if(a[n] && matches(...a[n],...b[n])) {
          ["省份","要塞","宣称者"].forEach((label,j)=>{
            if(a[n][j]!=null && b[n][j]!=null && a[n][j]!==b[n][j])
              notes.push("#"+n+" "+label+" "+(j===2?claimant:nation)(a[n][j])+" → "+(j===2?claimant:nation)(b[n][j]));
          });
        }
      } else if(page===5) {
        for(const n of new Set([...Object.keys(a),...Object.keys(b)]))
          if(a[n]!==b[n] && itemMatch(n)) notes.push(item(n)+" "+WorldDisplay.count(a[n])+" → "+WorldDisplay.count(b[n]));
      } else {
        const name=v=>page===3?nation(v[1])+" · 英雄 UID "+fmt(v[0]):page===6?v[0]+" · "+nation(v[1])+" · "+v[2]+" 回合":nation(v[0])+" · 结界 #"+v[1];
        // The archive has no per-holder history. Never attribute a worldwide
        // inventory or an unidentified hero change to the selected nation.
        const include=v=>page===3 ? matches(v[1]) : matches(v[page===6?1:0]);
        const left=new Set(a.filter(include).map(name)), right=new Set(b.filter(include).map(name));
        for(const v of left) if(!right.has(v)) notes.push("前次 "+v);
        for(const v of right) if(!left.has(v)) notes.push("本次 "+v);
      }
      if(notes.length) rows.push(["T"+prev.turn+" → T"+cur.turn,notes.join(" / ")]);
    }
    if(rows.length) table(["档案间隔","同视角记录变化"],rows.reverse());
  }
  function render(){
    if (!data) return;
    profiles.clear();
    content.replaceChildren(); metric.hidden=page!==0; inventory.hidden=page!==5;
    [...pages.children].forEach((b,i)=>b.setAttribute("aria-pressed",String(i===page)));
    if (page===0) chart(); else if(page===1) diplomacy(); else if(page===2) gods(); else others();
    const roles={god:2,prophet:2,hero:3,caster:7};
    const earlier=data.lastSeen.filter(r=>roles[r.role]===page && matches(r.nation));
    if(earlier.length) {
      content.append(node("p","已中断的连续记录 · 可能因缺档、身份变化或失去观察而结束, 无法据此推断死亡."));
      table(["最后记录","人物","国家","身份","最近位置"],earlier.map(r=>[
        "T"+r.turn,(r.name||unit(r.type))+" #"+r.uid,nation(r.nation),
        r.role==="prophet"?"先知":r.role==="caster"?"结界 #"+r.spell:WorldDisplay.layers[page],
        r.location?line("T"+r.location[0],location(r.location[1])):"—"]));
    }
    changes();
  }
  function select(i){page=i;search.value="";content.scrollTop=0;render();}
  const banner=node("div",null,"wi-map");
  banner.hidden=true;
  id("viewport").before(banner);
  function at(num) {
    return mapping && src===info ? pins.get(num) : null;
  }
  function redraw() {
    if (!plane) return;
    globalThis.TurnIntel?.refresh();
    globalThis.render();
  }
  function leaveMap(){
    if (!mapping) return;
    mapping=false; pins.clear(); banner.replaceChildren(); banner.hidden=true;
    redraw();
  }
  function resume(entry) {
    if(!mapping || src!==info || !data) return;
    leaveMap();
    dialog.showModal();
    if (!entry) return;
    filter.value=""; select(entry.page);
    const d=profiles.get(entry.p);
    if (d) {
      d.open=true;
      d.scrollIntoView({block:"center",inline:"nearest"});
      d.querySelector("summary").focus({preventScroll:true});
    }
  }
  function links(target,num) {
    const entries=at(num);
    if(!entries) return;
    const token=revision;
    for (const entry of entries) {
      const {page,p,extra}=entry;
      target.append(line(button([WorldDisplay.layers[page],nation(p.nation),extra,p.name||unit(p.type),"#"+p.uid]
        .filter(Boolean).join(" · "),()=>{if(token===revision)resume(entry);})));
    }
  }
  function showMap() {
    if (!data || src!==info || !plane || !dialog.open) return;
    mapping=true;
    const selectedLayers=new Set(), total=element("strong");
    function update(){
      pins=WorldDisplay.markers(data,selectedLayers);
      for (const [num,rows] of pins) {
        const visible=rows.filter(r=>matches(r.p.nation));
        if(visible.length) pins.set(num,visible); else pins.delete(num);
      }
      total.textContent="扩展情报 · "+(filter.value?nation(Number(filter.value)):"全部国家")+" · "+pins.size+" 省";
      redraw();
    }
    banner.append(total);
    for (const [key,text] of Object.entries(WorldDisplay.layers)) {
      const box=element("input"), label=element("label"), value=Number(key);
      box.type="checkbox"; box.checked=true; selectedLayers.add(value);
      box.onchange=()=>{
        if (!mapping || src!==info) return;
        if(box.checked) selectedLayers.add(value); else selectedLayers.delete(value);
        update();
      };
      label.append(box,text); banner.append(label);
    }
    banner.append(button("返回世界情报",()=>resume()),button("隐藏情报",clear));
    banner.hidden=false; dialog.close(); update();
  }
  function clear(){
    revision++;data=null;profiles.clear();leaveMap();
    inventory.value=""; search.value="";filter.replaceChildren(); selected=[];
    pages.replaceChildren();tools.replaceChildren();content.replaceChildren();notice.textContent="";
  }
  function view(active){
    if (active!==src || sourceKey!==identity(active)) {
      if(dialog.open) dialog.close();
      clear(); src=active; sourceKey=identity(active);
    }
    open.disabled=!active;
  }
  async function load(){
    const token=++revision;
    content.replaceChildren(element("p","正在核对回合、观察者与本地档案…"));
    try {
      const v=await api("world",null,{id:src.id});
      if(token!==revision || !dialog.open || src!==info || sourceKey!==identity(src)) return;
      if(v.turn!==src.turn || v.observer!==src.nation) throw Error("回合或观察者不符, 请重新读取.");
      data=v;
      selected=[v.observer,...countries().filter(c=>c.id!==v.observer).slice(0,2).map(c=>c.id)];
      options(filter,countries().map(c=>[c.id,nation(c.id)]),"全部国家");
      pages.append(...tabs.map((t,i)=>button(t,()=>select(i))));
      tools.append(metric,filter,inventory,search);
      if (plane) tools.append(button("按国家在地图标记人物",showMap));
      tools.append(button("隐藏情报",cover));
      notice.textContent=["同视角快照 "+v.history.rows.length+" 份","— 表示未核实或未公开",
        v.history.skipped.length?"已跳过冲突或异常回合 "+v.history.skipped.join("、"):"",...v.warnings].filter(Boolean).join(" · ");
      select(0);
    } catch(e) {
      if(token===revision){cover();notice.textContent=e.message;}
    }
  }
  function cover(){
    clear();
    const box=node("div",null,"wi-cover");
    box.append(element("h3","查看本回合的扩展情报"),
      element("p","包括其他国家的国库、外交、神祇与装备等文件记录. 这些内容可能超出游戏界面可见范围. 请按本局约定使用."),
      element("p","仅在本机读取当前观察者与同一分支的历史档案. 关闭后再次查看需要重新启用."),
      button("仅本次查看",load));
    content.append(box);
  }
  open.onclick=()=>{
    view(info);
    if(!src)return;
    if(mapping) return resume();
    title.textContent="世界情报 · "+(src.game||src.filename)+" · T"+src.turn+" · "+(src.nations[src.nation]||"#"+src.nation);
    cover();dialog.showModal();
  };
  metric.onchange=filter.onchange=inventory.onchange=search.oninput=render;
  dialog.onclose=()=>{if(!dialog.open && !mapping) clear();};
  document.addEventListener("visibilitychange",()=>{if(document.hidden && mapping) clear();});
  // A reference card may link back only while this observer's opt-in view is open.
  function chassis(type, box) {
    if (!data || !dialog.open || src!==info) return [];
    const token=revision;
    return countries().filter(c=>c.god?.type===type).map(c=>button(
      "本局 T"+src.turn+" · "+nation(c.id)+" · "+(c.god.name||"神祇")+" #"+c.god.uid,()=>{
        if (token!==revision || !dialog.open || src!==info) return;
        box.close(); filter.value=String(c.id); select(2);
        const card=profiles.get(c.god);
        if (card) { card.open=true; card.scrollIntoView({block:"nearest"}); }
      }));
  }
  return {view,at,links,chassis};
})();
