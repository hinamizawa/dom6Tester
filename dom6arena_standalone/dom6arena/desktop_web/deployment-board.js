"use strict";

// Campaign deployment tools inspired by the community OneAge scenario editor.
// A draft carries only display and tactical fields. Its IDs have meaning within
// one dialog. No recorded unit identity or army selection is edited here.
const DeploymentBoard = (() => {
  const formations = ["方阵", "单线", "疏线", "散兵", "双线"];
  const layoutFields = ["x","y","stance","target","formation"];
  const copyFields = [...layoutFields,"orders","gems","conservative"];
  const command = {0:"默认",1:"攻击",2:"射击",3:"飞行攻击",4:"护卫指挥官",5:"持续施法",6:"等待后攻击",
    7:"撤退",9:"射击并保持距离",10:"留在后方",11:"等待后射击",13:"前进施法"};
  const targets = {0:"默认",1:"指挥官",2:"弓箭手",3:"骑兵",4:"飞行单位",5:"最近敌军",7:"法师",8:"巨兽",9:"后排"};
  const guard = g => !g.commander && g.stance===4;
  const owners = groups => new Map(groups.filter(g=>g.commander).map(g=>[g.id,g]));
  function follow(groups,changed) {
    const leaders = owners(groups);
    for (const g of groups) if (guard(g) && (!changed || changed.has(g.leader))) {
      const captain = leaders.get(g.leader);
      if (captain) { g.x=captain.x; g.y=captain.y; }
    }
  }
  // A selected guard moves the same anchor as its commander. Never count
  // that position twice when distributing a line.
  function anchors(groups, selected) {
    const leaders=owners(groups);
    const ids=new Set(groups.filter(g=>selected.has(g.id)).map(g=>guard(g)?leaders.get(g.leader)?.id:g.id));
    return groups.filter(g=>ids.has(g.id));
  }
  function shift(groups,selected,dx,dy) {
    const block=anchors(groups,selected);
    if (!block.length) return;
    const clamp=(delta,key)=>Math.max(-15-Math.min(...block.map(g=>g[key])),
      Math.min(delta,15-Math.max(...block.map(g=>g[key]))));
    dx=clamp(dx,"x"); dy=clamp(dy,"y");
    if (!dx && !dy) return;
    for(const g of block) {g.x+=dx;g.y+=dy;}
    follow(groups,new Set(block.map(g=>g.id)));
  }
  function arrange(groups,selected,mode,gap) {
    const block=anchors(groups,selected), first=block[0];
    if (!first) return;
    const axis=mode==="lineX"?"x":"y", other=axis==="x"?"y":"x";
    if (mode.startsWith("line")) {
      const span=(block.length-1)*gap;
      if (!Number.isInteger(gap) || gap<1 || span>30) throw Error("间距超出布阵区, 请减小间距或减少组数");
      const start=Math.max(-15,Math.min(15-span,first[axis]-Math.floor(span/2)));
      block.forEach((g,i)=>{g[axis]=start+i*gap;g[other]=first[other];});
    } else for(const g of block) {
      if(mode==="alignX"||mode==="stack") g.x=first.x;
      if(mode==="alignY"||mode==="stack") g.y=first.y;
      if(mode==="flip") g.y=-g.y;
    }
    follow(groups,new Set(block.map(g=>g.id)));
  }
  function bulk(groups,selected,edit) {
    const leaders=owners(groups);
    for(const g of groups) {
      if(!selected.has(g.id)) continue;
      const stance=edit[g.commander?"commander":"squad"];
      if(stance!=null) g.stance=stance;
      if(stance!=null || edit.target!=null) {
        if([1,2,3,6,9,11].includes(g.stance)) {
          if(edit.target!=null) g.target=edit.target;
        } else g.target=0;
      }
      if(g.commander) {
        if(edit.orders) g.orders=[...edit.orders];
        if(edit.gems) g.gems=[...edit.gems];
        if(edit.conservative!=null) g.conservative=edit.conservative;
      } else if(guard(g)) {
        if(stance===4) {
          const leader=leaders.get(g.leader);
          if(leader) {g.x=leader.x;g.y=leader.y;}
          g.formation=0;
        }
      }
      else if(edit.formation!=null) g.formation=edit.formation;
    }
  }
  function fromMarks(marks) {
    return marks.filter(m=>m.layout && Number.isInteger(m.pick) && Math.abs(m.x)<=15 && Math.abs(m.y)<=15)
      .map(m=>{
        const commander=m.kind==="commander", leader=m.pick+"."+m.layout.record;
        const units=Object.entries(m.units).map(([k,n])=>k+" × "+n).join("、");
        return {...m.layout,commander,id:commander?leader:leader+"."+m.slot,
          leader:commander?undefined:leader,source:m.pick,slot:commander?-1:m.slot,
          type:m.type_id??(Object.keys(m.units).length===1?Object.keys(m.units)[0]:null),
          label:"省 "+m.province+" · "+m.name+(commander?"":" 第 "+(m.slot+1)+" 队")+" · "+units};
      });
  }
  function update(picks,rows) {
    // An edit only covers visible marks. Keep previously hidden units and
    // their source-bound settings intact if the user later restores them.
    for(const row of rows) {
      const pick=picks[row.source];
      const layouts=(pick.layouts||[]).filter(e=>e.record!==row.record || e.slot!==row.slot);
      const changes={};
      for(const key of layoutFields) if(row[key]!==row.original[key]) changes[key]=row[key];
      if(Object.keys(changes).length) layouts.push({record:row.record,slot:row.slot,changes});
      if(layouts.length) pick.layouts=layouts;
      else delete pick.layouts;
    }
  }
  function open({title,groups,selected,reverse=false,recorded=false,commit}) {
    if(!groups.length) return;
    const original=structuredClone(groups);
    if(!recorded) follow(original);
    let state={rows:structuredClone(original),ids:new Set([selected??groups[0].id])};
    const undo=[],redo=[];
    let drag;
    const box=element("dialog");
    box.className="deployment-board";
    box.setAttribute("aria-label",title);
    const heading=element("h2",title), wrap=element("div"), list=element("aside"), center=element("section"),
      controls=element("section"), foot=element("footer"), message=element("div"), total=element("strong");
    wrap.className="deployment-columns"; message.className="custom-notice"; message.role="status";
    const canvas=element("canvas");
    canvas.tabIndex=0; canvas.width=canvas.height=868;
    canvas.setAttribute("aria-label","布阵区, 可用方向键平移");
    const direction=reverse?"← 前方 +15　　后排 −15":"后排 −15　　前方 +15 →";
    center.append(element("b",direction),canvas,element("small","圆形为将领, 方形为小队. 空地框选, Ctrl / Shift 加选. 点同格切换, 拖动或按方向键移动. 护卫随将领移动."));
    wrap.append(list,center,controls);
    box.append(heading,wrap,message,foot);
    const button=(parent,text,action)=>{
      const b=element("button",text);
      b.type="button"; b.onclick=()=>{message.textContent="";try{action();}catch(e){message.textContent=e.message;}};
      parent.append(b);return b;
    };
    const section=(text)=>{
      const row=element("div");row.className="deployment-line";
      row.append(element("strong",text));controls.append(row);return row;
    };
    const field=(parent,name,item)=>{
      const label=element("label",name);label.append(item);parent.append(label);return item;
    };
    const choice=(row,name,entries)=>{
      const select=field(row,name,element("select"));
      options(select,[["","保持原设置"],...entries]);
      return select;
    };
    const value=c=>c.value===""?undefined:Number(c.value);
    function save(previous) {
      undo.push(previous);
      if (undo.length>70) undo.shift();
      redo.length=0;
    }
    function commitChange(change) {
      const before=structuredClone(state);
      change();
      save(before);render();
    }
    function history(from,to) {
      if(!from.length) return;
      to.push(state);state=from.pop();render();
    }
    function select(ids,add=false) {
      const next=new Set(add?state.ids:[]);
      for(const id of ids) if(add && next.has(id)) next.delete(id);else next.add(id);
      state.ids=next;
      render();
    }
    function chosen() {return state.rows.filter(g=>state.ids.has(g.id));}
    let row=section("选择");
    for(const [text,fn] of [["全军",()=>true],["指挥官",g=>g.commander],["小队",g=>!g.commander],
      ["同型",(g,f)=>f && g.commander===f.commander && g.type!=null && g.type===f.type],
      ["所部",(g,f)=>{const id=f?.commander?f.id:f?.leader;return id!=null && (g.id===id||g.leader===id);}]]) {
      button(row,text,()=>{const first=chosen()[0];select(state.rows.filter(g=>fn(g,first)).map(g=>g.id));});
    }
    row=section("对齐与间距");
    const distance=field(row,"间距",element("input"));
    Object.assign(distance,{type:"number",value:2,min:1,max:30});
    for(const [name,mode] of [["上下排开","lineY"],["前后排开","lineX"],["同格","stack"],["对齐 X","alignX"],["对齐 Y","alignY"],["上下镜像","flip"]]) {
      button(row,name,()=>commitChange(()=>arrange(state.rows,state.ids,mode,distance.valueAsNumber)));
    }
    row=section("批量命令与阵型");
    const cmd=choice(row,"持续命令",Object.entries(command).filter(([v])=>v!=="4"));
    const sq=choice(row,"小队命令",Object.entries(command).filter(([v])=>!["5","13"].includes(v)));
    const target=choice(row,"目标",Object.entries(targets));
    const form=choice(row,"阵型",Object.entries(formations));
    const conserve=recorded?null:choice(row,"节省宝石",[[1,"开启"],[0,"关闭"]]);
    button(row,"应用到所选",()=>commitChange(()=>bulk(state.rows,state.ids,{
      commander:value(cmd), squad:value(sq),target:value(target),formation:value(form),
      conservative:conserve && conserve.value!==""?Boolean(value(conserve)):undefined
    })));
    if (!recorded) {
      row=section("指挥官脚本与宝石");
      let clip;
      const clipText=element("small");
      button(row,"复制所选将领",()=>{
        const leaders=chosen().filter(g=>g.commander);
        if(leaders.length!==1) throw Error("请选择一组指挥官作为来源");
        clip=structuredClone(leaders[0]);
        clipText.textContent="已复制 "+clip.label;
      });
      const paste=key=>()=>{
        if(!clip) throw Error("请先复制所选将领");
        if(key==="gems" && !clip.gems) throw Error("该组沿用默认宝石, 请指定具体数量再复制");
        commitChange(()=>bulk(state.rows,state.ids,{[key]:clip[key]||[]}));
      };
      button(row,"粘贴五格脚本",paste("orders"));
      button(row,"粘贴九种宝石",paste("gems"));
      button(row,"宝石各 3",()=>commitChange(()=>bulk(state.rows,state.ids,{gems:Array(9).fill(3)})));
      button(row,"清空宝石",()=>commitChange(()=>bulk(state.rows,state.ids,{gems:Array(9).fill(0)})));
      row.append(clipText);
    }
    controls.append(element("small",recorded?"只修改本次推演. 已筛除的单位与单独加入的神明不参与编辑.":"调整组模板时保留筛选, 已排除的个人不会重新加入. 原军将领的护卫以实际将领位置为准."));
    foot.append(total);
    const prev=button(foot,"撤销",()=>history(undo,redo)), next=button(foot,"重做",()=>history(redo,undo));
    button(foot,recorded?"恢复原始布阵":"恢复初始布阵",()=>commitChange(()=>{
      state.rows=structuredClone(original);
      if(recorded)for(const g of state.rows) Object.assign(g,g.original);
    }));
    button(foot,"取消",()=>box.close());
    button(foot,"应用布阵",()=>{commit(state.rows);box.close();}).className="primary";
    const x=n=>15+(reverse?-n:n), point=e=>{
      const r=canvas.getBoundingClientRect(), cell=v=>Math.max(-15,Math.min(15,Math.floor(v*31)-15));
      return {x:cell((e.clientX-r.left)/r.width)*(reverse?-1:1),y:cell((e.clientY-r.top)/r.height)};
    };
    const same=(a,b)=>a.x===b.x && a.y===b.y;
    function draw() {
      const c=canvas.getContext("2d");
      c.fillStyle="#243f3c"; c.fillRect(0,0,868,868);
      for(let i=0;i<=31;i++) {
        c.fillStyle="#486159";c.fillRect(i*28,0,1,868);c.fillRect(0,i*28,868,1);
      }
      c.fillStyle="#738877";c.fillRect(434,0,2,868);c.fillRect(0,434,868,2);
      for(const g of state.rows) {
        const base=g.original;
        if(!base || same(base,g))continue;
        c.strokeStyle="#cfefce88";c.lineWidth=2;
        c.strokeRect(x(base.x)*28+3,(base.y+15)*28+3,22,22);
      }
      const cells=new Map();
      state.rows.forEach((g,i)=>{
        const key=g.x+","+g.y;
        if (!cells.has(key)) cells.set(key,[]);
        cells.get(key).push({...g,index:i+1});
      });
      c.textAlign="center";c.textBaseline="middle";c.font="bold 18px system-ui";
      for(const cell of cells.values()) {
        const selected=cell.find(g=>state.ids.has(g.id)), g=selected||cell[0], px=x(g.x)*28+14, py=(g.y+15)*28+14;
        c.fillStyle=selected?"#ffe1a3":"#b5dcd3";
        if(g.commander){c.beginPath();c.arc(px,py,13,0,Math.PI*2);c.fill();}
        else c.fillRect(px-12,py-12,24,24);
        c.fillStyle="#112a2d"; c.fillText(cell.length>1?"×"+cell.length:g.index,px,py,23);
      }
      if(drag?.box) {
        const a=drag.start,b=drag.point;
        c.fillStyle="#dce5b555";
        c.fillRect(Math.min(x(a.x),x(b.x))*28,(15+Math.min(a.y,b.y))*28,
          (Math.abs(a.x-b.x)+1)*28,(Math.abs(a.y-b.y)+1)*28);
      }
    }
    function render() {
      const scroll=list.scrollTop;
      list.replaceChildren();
      for(const [i,g] of state.rows.entries()) {
        const b=element("button",(i+1)+". "+g.label);
        b.type="button";
        b.append(element("small","("+g.x+", "+g.y+") · "+(command[g.stance]||"默认")+
          (g.target?" · "+(targets[g.target]||g.target):"")+(!g.commander && !guard(g)?" · "+(formations[g.formation]||formations[0]):"")));
        b.setAttribute("aria-pressed",state.ids.has(g.id));b.onclick=e=>select([g.id],e.ctrlKey||e.shiftKey||e.metaKey);
        list.append(b);
      }
      list.scrollTop=scroll;
      total.textContent="已选 "+state.ids.size+" / "+state.rows.length+" 组";
      prev.disabled=!undo.length;next.disabled=!redo.length;draw();
    }
    canvas.onpointerdown=e=>{
      if(drag || e.button!==0) return;
      canvas.focus();canvas.setPointerCapture(e.pointerId);
      const start=point(e), stack=state.rows.filter(g=>same(g,start)),add=e.ctrlKey||e.shiftKey||e.metaKey;
      const index=stack.findIndex(g=>state.ids.has(g.id));
      const clicked=stack[(index+1)%stack.length];
      drag={id:e.pointerId,start,point:start,before:structuredClone(state),box:!stack.length,clicked,add};
      if(stack.length && !add && index<0) select([clicked.id]);
    };
    canvas.onpointermove=e=>{
      if(!drag || drag.id!==e.pointerId) return;
      drag.point=point(e);
      if(!drag.box && !drag.add) {
        state.rows=structuredClone(drag.before.rows);
        shift(state.rows,state.ids,drag.point.x-drag.start.x,drag.point.y-drag.start.y);
      }
      draw();
    };
    canvas.onpointerup=e=>{
      if(!drag || drag.id!==e.pointerId) return;
      canvas.onpointermove(e);
      const {start:a,point:b,before,box:empty,clicked,add}=drag;
      drag=null;
      if(!empty) {
        if (same(a,b) || add) return select([clicked.id],add);
        save(before);
      } else if(same(a,b) && !add && state.ids.size) {
        const first=anchors(state.rows,state.ids)[0];
        if(first){shift(state.rows,state.ids,b.x-first.x,b.y-first.y);save(before);}
      } else {
        return select(state.rows.filter(g=>(g.x-a.x)*(g.x-b.x)<=0 && (g.y-a.y)*(g.y-b.y)<=0).map(g=>g.id),add);
      }
      render();
    };
    canvas.onpointercancel=canvas.onlostpointercapture=e=>{
      if(drag?.id===e.pointerId){state=drag.before;drag=null;render();}
    };
    canvas.onkeydown=e=>{
      const dir={ArrowLeft:[-1,0],ArrowRight:[1,0],ArrowUp:[0,-1],ArrowDown:[0,1]}[e.key];
      if(!dir) return;
      e.preventDefault();
      commitChange(()=>shift(state.rows,state.ids,dir[0]*(reverse?-1:1),dir[1]));
    };
    render();
    box.onclose=()=>box.remove();
    document.body.append(box);box.showModal();
  }
  return {open,shift,arrange,bulk,formations,layoutFields,copyFields,fromMarks,update};
})();
if(typeof module!=="undefined") module.exports=DeploymentBoard;
