"use strict";

// Campaign geography only. The marker and roster readers never consult this model.
const MapAnalysis = (scout => {
  const bits = [["深海",2052],["海洋",4],["森林",128],["沼泽",32],["荒地",64],
    ["高地",16],["农田",256],["山地",8388608],["洞穴",4096],["淡水",8]];
  const seasons = {open:4, winter:5, summer:6, closed:7, observed:4};
  function terrain(mask) {
    const types = bits.filter(([,flag])=>(mask & flag)===flag && (flag!==4 || !(mask & 2048))).map(([name])=>name);
    if (!types.some(t=>t!=="淡水")) types.unshift("平原");
    return types;
  }
  function read(info) {
    const {tiles,edges,gates,walls,partial,warnings}=info.geography;
    const lands=new Map(), capitals=[], thrones=[];
    for (const [key,[hex,population]] of Object.entries(tiles)) {
      const n=Number(key), current=info.provinces[n] ?? {}, base=BigInt(hex);
      const known=!current.hidden && current.terrain_bits!=null;
      const explored=known && !(BigInt(current.terrain_bits) & (1n<<32n));
      const mask=Number(BigInt.asUintN(32,explored ? BigInt(current.terrain_bits) : base));
      const initial=Number(BigInt.asUintN(32,base));
      // The opening template has flags beyond the low terrain word (Nexus and coast).
      const generation=scout.terrainInfo({independent:{original:hex}});
      const p=info.planes.find(plane=>plane.first<=n && n<=plane.last);
      if (!p) continue;
      lands.set(n,{n,first:p.first,mask,initial,generation,population,explored,water:!!(mask&4),
        deep:(mask&2052)===2052,owner:explored ? current.owner ?? null : null,
        cold:explored ? current.field?.cold : null, types:generation.template===2**35 ? ["枢纽"] : terrain(mask),
        fort:explored && !!current.fort,throne:explored && !!current.throne});
      if (explored && current.capital) capitals.push(n);
      if (explored && current.throne) thrones.push(n);
    }
    return {lands,capitals,thrones,edges,gates,walls,partial,warnings:[...warnings]};
  }

  function counts(world,accept=()=>true) {
    const r={total:0,explored:0,water:0,deep:0,cave:0,forts:0,thrones:0,terrain:new Map(),owners:new Map()};
    for (const p of world.lands.values()) {
      if (!accept(p)) continue;
      r.total++;
      r.explored+=+p.explored;
      r.water+=+p.water;
      r.deep+=+p.deep;
      r.cave+=+(p.first!==1);
      if (p.fort) r.forts++;
      if (p.throne) r.thrones++;
      r.owners.set(p.owner,(r.owners.get(p.owner)??0)+1);
      for (const t of p.types) r.terrain.set(t,(r.terrain.get(t)??0)+1);
    }
    r.land=r.total-r.water;
    return r;
  }

  function graph(world,season="open",travel="all") {
    if (!Object.hasOwn(seasons,season) || !["land","surface","all","water"].includes(travel)) throw Error("地图范围无效");
    const g=new Map();
    for (const [n,p] of world.lands) {
      if (travel==="surface" && p.first!==1) continue;
      if (travel==="water" ? !p.water : travel!=="all" && p.water) continue;
      g.set(n,[]);
    }
    function add(a,b) {
      if (!g.has(a) || !g.has(b)) return;
      g.get(a).push(b);
      g.get(b).push(a);
    }
    for (const [a,b,border] of world.edges) {
      if (border & seasons[season] || !g.has(a) || !g.has(b)) continue;
      if (season==="observed" && border&3) {
        const ca=world.lands.get(a).cold, cb=world.lands.get(b).cold;
        if (border&1 && !(ca<0 && cb<0)) continue;
        if (border&2 && !(ca>0 && cb>0)) continue;
      }
      add(a,b);
    }
    for (const [a,b] of world.gates) add(a,b);
    for (const links of g.values()) links.sort((a,b)=>a-b);
    return g;
  }

  function walk(g,start) {
    const dist=new Map(), prev=new Map(), queue=[];
    if (g.has(start)) { dist.set(start,0);queue.push(start); }
    for (let i=0;i<queue.length;i++) {
      const n=queue[i];
      for (const next of g.get(n)) if (!dist.has(next)) {
        dist.set(next,dist.get(n)+1);
        prev.set(next,n); queue.push(next);
      }
    }
    function route(goal) {
      if (!dist.has(goal)) return [];
      const path=[goal];
      while (goal!==start) path.push(goal=prev.get(goal));
      return path.reverse();
    }
    return {dist,route};
  }

  // Iterative Tarjan traversal avoids hitting the JS stack limit on narrow maps.
  function cuts(g) {
    const critical=new Set(), order=new Map(), low=new Map(), bridges=[];
    let parts=0;
    for (const source of g.keys()) {
      if (order.has(source)) continue;
      parts++;
      const stack=[];
      function visit(node,from) {
        order.set(node,order.size); low.set(node,order.get(node));
        stack.push({node,from,i:0,children:0});
      }
      visit(source,null);
      while (stack.length) {
        const top=stack.at(-1), {node,from}=top;
        const peers=g.get(node);
        if (top.i<peers.length) {
          const next=peers[top.i++];
          if (next===from) continue;
          if (!order.has(next)) { top.children++;visit(next,node); }
          else low.set(node,Math.min(low.get(node),order.get(next)));
        } else {
          stack.pop();
          if (from==null) {
            if (top.children>1) critical.add(node);
          } else {
            if (from!==source && low.get(node)>=order.get(from)) critical.add(from);
            if (low.get(node)>order.get(from)) bridges.push([from,node]);
            low.set(from,Math.min(low.get(node),low.get(from)));
          }
        }
      }
    }
    return {critical,bridges,parts};
  }

  // Maximum number of routes from a start to any rival, disjoint except
  // at their endpoints. Unit capacity on every intermediate province.
  function exits(g,start,rivals) {
    if (!g.has(start) || !rivals.size) return 0;
    const out=2*start+1, sink=-1, net=new Map();
    function edge(a,b,c=1) {
      if (!net.has(a)) net.set(a,new Map());
      if (!net.has(b)) net.set(b,new Map());
      net.get(a).set(b,c); net.get(b).set(a,0);
    }
    for (const [n,links] of g) {
      if (rivals.has(n)) { edge(n*2,sink,links.length); continue; }
      if (n!==start) edge(n*2,n*2+1);
      for (const other of links) if (other!==start) edge(n*2+1,other*2);
    }
    let amount=0;
    while (amount<g.get(start).length) {
      const seen=new Map([[out,null]]), q=[out];
      for (let i=0;i<q.length && !seen.has(sink);i++) {
        for (const [n,capacity] of net.get(q[i])) if (capacity>0 && !seen.has(n)) {
          seen.set(n,q[i]);q.push(n);
        }
      }
      if (!seen.has(sink)) break;
      for (let b=sink;b!==out;) {
        const a=seen.get(b);
        net.get(a).set(b,net.get(a).get(b)-1);
        net.get(b).set(a,net.get(b).get(a)+1);
        b=a;
      }
      amount++;
    }
    return amount;
  }

  // These are transparent opportunity indices. No hidden province value or
  // troop strength is inferred. Count overlapping terrain once per index.
  function balance(world,g,estimates=null) {
    const origins=world.capitals.filter(n=>g.has(n));
    const thrones=new Set(world.thrones.filter(n=>g.has(n)));
    const fields=new Map(),rows=[];
    for (const home of origins) {
      const d=walk(g,home).dist, others=new Set(origins.filter(n=>n!==home));
      const nearest=keys=>[...keys].reduce((v,n)=>Math.min(v,d.get(n)??Infinity),Infinity);
      rows.push({home,d,near:nearest(others),throne:nearest(thrones),routes:exits(g,home,others),
        ring:g.get(home).length,two:[...d.values()].filter(x=>x>0 && x<=2).length,
        area:0,solo:0,safe:0,early:0,thrones:0,farm:0,industry:0,magic:0,
        cave:nearest([...d.keys()].filter(n=>world.lands.get(n).first!==1)),
        population:0,resourceEstimate:0,siteEstimate:0,guards:0,missingEstimate:false});
    }
    for (const [n,p] of world.lands) {
      if (!g.has(n)) continue;
      let best=Infinity,second=Infinity,seats=[];
      for (const row of rows) {
        const steps=row.d.get(n);
        if (steps==null) continue;
        if (steps<best) { second=best;best=steps;seats=[row]; }
        else if (steps===best) { seats.push(row);second=best; }
        else second=Math.min(second,steps);
      }
      const who=seats.map(s=>s.home);
      fields.set(n,{who,best,second});
      for (const s of seats) {
        const share=1/seats.length;
        s.area+=share;
        if (best<=2) s.early+=share;
        if (seats.length===1) s.solo++;
        if (second>=best+2) s.safe++;
        if (thrones.has(n)) s.thrones+=share;
        if (p.initial & 256) s.farm+=share;
        if (p.initial & (128|16|8388608)) s.industry+=share;
        if (p.initial & 1024) s.magic+=share;
        if (estimates) {
          const value=estimates.get(n);
          s.population+=share*value.people;
          s.resourceEstimate+=share*value.resources;
          s.siteEstimate+=share*value.sites;
          if (value.guards==null) s.missingEstimate=true;
          else s.guards+=share*value.guards;
        }
      }
    }
    return {rows,fields};
  }

  // Comparative terrain proxies from TerwalEast/dom6tester fad66b7b,
  // atlas/economy.py. Use our existing 6.40 rules for expected defenders.
  function estimates(world,provinces,era,strength,rules,book) {
    const traits=new Map([[4,[9200,11,12]],[2052,[5650,12,16]],[256,[15600,7,7]],
      [32,[6200,9,16]],[64,[2850,8,19]],[16,[5900,18,14]],[128,[7500,15,14]],
      [8388608,[6100,19,16]],[4096,[7800,13,14]],[0,[9800,10,10]]]);
    const coast=new Set(), cache=new Map(), values=new Map();
    for (const [a,b] of world.edges) if ((world.lands.get(a).initial^world.lands.get(b).initial)&4)
      coast.add(world.lands.get(a).initial&4 ? b : a);
    const starts=new Set(world.capitals);
    for (const [n,p] of world.lands) {
      const m=p.initial, kind=(m&2052)===2052 ? 2052 : [...traits.keys()].find(t=>(m&t)===t);
      const [base,res,sites]=traits.get(kind), scale=m&2 ? 1.32 : m&1 ? .72 : 1;
      const people=p.population ?? Math.round(base*scale*(m&8?1.1:1)/10)*10;
      const terrain=p.generation.template, coastal=p.generation.coast || coast.has(n);
      const vp=p.throne ? (provinces[n]?.throne?.level??0) : 0;
      const key=[terrain,people,coastal,vp].join("/");
      let guards=0;
      if (vp<0 || vp>3) guards=null;
      else if (!starts.has(n)) {
        if (!cache.has(key)) {
          const model=rules.calculate(book,{era,strength,population:people,terrain,vp,coast:coastal});
          const count=model.base.reduce((sum,e)=>{
            const roster=rules.roster([e.row],model.ctx.s);
            return sum+(roster.soldiers+roster.commanders)*rules.numeric(e.p);
          },0);
          cache.set(key,model.base.length ? count : null);
        }
        guards=cache.get(key);
      }
      values.set(n,{people,resources:Math.round(res*scale),sites:sites+(m&1024?8:0),guards});
    }
    return values;
  }

  function csv(headings,rows) {
    function field(value) {
      let s=String(value??"");
      if (typeof value==="string" && /^[\s\uFEFF]*[=+@-]/.test(s)) s="'"+s;
      return '"'+s.replaceAll('"','""')+'"';
    }
    return "\uFEFF"+[headings,...rows].map(r=>r.map(field).join(",")).join("\r\n");
  }
  return {read,terrain,counts,graph,walk,cuts,exits,balance,estimates,csv};
})(typeof module!=="undefined" ? require("./independent_scout.js") : IndependentScout);
if (typeof module!=="undefined") module.exports=MapAnalysis;
