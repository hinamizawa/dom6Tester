"use strict";

// All map annotations belong to the active observer. A different army
// perspective changes only the picker. It never changes this map.
globalThis.TurnIntel = (() => {
  const button = (label, click) => {
    const node = element("button", label);
    node.type = "button";
    on(node, "click", click);
    return node;
  };
  const layerList = layerMenu.querySelector("div");
  for (const [key, text] of Object.entries({
    banners:"逐省显示国家旗帜", forts:"要塞", counts:"兵力数字", models:"放大显示代表兵种",
    capitals:"已核实首都", thrones:"已核实王座", sites:"地点 · 当前槽位", leads:"地点 · 战报线索",
    pictures:"放大显示当前地点图", artwork:"详情中显示地点图片", grain:"地形插画与水系"
  })) {
    const label = element("label"), input = element("input");
    input.type = "checkbox";
    input.id = "layer-" + key;
    input.checked = ["grain","capitals","thrones","forts","banners","artwork"].includes(key);
    label.append(input, text);
    layerList.insertBefore(label, layerList.querySelector("small"));
  }
  const fogLabel=element("label","未探索区域"), fog=element("select");
  fog.id="layer-relief";
  for (const [value,label] of [["full","完全遮蔽"],["mist","半透明地形"],["clear","原始地形"]]) {
    const option=element("option",label); option.value=value; fog.append(option);
  }
  fogLabel.append(fog);
  layerList.insertBefore(fogLabel,layerList.querySelector("small"));
  updateLayers();
  on(layerMenu, "change", refresh);

  const mergeBox = element("input"), mergeLabel = element("label");
  mergeBox.type = "checkbox";
  mergeLabel.append(mergeBox, " 合并同回合视角");
  mergeLabel.title = "仅扩充取兵列表，地图仍来自当前视角。不读取其他国家的命令。";
  id("source-view").parentNode.append(mergeLabel);
  const badge = element("small"), details = element("details"), heading = element("summary"), body = element("div");
  badge.className = "intel-badge";
  details.className = "province-intel";
  details.append(heading, body);
  details.hidden = true;
  id("province").parentNode.after(details);
  id("pick").after(badge);

  const historyCache = new WeakMap();
  function history(source) {
    if (!source?.turn_hash || source.archived === null) return Promise.resolve({});
    if (!historyCache.has(source)) historyCache.set(source,
      api("turn-intelligence", {id:source.turn_hash}).catch(error => {
        historyCache.delete(source);
        return {warnings:["历史档案未载入 · " + error.message]};
      }));
    return historyCache.get(source);
  }

  // A later empty observation is significant. It cannot establish that
  // earlier sites were destroyed, and a replay never establishes discovery.
  function siteIndex(source, archive = {}) {
    const past = new Map(), byProvince = new Map();
    const rows = [...(archive.reports ?? [])];
    if (!rows.some(row => row.turn_hash === source.turn_hash))
      for (const [province, , sites] of source.site_reports ?? [])
        rows.push({turn:source.turn, province, sites, turn_hash:source.turn_hash});
    for (const row of rows) {
      if (row.turn > source.turn || (row.turn === source.turn && row.turn_hash !== source.turn_hash)) continue;
      if (!past.has(row.province)) past.set(row.province, []);
      past.get(row.province).push(row);
    }
    const keys = new Set([...Object.keys(source.provinces).map(Number), ...past.keys()]);
    for (const num of keys) {
      const p = source.provinces[num] ?? {}, reports = past.get(num) ?? [];
      const entries = [], found = new Map();
      function observe(ids, row, recent) {
        const copies = new Map();
        for (const site of ids) {
          const occurrence = (copies.get(site) ?? 0) + 1, key = site+"."+occurrence;
          copies.set(site,occurrence);
          if (!found.has(key)) {
            const item = {site, occurrence, state:!row?"current":recent?"latest":"past", turns:[], reports:0,
              label:!row?"本回合槽位 · 发现状态未核实":"T"+row.turn+(recent?" 最近战报":" 仅旧战报")+
                " · "+row.turn_hash.slice(0,7)+" · 线索"};
            entries.push(item);
            found.set(key,item);
          }
          if (row) {
            const item=found.get(key);
            if (item.turns.at(-1)!==row.turn) item.turns.push(row.turn);
            item.reports++;
          }
        }
      }
      observe(p.sites ?? []);
      for (let i=reports.length-1;i>=0;i--) observe(reports[i].sites,reports[i],i===reports.length-1);
      for (const item of entries) {
        const data = source.site_data?.[item.site] ?? archive.site_data?.[item.site];
        item.mod = Boolean(data?.mod);
        item.name = (data?.name ?? "未识别地点") + " #" + item.site + (item.mod ? " · Mod" : "") +
          (data?.path && data.level != null ? " · 搜索 " + data.path + data.level : "");
      }
      if (entries.length) byProvince.set(num, entries);
    }
    return byProvince;
  }

  function scoutShares(report) {
    const total=report.total ?? 0;
    const accounted=report.units.reduce((sum,u)=>sum+(u.count ?? 0),0);
    return {accounted,denominator:Math.max(accounted,total),remainder:total-accounted};
  }

  let indexed, sites = new Map(), warnings = [];
  function refresh() {
    if (info !== indexed) {
      indexed = info;
      warnings = [];
      sites = info ? siteIndex(info) : new Map();
      const current = info;
      if (current) history(current).then(archive => {
        if (info !== current) return;
        warnings = archive.warnings ?? [];
        sites = siteIndex(current, archive);
        refresh();
        if (plane && layers.leads) render();
        if (finder.open) find();
      });
    }
    launch.disabled = mergeBox.disabled = !info || !plane;
    details.hidden = !plane || province == null;
    if (details.hidden) { heading.textContent=""; body.replaceChildren(); return; }
    const p = info.provinces[province] ?? {}, report = p.scout_report, list = sites.get(province) ?? [];
    heading.textContent = ["省 " + province + " · " + nationLabel(info.nation) + " 视角",
      p.capital && "原首都", p.throne && "王座", p.fort?.name, p.fort && globalThis.Siege?.wallLabel(p.fort),
      report?.besieging && "侦察发现围城部队", report && "侦察原文",
      list.length && (list.length + " 条地点记录"),
      globalThis.WorldIntel?.at(province) && "扩展人物记录"].filter(Boolean).join(" · ");
    body.replaceChildren(element("small", "T" + info.turn + " · " + info.filename + " · " + info.turn_hash.slice(0, 10)));
    globalThis.WorldIntel?.links(body,province);
    tooltip(body, p, province, true);
    if (p.fort) body.append(button("计算破墙与修复", () => Siege.open()));
    for (const {site, name, label, mod, reports, turns, occurrence} of list) {
      const line = element("div");
      const open = mod ? element("strong", name) : button(name, () => globalThis.FieldGuide?.open("site", site));
      if (!mod && layers.artwork && globalThis.FieldGuide?.portrait) open.prepend(FieldGuide.portrait("site", site, name));
      line.append(open, occurrence>1?" · 同编号第 "+occurrence+" 处":"", " · " + label);
      if (reports) line.append(element("small", "战报 "+reports+" 场 · "+turns.map(n=>"T"+n).join("、")));
      body.append(line);
    }
    if (report) {
      body.append(element("blockquote", report.text || "侦察原文不可用"));
      const {denominator,accounted}=scoutShares(report);
      body.append(element("small","报告总数 "+(report.total ?? "未知")+" · 各项合计 "+accounted+
        " (含推算)"+(denominator?" · 占比按 "+denominator+" 人计算":"")));
      for (const unit of report.units) {
        const count = unit.count;
        const line = element("div");
        line.append(unit.id ? button(unit.name, () => globalThis.FieldGuide?.open("unit", unit.id)) : unit.name,
          " · " + (unit.estimated ? "推算约 " : "报告 ") + (count ?? "?") +
          (denominator && count != null ? " · 约 " + (100 * count / denominator).toFixed(1) + "%" : ""));
        body.append(line);
      }
      for (const leader of report.leaders ?? []) body.append(element("div", "指挥官 · " + leader.name + " " + leader.personal));
      if (report.unmatched.length) body.append(element("small", "未匹配 · " + report.unmatched.join("、")));
      if (report.total && report.total !== accounted)
        body.append(element("div", accounted < report.total ? "与约数相差 " + (report.total-accounted) + " 名, 兵种未知, 未分配" :
          "各项合计高于报告约数，保留原记录"));
      if (!p.owner && globalThis.FieldGuide?.plan)
        body.append(button("推演独立军", () => FieldGuide.plan(info, province)));
    }
    for (const warning of [...warnings, ...(info.report_warnings ?? [])]) body.append(element("small", warning));
  }

  function labels(p) {
    const owner = n => n ? nationLabel(n) : "未确认";
    const fort = p.fort, throne = p.throne;
    return [
      p.capital && ("原首都 · " + owner(p.capital.nation) + " · 原名 " + p.capital.original),
      throne && ("王座 " + (throne.name ?? "#" + throne.id) + " · " + (throne.level ?? "?") +
        " 级 · " + (throne.claimant === 0 ? "未宣称" : "宣称者 " + owner(throne.claimant))),
      fort && (fort.name + " · 野外 " + owner(p.owner) + " · 城内 " + owner(fort.owner) + (p.besieged ? " · 被围" : "")),
      fort && globalThis.Siege?.wallLabel(fort)
    ].filter(Boolean);
  }

  function tooltip(target, p, num, expanded = false) {
    for (const text of labels(p)) target.append(element("div", text));
    if (p.population) target.append(element("div", "人口 " + p.population));
    if (p.besieged && p.fort?.owner === info.nation) target.append(element("div",
      "城方现有 " + (p.own_units ?? "?") + " · 城外估计 " + (p.scout_report?.total ?? "?")));
    if (!expanded && sites.has(num)) {
      const rows=sites.get(num);
      target.append(element("div", "地点 · " + rows.length + " 条记录"));
      for (const item of rows.slice(0,4)) target.append(element("div",item.name+" · "+item.label));
      if (rows.length>4) target.append(element("small","还有 "+(rows.length-4)+" 条, 点击省份查看详情"));
    }
  }

  const finder = element("dialog"), query = element("input"), results = element("div");
  finder.className = "intel-finder";
  finder.setAttribute("aria-label", "首都、王座和魔法地点");
  query.type = "search";
  query.placeholder = "搜索省号、首都、王座、国家或地点";
  query.setAttribute("aria-label", query.placeholder);
  query.oninput = () => find();
  const launch = button("地标与地点", () => {
    query.value = "";
    find();
    finder.showModal();
    query.focus();
  });
  launch.disabled = true;
  id("province-search").after(launch);
  finder.append(element("h2", "首都、王座和魔法地点"), query, button("关闭", () => finder.close()), results);
  document.body.append(finder);

  function find() {
    results.replaceChildren();
    if (!info) return;
    const search = query.value.trim().toLowerCase();
    results.append(element("small", "T" + info.turn + " · " + nationLabel(info.nation) + " 视角 · 战报线索不等于已发现"));
    for (const warning of warnings) results.append(element("small", warning));
    const nums = new Set([...Object.keys(info.provinces).map(Number), ...sites.keys()]);
    for (const num of [...nums].sort((a,b) => a-b)) {
      const p = info.provinces[num] ?? {}, area = info.planes.find(t => t.first <= num && num <= t.last);
      if (!area) continue;
      const text = [...labels(p), ...(sites.get(num) ?? []).map(o => o.name + " · " + o.label)];
      if (!text.length) continue;
      const label = area.title + " · #" + num + " " + (p.name ?? "") + " · " + text.join(" / ");
      if (!label.toLowerCase().includes(search)) continue;
      results.append(button(label, () => {
        finder.close();
        details.open = true;
        return locateProvince(num);
      }));
    }
    if (!results.querySelector("button")) results.append(element("p", "没有匹配记录"));
  }

  function compatible(a, b) {
    return a && b && !b.map_error && a.turn === b.turn && a.signature?.campaign &&
      JSON.stringify(a.signature) === JSON.stringify(b.signature);
  }

  on(mergeBox, "change", async () => {
    refreshProvince();
    if (!info || !mergeBox.checked) return;
    const active = info, key = side(), main = turns[key];
    const ids = new Set(loadedTurns().map(t => t.turn_hash));
    for (const p of Object.values(active.research ?? {})) {
      if (!mergeBox.checked || info !== active || main !== turns[key]) return;
      if (p.source !== "turn" || !p.sha256 || ids.has(p.sha256)) continue;
      try {
        const [source] = await inspectHistory([{libraryId:p.sha256}]);
        if (info !== active || main !== turns[key] || !mergeBox.checked) return;
        if (source.turn_hash !== p.sha256 || !compatible(active, source)) continue;
        if (!loadedTurns().some(t => t.turn_hash === source.turn_hash)) historyTurns[key].push(source);
        ids.add(source.turn_hash);
      } catch (e) { status("部分同回合视角未载入 · " + e.message); }
    }
    if (info === active) await showSource();
  });

  function merge(choices) {
    if (!mergeBox.checked) return;
    const seen = new Set([info.turn_hash]);
    for (const choice of choices) {
      choice.viewId = info.id;
      choice.title += " · " + info.filename + " " + info.turn_hash.slice(0, 7);
    }
    for (const src of loadedTurns()) {
      if (!compatible(info, src) || seen.has(src.turn_hash)) continue;
      seen.add(src.turn_hash);
      const land = src.provinces[province] ?? {};
      const tag = " · T" + src.turn + " · " + src.filename + " " + src.turn_hash.slice(0, 7);
      if (land.own_units) choices.push({kind:"own", province, nation:src.nation, copy:"own", viewId:src.id,
        title:"现有军队 · " + src.nations[src.nation] + " · " + land.own_units + tag});
      for (const [owner,count] of Object.entries(land.observed ?? {})) choices.push({kind:"observed",
        province, nation:Number(owner), copy:"observed", viewId:src.id,
        title:"当前已知 · " + (src.nations[owner] ?? owner) + " · " + count + " (可能不全)" + tag});
      for (const p of src.reports[province] ?? []) choices.push({...p, viewId:src.id, title:"战报 " +
        (p.seq + 1) + " · " + (src.nations[p.nation] ?? p.nation) + (p.copy === "attacker" ? " (攻)" : " (守)") +
        " · " + p.counts.join(" → ") + tag});
    }
  }

  async function compareOrders(src, pick) {
    if (src !== turns.player || src.archive || pick.kind !== "own") return;
    const request = {id:src.id, primaryId:src.id, pick:{kind:"own", copy:"own", nation:src.nation, province:pick.province}};
    // The read-only enemy preview never applies orders. Query the same
    // national file twice so that only the pending overlay differs.
    const [initial, pending] = await Promise.all(["enemy", "player"].map(side =>
      api("roster", null, {...request, side})));
    if (src !== turns.player) return;
    const dialog = element("dialog"), table = element("table");
    dialog.className = "order-comparison";
    dialog.append(button("关闭", () => dialog.close()), element("h2", "T" + src.turn + " · 省 " + pick.province +
      " · " + src.filename + " · " + src.turn_hash.slice(0, 8)));
    if (pending.with_orders) {
      const header = element("tr");
      for (const label of ["单位", "字段", "回合初", "当前命令"]) header.append(element("th", label));
      table.append(header);
      const before = new Map(initial.units.map(unit => [Strategy.identity(unit), unit]));
      const text = {
        "宝石":u => u.gems?.map((n,i) => n ? "FAWESDNGB"[i]+n : "").filter(Boolean).join(" "),
        "装备":u => u.equipment?.items.map((n,i) => n ? (i+1)+"号位 #"+n : "").filter(Boolean).join(" "),
        "施法":u => u.script?.slots.map(o => o.name ?? (o.id ? "#"+o.id : "[" + o.marker + "]")).join(" → "),
        "节省宝石":u => u.script?.conservative,
        "编组":u => u.slots?.join(", ") ?? u.squad,
        "行动":u => u.order && ("#" + u.order.code + (u.order.destination ? " → 省 " + u.order.destination : ""))
      };
      for (const unit of pending.units) {
        const prior = before.get(Strategy.identity(unit));
        if (!prior || unit.uid == null) continue;
        for (const [key, value] of Object.entries(text)) {
          const a = value(prior), b = value(unit);
          if (a === b || (a == null && b == null)) continue;
          const tr = element("tr");
          for (const label of ["#" + unit.uid + " " + (unit.commander || unit.name), key, a ?? "—", b ?? "—"])
            tr.append(element("td", String(label) || "无"));
          table.append(tr);
        }
      }
      dialog.append(table.children.length > 1 ? table : element("p", "已匹配个体的可比较字段未变。"));
    } else dialog.append(element("p", pending.stale_orders ? "命令与回合不匹配。" : "未读取到匹配命令。"));
    dialog.addEventListener("close", () => dialog.remove(), {once:true});
    document.body.append(dialog);
    dialog.showModal();
  }

  function sourceBadge(choice) {
    const src = choice?.viewId ? loadedTurns().find(t => t.id === choice.viewId) : info;
    badge.hidden = !choice || !src;
    if (badge.hidden) return;
    const pending = src === turns.player && !src.archive && choice.kind === "own";
    badge.textContent = "T" + src.turn + " · " + src.filename + " · " + src.turn_hash.slice(0, 8) +
      (pending ? " · 我方可采用匹配的当前命令" : " · 仅回合记录");
    if (pending) badge.append(button("对照命令", () => compareOrders(src, choice)));
  }

  const models = new Map();
  function modelRanks(types, total, density) {
    const ranks=types.filter(([id,count])=>id && count>0).sort((a,b)=>b[1]-a[1]).slice(0,2);
    if (!ranks.length || !Number.isInteger(total) || total<1) return [];
    const size=Math.min(24,Math.max(1,Math.round(total/density)));
    const sum=ranks.reduce((n,[,count])=>n+count,0);
    const first=Math.round(size*ranks[0][1]/sum);
    return Array.from({length:size},(_,i)=>ranks[i<first?0:1][0]);
  }
  const pictures=new Map();
  let pictureFrame;
  function sitePictures(records) {
    if (!layers.pictures || view.scale<.9 || !globalThis.FieldGuide?.portrait) return [];
    return records.filter(r=>r.state==="current" && !r.mod).map(r=>{
      if(!pictures.has(r.site)){
        const img=FieldGuide.portrait("site",r.site,r.name);
        img.loading="eager";
        img.addEventListener("load",()=>{
          if(!pictureFrame) pictureFrame=requestAnimationFrame(()=>{
            pictureFrame=null;
            if(plane && layers.pictures) render();
          });
        },{once:true});
        pictures.set(r.site,img);
      }
      return pictures.get(r.site);
    }).filter(img=>img.naturalWidth);
  }
  function marker(x, y, num, numbered) {
    const people=globalThis.WorldIntel?.at(num);
    const observed=info.provinces[num], p=observed?.hidden?null:observed;
    if (!p && !people) return;
    const counts = layers.counts && view.scale >= .22;
    const records=p ? sites.get(num) ?? [] : [];
    const hit=(dx,dy,w,h,kind)=>globalThis.mapHit?.(num,x+dx-w/2,y+dy-h/2,w,h,kind);
    context.save();
    const chip = (label, dx, dy, color,kind="caption") => {
      context.fillStyle = "#172a26ed";
      const w = context.measureText(label).width + 6;
      context.beginPath();
      context.roundRect(x+dx-w/2,y+dy-8,w,16,4);
      context.fill();
      context.fillStyle = color;
      context.fillText(label, x + dx, y + dy);
      hit(dx,dy,w,16,kind);
    };
    if(people) chip("人 "+people.length,numbered?49:41,-3,"#ffd795","person");
    if(!p) {context.restore(); return;}
    const flag = (country, dx) => {
      if (!country) return;
      const icon = nationFlag(country), colors = info.flag_colors?.[country];
      if (colors) {
        hit(dx,-20,20,16,"flag");
        const rgb = a => "rgb(" + a.join(",") + ")";
        context.fillStyle = rgb(colors.color ?? [38,55,53]);
        context.fillRect(x+dx-10,y-28,20,16);
        context.fillStyle = rgb(colors.secondarycolor ?? [248,233,192]);
        context.fillRect(x+dx-10,y-28,4,16);
        context.fillRect(x+dx-10,y-16,20,4);
        context.strokeStyle = "#0e1a1f";
        context.lineWidth = 2;
        context.strokeText(String(country), x+dx, y-20);
        context.fillStyle = "#fff";
        context.fillText(String(country), x+dx, y-20);
      } else if (icon?.naturalWidth) {
        hit(dx,-22,28,28,"flag");
        context.save();
        context.shadowColor = "#181603b0";
        context.shadowBlur = 2;
        context.shadowOffsetY = 1;
        context.drawImage(icon, x+dx-14, y-36, 28, 28);
        context.restore();
      } else chip(String(country), dx, -19, "#fff","flag");
    };
    const banners=layers.flags && layers.banners && (view.scale>=.35 || p.fort || p.capital || p.besieged);
    const fort=layers.forts && p.fort;
    if (banners || fort) {
      // Center only the flags we can identify. The fort owner may be
      // visible even when the observer cannot identify the besieger.
      const flags = banners && p.owner ? [p.owner] : [];
      if (banners && p.fort?.owner && (!p.owner || p.besieged) && p.fort.owner !== p.owner) flags.push(p.fort.owner);
      const slots = flags.length + Number(Boolean(fort));
      const offset = i => (i - (slots - 1) / 2) * 30;
      flags.forEach((country, i) => flag(country, offset(i)));
      if (fort) {
        hit(offset(flags.length),-21,21,19,"fort");
        context.save();
        context.translate(x + offset(flags.length), y-19);
        const keep = new Path2D("M-9 6V-5H-6V-3H-3V-10H-1V-8H1V-10H3V-3H6V-5H9V6Z");
        context.strokeStyle="#332e23";
        context.lineWidth=2.6;
        context.stroke(keep);
        context.fillStyle=p.besieged ? "#f39961" : "#ffedbe";
        context.fill(keep);
        context.fillStyle="#634c39";
        context.fillRect(-2,1,4,6);
        context.fillRect(-6,-1,1.5,3);
        context.fillRect(5,-1,1.5,3);
        context.restore();
      }
    }
    if ((layers.capitals && p.capital) || (layers.thrones && p.throne)) {
      context.save();
      context.font="bold 17px system-ui";
      context.strokeStyle="#352810";
      context.lineWidth=3.2;
      context.lineJoin="round";
      const badge = (symbol, dx) => {
        hit(dx,0,18,18,"landmark");
        context.strokeText(symbol,x+dx,y);
        context.fillStyle="#ffdc81";
        context.fillText(symbol,x+dx,y);
      };
      if (layers.capitals && p.capital) badge("★", numbered ? -25 : -18);
      if (layers.thrones && p.throne) badge("♛", numbered ? 25 : 18);
      context.restore();
    }
    const bottom = numbered ? 36 : 18;
    if (counts && !(layers.models && view.scale>=.55)) {
      const values = [];
      if (layers.own && p.own_units) values.push((p.besieged && p.fort?.owner === info.nation ? "内" : "") + p.own_units);
      if (layers.scout && p.scout) values.push((p.besieged ? "外" : "") + "≈" + (p.scout === true ? "?" : p.scout));
      if (values.length) chip(values.join(" / "), 0, bottom, "#fff2d9");
    }
    if (records.length && (layers.sites || layers.pictures || layers.leads) && (view.scale>=.25 || num===province)) {
      const images=sitePictures(records);
      const n=state=>records.filter(r=>r.state===state).length;
      const text=[(layers.sites || (layers.pictures && images.length<n("current"))) && n("current") && "◆"+n("current"),
        layers.leads && n("latest") && "◇"+n("latest"),layers.leads && n("past") && "◌"+n("past")].filter(Boolean);
      const dy=fort || (banners && p.owner)?-48:-22;
      if (text.length) chip(text.join(" "),0,dy,"#b5f4dc","site");
      images.forEach((img,i)=>{
        const sx=(i-(images.length-1)/2)*24, sy=dy-(text.length?21:0);
        context.fillStyle="#142924d9";
        context.fillRect(x+sx-12,y+sy-11,24,22);
        const zoom=Math.min(22/img.naturalWidth,20/img.naturalHeight);
        const w=zoom*img.naturalWidth,h=zoom*img.naturalHeight;
        context.drawImage(img,x+sx-w/2,y+sy-h/2,w,h);
        hit(sx,sy,24,22,"site");
      });
    }
    if (layers.models && view.scale >= .55 && globalThis.FieldGuide?.portrait) {
      const density=Number(id("model-density").value);
      function group(types,total,sign) {
        const ranked=modelRanks(types,total,density);
        const offset=numbered?18:0, start=sign*22;
        ranked.forEach((type, i) => {
          if (!models.has(type)) {
            const img = FieldGuide.portrait("unit", type, "");
            img.loading = "eager";
            img.addEventListener("load", render, {once:true});
            models.set(type, img);
          }
          const img = models.get(type);
          const dx=start+sign*(i%6)*10, dy=offset+Math.floor(i/6)*9;
          if (img.naturalWidth) {
            context.drawImage(img,x+dx-10,y+dy-11,20,22);
            hit(dx,dy,20,22,"model");
          }
        });
        const siege=p.besieged ? (sign<0?"外":p.fort?.owner===info.nation?"内":"") : "";
        chip(siege+(sign<0?"≈":"")+(total || "?"),start+sign*10,
          offset+19+Math.max(0,Math.floor((ranked.length-1)/6))*9,sign<0?"#ffd478":"#65ecdc");
      }
      if (layers.own && p.own_units) group(p.own_types ?? [],p.own_units,1);
      if (layers.scout && p.scout_report) {
        const report=p.scout_report;
        const totals=new Map();
        for (const u of report.units) if (u.id) totals.set(u.id,(totals.get(u.id)??0)+(u.count??1));
        group([...totals],report.total ?? scoutShares(report).accounted,-1);
      }
    }
    context.restore();
  }
  return {marker, refresh, tooltip, merge, sourceBadge, history, siteIndex, scoutShares, modelRanks, sitePictures};
})();
