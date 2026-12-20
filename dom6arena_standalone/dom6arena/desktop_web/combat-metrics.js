// Adapted from TerwalEast/dom6tester (230f88a), with local format and staging checks.
"use strict";

// Pure aggregation shared by the browser and the synthetic regression tests.
const CombatMetrics = (() => {
  const groups = {
    sources:[["source","按来源"],["element","按伤害类型"],["actor","按攻击者"],["victim","按受击者"],
      ["attackerType","按攻击兵种"],["victimType","按受击兵种"]],
    efficiency:[["caster","按施法者"],["spell","按法术"]],
    network:[["matrix","分摊矩阵"],["members","按成员"],["links","按联系"]]
  };
  const results = {completed:"原定完成",changed:"改施",interrupted:"中断",replaced:"重新准备",pending:"未见结果",unmatched:"中断 · 准备不明"};
  const columns = {
    efficiency:[["label","施法者"],["casts","施放"],["scriptLabel","脚本"],["scriptRate","完成率"],
      ["checks","检定"],["penetration","击穿率"],["scatter","偏靶率"],["enemy","敌伤"],["average","敌伤/次"],["fatigue","致疲劳"]],
    members:[["label","成员"],["role","角色"],["partners","联系"],["times","参与"],["given","转给奴隶"],
      ["received","分得"],["own","自身承担"],["peak","峰值"],["backlash","反噬"],["deathLabel","死因"]],
    links:[["label","主人 → 奴隶"],["times","分摊"],["received","分得"],["average","平均"],["peak","峰值"],["hot","≥100"],["estimated","推定匹配"]]
  };
  const circle = /^(Communion|Sabbath|Chorus) (Master|Slave)$/;
  const systemNames = {Communion:"共鸣", Sabbath:"巫宴", Chorus:"合唱"};
  const sum = (list,field) => list.reduce((acc,e)=>acc+(e[field]||0),0);
  const mean = (value,n) => n ? Math.round(value*100/n)/100 : null;
  const name = (s,uid) => s.units.get(uid)?.label ?? (uid>=0?"#"+uid:"来源未明");
  const side = (s,uid) => s.units.get(uid)?.nation ?? "?";
  const unique = arr => [...new Set(arr)];

  function direction(e, src, dst) {
    if (e.a>=0 && e.a===e.b) return "self";
    if (!src || !dst || src.nation==="?" || dst.nation==="?") return "unknown";
    return src.nation===dst.nation ? "ally" : "enemy";
  }

  function damageGroup(s,e,mode) {
    if (mode==="attackerType" || mode==="victimType") {
      const type=s.units.get(mode==="attackerType"?e.a:e.b)?.type || "兵种未明";
      return [type,type];
    }
    if (mode==="element") return [e.damage_type || "未注明",e.damage_type || "未注明"];
    if (mode==="actor") return [String(e.a),name(s,e.a)];
    if (mode==="victim") return [String(e.b),name(s,e.b)];
    return [e.kind+"/"+e.name,e.name];
  }

  function efficiency(s, mode, nation) {
    const grouped=new Map();
    function group(uid,spell) {
      const byUnit=mode==="caster", key=byUnit?uid:spell;
      if (!grouped.has(key)) grouped.set(key,{key:"eff/"+key, label:byUnit?name(s,uid):spell||"法术未明",
        nation:byUnit?side(s,uid):null, caster:byUnit?uid:null, attempts:[],events:[],orders:[],drains:0,own:0,given:0});
      return grouped.get(key);
    }
    for (const script of s.data.magic.scripts||[]) {
      if (nation && String(side(s,script.uid))!==nation) continue;
      for (const o of script.orders) if (o.spell)
        group(script.uid,o.name).orders.push({...o,uid:script.uid,opening:script.opening});
    }
    for (const a of s.data.magic.attempts) {
      if (nation && String(side(s,a.a))!==nation) continue;
      group(a.a,a.name).attempts.push(a);
    }
    for (const e of s.data.events) {
      if (e.kind!=="spell" || (nation && String(e.side)!==nation)) continue;
      group(e.a,e.name).events.push(e);
    }
    for (const d of s.data.magic.drains) {
      if (nation && String(side(s,d.master))!==nation) continue;
      const g=group(d.master,d.name);
      g.drains++;
      for (const f of d.shares) {
        if (f.uid==null) continue;
        if (f.uid===d.master) g.own+=f.gain;
        else g.given+=f.gain;
      }
    }
    if (s.estimate && mode==="spell") for (const hint of s.data.magic.summons) {
      if (nation && String(hint.nation)!==nation) continue;
      const g=group(null,hint.spell);
      const units=hint.ids.map(uid=>s.units.get(uid)).filter(Boolean);
      (g.indirect??=[]).push({...hint,hp:sum(units,"hp"),taken:sum(units,"taken"),kills:sum(units,"kills"),
        enemy:sum(units,"enemy"),friendly:sum(units,"friendly"),unknown:sum(units,"unknown")});
      g.summonHp=(g.summonHp||0)+sum(units,"hp");
    }
    return [...grouped.values()].map(g=>Object.assign(g,castStats(g.attempts,g.events,s.data.truncated,g.orders)));
  }

  const rolls=e=>e.resists || (e.mr?[{i:e.mr_i,target:e.check_target??e.b,result:e.mr}]:[]);
  function spellStats(events) {
    let checks=0,passed=0,reduced=0,impacts=0,off=0,checkedCasts=0;
    for (const e of events) {
      for (const mr of rolls(e)) {
        checks++;
        if (mr.result==="fail") passed++;
        if (mr.result==="reduce") reduced++;
      }
      if (e.cast && rolls(e).length) checkedCasts++;
      for (const [x,y] of e.impacts||[]) {
        impacts++;
        if (x!==e.aim[0] || y!==e.aim[1]) off++;
      }
    }
    return {checks,passed,reduced,checkedCasts,penetration:mean(100*passed,checks),
      impacts,off,scatter:mean(100*off,impacts)};
  }
  function castStats(attempts, events, truncated, orders=[]) {
    const count = key=>attempts.filter(x=>x.result===key).length;
    const casts=events.filter(e=>e.cast).length;
    const prepared=attempts.length-count("unmatched"), completed=count("completed");
    const enemy=sum(events,"enemy");
    const done=orders.filter(o=>o.hit!=null).length;
    return {prepared,casts,completed,changed:count("changed"),interrupted:count("interrupted")+count("unmatched"),
      uncertain:count("pending")+count("replaced"),rate:truncated?null:mean(100*completed,prepared),
      average:truncated?null:mean(enemy,casts),hp:sum(events,"hp"),friendly:sum(events,"friendly"),
      enemy,unknown:sum(events,"uncertainDamage"),fatigue:sum(events,"fatigue"),
      ...spellStats(events),done,planned:orders.length,missing:orders.length-done,
      scriptRate:truncated?null:mean(done*100,orders.length),scriptLabel:orders.length?done+"/"+orders.length:"—"};
  }

  function network(s) {
    const nodes=new Map(),edges=new Map(), sessions=[];
    function person(uid) {
      if (!nodes.has(uid)) nodes.set(uid,{key:"member/"+uid,member:uid,label:name(s,uid),nation:side(s,uid),
        roles:new Set(),systems:new Set(),joins:[],sessions:[],transfers:[],personal:[],backlashes:[]});
      return nodes.get(uid);
    }
    for (const e of s.data.events) {
      if (!e.cast || e.a<0) continue;
      const m=circle.exec(e.name);
      if (!m) continue;
      const u=person(e.a);
      u.roles.add(m[2]); u.systems.add(systemNames[m[1]]); u.joins.push(e.i);
    }
    for (const b of s.data.magic.backlash) person(b.uid).backlashes.push(b.i);
    for (const d of s.data.magic.drains) {
      const m=person(d.master);
      m.roles.add("Master"); m.sessions.push(d); sessions.push(d);
      for (const f of d.shares) {
        if (f.uid==null) continue;
        const u=person(f.uid);
        const link={d,f};
        u.personal.push(link);
        if (f.uid===d.master) continue;
        u.roles.add("Slave");
        const key=d.master+"/"+f.uid;
        if (!edges.has(key)) edges.set(key,{key,master:d.master,slave:f.uid,label:m.label+" → "+u.label,
          nation:m.nation,transfers:[]});
        edges.get(key).transfers.push(link);
        m.transfers.push(link); u.transfers.push(link);
      }
    }
    for (const g of edges.values()) {
      const fatigue=g.transfers.map(x=>x.f);
      Object.assign(g,shareStats(fatigue),{times:fatigue.length,received:sum(fatigue,"gain"),
        average:mean(sum(fatigue,"gain"),fatigue.length),masterRole:true,slaveRole:true});
    }
    for (const g of nodes.values()) {
      const sent=g.transfers.filter(x=>x.d.master===g.member);
      const got=g.personal.filter(x=>x.d.master!==g.member);
      const own=g.personal.filter(x=>x.d.master===g.member);
      Object.assign(g,shareStats(g.personal.map(x=>x.f)),{role:[...g.roles].map(r=>r==="Master"?"主人":"奴隶").join("/")||"未明",
        system:[...g.systems].join("/")||"未注明",
        partners:unique(g.transfers.map(x=>x.d.master===g.member ? x.f.uid : x.d.master)).length,
        times:g.sessions.length+got.length,given:sum(sent.map(x=>x.f),"gain"),
        received:sum(got.map(x=>x.f),"gain"),own:sum(own.map(x=>x.f),"gain"),
        masterRole:g.roles.has("Master"),slaveRole:g.roles.has("Slave"),
        backlash:g.backlashes.length,deathLabel:s.units.get(g.member)?.deathLabel ?? "—"});
    }
    return {nodes:[...nodes.values()],edges:[...edges.values()],sessions,byPair:edges};
  }
  function shareStats(fatigue) {
    return {peak:fatigue.length?fatigue.reduce((n,f)=>Math.max(n,f.after),0):null,
      hot:fatigue.filter(f=>f.after>=100).length, estimated:fatigue.filter(f=>f.method==="order").length};
  }

  function networkTotals(list, mode) {
    if (mode==="members") return [list.filter(x=>x.masterRole).length,list.filter(x=>x.slaveRole).length,
      unique(list.flatMap(x=>[...x.sessions.map(d=>d.i),...x.transfers.map(t=>t.d.i)])).length,
      sum(unique(list.flatMap(x=>x.transfers)).map(t=>t.f),"gain")];
    return [unique(list.map(x=>x.master)).length,unique(list.map(x=>x.slave)).length,
      unique(list.flatMap(x=>x.transfers.map(t=>t.d.i))).length,sum(list,"received")];
  }
  return {groups,results,columns,direction,damageGroup,efficiency,castStats,network,networkTotals,rolls,spellStats};
})();
if (typeof module!=="undefined") module.exports=CombatMetrics;
