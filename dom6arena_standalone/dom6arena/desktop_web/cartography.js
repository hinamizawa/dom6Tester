"use strict";

// The map is usable while the background illustration is being made.
const Atlas = (() => {
  const notice=id("terrain-status"), navigation=document.querySelector(".map-navigation");
  let worker, viewport;
  function clear() {
    worker?.terminate();
    worker=null;
    notice.hidden=true;
  }
  function prepare(map) {
    clear();
    const original=layers.relief;
    const underground=map.anchors.some(([, ,types])=>types[0]==="wall");
    map.land = map.anchors.map(([, , types], i) => {
      const p=info.provinces[map.first+i];
      if (types[0]==="wall") return {types:["wall"]};
      if (!p || p.hidden) return {types:original ? types : [underground ? "wall" : "fog"], concealed:true};
      return {types:p.terrain?.split("+") ?? types, winter:p.field?.cold>0};
    });
    if (map.original!==original) {
      map.original=original;
      map.art=null;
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
      const task=worker=new Worker("terrain.js");
      task.onmessage=({data})=>{
        if (worker!==task || plane!==map) return;
        clear();
        map.art=data;
        paintPlane();
        render();
      };
      task.onerror=e=>{
        e.preventDefault();
        if (worker===task && plane===map) fallback();
      };
      task.postMessage({width:map.width,height:map.height,pixels:map.pixels,heights:map.heights,anchors:map.land});
    } catch { fallback(); }
  }

  // Cache outlines separately so changing a selection never repaints terrain.
  function paint(map, ctx, political) {
    const {width:w,height:h,pixels,land}=map, art=layers.grain && map.art?.pixels;
    const colors=[rgb("#26343b")], walls=[true], owners=[null];
    for (const [i, p] of land.entries()) {
      const kind=p.types[0], wall=kind==="wall";
      const owner=!wall && !p.concealed ? ownerColors.get(ownerAt(map.first+i)) : null;
      const base=political && !p.concealed && !wall ? owner ?? unknownOwner[1] :
        map.terrain[kind]?.[1] ?? "#313e42";
      colors.push(rgb(base));
      owners.push(political && owner ? rgb(owner) : null);
      walls.push(wall);
    }
    const paint=ctx.createImageData(w,h), bytes=paint.data;
    const trace=!map.paths;
    if (trace) map.paths=colors.map(()=>new Path2D());
    function edge(p,q,x,y,dx,dy) {
      for (const n of [p,q]) {
        const path=map.paths[n];
        if (!path || walls[n]) continue;
        path.moveTo(x,y);
        path.lineTo(x+dx,y+dy);
      }
    }
    for (let y=0,i=0;y<h;y++) for (let x=0;x<w;x++,i++) {
      const p=pixels[i], west=pixels[x?i-1:i+w-1], north=pixels[y?i-w:i+pixels.length-w];
      const left=p!==west && !(walls[p] && walls[west]);
      const top=p!==north && !(walls[p] && walls[north]);
      if (trace && left) edge(p,west,x,y,0,1);
      if (trace && top) edge(p,north,x,y,1,0);
      const index=i*4,c=colors[p] ?? colors[0],t=owners[p];
      if (left || top) {
        bytes[index]=48; bytes[index+1]=52; bytes[index+2]=43;
      } else if (art && t) {
        const strong=(pixels[x>3?i-4:i+w-4]!==p || pixels[y>3?i-w*4:i+pixels.length-w*4]!==p ||
          pixels[x<w-4?i+4:i-w+4]!==p || pixels[y<h-4?i+w*4:i-pixels.length+w*4]!==p);
        const alpha=strong ? .89 : .48;
        for (let j=0;j<3;j++) bytes[index+j]=art[index+j]*(1-alpha)+t[j]*alpha;
      } else {
        bytes[index]=art ? art[index] : c[0];
        bytes[index+1]=art ? art[index+1] : c[1];
        bytes[index+2]=art ? art[index+2] : c[2];
      }
      bytes[index+3]=255;
    }
    ctx.putImageData(paint,0,0);
  }

  function highlight(markers,w,h) {
    const items=new Map(markers);
    if (province && !items.has(province)) items.set(province,[]);
    if (!items.size || !plane.paths || !view.scale) return;
    context.save();
    context.lineCap="round";
    const {scale,x,y}=view;
    for (let col=Math.floor(-x/scale/plane.width);col<=(w-x)/scale/plane.width;col++) {
      for (let row=Math.floor(-y/scale/plane.height);row<=(h-y)/scale/plane.height;row++) {
        context.save();
        context.translate(col*plane.width,row*plane.height);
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
  return {prepare,paint,highlight,visible,zoom,resize};
})();
