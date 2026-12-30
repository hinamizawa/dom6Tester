"use strict";

// Adapted from TerwalEast/dom6tester (fad66b7b). The local roster shares its command names.

// Pure projections of a pair of already matched, read-only turn snapshots.
// The UI never stores a report on an army pick or in persistent browser storage.
globalThis.OrderLedger = (() => {
  const turnOrderNames = Strategy.names;
  const resources = {gold:"金币", F:"火宝石", A:"气宝石", W:"水宝石", E:"土宝石", S:"星辰珍珠",
    D:"死亡宝石", N:"自然宝石", G:"幻术宝石", B:"血奴"};
  const engineering = new Set([18,19,20,44,45,64]);
  const sum = rows => rows.reduce((n,c)=>n+c.count,0);
  const loose = types => (types || []).reduce((n,t)=>n+t[1],0);
  const same = (a,b) => JSON.stringify(a) === JSON.stringify(b);
  const stock = view => view.treasury && {gold:view.treasury.gold,...view.treasury.gems};
  const rank = (a,b)=>b.count-a.count || (a.province??a.origin)-(b.province??b.origin) ||
    (a.uid??a.destination)-(b.uid??b.destination);
  const script = c => c.orders.slice(0,5);

  // Defend and Siege share order zero. Only the side controlling the field
  // can be identified as the besieger. No inference about individual walls.
  function order(c, land, own) {
    if (!c.code && land && (!land.fort || land.holder>0))
      return land.fort && land.owner===own && land.holder!==own ? "围城" : "防守";
    if (c.code===2 && c.destination) return "潜行";
    if (c.code===20 && land?.fort) return "升级城堡";
    return turnOrderNames[c.code] || "未识别 #" + c.code;
  }
  function category(c, name) {
    if (c.destination) return "调动";
    if (!turnOrderNames[c.code] || [1,46,68].includes(c.code)) return "待确认";
    if (c.code===4) return "研究";
    if (c.code===0 && name==="防守") return "防守";
    if (c.code===3) return "巡逻";
    if ([31,32].includes(c.code) || name==="围城") return "攻守城";
    if (engineering.has(c.code)) return "工程";
    if ([9,11,60,71].includes(c.code)) return "仪式与锻造";
    if ([2,73,74].includes(c.code)) return "隐匿与等待";
    return "其他";
  }
  function groupBy(rows,key) {
    const groups=new Map();
    for (const c of rows) {
      const k=key(c);
      if (!groups.has(k)) groups.set(k,[]);
      groups.get(k).push(c);
    }
    return groups;
  }
  function overview(report) {
    const {opening, current, nation:own}=report, view=current || opening;
    const leaders=view.leaders.map(c=>{
      const name=order(c,opening.lands?.[c.province] || current?.lands?.[c.province],own);
      return {...c,order:name,category:category(c,name)};
    }).sort(rank);
    const moving=current ? leaders.filter(c=>c.destination) : [];
    const routes=Array.from(groupBy(moving,c=>[c.province,c.destination,c.code].join("/")).values(),
      rows=>({origin:rows[0].province,destination:rows[0].destination,code:rows[0].code,
        leaders:rows,count:sum(rows)})).sort(rank);
    const points=new Set([...Object.keys(opening.lands||{}).map(Number),
      ...Object.keys(view.lands||{}).map(Number),...Object.keys(view.unattached).map(Number),
      ...leaders.map(c=>c.province),...moving.map(c=>c.destination)]);
    const at=groupBy(leaders,c=>c.province), to=groupBy(moving,c=>c.destination);
    function place(p) {
      const local=at.get(p)||[], incoming=to.get(p)||[], outgoing=local.filter(c=>c.destination);
      const staying=local.filter(c=>!c.destination && c.category!=="待确认");
      const unknown=local.filter(c=>c.category==="待确认"), free=view.unattached[p]||[];
      const before=opening.lands?.[p], now=current?.lands?.[p], land=before || now;
      const fort=land?.fort || 0, held=!!fort && land.holder===own;
      const besieged=held && land.owner>0 && land.owner!==own;
      const siege=!!fort && land.holder>0 && !held && land.owner===own;
      const works=local.filter(c=>engineering.has(c.code)), builders=works.filter(c=>c.code===20);
      // A missing row in .2h is common during a siege. Preserve the visible
      // structure and progress, but never carry old recruitment into this turn.
      const build=(now || before)?.build || builders[0]?.fort || 0;
      const progress=(now || before)?.progress;
      const changedPD=now?.pd!=null && before?.pd!=null && now.pd!==before.pd;
      const empty=held && now?.owner===own && now.recruits?.length===0 && !now.extra;
      const idle=!!(now?.build && !builders.length);
      return {p,local,incoming,outgoing,staying,unknown,free,heads:sum(local)+loose(free),
        before,now,land,fort,held,besieged,siege,works,builders,build,progress,changedPD,empty,idle,
        project:!!(build || works.length || changedPD || (now && before?.build)),recruits:now?.recruits};
    }
    const places=Array.from(points,place).sort((a,b)=>
      sum(b.incoming)-sum(a.incoming) || b.heads-a.heads || a.p-b.p);
    const forts=places.filter(s=>s.fort || s.project || s.local.some(c=>c.code===31 || c.code===32));
    const owned=forts.filter(s=>s.held);
    return {leaders,moving,routes,places,place,forts,owned,unassigned:places.reduce((v,x)=>v+loose(x.free),0),
      byId:new Map(leaders.map(c=>[c.uid,c])),categories:groupBy(leaders,c=>c.category)};
  }
  function budget(view) {
    const wallet=stock(view);
    const gems={}, expenses={}, sending={};
    function add(obj,k,n) { obj[k]=(obj[k]||0)+n; }
    for (const c of view.leaders) {
      for (const [k,n] of Object.entries(c.gems)) add(gems,k,n);
      for (const [k,n] of Object.entries(c.costs||{})) add(expenses,k,n);
    }
    for (const g of view.gifts||[]) if (g.kind!=="item") add(sending,g.kind,g.value);
    const recruits=Object.values(view.lands||{}).flatMap(s=>s.recruits||[]);
    const value=recruits.reduce((n,r)=>n+r.count*(r.cost??0),0);
    return {wallet,gems,expenses,sending,recruits,value,partial:!view.lands||recruits.some(r=>r.cost==null)};
  }

  // Siege relief uses only explicit breakout orders from inside. Sneaking
  // into the target is not an order to participate in its field battle.
  function battleGroups(place,fort) {
    const arrivals=place.incoming.filter(c=>c.code===1 || c.code===46);
    if(!fort) return {field:arrivals};
    const breakout=place.local.filter(c=>c.code===32);
    const storm=place.local.filter(c=>c.code===31);
    if(place.besieged || breakout.length)
      return {relief:arrivals, breakout, combined:breakout.length&&arrivals.length?[...breakout,...arrivals]:[],storm};
    return {field:arrivals,storm};
  }

  // The main queue can already be funded at turn start. Compare like-for-like
  // and keep the usual marginal 1, 2, 3... PD estimate separate from balances.
  function goldChanges(report) {
    if (!report.opening.lands || !report.current?.lands) return {};
    let recruit=0, defence=0, priceKnown=true, pdKnown=true;
    const value=rows=>{
      if (!rows || rows.some(r=>r.cost==null)) priceKnown=false;
      return (rows||[]).reduce((n,r)=>n+r.count*(r.cost??0),0);
    };
    const pd=n=>n*(n+1)/2;
    for (const [p,now] of Object.entries(report.current.lands)) {
      const was=report.opening.lands[p];
      if (!was || was.owner!==report.nation) return {};
      recruit+=value(now.recruits)-value(was.recruits);
      if (was.pd==null || now.pd==null) pdKnown=false;
      else defence+=pd(now.pd)-pd(was.pd);
    }
    return {recruit:priceKnown ? recruit : null,defence:pdKnown ? defence : null};
  }

  // Reconcile two snapshots. A transfer between commanders cancels in the
  // total. A treasury withdrawal and its matching carrier gain cancel too.
  function movements(report) {
    const {opening,current}=report;
    if(!current) return null;
    const start=budget(opening),end=budget(current),gold=goldChanges(report);
    const previous=new Map(opening.leaders.map(c=>[c.uid,c]));
    const changes=(read)=>{
      const rows=[];
      for(const c of current.leaders) {
        const delta=read(c)-read(previous.get(c.uid));
        if(delta) rows.push({c,delta});
      }
      return rows;
    };
    const reconcile=(before,now,carriers,gifts,declared)=>{
      const carried=carriers.reduce((n,r)=>n+r.delta,0);
      const sent=gifts?.reduce((n,r)=>n+(r.kind==="item"?1:r.value),0)??null;
      const residual=[before,now,sent,declared].every(Number.isFinite)?
        now-before+carried+sent+declared:null;
      return {before,now,carriers,carried,gifts,sent,declared,residual};
    };
    const byPath=Object.keys(resources).map(key=>{
      const orders=current.leaders.filter(c=>c.costs?.[key]);
      const carriers=key==="gold"?[]:changes(c=>c.gems[key]??0);
      const gifts=current.gifts?.filter(g=>g.kind===key);
      const amount=key==="gold"?gold.recruit:(end.expenses[key]??0);
      return {key,orders,...reconcile(start.wallet?.[key],end.wallet?.[key],carriers,gifts,amount)};
    });
    const oldItems=new Map(opening.treasury?.items),newItems=new Map(current.treasury?.items);
    const stock=(view,map,k)=>view.treasury?(map.get(k)??0):null;
    const counts=c=>{
      const items=new Map();
      for(const [,k] of c.items||[]) items.set(k,(items.get(k)??0)+1);
      return items;
    };
    const worn=new Map([...opening.leaders,...current.leaders].map(c=>[c,counts(c)]));
    const ids=new Set([...oldItems.keys(),...newItems.keys(),...[...worn.values()].flatMap(m=>[...m.keys()]),
      ...(current.gifts??[]).filter(g=>g.kind==="item").map(g=>g.value)]);
    const items=[];
    for(const key of ids) {
      const carriers=changes(c=>worn.get(c).get(key)??0);
      const gifts=current.gifts?.filter(g=>g.kind==="item"&&g.value===key);
      const before=stock(opening,oldItems,key),now=stock(current,newItems,key);
      if(carriers.length || gifts?.length || before!==now)
        items.push({key,...reconcile(before,now,carriers,gifts,0)});
    }
    return {byPath,items,unresolved:current.leaders.filter(c=>c.amounts&&!c.costs)};
  }

  // Compare identities, not names or vector order. Squad membership is a set
  // of UIDs, even when every soldier on each side has the same unit type.
  const operation=c=>[c.code,c.destination,c.subject,c.amounts,c.target_province,c.site_slot,c.fort];
  const tactics=c=>[c.stance,c.target,c.x,c.y,c.conserve];
  const groupOrders=g=>g && [g.action,g.target,g.formation,g.x,g.y];
  function compare(a,b) {
    const changes=[];
    function push(group, field, old, value, ref={}) {
      if (!same(old,value)) changes.push({group,field,old,value,...ref});
    }
    const past=new Map(a.leaders.map(c=>[c.uid,c]));
    for (const c of b.leaders) {
      const prev=past.get(c.uid);
      if (!prev) continue;
      const ref={uid:c.uid,p:c.province};
      if (!same(operation(prev),operation(c)))
        push("战略","战略命令",prev,c,ref);
      push("战略","形态",prev.type,c.type,ref);
      push("战略","姓名",prev.name,c.name,ref);
      push("脚本与站位","个人脚本",script(prev),script(c),ref);
      push("脚本与站位","常驻与站位",tactics(prev),tactics(c),ref);
      const old=groupBy(prev.groups,g=>g.slot), now=groupBy(c.groups,g=>g.slot);
      for (const slot of new Set([...old.keys(),...now.keys()])) {
        const x=old.get(slot)?.[0], y=now.get(slot)?.[0];
        if (!same(x?.members,y?.members) || !same(x?.types,y?.types))
          push("编队","小队成员",x,y,{...ref,slot});
        if (x && y) push("脚本与站位","小队命令",groupOrders(x),groupOrders(y),{...ref,slot});
      }
      push("装备与宝石","装备",prev.items,c.items,ref);
      push("装备与宝石","携带",prev.gems,c.gems,ref);
    }
    if (a.lands && b.lands) for (const [key,n] of Object.entries(b.lands)) {
      const v=a.lands[key], p=Number(key);
      if (!v) continue;
      if (v.recruits && n.recruits) {
        push("招募与工程","招募",v.recruits,n.recruits,{p});
        // The other queue exposes counts only. A masked province does not
        // establish a zero queue, so require both rows to be visible.
        push("招募与工程","额外队列记录数",v.extra??[0,0],n.extra??[0,0],{p});
      }
      if (v.pd!=null && n.pd!=null) push("招募与工程","省防",v.pd,n.pd,{p});
      push("招募与工程","在建城堡",[v.build,v.progress],[n.build,n.progress],{p});
      for (const [key,title] of [["lab","实验室"],["temple","神庙"]])
        if (v[key]!=null && n[key]!=null) push("招募与工程",title,v[key],n[key],{p});
    }
    if (a.treasury && b.treasury) {
      const x=stock(a), y=stock(b);
      for (const k of Object.keys(resources)) push("国库",resources[k],x[k],y[k]);
      push("国库","库存物品",a.treasury.items,b.treasury.items);
      push("国库","雇佣竞价",a.treasury.bids,b.treasury.bids);
    }
    if (a.gifts && b.gifts) push("国库","待发赠礼",a.gifts,b.gifts);
    if (a.research?.queue && b.research?.queue) push("研究","研究队列",a.research.queue,b.research.queue);
    return changes;
  }
  // Keep one *distinct* previous read, scoped to the open observer object.
  // Missing or stale files never reappear as the current data.
  function remember(history, report) {
    if (!report.current || history?.latest.version===report.version) return history;
    return {latest:{version:report.version,view:report.current,at:Date.now()},
      previous:history?.latest.view,previousVersion:history?.latest.version,previousTime:history?.latest.at};
  }
  return {resources,engineering,sum,loose,script,order,groupBy,overview,battleGroups,budget,goldChanges,movements,compare,remember};
})();

if (typeof module !== "undefined") module.exports = globalThis.OrderLedger;
