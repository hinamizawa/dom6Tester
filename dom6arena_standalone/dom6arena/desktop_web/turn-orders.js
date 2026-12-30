"use strict";

// A report belongs to one open player turn. Only two distinct successful
// reads survive, in memory. Do not put orders or the ledger into a save.
globalThis.TurnOrders = (() => {
  const L=OrderLedger, toggle=id("show-marches"), button=id("open-ledger"), local=id("province-ledger");
  const dialog=element("dialog"), bar=element("div"), nav=element("div"), summary=element("div");
  const query=element("input"), list=element("div"), notice=element("div"), category=element("select");
  const pages=["调动与留守","指挥官","城堡与工程","招募与国库","查漏","改动","复测"];
  const states={ready:"已配对",stale:"命令不匹配或已过期",missing:"未找到配对命令",
    unreadable:"命令记录未能完整核对",unavailable:"无法读取军令"};
  const visible=()=>source && source===info && side()==="player" && source===turns.player;
  const hash=s=>s?.slice(0,10)||"回合初", label=p=>"#"+p+" "+(source?.provinces[p]?.name||"");
  const unit=k=>report.types[k]||"单位 #"+k;
  const named=(k,name)=>name?name+" #"+k:"#"+k;
  const spell=k=>named(k,report.spells?.[k]);
  const item=k=>named(k,source.catalog?.find(i=>i.id===k)?.name);
  const script=slots=>slots.map(n=>n===-1?"空":n>0?spell(n):"标记 "+n).join(" / ");
  const gear=items=>items.map(([s,k])=>"槽"+(s+1)+" "+item(k)).join(", ")||"无";
  const fortType=k=>named(k,report.forts?.[k]);
  const researchQueue=rows=>rows?.map(key=>schools[key]||key).join(" → ")??"未知";
  const person=c=>(c.name||unit(c.type))+" #"+c.uid;
  const names=rows=>rows.map(c=>person(c)+" ×"+c.count).join("、");
  const types=rows=>rows.map(([k,n])=>unit(k)+" ×"+n).join("、");
  const short=rows=>rows.length?L.sum(rows)+" 人 · "+names(rows):"0";
  const values=obj=>obj==null?"未知":Object.entries(obj).filter(([,n])=>n).map(([k,n])=>(L.resources[k]||k)+" "+n).join(" · ")||"无";
  const pretty=x=>x==null?"未知":typeof x==="string"?x:JSON.stringify(x);
  const recruit=rows=>rows?.map(r=>(r.commander?"将 ":"")+unit(r.type)+" ×"+r.count+" ("+(r.cost??"?")+" 金/人)").join("、")??"未知";
  let source,report,model,history,page=0,serial=0,listing=0,busy=false;
  function action(title,fn) {
    const b=element("button",title);
    b.type="button";
    on(b,"click",async()=>{
      if (busy) return;
      notice.textContent="";
      try { await fn(); }
      catch(e) { notice.textContent=e.message; status(e.message); }
    });
    return b;
  }
  function row(title,lines,buttons=[]) {
    const block=element("article");
    block.append(element("strong",title));
    for(const text of lines) if(text) block.append(element("div",text));
    if (buttons.length) {
      const group=element("div"); group.className="ledger-buttons";
      group.append(...buttons); block.append(group);
    }
    list.append(block);
  }
  function matching(...texts) {
    const q=query.value.trim().toLowerCase(), surface=texts.join(" ").toLowerCase();
    return /^#\d+$/.test(q) ? new RegExp(q+"(?!\\d)").test(surface) : surface.includes(q);
  }
  const jump=p=>action("地图 "+label(p),async()=>{ dialog.close(); await locateProvince(p); });
  function strategic(c) {
    const order=c.order || L.order(c,report.opening.lands?.[c.province],report.nation);
    return [order,c.destination && "→ "+label(c.destination), c.subject!=null && ([11,71].includes(c.code)?item(c.subject):spell(c.subject)),
      c.amounts && "记录量 "+c.amounts.join("/")+(c.costs?" ("+values(c.costs)+")":" (道系未核实)"),
      c.target_province && "目标 "+label(c.target_province),
      c.fort && fortType(c.fort), c.site_slot!=null && "地点槽 "+c.site_slot].filter(Boolean).join(" ");
  }
  function commanders() {
    for(const c of model.leaders) {
      const title=person(c)+" · "+unit(c.type)+" · "+label(c.province)+" · "+strategic(c)+" · "+c.count+" 人";
      const groups=c.groups.map(g=>"小队 "+g.slot+" · "+types(g.types)+" · 站位 "+[g.x,g.y]+
        " · 阵型 "+g.formation+" · 命令 "+g.action+"/"+g.target+" · UID "+g.members.join(", "));
      if ((category.value && category.value!==c.category)|| !matching(title,c.category,script(c.orders),gear(c.items),...groups)) continue;
      row(title,[
        [c.prophet&&"先知",c.mercenary&&"佣兵","道系 "+(Object.entries(c.paths).map(([k,v])=>k+v).join(" ")||"无"),"携带 "+values(c.gems),
          "装备 "+gear(c.items)].filter(Boolean).join(" · "),
        "脚本 "+script(c.orders)+" · 常驻 "+c.stance+"/"+c.target+" · 站位 "+[c.x,c.y]+
          (c.conserve?" · 节省宝石":""),...groups],[jump(c.province),...(c.destination?[jump(c.destination)]:[])]);
    }
  }
  function destinations(s) {
    const buttons=[jump(s.p)];
    if (!report.current) return buttons;
    const castle=source.provinces[s.p]?.fort;
    const labels={field:"按目的地选兵",relief:"解围",breakout:"突围",combined:"联合解围",storm:"强攻"};
    const groups=L.battleGroups(s,castle);
    for(const [mode,rows] of Object.entries(groups)) if(rows.length)
      buttons.push(action(labels[mode]+" · "+L.sum(rows)+" 人",()=>handoff(s.p,rows,mode)));
    if(castle && (s.held || s.siege || groups.field?.length || groups.relief?.length))
      buttons.push(action("围城推演",()=>project(s)));
    return buttons;
  }
  function movement() {
    for (const s of model.places) {
      if(!s.heads && !s.incoming.length) continue;
      const incoming=Array.from(L.groupBy(s.incoming,c=>[c.province,c.code].join("/")).values(),rows=>
        "调入 "+label(rows[0].province)+" · "+rows[0].order+" · "+short(rows));
      const outgoing=s.outgoing.map(c=>person(c)+" ×"+c.count+" "+strategic(c));
      if(!matching(label(s.p),names(s.local),types(s.free),...incoming,...outgoing)) continue;
      row(label(s.p)+" · 原驻 "+s.heads+(report.current?" · 调入 "+L.sum(s.incoming)+" · 调出 "+L.sum(s.outgoing):""),
        report.current?[...incoming,outgoing.length && "调出 "+outgoing.join("、"),
          "留守 "+short(s.staying),s.free.length && "无领队 "+types(s.free),
          s.unknown.length && "待确认 "+short(s.unknown)]:
          ["回合初 "+names(s.local),s.free.length && "无领队 "+types(s.free)],destinations(s));
    }
  }
  function projects() {
    for (const s of model.forts) {
      const fort=source.provinces[s.p]?.fort;
      const title=[label(s.p),fort?.name||s.fort&&"堡型 #"+s.fort,s.siege&&"围城",s.besieged&&"被围",
        s.held&&"我方持有",fort&&Siege.wallLabel(fort)].filter(Boolean).join(" · ");
      const lines=[s.build&&"在建 "+fortType(s.build)+" · 进度 "+(s.progress??"未知"),
        s.changedPD&&"省防 "+s.before.pd+" → "+s.now.pd,s.idle&&"工程未见建设者",
        ...s.local.filter(c=>L.engineering.has(c.code)||c.category==="攻守城").map(c=>person(c)+" · "+strategic(c))];
      if (matching(title,...lines)) row(title,lines,destinations(s));
    }
  }
  function movementRows() {
    const details=L.movements(report);
    if(!details) return;
    const signed=n=>n==null?"未知":(n>0?"+":"")+n;
    const source=report.current.cost_source;
    row("收支核对 · 回合初 → 当前命令",[
      "未解释变化 = 国库变化 + 随身变化 + 待发赠礼 + 已识别申报量。金币只加主队列招募差额，省防估价、工程和竞价未扣除。",
      "仅核对记录，不预测下回合执行。负数表示另有减少，正数表示另有增加。"+" 物品按同类件数核对。",
      source && "道系参考 "+source.source+" "+(source.version??""),
      ...details.unresolved.map(c=>"申报量未归类 · "+person(c)+" · "+strategic(c))]);
    for(const entry of [...details.byPath,...details.items]) {
      const {key,before,now,carried,sent,orders,declared,residual}=entry;
      const title=(orders?L.resources[key]:"物品 "+item(key))+" · 国库 "+(before??"未知")+" → "+(now??"未知");
      const lines=["随身 "+signed(carried)+" · 待发 "+(sent??"未知")+
        (orders?(key==="gold"?" · 招募差额 ":" · 已识别申报 ")+(declared??"未知"):"")+" · 未解释变化 "+signed(residual),
        ...entry.carriers.map(({c,delta})=>person(c)+" · "+label(c.province)+" · 随身 "+signed(delta)),
        ...(entry.gifts??[]).map(g=>"→ 国家 #"+g.recipient+" ×"+(g.kind==="item"?1:g.value)),
        ...(orders??[]).map(c=>person(c)+" · "+strategic(c))];
      if(matching(title,...lines)) row(title,lines);
    }
  }
  function finances() {
    const v=report.current||report.opening,b=L.budget(v),delta=L.goldChanges(report);
    const gifts=v.gifts?.map(g=>(L.resources[g.kind]||"物品 #")+" "+g.value+" → 国家 #"+g.recipient).join("、");
    const stock=v.treasury?.items.map(([k,n])=>item(k)+" ×"+n).join("、");
    const bids=v.treasury?.bids.map(b=>"槽 "+b.slot+" · "+b.gold+" 金 → "+label(b.province)).join("、");
    row("国库 · "+values(b.wallet),["指挥官随身 "+values(b.gems),"库存物品 "+((stock??"未知")||"无"),
      "雇佣竞价 "+((bids??"未知")||"无"),"研究队列 "+(researchQueue(v.research?.queue)||"空"),
      report.current && "可识别待发赠礼 "+((gifts??"未知")||"无"),
      v.lands?"招募主队列已知金额 "+b.value+(b.partial?" (不全)":"")+" · 含回合初已付部分":"招募金额未知",
      report.current&&"相对回合初 · 招募增减 "+(delta.recruit??"未知")+" · 省防估价变化 "+(delta.defence??"未知")+" (按逐级加价估算)"]);
    movementRows();
    for(const s of model.places) {
      const record=report.current?s.now:s.before;
      if(!record || record.owner!==report.nation) continue;
      const desc=recruit(record.recruits)||"主队列空";
      if(matching(label(s.p),desc)) row(label(s.p)+" · 省防 "+(record.pd??"未知"),
        [desc,record.extra&&"另有未计入的队列记录 "+record.extra.join("/")],[jump(s.p)]);
    }
  }
  function review() {
    if(!report.current) return;
    for(const s of model.places) {
      const lines=[s.empty&&"持有城堡的主招募队列为空",s.idle&&"在建工程未见建设者",
        s.free.length&&"未分配士兵 "+types(s.free),
        ...s.local.filter(c=>["待确认","防守","隐匿与等待"].includes(c.category)).map(c=>person(c)+" · "+strategic(c))].filter(Boolean);
      if(lines.length&&matching(label(s.p),...lines)) row(label(s.p),lines,[jump(s.p)]);
    }
  }
  function differences() {
    if(!report.current) return;
    const previous=category.value==="previous", old=previous?history.previous:report.opening;
    if(!old) return;
    for(const change of L.compare(old,report.current)) {
      const {group,field,p,uid,slot}=change;
      function fmt(x) {
        if (field==="战略命令") return strategic(x);
        if (field==="招募") return recruit(x)||"空";
        if (field==="个人脚本") return script(x);
        if (field==="装备") return gear(x);
        if (field==="研究队列") return researchQueue(x);
        if (field==="小队成员") return x?types(x.types)+" · UID "+x.members.join(", "):"空";
        return pretty(x);
      }
      const title=[group,p&&label(p),uid!=null&&person(model.byId.get(uid)),slot!=null&&"小队 "+slot,field].filter(Boolean).join(" · ");
      const line=fmt(change.old)+" → "+fmt(change.value);
      if(matching(title,line)) row(title,[line],p?[jump(p)]:[]);
    }
  }
  async function retests(n) {
    if(!report.current) return;
    list.append(element("p","正在核对测试目录…"));
    const data=await api("tests");
    if(n!==listing) return;
    list.replaceChildren();
    for(const entry of data.entries) {
      const ref=entry.order_source;
      if(ref?.turn!==source.turn_hash||ref.orders===report.version||(!ref.god&&!ref.provinces.length)) continue;
      const line=[entry.game,entry.batch,hash(ref.orders),...ref.provinces.map(label),ref.god&&"神明"].filter(Boolean).join(" · ");
      if(matching(line)) row(line,[],[action("核对复测",async()=>{ dialog.close(); await Retest.open([entry.batch],testLibrary.refresh); })]);
    }
    if(data.warnings?.length) list.append(element("p",data.warnings.join(" · ")));
  }
  async function draw() {
    const n=++listing;
    if(!dialog.open) return;
    list.replaceChildren();
    list.scrollTop=0;
    for(const [i,b] of [...nav.children].entries()) b.setAttribute("aria-pressed",String(page===i));
    reload.disabled=sync.disabled=!!source?.archive||busy||refreshingOrders;
    category.hidden=![1,5].includes(page);
    if(!model) {
      summary.textContent=report?.reason||"正在读取回合和军令…";
      return;
    }
    const active=report.current||report.opening;
    summary.textContent=["T"+source.turn,source.filename,".trn "+hash(source.turn_hash),
      source.archive?"存档只读":states[report.status],report.current?".2h "+hash(report.version):"仅回合初, 无当前行军",
      active.heads+" 人",model.leaders.length+" 将",model.routes.length+" 条路线",model.unassigned+" 人无领队",
      ...new Set([...report.opening.warnings,...active.warnings])].join(" · ");
    if (!source.archive) {
      const versions=new Set([...orderPicks(),armies.player.pretender.selected].filter(Boolean).map(p=>rosterVersions.get(p)));
      if ([...versions].some(v=>v!==(report.version || null))) {
        const prior=[...versions].map(v=>v===undefined?"待核对":hash(v)).join(" / ");
        summary.append(element("strong"," · 已选部队 "+prior+"，命令页 "+hash(report.version)+"。请按需同步参战部队。"));
      }
    }
    if(page===1) options(category,[...model.categories].map(([k,v])=>[k,k+" "+v.length]),"全部命令");
    if(page===5) options(category,[["opening","与回合初比"],...(history?.previous?[["previous","与上次不同的命令比 · "+hash(history.previousVersion)]]:[])]);
    if(category.dataset.page===String(page)&&[...category.options].some(o=>o.value===category.dataset.chosen))
      category.value=category.dataset.chosen;
    const advice=["红色移动 · 白色虚线潜行 · 青色移动后巡逻。按目的地选兵不含潜行调入, 不代表实际交战。",
      "法术名称按基础资料显示，Mod 以编号为准。无法核实道系时保留原始数量。","工程与城墙按已知记录显示。推演假定援军到达。",
      "未解读的队列和资源用途不作零处理。","以下仅供复核, 防守和留空可能是有意安排。",
      "按身份比较。未读到的表不参与比较。","列出同一回合中使用不同军令版本的候选测试。复测前核对实际差异。"];
    notice.textContent=page>=4&&!report.current?"需要配对的当前命令。":advice[page];
    try { await [movement,commanders,projects,finances,review,differences,retests][page](n); }
    catch(error) { if(n===listing) notice.textContent=error.message; }
    if(n===listing&&!list.childElementCount) list.append(element("p","没有匹配的记录。"));
  }
  function open(p) {
    if(!visible()) return;
    page=0; query.value=p?"#"+p:"";
    if(!dialog.open) dialog.showModal();
    draw();
  }
  function refreshProvince() {
    chooser.refresh();
    button.disabled=!visible();
    local.hidden=!visible()||!province||!model;
    toggle.disabled=!visible()||!report?.current;
    if(!local.hidden) {
      const s=model.place(province);
      local.textContent=report.current?"本省军令 · 入 "+L.sum(s.incoming)+" · 出 "+L.sum(s.outgoing)+" · 留 "+L.sum(s.staying):"本省回合初";
    }
  }
  function redraw() { refreshProvince(); draw(); if(plane) render(); }
  function invalidate(primary) {
    if(source!==primary) return;
    ++serial;
    report=model=null;
    if(id("formation-dialog").open) id("formation-dialog").close();
    redraw();
  }
  function apply(primary,data) {
    if (primary!==source) return;
    ++serial;
    report=data||{reason:"请刷新军令"};
    history=L.remember(history,report);
    model=report.opening?L.overview(report):null;
    redraw();
  }
  function finish(primary) {
    if(primary===source&&!report) apply(primary,{reason:"刷新未完成, 请检查选兵并重新刷新。"});
    else if(primary===source) draw();
  }
  function hasChanged(primary,digest,stale) {
    return primary===source && (report?.version!==digest || (report?.status==="stale")!==!!stale);
  }
  async function switchView() {
    if(source!==turns.player) {
      ++serial; history=report=model=null;
      source=turns.player;
    }
    refreshProvince();
    if(!visible()) {
      if(dialog.open) dialog.close();
      return;
    }
    if(report) return;
    const token=++serial;
    try {
      const data=await api("turn-orders",null,{id:source.id});
      if(serial===token) apply(source,data);
    } catch(error) {
      if(serial===token) apply(source,{reason:error.message});
    }
  }
  function check(version,primary,data) {
    if(!visible() || source!==primary || version!==report?.version) throw Error("回合或军令视图已经切换。");
    if(!data?.current || data.version!==version) {
      invalidate(primary);
      finish(primary);
      throw Error("军令已变化, 请刷新后重新选择。");
    }
  }
  async function project(s) {
    const primary=source, version=report.version;
    const data=await api("turn-orders",null,{id:primary.id,province:s.p});
    check(version,primary,data);
    if(!data.projection) throw Error("未能核对推演部队。");
    await locateProvince(s.p);
    check(version,primary,data);
    if(province!==s.p) return;
    dialog.close();
    await Siege.open({ledgerGroups:data.projection,source:primary,province:s.p,role:s.held?"repair":"attack"});
  }
  // An explicit destination is a new filter, applied atomically to all of
  // its origins. Normal refresh uses Strategy.reconcile and keeps user edits.
  async function handoff(p,rows,mode) {
    if(running||refreshingOrders||addingPick) throw Error("请等待当前操作完成。");
    const primary=source,version=report.version, old=selections.player, prior=orderPicks();
    const other=old.filter(pick=>!prior.includes(pick)),panel=armies.player;
    if (other.some(pick=>pick.nation!==primary.nation) ||
        (panel.pretender.selected && Number(panel.nation.value)!==primary.nation))
      throw Error("请先核对其他来源的参战国家。");
    if(old.length && !confirm("用目标 #"+p+" 的军令重选我方当前主回合部队和筛选? 其他来源及独立选择的神明保留, 请另行核对。")) return;
    const byOrigin=L.groupBy(rows,c=>c.province);
    const picks=[...byOrigin.keys()].map(province=>({kind:"own",copy:"own",province,phase:"before",
      nation:primary.nation,title:"现有军队 · 目标 #"+p,sourceId:primary.id,turn:primary.turn,excluded:[]}));
    busy=true;
    try {
      const data=await api("refresh-orders",null,{id:primary.id,picks,ledger:true});
      check(version,primary,data.ledger);
      let reset=0;
      for(const [i,pick] of picks.entries()) {
        const group=data.groups[i], wanted=new Set();
        for(const c of byOrigin.get(pick.province)) {
          wanted.add(c.uid);
          for(const g of c.groups) for(const uid of g.members) wanted.add(uid);
        }
        if(group.province!==pick.province) throw Error("来源省份不符。");
        const excluded=group.units.filter(u=>!wanted.delete(u.uid)).map(u=>u.key);
        if(wanted.size) throw Error("名单有未能核对的身份, 保留原选择。");
        Object.assign(pick,group,{excluded,with_orders:true});
        rosterVersions.set(pick, version);
        const existing=prior.find(x=>x.province===pick.province);
        if(existing) {
          const result=Strategy.refreshAdjustments(existing,group.units);
          if(result.adjustments.length) pick.adjustments=result.adjustments;
          reset+=result.reset;
        }
      }
      await locateProvince(p);
      check(version,primary,data.ledger);
      if(!dialog.open||p!==province||old!==selections.player||running||refreshingOrders||addingPick) return;
      if(panel.nation.value!==String(primary.nation)) {
        updateNationList("player",primary.nation);
        fillResearch(panel);
      }
      reset+=panel.pretender.updateOrders(data.god,data.reason);
      if (data.god) rosterVersions.set(data.god, version);
      selections.player=[...other,...picks];
      reset+=pruneAdjustments(selections.player,panel.pretender.selected,false)||0;
      id("attacker").value="player";
      const land=source.provinces[p];
      if(mode==="field") {
        FortBattle.restore(null);
        if(land) Workbench.fortField(land,"军令 · 目标 #"+p);
      } else {
        FortBattle.restore({mode,type:land.fort.id,wall:land.fort.wall,inside:[p]});
        FortBattle.fromMap(mode==="storm");
      }
      refreshArmies();
      dialog.close();
      status("目标 #"+p+" · 已选 "+L.sum(rows)+" 人 · 请核对敌军、战场、其他来源和神明。"+
        (reset?"已撤销 "+reset+" 处失效换装。":""));
    } finally { busy=false; }
  }
  function drawMap(ctx,map,camera,w,h) {
    Marches.draw(ctx,map,camera,w,h,visible()&&toggle.checked?model?.routes:null,province);
  }
  function hit(x,y) {
    return visible()&&toggle.checked&&report?.current&&Marches.hit(x,y);
  }
  function tooltip(x,y,tip) {
    const r=hit(x,y);
    if(!r) return false;
    delete tip.dataset.province;
    tip.replaceChildren(element("strong",label(r.origin)+" → "+label(r.destination)),
      element("div",Marches.kinds[r.code]+" · "+short(r.leaders)),element("div","点击查看行军和目的地军令"));
    tip.hidden=false;
    tip.style.left=Math.max(4,Math.min(x+14,canvas.clientWidth-tip.offsetWidth-5))+"px";
    tip.style.top=Math.max(4,Math.min(y+14,canvas.clientHeight-tip.offsetHeight-5))+"px";
    return true;
  }
  function selectRoute(x,y) {
    const r=hit(x,y);
    if(!r) return false;
    mapTip.hidden=true; chooser.show(r); return true;
  }
  const chooser=Marches.chooser({label,unit,person,open,action,
    current:()=>visible() && !source.archive && report?.current ? model?.routes : null});
  local.after(chooser.button);
  const sync=action("同步参战部队",refreshOrders);
  const reload=action("仅重读 .2h",async()=>{
    if (!visible() || source.archive || busy || refreshingOrders) return;
    const primary=source, token=++serial;
    const data=await api("turn-orders",null,{id:primary.id});
    if (serial!==token || source!==primary) return;
    apply(primary,data);
    status("已重读命令和行军路线，参战部队未改动。");
  });
  reload.title="只更新命令和地图箭头，保留已选部队、编队、脚本和换装";
  sync.title="按当前命令重新核对编队、脚本、装备和神明";
  dialog.id="orders-ledger"; dialog.setAttribute("aria-label","回合命令");
  query.type="search";query.placeholder="搜省号、地名、姓名或命令";query.setAttribute("aria-label",query.placeholder);
  category.setAttribute("aria-label","筛选命令或选择比较基准");
  bar.append(element("h2","回合命令"),query,category,reload,sync,action("关闭",()=>dialog.close()));
  for(const [i,name] of pages.entries()) nav.append(action(name,()=>{ page=i; draw(); }));
  bar.className=nav.className="ledger-buttons";
  list.className="ledger-list"; notice.className="hint"; notice.setAttribute("role","status");
  dialog.append(bar,summary,nav,notice,list);
  document.body.append(dialog);
  on(button,"click",()=>open());
  on(local,"click",()=>open(province));
  on(query,"input",draw);
  on(category,"change",()=>{
    category.dataset.page=page; category.dataset.chosen=category.value; draw();
  });
  on(toggle,"change",render);
  return {switchView,invalidate,apply,finish,hasChanged,refreshProvince,drawMap,tooltip,selectRoute,
    defaults:settings=>{toggle.checked=settings.march_arrows!==false;}};
})();
