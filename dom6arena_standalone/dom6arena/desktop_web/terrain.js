"use strict";

// The worker takes only the province grid, signed elevations and terrain
// categories. All the artwork is generated locally in map coordinates.
const palette = {
  plains:[174,183,108], forest:[89,127,73], farm:[222,183,95], swamp:[107,147,117],
  mountains:[158,149,126], highland:[187,156,108], waste:[205,137,84],
  sea:[56,129,153], deep:[35,83,119], wall:[47,46,54], cave:[145,115,95], fog:[59,75,78]
};
const clamp = (x, a, b) => Math.max(a, Math.min(b, x));
function hash(x, y, seed=0) {
  let h = Math.imul(x, 1664525) ^ Math.imul(y, 1013904223) ^ Math.imul(seed, 2246822519);
  h = Math.imul(h ^ h >>> 16, 0x7feb352d);
  h = Math.imul(h ^ h >>> 15, 0x846ca68b);
  return ((h ^ h >>> 16) >>> 0) / 4294967296;
}

// Periodic washes and flecks of pigment at multiple scales.
function paper() {
  const field = new Float32Array(512*512);
  for (const [step,amplitude] of [[128,24],[64,26],[32,18],[16,11],[8,9],[4,10],[1,14]]) {
    for (let y=0; y<512; y++) {
      const j=Math.floor(y/step), b=(j+1)%(512/step), v=(y%step)/step;
      for (let x=0;x<512;x+=step) {
        const i=x/step, a=(i+1)%(512/step);
        const left=hash(i,j,step)*(1-v)+hash(i,b,step)*v;
        const right=hash(a,j,step)*(1-v)+hash(a,b,step)*v;
        for (let k=0;k<step;k++) field[y*512+x+k]+=amplitude*(left+(right-left)*k/step-.5);
      }
    }
  }
  return field;
}

function material({types, winter}) {
  const has = name => types.includes(name);
  const kind = types[0];
  const rock = kind==="wall", fog=kind==="fog", cave=has("cave");
  const sea=has("deep") || has("sea");
  const base = palette[kind] ?? palette.plains;
  const rgb = base.map((v,i)=>cave && !sea ? v*.55+palette.cave[i]*.45 : v);
  return {kind, rgb, rock, fog, sea, cave, forest:has("forest"), farm:has("farm"),
    mountain:has("mountains"), high:has("highland"), swamp:has("swamp"), waste:has("waste"),
    snow:winter && !rock && !fog && !cave};
}

function ground(map, lands) {
  const {width:w,height:h,pixels:ids,heights:z,wrap=[false,false]}=map;
  const rgba=new Uint8ClampedArray(ids.length*4), wet=new Uint8Array(ids.length);
  const noise=paper();
  for (let i=0;i<ids.length;i++) {
    const p=lands[ids[i]];
    if (!p || p.rock || p.fog) continue;
    wet[i]=z[i]===-32000 ? 2 : p.sea || (!p.cave && z[i]<0) ? 1 : 0;
  }
  for (let y=0,i=0; y<h; y++) {
    const top=y ? -w : wrap[1] ? (h-1)*w : 0, bottom=y<h-1 ? w : wrap[1] ? -(h-1)*w : 0;
    for (let x=0;x<w;x++,i++) {
      const p=lands[ids[i]] ?? lands[0];
      const west=i+(x ? -1 : wrap[0] ? w-1 : 0), east=i+(x<w-1 ? 1 : wrap[0] ? 1-w : 0);
      const elevation=z[i], n=noise[(y&511)*512+(x&511)];
      let r=p.rgb[0], g=p.rgb[1], b=p.rgb[2], shade=n;
      if (p.fog || p.rock) {
        shade*=.62;
      } else if (wet[i]) {
        const depth=wet[i]===2 ? .04 : clamp(-elevation/730+(p.kind==="deep" ? .23 : 0),0,1);
        const coast=!wet[west] || !wet[east] || !wet[i+top] || !wet[i+bottom];
        const foam=coast ? (wet[i]===2 ? 13 : 54) : 0;
        r=66-depth*39+foam; g=163-depth*88+foam; b=177-depth*65+foam;
        shade=n*.6+noise[((y*3)&511)*512+(x&511)]*.27;
      } else {
        // Do not borrow elevations from invisible neighbours or treat the
        // river sentinel as the bottom of a cliff.
        if (ids[west]===ids[i] && ids[i+top]===ids[i] && !wet[west] && !wet[i+top]) {
          shade+=clamp((elevation*2-z[west]-z[i+top])*.105,-30,26);
        }
        if (p.cave) shade+=clamp(elevation*.22,-66,10);
        if (wet[west] || wet[east] || wet[i+top] || wet[i+bottom]) {
          r+=26; g+=13; b+=8;
        }
        if (p.farm && !p.forest) {
          // Stagger fields on a slanted grid with alternating furrows.
          const a=(x+.46*y)*.87+n*.035, d=(y-.35*x)*.87;
          const row=Math.floor(d/24), u=a+(row%2)*17+5000, v=d-row*24;
          const k=hash(Math.floor(u/34),row,ids[i]);
          const line=k<.5 ? u : v;
          const furrow=u%34<2 || v<2 ? -32 : line%5<1.5 ? -15 : 5;
          r+=furrow-72*k*k; g+=furrow*.85+18*(k-.5); b+=furrow*.64-25*k;
        }
      }
      if (p.snow) {
        const frost=clamp(.35+n*.009,0,.74);
        r+=(226-r)*frost;g+=(232-g)*frost;b+=(228-b)*frost;
      }
      const j=i*4;
      rgba[j]=r+shade; rgba[j+1]=g+shade; rgba[j+2]=b+shade*.78; rgba[j+3]=255;
    }
  }
  return {rgba,wet};
}

// Hand-drawn motifs are stamped back-to-front. No point of interest,
// settlement or movement connection is inferred from this decoration.
function illustrate(ctx, kind, variation, snow) {
  function ink(fill, stroke, d, width=1) {
    const path=new Path2D(d);
    if (fill) { ctx.fillStyle=fill; ctx.fill(path); }
    if (stroke) { ctx.strokeStyle=stroke; ctx.lineWidth=width; ctx.stroke(path); }
  }
  const shadow="rgba(43,38,25,.31)", dark="#263f33", light=snow?"#dce9cc":"#b7ce72";
  if (kind==="pine" || kind==="oak") {
    ink(shadow,null,"M-6 -1Q9 -4 14 1Q11 4 -4 2Z");
    ink(null,"#4e3724","M0 0L0 -9",2.9);
    if (kind==="pine") {
      ink(variation>.4?"#285740":"#386440",dark,"M0 -25L-5 -15L-3 -16L-8 -9L-5 -10L-10 -4Q0 0 10 -4L5 -10L8 -9L3 -16L5 -15Z",1.3);
      ink(snow?"#d4e4da":"#72974d",null,"M0 -24L-4 -16L-1 -18L-7 -10L-2 -12L-8 -5L0 -7L-1 -11L2 -13L-1 -15Z");
      ink(null,light,"M-4 -17L-1 -21M-6 -10L-2 -14M-7 -5L-4 -8");
    } else {
      ink(variation>.56?"#507536":"#436735",dark,"M-7 -6Q-14 -13 -8 -16Q-8 -23 -2 -22Q6 -26 7 -18Q14 -14 9 -8Q9 -3 1 -5Q-4 -3 -7 -6Z",1.2);
      ink(snow?"#abc6b5":"#84a946",null,"M-8 -9Q-12 -13 -7 -16Q-7 -22 -2 -21Q5 -25 6 -17L2 -18L4 -14L-2 -15L-3 -10Z");
      ink(null,light,"M-7 -16Q-6 -21 -2 -20M-8 -14L-9 -11M-1 -18L2 -19",1.5);
    }
  } else if (kind==="peak" || kind==="ridge") {
    const high=kind==="peak";
    ink(shadow,null,"M-21 0L6 -13L32 1L16 4Z");
    ink(high?"#837768":"#ad7851","#65513d","M-24 0L-16 -8L-12 -10L-3 -24L0 -25L9 -12L13 -11L21 -2L24 0L4 -3L0 0L-8 -2",1.2);
    ink(high?"#dbcdaf":"#efc989",null,"M-23 0L-11 -10L-1 -24L-3 -13L-7 -8L-6 -4L-10 -1L-14 -3Z");
    ink("#514944aa",null,"M1 -22L7 -12L5 -13L10 -6L3 -9L1 -7L-2 -12ZM10 -11L19 -3L13 -4Z");
    ink(null,"#675543","M-14 -6L-9 -10L-5 -17M-3 -9L-6 -3M1 -9L5 -5M7 -8L12 -3");
    if (high || snow) ink("#f8f2d8",null,"M-10 -13L-3 -24L0 -25L8 -13L3 -16L2 -13L-2 -18L-5 -15L-5 -18Z");
  } else if (kind==="reeds") {
    ink("#457975","#a3bd91","M-18 0Q-8 -8 17 -2Q21 0 7 1Q12 5 -11 4L-5 2Z");
    ink(null,"#b1d3b1","M-12 0L-4 0M4 2L10 1M5 -2L12 -2");
    ink(null,"#445634","M-3 0L-8 -10M-3 0L-3 -13M-1 -1L3 -8M9 -1L11 -8M8 -1L6 -6",1.6);
    ink(null,"#c7914c","M-3 -14L-3 -10M11 -9L11 -7",2.4);
  } else if (kind==="waves") {
    ink(null,"#1f566680","M-13 1Q-6 2 -4 0Q0 2 5 1M0 5Q5 6 10 4",1.5);
    ink(null,"#b6e2cdac","M-13 0Q-6 1 -4 -1Q0 1 5 0M0 4Q5 5 10 3M2 -4L9 -4",1.25);
  } else if (kind==="rock") {
    ink(shadow,null,"M-13 1L4 -6L16 1L8 3Z");
    ink("#71554c","#574438","M-11 0L-7 -10L0 -12L5 -4L8 0L0 -1L-5 1ZM6 0L8 -6L14 0Z");
    ink("#e2ae73",null,"M-10 -1L-7 -9L-1 -11L-4 -6L-4 -1ZM7 -1L8 -5L10 -3Z");
  } else if (kind==="dune") {
    ink("#b3693d","#9c6037","M-19 1Q1 -9 6 -8Q11 -2 21 0L8 0L3 -3Z");
    ink(null,"#f4c584","M-21 1Q1 -10 6 -9M-12 3L-5 1",2);
  } else {
    ink(null,"#6a7437bb","M-4 -4L-1 0L-1 -6M0 0L4 -4M6 0L8 -3",1.3);
    ink(null,"#ebd788","M-5 -4L-3 -1M0 -6L0 -3");
  }
}

function decorate(ctx, map, lands, wet) {
  const {width:w,height:h,pixels,heights,wrap=[false,false]}=map;
  const unit=clamp(Math.sqrt(pixels.length/map.anchors.length)/150,.75,1.55);
  const step=Math.round(15*unit), stamps=[];
  for (let row=0;row<h;row+=step) for (let col=0;col<w;col+=step) {
    const x=col+Math.floor(step*hash(col,row,1)),y=row+Math.floor(step*hash(col,row,2));
    if (x>=w || y>=h) continue;
    const i=y*w+x,id=pixels[i],p=lands[id];
    if (!p || p.rock || p.fog || wet[i]===2 || !id) continue;
    const r=hash(x,y,id), v=hash(x,y,42), patch=hash(x>>5,y>>5,id);
    let kind;
    if (wet[i]) kind=r<.12 && "waves";
    else if (p.cave && heights[i]<0) continue;
    else if (p.forest && r<.57+patch*.36) kind=v>.48?"oak":"pine";
    else if (p.swamp && r<.38) kind="reeds";
    else if (p.high && r<.33) kind="ridge";
    else if (p.mountain && r<.24) kind="peak";
    else if (p.waste && r<.22) kind=v<.65?"dune":"rock";
    else if (p.cave && r<.18) kind="rock";
    else if (!p.farm && r<.19) kind=patch>.82?"oak":"grass";
    if (!kind) continue;
    const scale=(.68+.62*hash(x,y,44))*unit;
    const radius=Math.ceil(scale*({peak:21,ridge:20,reeds:14,waves:12,dune:14,rock:11}[kind]||7));
    const tall=Math.ceil(scale*({peak:24,ridge:23,pine:24,oak:21,reeds:12}[kind]||6));
    // Keep symbols on their own shore and on the visible side of fog.
    let fits=true;
    for (const offset of [-tall,-Math.floor(tall/2),0]) for (const a of [-radius,0,radius]) {
      if ((!wrap[0] && (x+a<0 || x+a>=w)) || (!wrap[1] && y+offset<0)) fits=false;
      const j=((y+offset+h)%h)*w+(x+a+w)%w;
      if (wet[i]!==wet[j] || pixels[j]!==id) fits=false;
    }
    if (fits) stamps.push({x,y,kind,scale,v,snow:p.snow});
  }
  ctx.lineJoin=ctx.lineCap="round";
  for (const {x,y,kind,scale,v,snow} of stamps.sort((a,b)=>a.y-b.y)) {
    const dx=!wrap[0]?0:x<54?w:x>w-54?-w:0,dy=!wrap[1]?0:y<54?h:y>h-54?-h:0;
    for (const ox of dx?[0,dx]:[0]) for (const oy of dy?[0,dy]:[0]) {
      ctx.setTransform(scale*(v>.5 ? 1 : -1),0,0,scale,x+ox,y+oy);
      illustrate(ctx,kind,v,snow);
    }
  }
  ctx.resetTransform();
  return stamps.length;
}

function landscape(map) {
  const {width,height}=map;
  const lands=[material({types:["fog"]}),...map.anchors.map(material)];
  const {rgba,wet}=ground(map,lands);
  const tile=new OffscreenCanvas(width,height);
  const ctx=tile.getContext("2d",{willReadFrequently:true});
  ctx.putImageData(new ImageData(rgba,width,height),0,0);
  const count=decorate(ctx,map,lands,wet);
  const pixels=ctx.getImageData(0,0,width,height).data;
  // Sharp bays can extend inside the sampled footprint of a tree. Restore
  // those pixels so no foliage can cross water, fog or the mouth of a cave.
  for (let i=0;i<map.pixels.length;i++) {
    const p=lands[map.pixels[i]];
    if (!p || p.rock || p.fog || wet[i]===2) {
      const j=i*4;
      pixels[j]=rgba[j]; pixels[j+1]=rgba[j+1]; pixels[j+2]=rgba[j+2];
    }
  }
  return {count, pixels};
}

if (typeof module!=="undefined") module.exports={material,ground,decorate};
else self.onmessage = ({data}) => {
  const result=landscape(data);
  self.postMessage(result,[result.pixels.buffer]);
};
