"use strict";

// This editor contributes a normal, filterable source to either army. Keep
// group IDs when a template branches. Individual identity is group + ordinal.
const CustomUnits = (() => {
  const stances = {0:"默认",1:"攻击",2:"射击",3:"飞行攻击",4:"护卫指挥官",5:"持续施法",6:"等待后攻击",
    7:"撤退",9:"射击并保持距离",10:"留在后方",11:"等待后射击",13:"前进施法"};
  const targets = {0:"默认",1:"指挥官",2:"弓箭手",3:"骑兵",4:"飞行单位",5:"最近敌军",7:"法师",8:"巨兽",9:"后排"};
  const heroes = {0:"无"};
  ["怪力","卓越武艺","闪电反射","钢铁意志","英勇","坚不可摧","强韧","迅捷","精准","耐力","异常肥胖","非凡敏捷"]
    .forEach((name,i)=>heroes[1+i]=name);
  ["威严","战吼","统御亡灵","研究专才","第三只眼","愚钝","残酷","收割灵魂","快速施法","巨魔之血","传说狂战士",
    "幸运","巨人之血","巨灵之血","穴居人之血","鱼人之血"].forEach((name,i)=>heroes[100+i]=name);
  const references = (picks,info,kept=(p,u)=>!p.excluded.includes(u.key)) => picks.filter(p=>p.kind !== "custom").flatMap(p=>
    p.units.filter(u=>u.commander && u.uid != null && kept(p,u)).map(u=>({
      label:"T"+p.turn+" 省 "+p.province+" · "+u.commander+" #"+u.uid,
      free:u.free_slots??[],
      ref:{kind:p.kind,province:p.province,seed:p.seed??null,phase:p.phase??"before",digest:info(p).turn_hash,uid:u.uid,type:u.id}
    })));
  function available(side, known) {
    const god=armies[side].pretender.selected;
    return references(selections[side],pickInfo,(p,u)=>{
      if(Strategy.sameGod(u,god)) return p.sourceId===turns[side].id && p.kind!=="battle";
      const group=known.get(Strategy.identity(u));
      return group?.winner===p && !group.excluded;
    });
  }
  const sameRef = (a,b) => a && b && Object.keys(a).length === Object.keys(b).length &&
    Object.keys(a).every(k=>Object.hasOwn(b,k) && a[k]===b[k]);
  // Mirror custom_units.attach while filters are still local to the dialog.
  function assignments(groups, units, captains) {
    const leaders=new Map(), soldiers=new Set(), links=new Map();
    for(const u of units) {
      if(!u.commander) {soldiers.add(u.custom_group);continue;}
      if(!leaders.has(u.custom_group)) leaders.set(u.custom_group,[]);
      leaders.get(u.custom_group).push({key:u.key,label:u.commander,free:[0,1,2,3,4]});
    }
    const external=captains.map(c=>({...c,free:[...c.free]}));
    for(const g of groups) {
      if(!soldiers.has(g.id)) continue;
      const candidates=g.captain ? external.filter(c=>sameRef(c.ref,g.captain)) : leaders.get(g.leader)??[];
      if(g.captain && candidates.length!==1) continue;
      for(const leader of candidates) {
        const slot=leader.free.findIndex(i=>g.stance===4 ? i===0 : i!==0);
        if(slot<0) continue;
        links.set(g.id,{key:leader.key,label:leader.label,slot:leader.free.splice(slot,1)[0]+1});
        break;
      }
    }
    return links;
  }
  function prophetPaths(paths) {
    const levels=paths?.length ? [...paths] : Array(10).fill(0);
    levels[9]=Math.max(3,levels[9]);
    return levels;
  }
  function fresh(groups, commander, base) {
    let id;
    do id = crypto.getRandomValues(new Uint32Array(1))[0] & 0x7fffffff;
    while (!id || groups.some(g=>g.id === id));
    if (base) return {...structuredClone(base),id,prophet:false};
    return {id,commander,count:1,type:commander ? 34 : 38};
  }
  function template(data) {
    if (data?.format !== "Dom6Tester-custom-1" || !Array.isArray(data.groups) || !data.groups.length ||
        data.groups.length > 512 || !data.groups.every(g=>g && typeof g.commander === "boolean" &&
          Number.isInteger(g.id) && g.id > 0 && Number.isInteger(g.type)))
      throw Error("请选择有效的自建军模板");
    return data.groups;
  }
  async function open(side) {
    const panel=armies[side], picks=selections[side], original=picks.find(p=>p.kind==="custom");
    const source=original ? pickInfo(original) : turns[side], nation=Number(panel.nation.value);
    if (!source || !panel.nation.value) throw Error("请先选择国家");
    const active=()=>picks===selections[side] && nation===Number(panel.nation.value) &&
      (original ? picks.includes(original) && pickInfo(original)===source : turns[side]===source);
    status("正在读取本局兵种和装备…");
    const catalog=await api("custom-catalog",null,{id:source.id});
    if (!active()) return;
    status("");
    const units=new Map(catalog.units.map(u=>[u[0],u]));
    const gear=new Map(source.catalog.map(i=>[i.id,i]));
    const captains=available(side,rosterSelection(picks).known);
    const box=element("dialog"), title=element("h2",panel.label+"自建军 · "+source.nations[nation]+" · T"+source.turn);
    box.className="custom-army";
    box.setAttribute("aria-label",title.textContent);
    const body=element("div"), sidebar=element("aside"), list=element("div"), detail=element("section");
    const notice=element("div"), footer=element("footer"), total=element("strong");
    notice.className="custom-notice"; notice.role="status";
    body.className="custom-body"; list.className="custom-list";
    body.append(sidebar,detail);
    box.append(title,body,notice,footer);
    let groups=structuredClone(original?.groups ?? []), current=groups[0], busy=false;
    function button(parent,text,action) {
      const b=element("button",text);
      b.type="button";
      b.onclick=async()=>{
        if (busy) return;
        notice.textContent="";
        try { await action(); } catch(e) { notice.textContent=e.message; }
      };
      parent.append(b);
      return b;
    }
    function groupName(g) {
      return (groups.indexOf(g)+1)+". "+(g.commander?"将":"兵")+" · "+(g.name||units.get(g.type)?.[1]||"#"+g.type)+" × "+(g.count??1);
    }
    function refresh() {
      list.replaceChildren();
      total.textContent=groups.length+" 组 · "+groups.reduce((s,g)=>s+(g.count??1),0)+" 人";
      for (const g of groups) {
        const b=button(list,groupName(g),()=>edit(g));
        b.setAttribute("aria-pressed",g===current);
        if (g.leader || g.captain) {
          const leader=groups.find(x=>x.commander && x.id===g.leader);
          b.append(element("small","↳ "+(leader?groupName(leader):captains.find(c=>sameRef(c.ref,g.captain))?.label??"带队人未选")));
        }
      }
    }
    function add(commander,base) {
      const group=fresh(groups,commander,base);
      if (!base && !commander)
        group.leader=(current?.commander ? current : groups.find(g=>g.commander))?.id??0;
      groups.push(group); edit(group);
      list.lastElementChild?.scrollIntoView({block:"nearest"});
    }
    const actions=element("div");
    button(actions,"＋ 指挥官",()=>add(true));
    button(actions,"＋ 士兵",()=>add(false));
    sidebar.append(total,actions,list,element("small","同组采用同一配置。单人设为 1，或复制本组后调整。可在主界面继续筛选个人和修改装备。"));
    function line(parent=detail) {
      const row=element("div");
      row.className="custom-line"; parent.append(row); return row;
    }
    function field(row,text,node) {
      const label=element("label",text);
      label.append(node); row.append(label); return node;
    }
    function number(row,text,obj,key,min,max,defaultValue=0) {
      const input=field(row,text,element("input"));
      Object.assign(input,{type:"number",min,max,value:obj[key]??defaultValue});
      input.oninput=()=>{
        obj[key]=input.valueAsNumber;
        if(key==="count") refresh();
      };
      return input;
    }
    function select(row,text,values,value,change) {
      const input=field(row,text,element("select"));
      options(input,values);
      input.value=String(value??0);
      input.onchange=()=>change(input.value);
      return input;
    }
    function check(row,text,value,change) {
      const input=field(row,text,element("input"));
      input.type="checkbox"; input.checked=!!value;
      input.onchange=()=>change(input.checked);
      return input;
    }
    function vector(g,key,label,defaults,max) {
      const row=line();
      row.classList.add("custom-vector");
      row.append(element("b",label));
      const values=g[key]??[...defaults];
      for(let i=0;i<defaults.length;i++){
        const input=number(row,"FAWESDNGBH"[i],values,i,0,max);
        input.addEventListener("input",()=>g[key]=values);
      }
    }
    function edit(g) {
      current=g; refresh(); detail.replaceChildren(); detail.scrollTop=0;
      if (!g) {detail.append(element("p","先添加指挥官或士兵，也可导入模板。"));return;}
      let row=line();
      row.append(element("strong",g.commander?"指挥官":"士兵"));
      button(row,"复制本组",()=>add(g.commander,g));
      button(row,"移除本组",()=>{
        groups=groups.filter(x=>x!==g); edit(groups[0]);
      });
      const u=units.get(g.type);
      row=line();
      const query=field(row,"名称或编号",element("input"));
      query.type="search"; query.placeholder="输入英文名或 ID";
      const types=field(row,"本局兵种",element("select"));
      types.className="custom-type";
      function search() {
        const q=query.value.trim().replace(/^#/,"").toLowerCase();
        const choices=catalog.units.filter(([id,name])=>!q||String(id).startsWith(q)||name.toLowerCase().includes(q));
        choices.sort((a,b)=>Number(String(b[0])===q)-Number(String(a[0])===q));
        const shown=choices.slice(0,120);
        if (!q && u && !shown.includes(u)) shown.unshift(u);
        options(types,shown.map(u=>[u[0],"#"+u[0]+" "+u[1]+(u[7]?" · Mod":"")]),q?choices.length+" 种匹配，点击选择":"选择兵种");
        if (!q && u) types.value=g.type;
      }
      query.oninput=search; search();
      types.onchange=()=>{
        if (!types.value) return;
        g.type=Number(types.value);
        delete g.hp; delete g.paths; delete g.barding;
        if(g.prophet) g.paths=prophetPaths(units.get(g.type)[4]);
        edit(g);
      };
      number(row,"人数",g,"count",1,g.commander?256:10000,1);
      if (!u) {detail.append(element("p","当前模组没有该兵种，请更换。"));return;}
      row=line();
      if (g.commander) {
        const name=field(row,"姓名",element("input"));
        name.value=g.name??""; name.placeholder=u[1]; name.oninput=()=>{g.name=name.value;refresh();};
      }
      number(row,"当前生命",g,"hp",1,32767,u[2]);
      number(row,"经验",g,"xp",0,32767);
      if(u[3]) select(row,"马铠 · 坐骑 #"+u[3],[[0,"无"],...source.catalog.filter(i=>i.type==="barding")
        .map(i=>[i.id,i.name])],g.barding,v=>g.barding=Number(v));
      if (u[5]) detail.append(element("small","唯一单位，请保持人数为 1。"));
      if (u[6]) detail.append(element("small","按普通单位加入。若需本局神明，请使用独立的神明选择。"));
      const wounds=element("details");
      const summary=element("summary");
      const displayWounds=()=>summary.textContent="伤病与状态 · "+(g.wounds?.map(bit=>catalog.conditions[bit]).join("、")||"无");
      displayWounds(); wounds.append(summary); detail.append(wounds);
      row=line(wounds);
      for(const [key,name] of Object.entries(catalog.conditions)) {
        const bit=Number(key);
        check(row,name,g.wounds?.includes(bit),yes=>{
          const set=new Set(g.wounds);
          if(yes) set.add(bit); else set.delete(bit);
          g.wounds=[...set]; displayWounds();
        });
      }
      row=line();
      if(!g.commander) {
        const leaders=groups.filter(x=>x.commander);
        const entries=[["","不编队"],...leaders.map(x=>["g"+x.id,groupName(x)]),
          ...captains.map((c,i)=>["r"+i,c.label])];
        const ref=g.captain ? "r"+captains.findIndex(c=>sameRef(c.ref,g.captain)) : g.leader ? "g"+g.leader : "";
        if(!entries.some(([id])=>id===ref)) entries.push([ref,"原指挥官未选 · 按未编队处理"]);
        const leaderSelect=select(row,"带队指挥官",entries,ref,v=>{
          delete g.captain; delete g.leader;
          if(v.startsWith("g")) g.leader=Number(v.slice(1));
          if(v.startsWith("r")) g.captain=captains[Number(v.slice(1))].ref;
          edit(g);
        });
        if(ref==="r-1") leaderSelect.selectedOptions[0].disabled=true;
        detail.append(element("small","同组取首位入选指挥官。无空位或带队人未入选将按未编队处理。未编队的进攻士兵可能留守。"));
      }
      if (!g.leader && !g.captain)
        check(row,"联合解围时从堡内突围",g.inside,v=>g.inside=v);
      if (g.commander || g.leader || g.captain) {
        row=line();
        number(row,"横坐标",g,"x",-15,15); number(row,"纵坐标",g,"y",-15,15);
        select(row,"战斗命令",Object.entries(stances).filter(([v])=>g.commander?v!=="4":!["5","13"].includes(v)),
          g.stance,v=>g.stance=Number(v));
        select(row,"攻击目标",Object.entries(targets),g.target,v=>g.target=Number(v));
      }
      if(!g.commander) return;
      row=line();
      select(row,"英雄能力",Object.entries(heroes),g.hero,v=>g.hero=Number(v));
      number(row,"强度",g,"strength",1,65535,100);
      if(nation) check(row,"先知",g.prophet,v=>{
        g.prophet=v;
        if(v) g.paths=prophetPaths(g.paths??u[4]);
        edit(g);
      });
      check(row,"节省宝石",g.conservative,v=>g.conservative=v);
      vector(g,"paths","道系",u[4].length ? u[4] : Array(10).fill(0),15);
      vector(g,"gems","宝石",Array(9).fill(0),255);
      if(side==="enemy") detail.append(element("small","填写具体宝石数后优先使用本组设置，未改动的组跟随敌方宝石假设。"));
      row=line();
      const items=field(row,"装备",element("select"));
      options(items,source.catalog.filter(i=>!i.unsupported).map(i=>[i.id,"#"+i.id+" "+i.name]),"选择装备");
      button(row,"添加",()=>{if(items.value){(g.items??=[]).push(Number(items.value));edit(g);}});
      if (g.items?.length) {
        row=line();
        g.items.forEach((id,i)=>button(row,(gear.get(id)?.name??"#"+id)+" ×",()=>{g.items.splice(i,1);edit(g);}));
      }
      row=line();
      const orders=g.orders??[];
      const actions={"-1":"空","-2":"变形","-3":"等待","-4":"射击","-5":"攻击","-6":"飞行攻击","0":"施法",...catalog.spells};
      const datalist=element("datalist"); datalist.id="custom-spell-list";
      for(const [code,name] of Object.entries(actions)) datalist.append(new Option(name,code));
      detail.append(datalist);
      for (let i=0;i<5;i++) {
        const input=field(row,"第 "+(i+1)+" 轮",element("input"));
        input.setAttribute("list",datalist.id);
        input.value=orders[i]??-1;
        const text=element("small",actions[input.value]); input.parentElement.append(text);
        input.oninput=()=>{
          while(orders.length<=i) orders.push(-1);
          orders[i]=input.value===""?-1:Number(input.value);
          g.orders=orders; text.textContent=actions[orders[i]]??"未知法术";
        };
      }
      detail.append(element("small","脚本可按编号或英文名查找。空栏 -1，施法 0，等待 -3。施法条件、特殊能力和装备效果以实际战斗为准。"));
    }
    const file=element("input");
    file.type="file"; file.accept=".json"; file.hidden=true; footer.append(file);
    file.onchange=async()=>{
      try {
        if(!file.files.length) return;
        if(file.files[0].size>2000000) throw Error("模板过大");
        const next=template(JSON.parse(await file.files[0].text()));
        await prepare(next);
        groups=next; edit(groups[0]);
        notice.textContent="已载入草稿。确认本局的兵种、模组、装备和带队人后应用。";
      } catch(e){notice.textContent=e.message;}
      finally {file.value="";}
    };
    async function prepare(groups) {
      const pick={kind:"custom",title:"自建军",province:0,phase:"before",copy:"custom",sourceId:source.id,
        turn:source.turn,nation,groups,excluded:[]};
      const {units,rosterHash}=await api("roster",null,{id:source.id,side,pick,primaryId:turns[side].id});
      return {...pick,units,rosterHash,with_orders:false};
    }
    button(footer,"导入模板",()=>file.click());
    button(footer,"导出模板",async()=>{
      const saved=structuredClone(groups);
      await prepare(saved);
      const data=JSON.stringify({format:"Dom6Tester-custom-1",groups:saved},null,2);
      const url=URL.createObjectURL(new Blob([data],{type:"application/json"}));
      const link=element("a"); link.href=url; link.download="Dom6Tester-army-"+nation+".json"; link.click();
      setTimeout(()=>URL.revokeObjectURL(url),30000);
      notice.textContent="模板保留各组和带队人。个人筛选与装备调整请用完整方案保存。";
    });
    button(footer,"取消",()=>box.close());
    button(footer,"应用自建军",async()=>{
      busy=true;
      try {
        const pick=await prepare(structuredClone(groups));
        if(!active() || !box.open) return;
        const reset=original ? Workbench.keepChanges(original,pick) : 0;
        if(original) picks.splice(picks.indexOf(original),1,pick); else picks.push(pick);
        box.close(); refreshArmies();
        status("已加入自建军 · "+pick.units.length+" 人"+(reset?" · 原装备调整已重置 "+reset+" 人":""));
      } finally {busy=false;}
    }).className="primary";
    box.onclose=()=>box.remove();
    document.body.append(box); box.showModal();
    if (current) edit(current); else add(true);
  }
  return {open, fresh, template, references, sameRef, available, assignments, prophetPaths};
})();
if(typeof module!=="undefined") module.exports=CustomUnits;
