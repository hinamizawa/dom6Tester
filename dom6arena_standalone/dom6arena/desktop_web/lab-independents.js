// Standalone deployment from the same vanilla templates as 独立军谱. See GUIDE-SOURCES.md.
"use strict";

((R,S)=>{
  const terrain={plains:0,forest:128,swamp:32,mountains:16,highland:16,waste:64,farm:256,sea:4};
  const labels=["player","enemy"];
  const title=(data,c)=>(data.names[c.base.row.pool]||"额外守军")+" · "+S.key(c);
  const unit=(data,id)=>(data.units[id]||"未知兵种")+" #"+id;
  const report={units:[]};
  const rank=(data,settings)=>S.rank(data,{scout_report:report},settings);
  const preset=(c,settings,mode)=>S.draft(c,settings,report,mode);
  const zeros=n=>Array(n).fill(0);
  const fixed=g=>(g.gear||[]).filter(v=>Array.isArray(v)&&v[1]===100).map(v=>v[0]);

  // Scout drafts can mix types in a single line. Each D6Arena1 squad must
  // have one type, and each commander can take at most five squads.
  function compose(source,index,c,draft) {
    if(source.format!=="D6Arena1"||![0,1].includes(index))throw Error("请选择自建战场中的一方.");
    const error=S.validate(draft),size=S.counts(draft);
    if(error)throw Error(error);
    if(!size.leaders||size.leaders>40||size.troops>1000)throw Error("每方需要 1–40 将, 最多 1,000 兵. 可修改兵数或改用偏少档.");
    const plan=structuredClone(source),side=plan.sides[index],warnings=new Set(),awards=[];
    const key=()=>crypto.randomUUID();
    for(const leader of plan.sides[1-index].leaders)
      for(const u of [leader,...leader.squads])u.key??=key();
    const rows=new Map(S.rows(c).map(r=>[r.id,r]));
    const leaders=[],ordinary=[];
    for(const g of draft.groups) {
      if(!g.count)continue;
      const model=rows.get(g.row).groups[g.index],gear=fixed(model);
      if(rows.get(g.row).mages||model.troops?.some(t=>typeof t[1]==="string"))
        warnings.add("随机兵种和法师按预设样本展开.");
      for(let copy=0;copy<g.count;copy++) {
        const n=leaders.length;
        const pos=[-6-3*Math.floor(n/11),Math.round(24*((n%11+1)/(Math.min(size.leaders,11)+1)-.5))];
        const leader={key:key(),id:g.id,pos,script:Array(5).fill(65535),final:0,target:0,
          paths:null,gems:zeros(9),gear:zeros(23),squads:[]};
        leaders.push(leader);
        if(gear.length)awards.push({leader,gear});
        for(const t of g.troops) {
          const count=Math.floor(t.count/g.count)+(copy<t.count%g.count?1:0);
          if(!count)continue;
          const role=model.troops[t.line][0];
          if(role==="g") {
            if(count>5||leader.squads.length)throw Error("每名将领最多一支护卫队, 每队最多 5 人.");
            leader.squads.push({key:key(),id:t.id,count,pos:[...pos],order:4,target:0,formation:0});
          } else {
            if(role==="x")warnings.add("合队中的不同兵种分队部署.");
            for(let left=count;left>0;left-=250)
              ordinary.push({leader,id:t.id,count:Math.min(left,250)});
          }
        }
      }
    }
    const overflow=[];
    function deploy(leader,{id,count}) {
      const slot=leader.squads.length;
      leader.squads.push({key:key(),id,count,pos:[2+slot*2,leader.pos[1]],order:0,target:0,formation:0});
    }
    for(const t of ordinary) {
      if(t.leader.squads.length<5)deploy(t.leader,t);
      else overflow.push(t);
    }
    for(const t of overflow) {
      const other=leaders.find(l=>l.id===t.leader.id&&l.squads.length<5);
      if(!other)throw Error("拆分后每将超过 5 队. 请减少兵数或兵种.");
      deploy(other,t);
      warnings.add("混编部队已按兵种拆队, 超出 5 队的部分交给同型将领.");
    }
    if(plan.independent&&plan.independent!==labels[index])warnings.add("另一方恢复为原占位国家参战.");
    if(side.pretenderPaths||side.divine!=null||side.blesses?.length)warnings.add("已清除本方伪神、神术和祝福设置.");
    if(plan.fort||plan.pd)warnings.add("保留原要塞和省防设置, 请核对实际参战方.");
    if(plan.mods?.length)warnings.add("按原版编号生成, 模组可能改变单位属性.");
    if((terrain[plan.terrain]===4)!==R.sea.includes(draft.options.terrain))
      warnings.add("守军模板和战场的水陆条件不同, 请检查生存能力.");
    delete side.pretenderPaths;
    delete side.divine;
    delete side.blesses;
    side.research=Array(7).fill(8);
    side.leaders=leaders;
    plan.independent=labels[index];
    warnings.add("保留占位国家, 七系科研设为 8. 自然道系, 无预设宝石、随机装备或地点效果.");
    return {plan,awards,warnings};
  }

  // Consult the editor's mod-aware catalogue and slot rules. Leave unavailable
  // and unplaceable items visible in the warning, never guess an item slot.
  async function equip({plan,awards,warnings},data,query) {
    if(!awards.length)return;
    const mods=plan.mods||[],catalog=await query("catalog",{mods});
    const types=new Map(catalog.items.map(([id,,type])=>[id,type])),bodies=new Map();
    for(const {leader,gear} of awards) {
      if(!bodies.has(leader.id))bodies.set(leader.id,await query("slots",{id:leader.id,mods}));
      const {slots,blocked}=bodies.get(leader.id);
      let hands=slots.filter(s=>s.index<8).length;
      for(const id of gear) {
        const type=types.get(id),need=type==="2-h wpn"?2:1;
        const slot=slots.find(s=>!s.locked&&!leader.gear[s.index]&&s.types.includes(type));
        if(!slot||blocked.includes(id)||(slot.index<8&&need>hands)) {
          warnings.add("未装配 "+(data.items[id]||"#"+id)+".");
          continue;
        }
        if(slot.index<8)hands-=need;
        leader.gear[slot.index]=id;
      }
    }
  }

  async function query(op,body) {
    const response=await fetch("arena-design",{method:"POST",headers:{"Content-Type":"application/json"},
      body:JSON.stringify({op,...body})});
    const value=await response.json();
    if(!response.ok)throw Error(value.error||"无法核对战场方案.");
    return value;
  }

  function element(tag,text="",cls="") {
    const e=document.createElement(tag);
    e.textContent=text;
    e.className=cls;
    return e;
  }
  function select(values,title) {
    const e=element("select");
    e.setAttribute("aria-label",title);
    for(const [value,label] of values)e.add(new Option(label,String(value)));
    return e;
  }
  async function open(plan,index,onApply,onError) {
    const box=element("dialog"),side="AB"[index],snapshot=JSON.stringify(plan);
    const heading=element("div","","between"),close=element("button","取消","plain");
    const status=element("p","正在载入独立军谱…","sub");
    heading.append(element("h2","独立军谱 · "+side+" 方"),close);
    close.onclick=()=>box.close();
    box.onclose=()=>box.remove();
    box.setAttribute("aria-label","独立军谱 · "+side+" 方");
    box.style.width="min(710px,96vw)";
    box.append(heading,status);
    document.body.append(box);
    box.showModal();
    try {
      const response=await fetch(new URL("independent.json",location.href));
      if(!response.ok)throw Error("无法载入独立军谱.");
      const data=await response.json();
      if(!box.open)return;
      const settings={...R.defaults,terrain:terrain[plan.terrain]??0,era:Number(document.getElementById("era")?.value)||2};
      const filters=element("div","","row"),controls={};
      const search=element("input"),list=select([],"可选编制"),roster=element("fieldset");
      const info=element("small"),total=element("strong"),notes=element("p","","sub");
      const mode=select([["mean","均值取整"],["low","偏少 · 各队 5% 分位"],["high","偏多 · 各队 95% 分位"]],"预设人数");
      const commit=element("button","替换 "+side+" 方","primary");
      let result,chosen,draft,preview;
      function filter(key,label,choices,max) {
        const control=controls[key]=choices?select(choices,label):element("input");
        if(max) {
          control.type="number";
          control.min="0";
          control.max=String(max);
          control.value=settings[key];
          control.style.width=max>25?"8em":"5em";
        } else if(!choices)control.type="checkbox";
        control.onchange=()=>{
          if(max&&(!control.value||!control.checkValidity())) {
            control.value=settings[key];
            return;
          }
          settings[key]=control.type==="checkbox"?control.checked:
            key==="trait"?control.value:Number(control.value);
          refresh();
        };
        const row=element("label",label+" ");
        row.append(control);
        filters.append(row);
      }
      filter("era","时代",[[1,"EA"],[2,"MA"],[3,"LA"]]);
      filter("terrain","生成地形",[...R.lands]);
      filter("coast","沿海");
      filter("strength","强度",null,25);
      filter("population","初始人口",null,10000000);
      filter("vp","胜利点",[0,1,2,3].map(v=>[v,v]));
      filter("trait","王座属性",[["plain","普通"],["wild","荒野"],["evil","邪恶"],["both","双重"],["sea","海洋"]]);
      const footer=element("div","","between"),caption=element("div","","row");
      const gearLabel=element("label","带入可核实的固定装备"),gear=element("input");
      gear.type="checkbox";
      gear.checked=true;
      gearLabel.prepend(gear);
      search.type="search";
      search.placeholder="按模板编号、居民、兵种名称或编号搜索";
      search.setAttribute("aria-label",search.placeholder);
      list.size=5;
      list.className="wide";
      caption.append(mode,total,gearLabel);
      footer.append(element("small","只替换本方军队和国家设置, 战场地形不变."),commit);
      status.textContent="原版 "+data.version+" · 权重为开局生成概率. 切换编制或人数档位会重置手动兵数.";
      notes.setAttribute("role","status");
      box.append(filters,search,info,list,roster,notes,footer);
      function review() {
        preview=null;
        try {
          preview=compose(plan,index,chosen,draft);
          const size=S.counts(draft);
          total.textContent=size.leaders+" 将 / "+size.troops+" 兵";
          notes.className="sub";
          notes.textContent=[...preview.warnings].join(" ");
          commit.disabled=false;
        } catch(error) {
          notes.className="warn";
          notes.textContent=error.message;
          total.textContent="";
          commit.disabled=true;
        }
      }
      function show() {
        chosen=result.list[Number(list.value)];
        roster.replaceChildren();
        if(!list.value||!chosen) {
          preview=null;
          roster.append(element("p","无符合条件的编制. 请调整生成条件或搜索词."));
          notes.textContent="";
          commit.disabled=true;
          return;
        }
        draft=preset(chosen,settings,mode.value);
        const models=new Map(S.rows(chosen).map(r=>[r.id,r]));
        const panel=element("div","","scroll");
        panel.style.maxHeight="min(29vh,320px)";
        roster.append(element("legend",title(data,chosen)),caption,panel);
        gearLabel.hidden=true;
        for(const g of draft.groups) {
          if(!g.count)continue;
          const model=models.get(g.row).groups[g.index],items=fixed(model);
          panel.append(element("div",unit(data,g.id)+(model.name?" · "+model.name:"")+" × "+g.count));
          if(items.length) {
            gearLabel.hidden=false;
            panel.append(element("small",items.map(id=>data.items[id]||"#"+id).join(" / ")));
          }
          for(const t of g.troops) {
            const [role,,formula]=model.troops[t.line],row=element("div","","between");
            const label=R.roles[role]+" · "+unit(data,t.id)+" · "+formula;
            const input=element("input");
            input.type="number";
            input.min="0";
            input.max=role==="g"?"5":"1000";
            input.value=t.count;
            input.style.width="6em";
            input.setAttribute("aria-label",label);
            input.oninput=()=>{t.count=input.valueAsNumber;review();};
            row.append(element("small",label),input);
            panel.append(row);
          }
        }
        review();
      }
      function searchRows() {
        const q=search.value.trim().toLowerCase(),old=list.value;
        list.replaceChildren();
        result.list.forEach((c,n)=>{
          const name=title(data,c);
          if(q&&!name.toLowerCase().includes(q)&&
             ![...c.types.keys()].some(id=>unit(data,id).toLowerCase().includes(q)))return;
          const first=c.types.keys().next().value;
          list.add(new Option(name+" · "+unit(data,first)+" · "+R.percent(c.p)+" · 约 "+Math.round(c.mean)+" 人",String(n)));
        });
        list.value=old;
        if(list.selectedIndex<0&&list.length)list.selectedIndex=0;
        info.textContent=list.length+" 种 · 有效强度 S = "+result.model.ctx.s;
        if(!list.value||chosen!==result.list[Number(list.value)]||!roster.contains(caption))show();
      }
      function refresh() {
        const sea=R.sea.includes(settings.terrain),nexus=settings.terrain===R.NEXUS;
        controls.coast.disabled=!R.surface.includes(settings.terrain);
        controls.trait.disabled=sea||nexus||settings.vp===0;
        controls.vp.disabled=nexus;
        result=rank(data,settings);
        for(const [key,control] of Object.entries(controls)) {
          if(key==="coast")control.checked=result.model.ctx.coast;
          else control.value=result.model.ctx[key];
        }
        list.replaceChildren();
        searchRows();
      }
      mode.onchange=list.onchange=show;
      search.oninput=searchRows;
      commit.onclick=async()=>{
        if(!preview)return;
        const work=preview;
        box.inert=true;
        let applied=false;
        notes.textContent="正在核对编制和装备…";
        try {
          if(gear.checked)await equip(work,data,query);
          else if(work.awards.length)work.warnings.add("未带入固定装备.");
          if(!box.open)return;
          const checked=await query("validate",{plan:work.plan});
          if(!box.open)return;
          if(snapshot!==JSON.stringify(plan))throw Error("战场已改变, 请重新打开独立军谱.");
          applied=true;
          box.close();
          await onApply(checked.plan,[S.key(chosen),...work.warnings,...checked.warnings].join(" "));
        } catch(error) {
          if(applied){onError(error);return;}
          if(!box.open)return;
          review();
          notes.className="warn";
          notes.textContent=error.message+(work.awards.length?" 可取消固定装备后重试.":"");
        } finally {box.inert=false;}
      };
      refresh();
      search.focus();
    } catch(error) {
      if(!box.open)return;
      box.close();
      onError(error);
    }
  }

  if(typeof module!=="undefined")module.exports={compose,rank,preset,equip,open};
  else globalThis.LabIndependents={open};
})(typeof module!=="undefined"?require("./independent_rules.js"):IndependentRules,
   typeof module!=="undefined"?require("./independent_scout.js"):IndependentScout);
