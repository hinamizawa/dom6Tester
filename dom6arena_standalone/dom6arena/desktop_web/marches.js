"use strict";

// Lane assignment adapted from TerwalEast/dom6tester fad66b7b. Draw in local
// camera coordinates so panning across many copies keeps hit testing aligned.
globalThis.Marches = (() => {
  const kinds = {1:"移动", 2:"潜行", 46:"移动后巡逻"};
  const colours = {1:"#f65b47", 2:"#f5f0e7", 46:"#68def2"};
  const touch = (r,p) => r.origin===p || r.destination===p;
  function lanes(routes) {
    const pairs=new Map(), result=[];
    for (const r of routes) {
      const key=[Math.min(r.origin,r.destination),Math.max(r.origin,r.destination)].join("/");
      if (!pairs.has(key)) pairs.set(key,[]);
      pairs.get(key).push(r);
    }
    for (const group of pairs.values()) {
      group.sort((a,b)=>a.origin-b.origin || a.code-b.code);
      for (const [i,r] of group.entries())
        result.push({r,lane:(r.origin<r.destination?1:-1)*(i-(group.length-1)/2)});
    }
    return result;
  }

  // For a non-repeating display of a wrapped map, clip both seam copies at
  // the physical map edges. Repeating the picture alone does not imply wrap.
  function layout(map,camera,frame,w,h,routes) {
    const sx=map.width*camera.scale, sy=map.height*camera.scale;
    const offsets=(repeat,wrap,origin,size,limit)=>{
      const first=repeat?Math.floor(-origin/size):0;
      const last=repeat?Math.floor((limit-origin)/size):0;
      const pad=wrap?1:0;
      return Array.from({length:last-first+1+2*pad},(_,i)=>origin+(first+i-pad)*size);
    };
    const [wx,wy]=map.wrap||[];
    const xs=offsets(frame.repeatX,wx,camera.x,sx,w), ys=offsets(frame.repeatY,wy,camera.y,sy,h);
    const clip=[frame.repeatX?0:camera.x,frame.repeatY?0:camera.y,frame.repeatX?w:sx,frame.repeatY?h:sy];
    const shortest=(v,n,wrap)=>wrap && Math.abs(v)>n/2 ? v-Math.sign(v)*n : v;
    const paths=[], portals=new Map();
    for (const {r,lane} of lanes(routes)) {
      const a=map.anchors[r.origin-map.first], b=map.anchors[r.destination-map.first];
      if ((!a&&!b) || a?.[2]?.[0]==="wall" || b?.[2]?.[0]==="wall") continue;
      const [ax,ay]=a||b, remote=!a?r.origin:!b?r.destination:null;
      const x0=(ax+.5)*camera.scale,y0=(ay+.5)*camera.scale;
      let dx,dy;
      if (!remote) {
        dx=shortest((b[0]-ax)*camera.scale,sx,wx);
        dy=shortest((b[1]-ay)*camera.scale,sy,wy);
      } else {
        const local=a?r.origin:r.destination, n=portals.get(local)||0;
        portals.set(local,n+1);
        dx=(x0>sx/2?-1:1)*(55+n%3*28);
        dy=(y0>sy/2?-1:1)*(40+Math.floor(n/3)*23);
      }
      const length=Math.hypot(dx,dy);
      if (length<3) continue;
      const ux=dx/length,uy=dy/length,shift=lane*Math.min(13,length*.2),gap=Math.min(15,length*.2);
      for (const tx of xs) for (const ty of ys) {
        let x=x0+tx-uy*shift,y=y0+ty+ux*shift;
        if (x+Math.min(0,dx)>w+24 || x+Math.max(0,dx)<-24 ||
            y+Math.min(0,dy)>h+24 || y+Math.max(0,dy)<-24) continue;
        const tag=remote && {x:x+dx,y:y+dy,n:remote};
        const start=a?gap:length-17, end=a?length-(tag?17:gap):gap;
        const stroke=Math.max(1.7,Math.min(10,Math.abs(end-start)*.2,2.6+.94*Math.log2(r.count)));
        paths.push({r,tag,stroke,x:x+start*ux,y:y+start*uy,ex:x+end*ux,ey:y+end*uy});
      }
    }
    return {clip,paths};
  }
  let last=null;
  function draw(ctx,map,camera,w,h,routes,focus) {
    last=null;
    if (!routes?.length) return;
    last=layout(map,camera,map.projection,w,h,routes);
    const {clip,paths}=last;
    const highlight=routes.some(r=>touch(r,focus));
    ctx.save();
    ctx.beginPath();ctx.rect(...clip);ctx.clip();
    ctx.textAlign="center";ctx.textBaseline="middle";ctx.font="bold 11px system-ui";
    for (const {r,x,y,ex,ey,stroke,tag} of paths) {
      const angle=Math.atan2(ey-y,ex-x), length=Math.hypot(ex-x,ey-y);
      const head=Math.min(length*.4,5+stroke*1.3), colour=colours[r.code];
      ctx.save();ctx.translate(x,y);ctx.rotate(angle);
      ctx.globalAlpha=highlight&&!touch(r,focus) ? .52 : .96;
      ctx.lineJoin="round";ctx.lineCap="round";
      for (const extra of [3,0]) {
        ctx.beginPath();ctx.moveTo(0,0);ctx.lineTo(length-head*.65,0);
        ctx.setLineDash(r.code===2?[5,6]:[]);
        ctx.strokeStyle=extra?"#20222a":colour;ctx.lineWidth=stroke+extra;ctx.stroke();
        ctx.setLineDash([]);
      }
      ctx.beginPath();ctx.moveTo(length,0);ctx.lineTo(length-head,-head*.67);ctx.lineTo(length-head,head*.67);ctx.closePath();
      ctx.strokeStyle="#20222a";ctx.lineWidth=2;ctx.stroke();ctx.fillStyle=colour;ctx.fill();
      ctx.restore();
      if (tag) {
        const label="#"+tag.n;
        ctx.fillStyle="#142536";ctx.fillRect(tag.x-20,tag.y-9,40,18);
        ctx.fillStyle=colour;ctx.fillText(label,tag.x,tag.y);
      }
    }
    ctx.restore();
  }
  function hit(x,y) {
    if (!last) return;
    const [left,top,w,h]=last.clip;
    if (x<left||y<top||x>left+w||y>top+h) return;
    for (const p of last.paths) {
      const dx=p.ex-p.x,dy=p.ey-p.y, t=Math.min(1,Math.max(0,((x-p.x)*dx+(y-p.y)*dy)/(dx*dx+dy*dy)));
      if (Math.hypot(x-p.x-t*dx,y-p.y-t*dy)<=3+p.stroke/2 ||
          (p.tag&&Math.abs(x-p.tag.x)<20&&Math.abs(y-p.tag.y)<9)) return p.r;
    }
  }
  // Use the same grouped orders as the arrows. This deliberately includes
  // routes on other planes and groups stealth separately from open moves.
  function chooser({label,unit,person,open,action,current}) {
    const box=element("dialog"), picker=element("select"), detail=element("div");
    box.id="march-routes";
    box.setAttribute("aria-label","我方行军路线");
    picker.setAttribute("aria-label","全部位面的行军路线");
    let routes=null;
    function reset() {
      if (box.open) box.close();
      routes=null; picker.replaceChildren(); detail.replaceChildren();
    }
    function describe(){
      const route=routes?.[Number(picker.value)];
      if (!route || routes!==current()) return reset();
      const {origin,destination,leaders}=route;
      const go=(title,fn)=>action(title,()=>{
        const valid=routes===current() && routes?.includes(route);
        reset();
        if(valid) return fn();
      });
      const endpoints=element("div");
      endpoints.append(go("起点 "+label(origin),()=>locateProvince(origin)),
        go("终点 "+label(destination),()=>locateProvince(destination)),
        go("目的地军令",()=>open(destination)));
      detail.replaceChildren(endpoints,element("p",leaders.length+" 将 · 共 "+route.count+" 人 · 仅为当前命令, 不代表已抵达."));
      for (const c of leaders) {
        const leader=element("details");
        const link=(type,n)=>action(unit(type)+" #"+type+(n?" ×"+n:""),()=>{
          if (routes===current()) return globalThis.FieldGuide?.open("unit",type);
        });
        leader.append(element("summary",person(c)+" · "+unit(c.type)+" · "+c.count+" 人"),link(c.type));
        for (const group of c.groups) {
          const row=element("div","小队 "+group.slot+" ");
          for (const [type,n] of group.types) row.append(link(type,n));
          leader.append(row);
        }
        detail.append(leader);
      }
    }
    function show(focus){
      routes=current();
      if(!routes?.length || (focus && !routes.includes(focus))) return reset();
      options(picker,routes.map((r,i)=>[i,label(r.origin)+" → "+label(r.destination)+" · "+
        (kinds[r.code]||"命令 #"+r.code)+" · "+r.leaders.length+" 将 "+r.count+" 人"]));
      picker.value=String(Math.max(0,routes.indexOf(focus)));
      describe();
      box.showModal();
    }
    const button=action("行军路线",()=>show());
    button.setAttribute("aria-haspopup","dialog");
    button.hidden=true;
    picker.onchange=describe;
    box.onclose=()=>{if(!box.open)reset();};
    box.append(element("h2","我方行军 · 全部位面"),picker,action("关闭",reset),detail);
    document.body.append(box);
    function refresh(){
      const active=current();
      if (routes && routes!==active) reset();
      button.hidden=!active?.length;
      button.textContent="行军路线 · "+(active?.length||0);
    }
    return {button,show,refresh};
  }
  return {layout,draw,hit,kinds,chooser};
})();
if (typeof module!=="undefined") module.exports=globalThis.Marches;
