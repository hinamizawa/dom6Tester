// Adapted from TerwalEast/dom6tester 7c7ebab (25 Dec 2026). See GUIDE-SOURCES.md.
"use strict";

// Pure queries over the local vanilla rule book. No active turn or battle state.
const IndependentRules = (() => {
  const NEXUS = 2 ** 35;
  const lands = new Map([
    [0,"平原"], [128,"森林"], [16,"高地"], [32,"沼泽"], [64,"荒地"], [256,"农田"],
    [4096,"洞穴"], [4,"海洋 / 地下浅海"], [2052,"深海"], [6148,"地下深海"], [NEXUS,"枢纽"]
  ]);
  const surface = [0,16,32,64,128,256];
  const sea = [4,2052,6148];
  const roles = {g:"护卫",t:"士兵",s:"分队",x:"合队"};
  const defaults = {era:2, terrain:128, coast:false, strength:5, population:8000,
    poptype:"", vp:0, trait:"plain", throne:""};
  const randomUnits = {
    batch: [[191,192,193,194,195,196]],
    individual: [[453,454,455,456,457,458,459,460,461,468], [466,467,487,488,530,636,637,659]]
  };

  // Keep the products exact even for very rare coast × site × guard branches.
  function fraction(n, d=1) {
    n = BigInt(n);
    d = BigInt(d);
    if (d <= 0n) throw new RangeError("无效的概率分母");
    let a=n, b=d;
    while (b) [a,b]=[b,a%b];
    return [n/a,d/a];
  }
  const one = fraction(1), zero = fraction(0);
  const times = ([a,b],[c,d]) => fraction(a*c,b*d);
  const plus = ([a,b],[c,d]) => fraction(a*d+c*b,b*d);
  const over = ([a,b],[c,d]) => fraction(a*d,b*c);
  const numeric = ([a,b]) => Number(a)/Number(b);
  const exact = ([a,b]) => b===1n ? String(a) : a+"/"+b;
  const sum = values => values.reduce(plus,zero);
  function percent(p) {
    const v=numeric(p)*100;
    if (v===0 || v===100) return v+"%";
    if (v<0.000001) return "<0.000001%";
    if (v>=99.995) return ">99.99%";
    return Number(v.toFixed(v>=0.1 ? 2 : v>=0.001 ? 4 : 6))+"%";
  }

  function conditions(data, options) {
    const ctx={...defaults,...options};
    const {terrain,era,population,strength}=ctx;
    ctx.coast=ctx.coast && surface.includes(terrain);
    if (terrain===NEXUS) {
      ctx.vp=0;
      ctx.poptype="";
    }
    if (sea.includes(terrain)) ctx.trait="sea";
    // The game only stores whole tens of residents.
    const n=Math.floor(population/10);
    ctx.delta=n<150 ? -2 : n<350 ? -1 : n<=1000 ? 0 : n<=1500 ? 1 : n<=2000 ? 2 : 3;
    ctx.s=strength===0 ? 0 : Math.max(1,strength+ctx.delta+3*ctx.vp);
    const [a,b]=ctx.coast ? data.coast[era] : [0,1];
    ctx.baseWeights={[era+"-"+terrain]:fraction(b-a,b)};
    if (a) ctx.baseWeights[era+"-coast"]=fraction(a,b);
    const pools=ctx.vp ? data.extra[ctx.vp+"-"+ctx.trait] : {none:[1,1]};
    ctx.extraWeights=Object.fromEntries(Object.entries(pools).map(([k,v])=>[k,fraction(...v)]));
    return ctx;
  }

  // Each route sums disjoint branches. A branch starts with its constant
  // fraction followed by [shift, denominator, sign] strength checks. A
  // negative shift denotes integer division, a negative sign the complement.
  function branch([n,d,...checks],s) {
    let p=fraction(n,d);
    for (const [shift,den,sign] of checks) {
      const x=shift<0 ? Math.floor(s/-shift) : s-shift;
      const q=Math.max(0,Math.min(x,den));
      p=times(p,fraction(sign<0 ? den-q : q,den));
    }
    return p;
  }
  function weigh(row,ctx) {
    const weights=typeof row.pool==="number" ? ctx.baseWeights : ctx.extraWeights;
    const routes=[];
    for (const [key,outer] of Object.entries(weights)) {
      for (const path of row.routes[key] || []) {
        const local=branch(path,ctx.s);
        const p=times(outer,local);
        if (p[0]) routes.push({key,outer,path,local,p});
      }
    }
    const p=sum(routes.map(v=>v.p));
    return {row,routes,p,raw:p};
  }

  const none={id:"none",pool:"none",groups:[],routes:{none:[[1,1]]}};
  const disabled={id:"off",pool:"off",groups:[],routes:{}};
  function calculate(data,options={}) {
    const ctx=conditions(data,options), populations=new Map(), base=[], extra=[];
    for (const row of [...data.rows,none]) {
      const entry=weigh(row,ctx);
      if (!entry.p[0]) continue;
      if (typeof row.pool!=="number") {
        extra.push(entry);
        continue;
      }
      populations.set(row.pool, plus(populations.get(row.pool) || zero,entry.p));
      if (ctx.poptype==="" || row.pool===Number(ctx.poptype)) base.push(entry);
    }
    // Only an observed population type changes the denominator. Free text
    // and feature filters narrow the list without changing any odds.
    const mass=sum(base.map(e=>e.raw));
    if (mass[0] && !ctx.strength && ctx.terrain!==NEXUS) {
      base.splice(0,base.length,{row:disabled,routes:[],p:one,raw:mass});
    } else if (ctx.poptype!=="" && mass[0]) {
      for (const e of base) e.p=over(e.raw,mass);
    }
    return {ctx,base,extra,populations,mass};
  }
  function entries(model,mode) {
    const {base,extra}=model;
    if (mode==="base") return base.map(b=>({base:b,p:b.p}));
    if (mode==="extra") return extra.map(e=>({extra:e,p:e.p}));
    return base.flatMap(b=>extra.map(e=>({base:b,extra:e,p:times(b.p,e.p)})));
  }

  // The index can be browsed before a terrain or a level has been chosen.
  // Describe the union across the row's possible routes and VP levels.
  function strengths(row) {
    const base=typeof row.pool==="number", nexus=row.pool===0;
    const minVP=base ? 0 : row.pool==="epic" ? 2 : 1;
    const maxVP=nexus ? 0 : base || row.pool==="epic" || row.pool==="sea" ? 3 : 2;
    const paths=Object.values(row.routes).flat();
    const levels=[];
    for (let s=0;s<=25+3+3*maxVP;s++) {
      if (!s ? base && !nexus : s<3*minVP-1) continue;
      if (paths.some(path=>branch(path,s)[0])) levels.push(s);
    }
    return levels;
  }

  // One optional check per entry, in assignment order. Levels here are the
  // visible Construction levels, not the zero-based equipment table codes.
  function itemRolls(q) {
    return [[7,20*(q-3)],[5,20*(q-3)],[5,10*(q-2)],[3,5*q],
      [3,20*(q-2)],[3,50*(q-3)],[1,10*q]].filter(([,chance])=>chance>0);
  }

  function mages(s) {
    const q=Math.min(s,10);
    return [1,5,10,10,5,1].map((choose,k)=>({
      count:k+1,p:fraction(choose*q**k*(10-q)**(5-k),100000)
    })).filter(x=>x.p[0]);
  }

  // All variable guards use one open die or one uniform draw. Only outcomes
  // below the cap need enumerating, even when a die can explode forever.
  function guardMean(sides,add) {
    let mean=5, mass=1/sides;
    for (let n=1; n+add<5; ++n) {
      mean-=(5-Math.max(0,n+add))*mass;
      if (!(n%(sides-1))) mass/=sides;
    }
    return mean;
  }
  function count(formula,s,guard=false) {
    const clamp=n=>Math.max(0,guard ? Math.min(n,5) : n);
    const fixed=n=>({text:String(clamp(n)),mean:clamp(n),fixed:true});
    let t=formula.replace(/floor\(S\/(\d+)\)/g,(_,d)=>Math.floor(s/d))
      .replace(/ceil\(S\/(\d+)\)/g,(_,d)=>Math.ceil(s/d))
      .replace(/(\d*)S/g,(_,n)=>Number(n||1)*s);
    if (formula==="(U(0,S-1)+1)") t="U(1,"+s+")";
    const uniform=t.match(/^U\(1,(\d+)\)$/);
    if (uniform) {
      const k=+uniform[1];
      if (k<=1) return fixed(k);
      let total=0;
      for (let i=1;i<=k;i++) total+=clamp(i);
      return {text:t,mean:total/k};
    }
    // Simplify the integer pieces only, never evaluate arbitrary expressions.
    for (let i=0;i<3;i++) {
      t=t.replace(/\((-?\d+)\)/g,"$1")
        .replace(/\((\d+)([+-]\d+)\)/g,(_,a,b)=>+a + +b)
        .replace(/^(\d+)([+-]\d+)$/,(_,a,b)=>+a + +b)
        .replace(/(-?\d+)d(\d+)/g,(roll,n,k)=>+n<1 || +k<1 ? "0" : +k===1 ? n : roll);
    }
    if (/^-?\d+$/.test(t)) return fixed(+t);
    t=t.replace(/^\((.*)\)$/,"$1");
    const parts=t.match(/^(\d+)d(\d+)([+-]\d+)?$/);
    if (parts) {
      const n=+parts[1], k=+parts[2], a=Number(parts[3]||0);
      const mean=guard ? guardMean(k,a) : n*(k+2)/2+a;
      return {text:t,mean};
    }
    // Two independent open dice, e.g. the Nexus' 1d4+1d4.
    const pair=t.match(/^1d(\d+)\+1d(\d+)$/);
    if (pair) return {text:t,mean:(+pair[1]+ +pair[2]+4)/2};
    throw new Error("未知人数公式 "+formula);
  }

  function squads(group,s) {
    let slots=0;
    // The four-slot check happens after the count check. In particular,
    // at S=0 the three empty rolls in H.01 leave room for its fixed troops.
    return (group.troops || []).map(([role,type,formula])=>{
      const amount=count(formula,s,role==="g");
      const skipped=amount.mean>0 && role!=="x" && slots++>=4;
      return {role,type,formula,amount,skipped};
    });
  }

  function roster(rows,s) {
    const leaders=new Map(), troops=new Map();
    const add=(group,type,n)=>group.set(type,(group.get(type)||0)+n);
    for (const row of rows) {
      // A.10 chooses templates with replacement, once plus five independent
      // checks. Count its expected draws, not all seven possible leaders.
      const copies=row.mages ? (1+5*Math.min(s/10,1))/row.groups.length : 1;
      for (const group of row.groups) {
        add(leaders,group.id,copies);
        for (const {type,amount,skipped} of squads(group,s)) {
          if (!skipped && amount.mean) add(troops,type,copies*amount.mean);
        }
      }
    }
    const total=map=>[...map.values()].reduce((a,b)=>a+b,0);
    return {leaders,troops,commanders:total(leaders),soldiers:total(troops)};
  }
  function indexEntry(data,row) {
    const ids=new Set(), words=[row.id], links=[], seen=new Set();
    const norm=s=>String(s).normalize("NFD").replace(/[\u0300-\u036f]/g,"").replace(/[’‘]/g,"'").toLowerCase();
    const add=(kind,id,label)=>{
      const name=data[kind+"s"][id] || "#"+id;
      ids.add(String(id));
      words.push(name,label);
      if (!seen.has(kind+id)) links.push({kind,id,name,label});
      seen.add(kind+id);
    };
    const extra=typeof row.pool!=="number", levels=strengths(row);
    const group=extra ? "额外守军" : data.names[row.pool]+" #"+row.pool;
    words.push(group);
    if (!extra) ids.add(String(row.pool));
    if (row.site) add("site",row.site,"地点");
    for (const g of row.groups) {
      if (g.name) words.push(g.name);
      add("unit",g.id,g.name || "指挥官");
      const available=new Set();
      for (const s of levels) for (const t of squads(g,s))
        if (!t.skipped && t.amount.mean>0) available.add(t.type);
      for (const type of available)
        for (const n of randomUnits[type]?.flat() ?? [type]) add("unit",n,randomUnits[type]?"随机兵种":"士兵");
      for (const gear of g.gear ?? []) {
        if (Array.isArray(gear)) add("item",gear[0],gear[1]+"%");
        else words.push("随机装备");
      }
    }
    if (extra) for (const n of data.supplies) add("item",n,"可能补给");
    if (row.mages) words.push("游方法师团");
    const haystack=norm(words.join(" "));
    return {row,group,links,levels,matches(value) {
      const query=norm(value.trim().replace(/^#/,""));
      return /^\d+$/.test(query) ? ids.has(query) : haystack.includes(query);
    }};
  }

  function indexRoutes(data,entry) {
    const {row,levels}=entry;
    const traits={plain:"普通",evil:"邪恶",wild:"荒野",both:"双重",sea:"海洋"};
    const ranges=values=>{
      const groups=[];
      for (const v of values) {
        if (groups.at(-1)?.end===v-1) groups.at(-1).end=v;
        else groups.push({start:v,end:v});
      }
      return groups.map(g=>g.start===g.end?g.start:g.start+"–"+g.end).join(", ");
    };
    const result=[];
    for (const [key,paths] of Object.entries(row.routes)) {
      const active=levels.filter(s=>paths.some(route=>branch(route,s)[0]));
      if (typeof row.pool==="number") {
        const [era,land]=key.split("-");
        result.push(["","EA","MA","LA"][era]+" · "+(land==="coast"?"沿海":lands.get(+land))+" · S "+ranges(active));
      } else {
        for (const [mode,pools] of Object.entries(data.extra)) {
          if (!pools[key]?.[0]) continue;
          const [vp,trait]=mode.split("-");
          const possible=active.filter(s=>!s || s>=3*vp-1 && s<=28+3*vp);
          if (possible.length) result.push("胜利点 "+vp+" · "+traits[trait]+" · S "+ranges(possible));
        }
      }
    }
    return result;
  }
  return {lands,surface,sea,roles,NEXUS,defaults,randomUnits,conditions,calculate,entries,indexEntry,indexRoutes,
    weigh,exact,sum,times,numeric,percent,itemRolls,mages,count,squads,roster,strengths};
})();
if (typeof module!=="undefined") module.exports=IndependentRules;
