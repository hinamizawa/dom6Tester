"use strict";

// The map is usable while the background illustration is being made.
const Atlas = (() => {
  const notice=id("terrain-status"), navigation=document.querySelector(".map-navigation");
  let worker, viewport;
  function defaults(values) {
    if (["repeat","single","map"].includes(values.map_wrap)) id("map-wrap").value=values.map_wrap;
    id("layer-borders").checked=values.nation_borders!==false;
    updateLayers();
    if ([4,8,16].includes(values.model_density)) id("model-density").value=String(values.model_density);
  }
  function clear() {
    worker?.terminate();
    worker=null;
    notice.hidden=true;
  }
  function landFor(map,source,original) {
    const underground=map.anchors.some(([, ,types])=>types[0]==="wall");
    return map.anchors.map(([, , types], i) => {
      const p=source.provinces[map.first+i];
      if (types[0]==="wall") return {types:["wall"]};
      if (!p || p.hidden) return {types:original ? types : [underground ? "wall" : "fog"], concealed:true};
      return {types:p.terrain?.split("+") ?? types, winter:p.field?.cold>0, owner:p.owner || null};
    });
  }
  // Each preview owns its own worker. A delayed response from the historical
  // map must never repaint or cancel an active campaign.
  function illustrate(map,complete,fallback) {
    const task=new Worker("terrain.js");
    task.onmessage=({data})=>{
      task.terminate();
      complete(data);
    };
    task.onerror=e=>{
      e.preventDefault();
      task.terminate();
      fallback();
    };
    task.postMessage({width:map.width,height:map.height,pixels:map.pixels,heights:map.heights,anchors:map.land,wrap:map.wrap});
    return task;
  }
  function prepare(map) {
    clear();
    const original=layers.relief;
    map.land=landFor(map,info,original);
    if (map.original!==original) {
      map.original=original;
      map.art=null;
      map.paths=null;
    }
    if (!layers.grain || map.art) return;
    notice.textContent="正在绘制地形…";
    notice.hidden=false;
    function fallback() {
      clear();
      notice.textContent="地形插画不可用 · 已切换简图";
      notice.hidden=false;
    }
    try {
      const task=worker=illustrate(map,data=>{
        if (worker!==task || plane!==map) return;
        clear();
        map.art=data;
        paintPlane();
        render();
      },()=>{
        if (worker===task && plane===map) fallback();
      });
    } catch { fallback(); }
  }

  // Join adjacent pixel edges once per plane. Separate one-pixel subpaths
  // would restart every dash and make an uncertain boundary look solid.
  function borderPath(graph,stride) {
    const path=new Path2D();
    function walk(start) {
      let at=start;
      path.moveTo(at%stride,Math.floor(at/stride));
      do {
        const next=graph.get(at).pop(), exits=graph.get(next);
        exits.splice(exits.indexOf(at),1);
        if (next===start) { path.closePath(); break; }
        const x=next%stride, y=Math.floor(next/stride);
        if (exits.length!==1) { path.lineTo(x,y); break; }
        const end=exits[0];
        if (end-next!==next-at) path.lineTo(x,y);
        at=next;
      } while (true);
    }
    // Start at open ends or junctions, then draw enclosed territories.
    for (const [v,edges] of graph) if (edges.length!==2) while (edges.length) walk(v);
    for (const [v,edges] of graph) if (edges.length) walk(v);
    return path;
  }

  // Cache outlines separately so changing a selection never repaints terrain.
  function paint(map, ctx, political) {
    const {width:w,height:h,pixels,land,wrap=[false,false]}=map, art=layers.grain && map.art?.pixels;
    const colors=[rgb("#26343b")], walls=[true], owners=[null];
    const mist=layers.mist && map.original && rgb("#26343b");
    for (const [i, p] of land.entries()) {
      const kind=p.types[0], wall=kind==="wall";
      const owner=political && p.owner ? ownerColors.get(p.owner) : null;
      const base=political && !p.concealed && !wall ? owner ?? unknownOwner[1] :
        map.terrain[kind]?.[1] ?? "#313e42";
      colors.push(rgb(base));
      owners.push(political && owner ? rgb(owner) : null);
      walls.push(wall);
    }
    const paint=ctx.createImageData(w,h), bytes=paint.data;
    const trace=!map.paths;
    if (trace) map.paths=colors.map(()=>new Path2D());
    const known=new Map(), uncertain=new Map();
    function segment(graph,a,b) {
      if (!graph.has(a)) graph.set(a,[]);
      if (!graph.has(b)) graph.set(b,[]);
      graph.get(a).push(b);
      graph.get(b).push(a);
    }
    function edge(p,q,x,y,dx,dy) {
      for (const n of [p,q]) {
        const path=map.paths[n];
        if (!path || walls[n]) continue;
        path.moveTo(x,y);
        path.lineTo(x+dx,y+dy);
      }
      if (!p || !q || walls[p] || walls[q]) return;
      // Compare field ownership in this observer's turn, never flag colours,
      // the current army picker, a fort garrison or a past battle winner.
      const a=land[p-1]?.owner, b=land[q-1]?.owner;
      if (a===b || (!a && !b)) return;
      const graph=a && b ? known : uncertain;
      const start=y*(w+1)+x, end=start+dx+dy*(w+1);
      segment(graph,start,end);
      // Mirror real wrap seams for a single-copy view. Map tiling alone
      // never creates contact between the two ends of a flat map.
      if (!x && dy) segment(graph,start+w,end+w);
      if (!y && dx) segment(graph,start+h*(w+1),end+h*(w+1));
    }
    for (let y=0,i=0;y<h;y++) for (let x=0;x<w;x++,i++) {
      const p=pixels[i], west=x ? pixels[i-1] : wrap[0] ? pixels[i+w-1] : 0,
        north=y ? pixels[i-w] : wrap[1] ? pixels[i+pixels.length-w] : 0;
      const left=p!==west && !(walls[p] && walls[west]);
      const top=p!==north && !(walls[p] && walls[north]);
      if (trace && left) edge(p,west,x,y,0,1);
      if (trace && top) edge(p,north,x,y,1,0);
      if (trace && x===w-1 && !wrap[0]) edge(p,0,w,y,0,1);
      if (trace && y===h-1 && !wrap[1]) edge(p,0,x,h,1,0);
      const index=i*4,c=colors[p] ?? colors[0],t=owners[p];
      if (left || top) {
        bytes[index]=48; bytes[index+1]=52; bytes[index+2]=43;
      } else if (art && t) {
        const strong=(!wrap[0] && (x<4 || x>=w-4) || !wrap[1] && (y<4 || y>=h-4) ||
          pixels[x>3?i-4:i+w-4]!==p || pixels[y>3?i-w*4:i+pixels.length-w*4]!==p ||
          pixels[x<w-4?i+4:i-w+4]!==p || pixels[y<h-4?i+w*4:i-pixels.length+w*4]!==p);
        const alpha=strong ? .89 : .48;
        for (let j=0;j<3;j++) bytes[index+j]=art[index+j]*(1-alpha)+t[j]*alpha;
      } else {
        bytes[index]=art ? art[index] : c[0];
        bytes[index+1]=art ? art[index+1] : c[1];
        bytes[index+2]=art ? art[index+2] : c[2];
      }
      if (mist && land[p-1]?.concealed) {
        for (let j=0;j<3;j++) bytes[index+j]=.48*bytes[index+j]+.52*mist[j];
      }
      bytes[index+3]=255;
    }
    if (trace) map.borders={known:borderPath(known,w+1), uncertain:borderPath(uncertain,w+1)};
    ctx.putImageData(paint,0,0);
  }

  function borders(map,ctx,scale) {
    if (!layers.borders || !map.borders) return;
    ctx.save();
    ctx.lineCap=ctx.lineJoin="round";
    const size=Math.min(1.4,.72+.48*scale);
    function line(path,width,color) {
      ctx.strokeStyle=color;
      ctx.lineWidth=width*size/scale;
      ctx.stroke(path);
    }
    ctx.setLineDash([3.5*size/scale,6*size/scale]);
    line(map.borders.uncertain,2.6,"#282124cc");
    line(map.borders.uncertain,1.05,"#fff6db");
    ctx.setLineDash([]);
    line(map.borders.known,3.9,"#211d29");
    line(map.borders.known,1.55,"#fff9e7");
    ctx.restore();
  }

  function highlight(markers,w,h) {
    const items=new Map(markers);
    if (province && !items.has(province)) items.set(province,[]);
    if ((!items.size && !layers.borders) || !plane.paths || !view.scale) return;
    context.save();
    context.lineCap="round";
    const {scale,x,y}=view;
    const {repeatX,repeatY}=plane.projection;
    for (let col=repeatX?Math.floor(-x/scale/plane.width):0;col<=(repeatX?(w-x)/scale/plane.width:0);col++) {
      for (let row=repeatY?Math.floor(-y/scale/plane.height):0;row<=(repeatY?(h-y)/scale/plane.height:0);row++) {
        context.save();
        context.translate(col*plane.width,row*plane.height);
        borders(plane,context,scale);
        for (const [num,sides] of items) {
          const path=plane.paths[num-plane.first+1];
          if (!path) continue;
          context.lineWidth=(num===province ? 4.4 : 3.4)/scale;
          context.strokeStyle="#17271ecc";
          context.stroke(path);
          context.lineWidth-=1.9/scale;
          context.strokeStyle=sides.length ? selectionColors[sides[0]] : "#ffe39b";
          context.stroke(path);
          if (sides.length>1) {
            context.strokeStyle=selectionColors[sides[1]];
            context.lineWidth=.9/scale;
            context.stroke(path);
          }
        }
        context.restore();
      }
    }
    context.restore();
  }

  function zoom(factor,x=canvas.clientWidth/2,y=canvas.clientHeight/2) {
    if (!plane) return;
    const scale=Math.max(.05, Math.min(4, view.scale*factor));
    view.x=x-(x-view.x)*scale/view.scale;
    view.y=y-(y-view.y)*scale/view.scale;
    view.scale=scale;
    render();
  }
  const wide=id("map-wide");
  function expand(active) {
    document.querySelector(".map-area").classList.toggle("expanded",active);
    wide.title=active ? "收起地图 (Esc)" : "展开地图";
    wide.setAttribute("aria-label",wide.title);
    wide.setAttribute("aria-pressed",String(active));
  }
  on(wide,"click",()=>expand(wide.getAttribute("aria-pressed")!=="true"));
  on(id("zoom-in"),"click",()=>zoom(1.35));
  on(id("zoom-out"),"click",()=>zoom(1/1.35));
  document.addEventListener("keydown",e=>{
    if (e.key==="Escape" && !e.defaultPrevented && !document.querySelector("dialog[open],#map-layers[open]")) expand(false);
  });
  canvas.addEventListener("keydown",e=>{
    if (!plane || e.ctrlKey || e.metaKey || e.altKey) return;
    switch(e.key) {
      case "ArrowLeft": view.x+=60; break;
      case "ArrowRight": view.x-=60; break;
      case "ArrowUp": view.y+=60; break;
      case "ArrowDown": view.y-=60; break;
      case "+": case "=": zoom(1.25); break;
      case "-": zoom(.8); break;
      case "0": fit(); break;
      default: return;
    }
    e.preventDefault();
    render();
  });
  function visible(active) {
    navigation.hidden=!active;
    if (!active) {
      viewport=null;
      clear();
      expand(false);
    } else if (canvas.clientWidth && canvas.clientHeight) {
      viewport={width:canvas.clientWidth,height:canvas.clientHeight};
    }
  }
  function resize() {
    if (!plane) return render();
    const w=canvas.clientWidth,h=canvas.clientHeight;
    if (!w || !h) return;
    if (!viewport) return fit();
    const old=Math.min(viewport.width/plane.width,viewport.height/plane.height);
    if (Math.abs(view.scale-old)<1e-7 && province===null) return fit();
    // Preserve the point under the centre when expanding a zoomed map.
    view.x+=(w-viewport.width)/2;
    view.y+=(h-viewport.height)/2;
    render();
  }
  return {defaults,landFor,illustrate,prepare,paint,borders,highlight,visible,zoom,resize};
})();
