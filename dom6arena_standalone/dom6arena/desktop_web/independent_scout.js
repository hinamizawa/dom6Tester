// Adapted from TerwalEast/dom6tester 7c7ebab (25 Dec 2026). See GUIDE-SOURCES.md.
"use strict";

// Match the observer's scout evidence against the same rule book used by
// 独立军谱. A generation probability is a prior, never a posterior confidence.
const IndependentScout = (R => {
  const sum = list => list.reduce((a,b)=>a+b,0);
  const add = (m,id,n) => m.set(id,(m.get(id)||0)+n);
  const norm = text => String(text || "").trim().toLowerCase().replace(/[’‘]/g,"'");
  const pools = R.randomUnits;
  const key = c => c.base.row.id + "/" + c.extra.row.id;
  const rows = c => [c.base.row,c.extra.row].filter(r=>r.groups.length);
  const range = stat => stat.low===stat.high ? String(stat.low) : stat.low+"–"+stat.high;
  const isScout = p => !!(p && !p.hidden && !p.owner && p.scout_report);

  function generationTerrain(bits) {
    const has=n=>!!(bits & BigInt(n));
    if (has(R.NEXUS)) return R.NEXUS;
    if (has(4)) return !has(2048) ? 4 : has(4096) ? 6148 : 2052;
    if (has(4096)) return 4096;
    return [256,128,16,32,64].find(has) || 0;
  }

  // Dynamic maps can start with a bare template (0, freshwater, mountains…).
  // The visible turn carries the actual woodland, farm, swamp, etc. A live
  // zero is itself a valid plains observation, distinct from a missing mask.
  const landBits={sea:4,deep:2052,cave:4096,farm:256,forest:128,highland:16,swamp:32,waste:64};
  function terrainInfo(p) {
    const original=p.independent?.original;
    const base=BigInt(original ?? 0);
    const live=p.terrain_bits!=null ? BigInt(p.terrain_bits) : p.terrain ?
      p.terrain.split("+").reduce((mask,key)=>mask | BigInt(landBits[key] ?? 0),0n) : base;
    const template=original==null ? null : generationTerrain(base);
    const current=template===R.NEXUS ? R.NEXUS : generationTerrain(live);
    return {current,template,coast:!!((base | live) & (1n<<37n))};
  }

  function options(data,p) {
    const context=p.independent || {};
    const {current:terrain,coast}=terrainInfo(p);
    const throne=data.thrones[p.throne?.id];
    const pop=p.field?.poptype;
    return {terrain,era:context.era ?? R.defaults.era,strength:context.strength ?? R.defaults.strength,
      population:context.initial ?? p.population ?? R.defaults.population,
      coast:R.surface.includes(terrain) && coast,
      vp:terrain===R.NEXUS ? 0 : (p.throne?.level ?? throne?.[1] ?? context.vp ?? 0),
      trait:throne?.[2] || "plain",poptype:pop && data.names[pop] && terrain!==R.NEXUS ? pop : ""};
  }

  function suggest(data,p) {
    const opts=options(data,p);
    const result=rank(data,p,opts);
    if (opts.poptype==="" || result.model.mass[0]) return {opts,result,relaxed:false};

    // A later terrain change can also make the original population
    // impossible. Try the template before discarding a known population.
    const {template,coast}=terrainInfo(p);
    if (template!=null && template!==opts.terrain) {
      const original={...opts,terrain:template,coast:R.surface.includes(template) && coast};
      const other=rank(data,p,original);
      if (other.model.mass[0]) return {opts:original,result:other,relaxed:false};
    }
    const relaxed={...opts,poptype:""};
    return {opts:relaxed,result:rank(data,p,relaxed),relaxed:true};
  }

  // Discrete open dice. For a k-sided die each ordinary face contributes
  // p(x-j)/k. Rolling the last face adds k-1 and repeats the same draw.
  // Keep all but 1e-10 of the mass, not a made-up hard maximum.
  const cache=new Map();
  function dice(n,k) {
    let p=[1];
    for (let roll=0;roll<n;roll++) {
      const q=[0];
      let window=0, mass=0;
      for (let i=1; mass<1-1e-10; ++i) {
        window+=(p[i-1]||0)-(p[i-k]||0);
        const v=Math.max(0,(window+(q[i-k+1]||0))/k);
        q.push(v);
        mass+=v;
        if (i>p.length+64*k) break;
      }
      p=q.map(x=>x/mass);
    }
    return p;
  }
  function combine(p,q) {
    if (p.length===1 || q.length===1) return p.length===1 ? q : p;
    const out=Array(p.length+q.length-1).fill(0);
    for (let i=0;i<p.length;i++) if (p[i]>1e-15) {
      for (let j=0;j<q.length;j++) out[i+j]+=p[i]*q[j];
    }
    while (out.length>1 && out[out.length-1]<1e-13) out.pop();
    return out;
  }
  function quantile(p,q) {
    let mass=0;
    for (let i=0;i<p.length;i++) {
      mass+=p[i];
      if (mass+1e-9>=q) return i;
    }
    return p.length-1;
  }
  function summary(p) {
    const mean=sum(p.map((v,i)=>i*v));
    return {p,mean,low:quantile(p,.05),high:quantile(p,.95),median:quantile(p,.5)};
  }
  function certain(n) {
    const p=Array(n+1).fill(0);
    p[n]=1;
    return p;
  }
  function distribution(squad) {
    const {text,mean,fixed}=squad.amount, guard=squad.role==="g";
    const id=text+(guard ? "g" : "");
    if (cache.has(id)) return cache.get(id);
    let mass,shift=0;
    const uniform=text.match(/^U\(1,(\d+)\)$/);
    const pair=text.match(/^1d(\d+)\+1d(\d+)$/);
    if (fixed) mass=certain(mean);
    else if (uniform) mass=[0,...Array(+uniform[1]).fill(1/+uniform[1])];
    else if (pair) mass=combine(dice(1,+pair[1]),dice(1,+pair[2]));
    else {
      const [,n,k,a]=text.match(/^(\d+)d(\d+)([+-]\d+)?$/);
      mass=dice(+n,+k);
      shift=Number(a || 0);
    }
    if (shift || guard) {
      const dst=Array(guard ? 6 : Math.max(1,mass.length+shift)).fill(0);
      mass.forEach((v,i)=>{ dst[Math.max(0,Math.min(dst.length-1,i+shift))]+=v; });
      mass=dst;
    }
    const result=summary(mass);
    if (cache.size>=512) cache.clear();
    cache.set(id,result);
    return result;
  }
  const active = (g,s) => R.squads(g,s).map((a,line)=>({...a,line}))
    .filter(a=>!a.skipped && a.amount.mean>0);

  function mixture(weighted) {
    const p=Array(Math.max(...weighted.map(([dist])=>dist.length))).fill(0);
    for (const [dist,weight] of weighted) dist.forEach((v,i)=>{p[i]+=v*weight;});
    return p;
  }
  function groupMass(group,s) {
    return active(group,s).reduce((p,squad)=>combine(p,distribution(squad).p),certain(1));
  }
  function rowMass(row,s) {
    const masses=row.groups.map(g=>groupMass(g,s));
    if (!row.mages) return masses.reduce(combine,[1]);
    const draw=mixture(masses.map(m=>[m,1/masses.length]));
    let p=[1], prev=0;
    return mixture(R.mages(s).map(({count,p:chance})=>{
      while (prev<count) {p=combine(p,draw); prev++;}
      return [p,R.numeric(chance)];
    }));
  }
  function totals(c) {
    return c.stats ??= summary(rows(c).map(r=>c.mass(r)).reduce(combine,[1]));
  }

  // "Commanded by ..." identifies one leader, not the size of a
  // same-type squad (e.g. the Ghoul leaders in G035.04).
  const troopCount=clue=>clue.known && !(clue.leader && !clue.confirmed && clue.count===1);

  // Replace observed troop rolls with their actual combined count. A type
  // can appear under several leaders, or as both a soldier and a commander.
  // For a mixed roll only its known part supplies a lower bound. Use the
  // same proposed mage draws and batch choices as the editable draft.
  function estimate(c) {
    if (c.estimate) return c.estimate;
    const resolved=new Set();
    for (const [clue,ids] of c.matches) if (troopCount(clue)) ids.forEach(id=>resolved.add(id));
    if (!resolved.size) return totals(c);
    const templates=new Map(rows(c).map(r=>[r.id,r.groups]));
    const plan=draft(c,{},{}), unknown=[];
    let fixed=0, anchored=0;
    for (const g of plan.groups) {
      if (!g.count) continue;
      fixed+=g.count;
      for (const squad of active(templates.get(g.row)[g.index],c.s)) {
        const line=g.troops.filter(t=>t.line===squad.line);
        const known=line.filter(t=>resolved.has(t.id));
        const n=sum(known.map(t=>t.count));
        anchored+=n;
        if (known.length===line.length) {
          fixed+=n;
          continue;
        }
        let p=[1];
        for (let i=0;i<g.count;i++) p=combine(p,distribution(squad).p);
        if (n) {
          const tail=p.slice(n), mass=sum(tail);
          fixed+=n;
          p=mass ? tail.map(q=>q/mass) : [1];
        }
        unknown.push(p);
      }
    }
    if (!anchored) return totals(c);
    const p=unknown.reduce(combine,[1]);
    return c.estimate={low:fixed+quantile(p,.05),high:fixed+quantile(p,.95),anchored};
  }

  function evidence(p) {
    const report=p.scout_report;
    const confirmed=new Set(report.confirmed ?? p.army?.types?.map(a=>a[0]) ?? []);
    const named=report.leaders || [];
    return report.units.map(unit=>({
      ...unit,confirmed:!unit.estimated && confirmed.has(unit.id),known:!unit.estimated && unit.count>0,
      leader:named.find(n=>n.id===unit.id && norm(n.name)===norm(unit.name))
    }));
  }
  function matching(data,unit,id) {
    // An unnumbered sighting can match every variant with the same name.
    return unit.confirmed ? unit.id===id : norm(data.units[id])===norm(unit.name);
  }
  function expandedTypes(row,s) {
    const {troops,leaders}=R.roster([row],s);
    for (const [kind,groups] of Object.entries(pools)) {
      if (!troops.has(kind)) continue;
      const amount=troops.get(kind);
      troops.delete(kind);
      groups.forEach((ids,i)=>{
        const weight=kind==="batch" ? 1 : i ? .03 : .97;
        for (const id of ids) add(troops,id,weight*amount/ids.length);
      });
    }
    return {troops,leaders};
  }
  function rank(data,p,settings=options(data,p)) {
    const model=R.calculate(data,settings);
    const s=model.ctx.s, report=p.scout_report, seen=evidence(p);
    const profiles=new Map(), masses=new Map();
    function mass(row) {
      if (!masses.has(row.id)) masses.set(row.id,rowMass(row,s));
      return masses.get(row.id);
    }
    function evaluate(c) {
      const types=new Map(), leaders=new Map();
      const candidates=rows(c);
      for (const r of candidates) {
        if (!profiles.has(r.id)) profiles.set(r.id,expandedTypes(r,s));
        const info=profiles.get(r.id);
        for (const [n,num] of info.troops) add(types,n,num);
        for (const [n,num] of info.leaders) {add(leaders,n,num); add(types,n,num);}
      }
      const total=sum([...types.values()]);
      const hits=[],missing=[],matches=new Map();
      let score=.4*Math.log(R.numeric(c.p));
      const known=new Set();
      for (const clue of seen) {
        const ids=[...(clue.leader ? leaders : types).keys()].filter(id=>matching(data,clue,id));
        if (!ids.length) {
          missing.push(clue);
          score-=clue.confirmed ? 14 : 6;
          continue;
        }
        hits.push(clue);
        matches.set(clue,ids);
        ids.forEach(id=>known.add(id));
        if (clue.leader && candidates.some(r=>r.groups.some(g=>g.name && norm(g.name)===norm(clue.leader.personal)))) score+=6;
        if (clue.known) {
          const mean=sum(ids.map(id=>types.get(id)));
          score-=Math.min(5,2*Math.abs(Math.log((1+mean)/(1+clue.count))));
        }
      }
      if (report.total) score-=Math.min(5,3*Math.abs(Math.log((1+total)/(1+report.total))));
      if (hits.length) {
        for (const [id,n] of types) if (!known.has(id) && n>=Math.max(4,total*.13))
          score-=Math.min(3,5*n/total);
      }
      const site=candidates.find(r=>r.site && p.independent?.sites?.includes(r.site))?.site;
      if (site) score+=9;
      const unresolved=missing.filter(m=>m.confirmed).length;
      return {...c,score,mean:total,types,leaders,hits,missing,matches,unresolved,site,s,mass};
    }
    const list=R.entries(model,"pairs").filter(c=>rows(c).length).map(evaluate);
    // Keep partial matches available for losses, events and non-vanilla maps.
    list.sort((a,b)=>a.unresolved-b.unresolved || a.missing.length-b.missing.length ||
      b.score-a.score || key(a).localeCompare(key(b)));
    return {model,list,seen,unmatched:report.unmatched || []};
  }

  // Allocate an integer total across repeated troop types without losing a
  // person to rounding. Redistribute overflow from capped bodyguard slots.
  function split(n,weights,caps=[]) {
    const out=weights.map(()=>0);
    let left=Math.max(0,Math.round(n));
    while (left) {
      const live=weights.map((w,i)=>({i,w})).filter(({i})=>out[i]<(caps[i] ?? Infinity));
      if (!live.length) break;
      const mass=sum(live.map(t=>t.w));
      let used=0;
      for (const t of live) {
        const share=mass ? left*t.w/mass : left/live.length;
        const assigned=Math.min((caps[t.i] ?? Infinity)-out[t.i],Math.floor(share));
        out[t.i]+=assigned;
        used+=assigned;
        t.fraction=share-assigned;
      }
      left-=used;
      live.sort((a,b)=>b.fraction-a.fraction);
      for (const {i} of live) if (left && out[i]<(caps[i] ?? Infinity)) {
        out[i]++;
        left--;
      }
    }
    return out;
  }
  function counts(plan) {
    let leaders=0,troops=0,mages=0;
    const types=new Map();
    for (const g of plan.groups) if (g.count || g.keepTroops) {
      leaders+=g.count;
      if (g.row==="A.10") mages+=g.count;
      add(types,g.id,g.count);
      for (const t of g.troops) {
        troops+=t.count;
        add(types,t.id,t.count);
      }
    }
    return {leaders,troops,mages,types,total:leaders+troops};
  }
  function validate(plan) {
    const valid=(n,cap)=>Number.isInteger(n) && n>=0 && n<=cap;
    if (!plan.groups.every(g=>valid(g.count,10000) && g.troops.every(t=>valid(t.count,10000))))
      return "请输入非负整数, 单省最多 10,000 人.";
    const size=counts(plan);
    if (!size.total) return "请保留士兵或指挥官.";
    if (size.total>10000) return "单省参战人数不能超过 10,000。";
    return "";
  }
  function mageCounts(row,c,mode) {
    if (!row.mages) return row.groups.map(()=>1);
    const choices=R.mages(c.s), expected=1+5*Math.min(c.s/10,1);
    const n=mode==="low" ? choices[0].count : mode==="high" ? choices.at(-1).count : Math.round(expected);
    const result=row.groups.map(()=>0);
    // A.10 draws with replacement. Give reported schools first choice.
    const order=row.groups.map((g,index)=>{
      const support=new Set(active(g,c.s).map(a=>a.type));
      let score=0;
      for (const ids of c.matches.values()) {
        if (ids.includes(g.id)) score+=4;
        if (ids.some(id=>support.has(id))) score+=1;
      }
      return {index,score};
    }).sort((a,b)=>b.score-a.score);
    for (let i=0;i<n;i++) result[order[i].index]++;
    return result;
  }

  function draft(c,settings,report,mode="report") {
    const plan={version:1,base:c.base.row.id,extra:c.extra.row.id,
      options:{...settings},groups:[]};
    const fields=[], observed=[...new Set([...c.matches.values()].flat())];
    const byLeader=new Map();
    for (const row of rows(c)) {
      const copies=mageCounts(row,c,mode);
      row.groups.forEach((g,index)=>{
        const count=copies[index], troops=[];
        const group={row:row.id,index,id:g.id,count,troops};
        plan.groups.push(group);
        if (count) add(byLeader,g.id,count);
        for (const squad of active(g,c.s)) {
          const {type,line}=squad, stat=distribution(squad);
          const initial=mode==="low" ? stat.low : mode==="high" ? stat.high : Math.round(stat.mean);
          const scale=count || 1;
          let ids=[type], weights=[1];
          if (type==="batch") {
            const available=pools.batch[0];
            const choices=observed.filter(n=>available.includes(n)).concat(available.filter(n=>!observed.includes(n)));
            ids=[choices[line%choices.length]];
          } else if (type==="individual") {
            ids=pools.individual.flat();
            weights=ids.map(id=>pools.individual[0].includes(id) ? .097 : .00375);
          }
          const values=split(initial*scale,weights);
          ids.forEach((id,i)=>{
            const troop={line,id,count:values[i]};
            troops.push(troop);
            if (count) fields.push({troop,mean:stat.mean*count*weights[i],
              min:ids.length>1 ? 0 : stat.low*count,
              max:stat.high*count,
              cap:squad.role==="g" ? 5*count : Infinity});
          });
        }
      });
    }
    if (mode!=="report") return plan;
    function assign(list,n,limit=false) {
      const floor=limit ? list.map(f=>f.min) : list.map(()=>0);
      const values=split(n-sum(floor),list.map(f=>Math.max(0,f.mean-(limit ? f.min : 0))),
        list.map((f,i)=>Math.min(f.cap,limit ? f.max : Infinity)-floor[i]));
      list.forEach((f,i)=>{f.troop.count=floor[i]+values[i];});
    }
    const assigned=new Set();
    for (const [clue,ids] of c.matches) {
      if (!troopCount(clue)) continue;
      const list=fields.filter(f=>ids.includes(f.troop.id) && !assigned.has(f));
      const n=clue.count-sum(ids.map(n=>byLeader.get(n)||0));
      assign(list,n);
      list.forEach(f=>assigned.add(f));
    }
    // The headline is rounded and can be lower than the observed counts.
    // Use it only to nudge the unobserved lines within their central ranges.
    const rest=fields.filter(f=>!assigned.has(f));
    if (report.total && rest.length) {
      const known=sum([...byLeader.values()])+sum([...assigned].map(f=>f.troop.count));
      const expected=sum(rest.map(f=>f.mean));
      const target=.6*Math.max(0,report.total-known)+.4*expected;
      assign(rest,target,true);
    }
    return plan;
  }

  function draftKey(candidate,settings) {
    return JSON.stringify([key(candidate),...Object.keys(R.defaults).map(k=>String(settings[k]??R.defaults[k]))]);
  }

  function droppedExclusions(previous) {
    const removed=new Set(previous?.excluded ?? []);
    return (previous?.units ?? []).filter(u=>u.uid==null && removed.has(u.key));
  }

  return {options,terrainInfo,suggest,isScout,evidence,rank,totals,estimate,distribution,draft,active,counts,validate,split,key,range,rows,draftKey,droppedExclusions};
})(typeof module!=="undefined" ? require("./independent_rules.js") : IndependentRules);
if (typeof module!=="undefined") module.exports=IndependentScout;
