"use strict";

// Source orders, before the engine deploys the arena. A retest and a pair
// of historical batches use the same comparison and the same identity rules.
const OrderComparison = (() => {
  const sideLabel = {player:"我方", enemy:"敌方"};
  const same = (a,b) => JSON.stringify(a) === JSON.stringify(b);
  const vector = a => a.map((n,i) => n ? "FAWESDNGBH"[i]+n : "").filter(Boolean).join(" ") || "无";
  const slot = s => s.id != null ? (s.name || "法术")+" #"+s.id :
    s.marker === 65535 ? "空" : "非指定法术 #"+s.marker;
  const position = v => "("+v.join(", ")+")";
  const items = a => a.flatMap((n,i)=>n ? ["格"+(i+1)+" #"+n] : []).join(" · ") || "无";
  const listed = a => a.join(" · ") || "无";
  function index(snapshot,side) {
    const army = snapshot[side], result = new Map(), members=new Map();
    for (const u of army.units) {
      if (u.leader==null || u.slot==null) continue;
      const digest=u.leader_group ? "custom" : snapshot.sources[u.leader_source??u.source] ?? army.digest;
      const key=[digest,u.leader,u.slot].join("/");
      if (!members.has(key)) members.set(key,[]);
      members.get(key).push(u.uid);
    }
    for (const u of army.units) {
      const digest = u.group ? "custom" : snapshot.sources[u.source] ?? army.digest;
      const key = [digest,army.nation,u.uid,u.kind,Number(u.commander)].join("/");
      const title = u.name+" #"+u.uid;
      if (result.has(key)) throw Error("同一来源有重复身份, 无法逐人比较");
      result.set(key,{title,u,digest});
      for (const squad of u.squads ?? []) {
        const selected=members.get([digest,u.uid,squad.slot].join("/")) ?? [];
        result.set(key+"/"+squad.slot,{title:title+" · 第 "+squad.slot+" 队",
          u:{...squad,members:selected.sort((a,b)=>a-b)},squad:true,digest});
      }
    }
    for (const row of army.estimates) {
      const key = ["estimate",army.nation,row.province,row.kind,Number(row.commander)].join("/");
      result.set(key,{title:row.name+" #"+row.kind+" · "+(row.commander?"估计指挥官":"估计士兵")+
        (row.province ? " · 省 "+row.province : " · 增援"),u:row});
    }
    return result;
  }

  function compareUnits(before,after,side) {
    const a = index(before,side), b = index(after,side), rows = [];
    for (const key of new Set([...a.keys(),...b.keys()])) {
      const left = a.get(key), right = b.get(key), old = left?.u, next = right?.u;
      const unit = right ?? left, fields = [];
      function field(label,x,y,format=String) {
        if (x == null && y == null) return;
        fields.push({label,old:x == null ? "—" : format(x),next:y == null ? "—" : format(y),changed:!same(x,y)});
      }
      const diff = (label,k,format) => field(label,old?.[k],next?.[k],format);
      if (!old || !next) {
        const tag = u => u ? (u.commander?"指挥官":unit.squad?"小队":"士兵")+" · "+(u.count ?? 1)+" 人" : null;
        field(old ? "移除" : "新增",tag(old),tag(next));
      }
      diff("省份","province");
      diff("人数","count");
      diff("自建组号","group");
      diff("突围","inside",v=>v?"是":"否");
      diff("先知","prophet",v=>v?"是":"否");
      diff("英雄能力及强度","hero",listed);
      diff("马铠","barding",listed);
      diff("指挥官","leader",n=>"#"+n);
      diff("所属小队","slot");
      diff("位置","position",position);
      diff("小队战术代码","orders",listed);
      diff("小队阵型","formation",n=>["方阵","单线","疏线","散兵","双线"][n]??"#"+n);
      diff("成员编号","members",a=>a.join(", ") || "无");
      diff("战略命令","order",o=>Strategy.orderLabel(o));
      diff("后续姿态代码","stance");
      diff("其他战术字段摘要","tactics");
      for (let i=0;i<5;i++) {
        const x=old?.slots?.[i], y=next?.slots?.[i];
        field("脚本 "+(i+1),x,y,slot);
      }
      diff("装备","items",items);
      diff("宝石与血奴","gems",vector);
      diff("保守使用宝石","conservative",v=>v?"开":"关");
      diff("道系","paths",vector);
      diff("生命","hp");
      diff("换装生命调整","hp_delta");
      diff("经验","xp");
      diff("伤病","conditions",listed);
      diff("坐骑及随乘兵种","linked",listed);
      rows.push({key,title:unit.title,squad:unit.squad,fields,kind:unit.u.kind,digest:unit.digest,
        status:!old?"added":!next?"removed":fields.some(f=>f.changed)?"changed":"same",
        from:old?.position,to:next?.position});
    }
    return rows;
  }

  function svg(tag,attrs,parent) {
    const n=document.createElementNS("http://www.w3.org/2000/svg",tag);
    for (const [key,val] of Object.entries(attrs)) n.setAttribute(key,val);
    parent.append(n);
    return n;
  }

  function overlay(panel,rows) {
    const marks=rows.filter(r=>r.from || r.to);
    if (!marks.length) return;
    const plot=svg("svg",{viewBox:"0 0 800 280",class:"order-overlay",role:"img",
      "aria-label":"布阵中心与移动方向, 坐标见下表"},panel);
    const points=marks.flatMap(r=>[r.from,r.to].filter(Boolean));
    const axis=i=>points.map(p=>p[i]);
    const lo=[0,1].map(i=>Math.min(0,...axis(i))), hi=[0,1].map(i=>Math.max(0,...axis(i)));
    const scale=Math.min(32,740/(hi[0]-lo[0]),232/(hi[1]-lo[1]));
    const transform=(i,n)=>(i?140:400)+(n-(lo[i]+hi[i])/2)*scale;
    const point=p=>p.map((n,i)=>transform(i,n));
    for (const i of [0,1]) {
      const limit=i?280:800;
      const step=scale<10?10:5;
      for(let tick=0;tick<limit;tick+=step) {
        for(const value of tick?[tick,-tick]:[0]) {
          const n=transform(i,value);
          if (n<0 || n>limit) continue;
          const line=i?{x1:0,y1:n,x2:800,y2:n}:{x1:n,y1:0,x2:n,y2:280};
          svg("line",{...line,stroke:value?"#37564a":"#789183"},plot);
          svg("text",{x:i?6:n+3,y:i?n-4:274,fill:"#b4caba","font-size":12},plot).textContent=value;
        }
      }
    }
    function mark(r,p,old) {
      const [x,y]=point(p), fill=old?"#adb9bd":r.status==="added"?"#64e1bc":r.status==="same"?"#78b5c6":"#ffd37d";
      const n=r.squad ? svg("rect",{x:x-4,y:y-4,width:8,height:8,fill},plot) :
        svg("circle",{cx:x,cy:y,r:5,fill},plot);
      svg("title",{},n).textContent=r.title+(old?" · 原 ":" · 新 ")+position(p);
    }
    for (const r of marks) {
      if (r.from && r.to && !same(r.from,r.to)) {
        const [x,y]=point(r.from), [a,b]=point(r.to);
        svg("line",{x1:x,y1:y,x2:a,y2:b,stroke:"#ffd37d","stroke-width":1.7},plot);
        svg("path",{d:"M -13 -4 L -5 0 L -13 4",transform:"translate("+a+" "+b+") rotate("+
          Math.atan2(b-y,a-x)*180/Math.PI+")",stroke:"#ffd37d","stroke-width":2,fill:"none"},plot);
      }
    }
    for (const r of marks) if (r.from) mark(r,r.from,true);
    for (const r of marks) if (r.to) mark(r,r.to,false);
  }

  function select(label,choices) {
    const box=element("select");
    box.setAttribute("aria-label",label);
    options(box,choices);
    return box;
  }
  function table(host,columns) {
    const frame=element("div"), node=element("table");
    frame.tabIndex=0;
    frame.className="analysis-scroll";
    frame.append(node);
    host.append(frame);
    cells(node.createTHead().insertRow(),columns,true);
    return node.createTBody();
  }
  function bar(...nodes) {
    const row=element("div");
    row.className="bar analysis-tools";
    row.append(...nodes);
    return row;
  }
  function preview(container,before,after) {
    if (!before || !after) {
      container.replaceChildren(element("p","缺少布阵记录或校验未通过, 无法确认旧命令和逐人变化. 仍可比较已记录的配置与战损."));
      return;
    }
    const side=select("选择阵营",Object.entries(sideLabel)), label=element("label");
    const changedOnly=element("input"), search=element("input"), panel=element("div");
    changedOnly.type="checkbox";
    changedOnly.checked=true;
    label.append(changedOnly," 只看变化");
    search.type="search";
    search.placeholder="姓名、兵种或来源编号";
    search.setAttribute("aria-label",search.placeholder);
    panel.className="order-diff";
    container.replaceChildren(bar(side,search,label),panel);
    function draw() {
      const rows=compareUnits(before,after,side.value);
      const total=status=>rows.filter(r=>!r.squad && r.status===status && r.digest).length;
      const q=search.value.trim().toLowerCase();
      const visible=rows.filter(r=>(!changedOnly.checked || r.status!=="same") &&
        (!q || (r.title+" "+(r.kind??"")).toLowerCase().includes(q)));
      panel.replaceChildren(element("p","已识别个人 · 新增 "+total("added")+" · 移除 "+total("removed")+
        " · 改动 "+total("changed")+"　|　显示 "+visible.length+" 项, 含小队及估计人数"));
      if (before.synthetic || after.synthetic)
        panel.append(element("p","战前方案采用各自测试局的编号, 只在相同战前回合间核对个人. 不比较测试局接管的战略行动."));
      if (!same(before.sources,after.sources) || before[side.value].nation!==after[side.value].nation)
        panel.append(element("p","来源不同. 仅关联同一来源回合、国家、身份与编号, 新增及移除也可能来自视角变化."));
      if (!visible.length) return;
      overlay(panel,visible);
      panel.append(element("small","圆点为指挥官, 方块为小队. 灰为原位, 金为变化, 绿为新增, 蓝为未变. 按来源坐标绘制, 同格可重叠. 缺记录显示 —, 实际开战以回放为准."));
      const body=table(panel,["单位 / 来源 ID","项目","原配置","新配置"]);
      for (const row of visible) {
        const scriptChanged=row.fields.some(f=>f.changed && f.label.startsWith("脚本 "));
        for (const f of row.fields) {
          if (changedOnly.checked && !f.changed && !(scriptChanged && f.label.startsWith("脚本 "))) continue;
          const tr=body.insertRow();
          if (f.changed) tr.className=row.status;
          cells(tr,[row.title,f.label,f.old,f.next]);
          tr.cells[0].title=(row.digest ?? "").slice(0,12)+(row.kind!=null?" · 兵种 #"+row.kind:"");
        }
      }
    }
    side.onchange=changedOnly.onchange=search.oninput=draw;
    draw();
  }
  async function compare(entries,panel) {
    if (entries.length<2) throw Error("需要两批可读记录");
    const labels=entries.map((e,i)=>[i,(e.name?e.name+" · ":"")+e.batch]);
    const a=select("原批次",labels), b=select("新批次",labels), output=element("div");
    b.selectedIndex=1;
    panel.replaceChildren(bar("原批次",a,"新批次",b),output);
    function draw() {
      const left=entries[a.value].settings, right=entries[b.value].settings;
      const warning=left.order_snapshot_warning || right.order_snapshot_warning;
      if (warning) return output.replaceChildren(element("p",warning));
      preview(output,left.order_snapshot,right.order_snapshot);
    }
    a.onchange=b.onchange=draw;
    draw();
  }

  function summary(actor,total) {
    const states={alive:0,retreated:0,dead:0,unmatched:0,held:0};
    let uncertain=0, evidence=0;
    for (const t of actor.trials) {
      if (Object.hasOwn(states,t.state)) states[t.state]++;
      else {
        uncertain++;
        if (t.death) evidence++;
      }
    }
    return {...states,known:states.alive+states.retreated+states.dead,uncertain,evidence,missing:total-actor.trials.length};
  }
  async function casualties(entries,panel) {
    panel.textContent="正在核对逐人伤亡…";
    const results=await Promise.allSettled(entries.map(e=>api("tracking",{batch:e.batch,commander_fates:1})));
    const groups=new Map(), coverage=[];
    for (const [i,r] of results.entries()) {
      if (!r.value) { coverage.push(entries[i].batch+" 缺少追踪记录"); continue; }
      const {actors,total,warnings}=r.value;
      if (warnings.length) coverage.push(entries[i].batch+" · "+warnings.length+" 条追踪提示");
      for (const actor of actors.filter(a=>a.commander)) {
        const k=Metrics.actorKey(actor);
        if (!groups.has(k)) groups.set(k,{actor,columns:[]});
        const g=groups.get(k);
        const source=entries[i].settings.order_snapshot;
        const unit=source?.[actor.side]?.units.find(u=>u.uid===actor.source_uid && u.kind===actor.type_id &&
          u.commander && (source.sources[u.source] ?? source[actor.side].digest)===actor.digest);
        if (unit?.paths) g.mage=unit.paths.slice(0,9).some(Boolean);
        g.columns[i]=g.columns[i] ? {conflict:true} : summary(actor,total);
      }
    }
    const search=element("input"), side=select("阵营",[["","双方"],...Object.entries(sideLabel)]);
    search.type="search"; search.placeholder="姓名、兵种或来源编号"; search.setAttribute("aria-label",search.placeholder);
    const role=select("身份",[["","全部指挥官"],["mage","已知法师"]]), output=element("div");
    panel.replaceChildren(bar(side,role,search),element("small","阵亡率以确认在场生还、撤出生还或阵亡的场次为分母. 去向不明时单列有死亡线索的场次. 缺记录或身份不符不计入. 法师筛选要求有已知非圣道系."),output);
    if (coverage.length) panel.append(element("p",coverage.join(" · ")));
    function draw() {
      const labels=["指挥官 / 来源",...entries.map(e=>e.name||e.batch)];
      const rows=[];
      for (const {actor:a,columns,mage} of groups.values()) {
        if (side.value && a.side!==side.value || role.value && !mage) continue;
        const name=sideLabel[a.side]+" · "+a.name+" #"+a.source_uid+(mage?" · 法师":"")+
          "\n兵种 #"+a.type_id+" · "+a.digest.slice(0,10);
        if (!name.toLowerCase().includes(search.value.trim().toLowerCase())) continue;
        rows.push([name,...entries.map((_,i)=>{
          const c=columns[i];
          if (!c) return "—";
          if (c.conflict) return "身份重复";
          return "阵亡 "+c.dead+"/"+c.known+" ("+(c.known?percent.format(c.dead/c.known):"—")+")"+
            "\n同省生还 "+c.alive+" · 异省生还 "+c.retreated+" · 不明 "+c.uncertain+
            (c.evidence?" (含死亡线索 "+c.evidence+")":"")+
            "\n留守 "+c.held+" · 未匹配 "+c.unmatched+" · 缺记录 "+c.missing;
        })]);
      }
      output.replaceChildren();
      if (!rows.length) return output.append(element("p","没有可核实的匹配指挥官."));
      output.append(Metrics.download("指挥官伤亡对比",labels,rows));
      const body=table(output,labels);
      body.parentElement.parentElement.classList.add("cost-comparison");
      for (const row of rows) cells(body.insertRow(),row);
    }
    side.onchange=role.onchange=search.oninput=draw;
    draw();
  }
  return {compareUnits,summary,preview,compare,casualties};
})();
if (typeof module!=="undefined") module.exports=OrderComparison;
