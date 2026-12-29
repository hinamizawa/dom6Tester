"use strict";

// Integer points throughout. Keep tenths until each army has been summed.
globalThis.Siege = (() => {
  let target = 1;
  function defaults(values) { target = values.siege_deadline ?? 1; }
  const notices = {breached:"已破墙", damaged:"城墙受损", repairing:"修复抵消破坏", very_slowly:"进展极慢",
    unharmed:"未受损", undamaged:"尚未低于基础值", hardly:"略有损伤", lightly:"轻损",
    moderately:"中度受损", severely:"严重受损", critically:"濒临破墙"};
  const effects = {113:"Iron Walls", 129:"Ice Walls", 130:"Immaculate Fort", 142:"Enchanted Walls"};
  function wallLabel(fort) {
    return ["城墙 " + (fort.wall ?? "未知"), fort.wall_base && "基础 " + fort.wall_base,
      notices[fort.siege_notice], ...(fort.wall_effects ?? []).map(i => effects[i])].filter(Boolean).join(" · ");
  }

  function forecast(wall, maximum, attack, repair, immaculate, deadline) {
    // If the maximum falls before resolution, cap the old wall first.
    if (wall != null && maximum != null) wall = Math.min(wall, maximum);
    const surplus = attack - repair;
    const damage = immaculate && surplus > 0 ? Math.floor(surplus / 2) : surplus;
    const left = wall == null ? null : Math.max(0, wall - damage);
    return {surplus, damage,
      next:left == null || (damage < 0 && maximum == null) ? null : Math.min(maximum ?? left, left),
      turns:wall === 0 ? 0 : wall != null && damage > 0 ? Math.ceil(wall / damage) : null,
      extra:wall == null || deadline == null ? null : wall === 0 ? 0 :
        Math.max(0, Math.ceil(wall / deadline) * (immaculate ? 2 : 1) - surplus)};
  }

  function eligible(row, side, recorded) {
    if (side === "attack" && row.unsquadded) return false;
    return !recorded || row[side === "attack" ? "attacking" : "repairing"];
  }

  function aggregate(groups, side, recorded = false) {
    let tenths = 0, missing = 0, count = 0, skipped = 0;
    for (const group of groups) for (const row of group.units) {
      if (!eligible(row, side, recorded)) {
        skipped += row.count;
        continue;
      }
      const points = row[side + "10"];
      if (points == null) missing += row.count;
      else tenths += points * row.count;
      count += row.count;
    }
    return {count, skipped, missing, tenths, points:missing ? null : Math.floor(tenths / 10)};
  }

  // At a breach or full wall the change is capped.
  function infer(previous, wall, maximum, attack, immaculate, slow = false) {
    if (attack == null || previous == null || !wall || !maximum || wall >= maximum || previous > maximum) return null;
    const drop = previous - wall;
    const high = attack - (immaculate && drop > 0 ? drop * 2 : drop);
    if (high < 0) return null;
    const range = {low:Math.max(0, high - Number(immaculate && drop >= 0)), high};
    if (slow) {
      range.low = Math.max(range.low, attack - 14);
      range.high = Math.min(range.high, attack - 1);
      if (range.low > range.high) return {conflict:true};
    }
    return range;
  }

  function button(label, action) {
    const node = element("button", label);
    node.type = "button";
    node.onclick = action;
    return node;
  }

  const tenths = n => n == null ? "?" : (n / 10).toFixed(1);
  function breakdown(parent, title, groups, side, recorded) {
    const summary = element("details");
    summary.append(element("summary", title + " · 单位明细"));
    summary.append(element("small", "每个个体的破墙力 (Siege Strength) 和修墙力 (Siege Defense) 已含可识别的加成. 小计只计本方任务."));
    for (const group of groups) {
      if (group.turn) summary.append(element("strong", "T" + group.turn + " · #" + group.province +
        (group.arriving === true ? " · 调入" : group.arriving === false ? " · 留守" :
          group.pretender ? " · 神明" : group.kind === "scout" ? " · 侦察估计" : group.kind === "battle" ? " · 战报" : "")));
      const table = element("table"), head = table.createTHead().insertRow(), body = table.createTBody();
      for (const text of ["兵种", "数量", "力量", "破墙", "修墙", "小计"]) head.append(element("th", text));
      for (const u of group.units) {
        const active = eligible(u, side, recorded);
        const row = body.insertRow(), points = u[side + "10"];
        const prefix = u.linked ? "坐骑" : u.role === "wall" ? "城墙" : u.role === "gate" ? "城门" : "";
        const label = row.insertCell();
        label.textContent = [prefix, u.name, "#" + u.kind].filter(Boolean).join(" ");
        const extras = [u.items?.length && "装备 #" + u.items.join(" / #"), u.siegebonus && "攻城加成 " + u.siegebonus,
          u.castledef && "守城加成 " + u.castledef].filter(Boolean);
        if (extras.length) label.append(element("small", extras.join(" · ")));
        for (const value of [u.count, u.strength ?? "?", tenths(u.attack10), tenths(u.repair10),
          !active ? "不计" : points == null ? "?" : tenths(points * u.count)]) row.insertCell().textContent = value;
      }
      const wrap = element("div");
      wrap.className = "siege-scroll";
      wrap.append(table);
      summary.append(wrap);
    }
    parent.append(summary);
  }

  function selected(land) {
    if (!selections.player.length && !selections.enemy.length &&
        !armies.player.pretender.selected && !armies.enemy.pretender.selected) return null;
    const attacker = id("attacker").value, pretenders = {};
    for (const side of ["player","enemy"]) {
      const god = armies[side].pretender.request();
      if (god) pretenders[side] = god;
    }
    // The target province determines movement for both sides, even when
    // the participating armies were selected from other turns or locations.
    const water = !!(BigInt(land?.terrain_bits || 0) & 4n) ||
      (land?.terrain ?? "").split("+").some(key => key === "sea" || key === "deep");
    return {...sourceIds(), attacker, player:selectedPicks("player"), enemy:selectedPicks("enemy"),
      pretenders, siege:true, siege_water:water};
  }

  async function open(projection) {
    const source = info, num = province, land = source?.provinces?.[num], fort = land?.fort;
    const dialog = element("dialog"), close = button("关闭", () => dialog.close());
    dialog.className = "siege-dialog";
    dialog.setAttribute("aria-label", "围城计算");
    dialog.onclose = () => dialog.remove();
    const bar = element("div");
    bar.className = "bar";
    bar.append(element("h2", "围城计算"), close);
    const subtitle = element("div", fort ? "T" + source.turn + " · #" + num + " " + (land.name ?? "") + " · " +
      fort.name + " · " + wallLabel(fort) : "手动试算 · 在地图上选择有要塞的省份可读取城墙和当地部队.");
    const pending = element("p", "正在核对回合记录和已选部队…");
    dialog.append(bar, subtitle, pending);
    document.body.append(dialog);
    dialog.showModal();
    const warnings = [];
    let request;
    try { request = selected(land); } catch (error) { warnings.push(error.message); }
    const load = (action, body) => api(action, null, body).catch(error => {
      warnings.push((action === "siege" ? "本省记录" : "已选部队") + "未载入 · " + error.message);
      return null;
    });
    const [local, picked] = await Promise.all([fort && load("siege", {id:source.id, province:num}),
      request && load("preview", request)]);
    if (!dialog.open) return;
    pending.remove();
    if (source !== info || num !== province) {
      dialog.append(element("p", "地图或回合已切换, 请关闭后重新计算."));
      return;
    }
    if (picked?.stale_orders) warnings.push("已忽略不匹配的待提交命令, 使用回合初记录.");
    const attacker = request?.attacker;
    const choices = picked ? {attack:picked[attacker], repair:picked[attacker === "player" ? "enemy" : "player"]} : {};
    if (projection?.ledgerGroups && projection.source===source && projection.province===num) {
      choices.ledger=projection;
      warnings.push("军令推演假定普通移动和移动后巡逻部队成功到达并参与围城, 不计潜行调入. 未考虑途中战斗及驻军变动.");
    }
    build(dialog, source, land, local ?? {}, choices, warnings);
  }

  function build(dialog, source, land, local, choices, warnings) {
    const fort = land?.fort ?? {}, guards = local.guards, prev = local.previous;
    const spells = fort.wall_effects ?? [];
    const base = fort.wall_base, current = fort.wall;
    const cap = base && base + (spells.includes(113) ? 2000 : 0) + (spells.includes(142) ? 100 : 0);
    const uncertain = spells.includes(129) || [20,21,22,23,26].includes(fort.id) || current > cap;
    const grid = element("div"), output = element("div"), notes = element("div"), detail = element("div");
    grid.className = "siege-grid";
    output.className = "siege-output";
    output.setAttribute("aria-live", "polite");
    const values = {}, labels = {};
    function number(key, title, value, min = 0) {
      const label = element("label", title), input = element("input");
      input.type = "number";
      input.min = min;
      input.max = 99999999;
      input.step = 1;
      input.placeholder = "未知";
      input.value = value ?? "";
      input.id = "siege-" + key;
      labels[key] = element("small");
      label.append(input, labels[key]);
      grid.append(label);
      values[key] = input;
      input.oninput = () => {
        labels[key].textContent = "手填";
        update();
      };
    }
    const picker = element("div");
    picker.className = "siege-options";
    number("wall", "剩余城墙", current);
    number("maximum", "上限假设", uncertain ? null : cap, 1);
    number("deadline", "目标回合数", target, 1);
    number("attack", "围城军破墙力");
    number("repair", "驻军修墙力");
    number("guards", "自动守卫修墙力", guards?.repair);
    labels.wall.textContent = current == null ? "可手填" : ".trn 记录";
    labels.maximum.textContent = uncertain ? "请核对修正" : cap > base ? "含法术 +" + (cap - base) : base ? "按基础值" : "可留空";
    labels.guards.textContent = guards?.repair != null ? "城门 + 城墙" : "可手填";
    const check = element("input"), checkLabel = element("label");
    check.type = "checkbox";
    check.checked = spells.includes(130);
    check.onchange = update;
    checkLabel.append(check, " Immaculate Fort · 正净伤害减半取整");
    dialog.append(grid, checkLabel, output, picker, notes, detail);
    if (fort.id) {
      const action = button("模拟破城后的强攻", () => {
        try {
          if (source !== info || land !== info?.provinces[province]) throw Error("省份已切换, 请重新计算.");
          if (!values.wall.validity.valid) throw Error("请核对剩余城墙.");
          FortBattle.fromMap(true, values.wall.value === "" ? null : values.wall.valueAsNumber);
          dialog.close();
          id("battle-type").focus();
          id("fort-options").scrollIntoView({block:"center"});
        } catch (error) { actionNote.textContent = error.message; }
      });
      const actionNote = element("small", "带入要塞、城墙和战场, 保留选兵. 破墙和修墙数值不会转成部队.");
      action.className = "primary";
      output.after(action, actionNote);
    }
    warnings.push(...(local.warnings ?? []), ...(guards?.warnings ?? []));

    function option(key, title, amount, initial = false) {
      if (amount == null || amount < 0) return;
      const fill = () => {
        values[key].value = amount;
        labels[key].textContent = title;
      };
      if (initial) fill();
      picker.append(button(title + " " + amount, () => { fill(); update(); }));
    }
    for (const side of ["attack", "repair"]) {
      const record = local[side], picks = choices[side], name = side === "attack" ? "破墙" : "修墙";
      const localName = record?.kind === "own" ? "本省命令" : record?.kind === "scout" ? "侦察估计" : "可见单位";
      function add(groups, label, recorded, initial) {
        const result = aggregate(groups, side, recorded);
        const text = label + " · " + name;
        option(side, text, result.points, initial);
        const total = tenths(result.tenths) + (result.missing ? " + 未知" : "");
        const skipped = result.skipped ? ", 未计 " + result.skipped : "";
        breakdown(detail, text + " " + total + " (" + result.count + " 个体" + skipped + ")", groups, side, recorded);
        for (const group of groups) warnings.push(...group.warnings);
      }
      if (record) {
        add([record], localName, record.kind === "own", true);
        if (record.kind === "own") {
          const all = aggregate([record], side);
          if (aggregate([record], side, true).skipped > all.skipped) option(side, "全员 · " + name, all.points);
        }
      }
      if (picks?.length) add(picks, "已选" + (side === "attack" ? "攻方" : "守方"), false, !land?.fort);
      if (choices.ledger?.role===side) add(choices.ledger.ledgerGroups, "军令推演", true, true);
    }
    option("repair", "假设无驻军", 0);
    if (guards?.units.length) {
      option("guards", "自动守卫", guards.repair);
      breakdown(detail, "自动守卫 · 修墙 " + tenths(guards.repair10), [guards], "repair", false);
    }
    const history = element("p");
    if (prev && current != null) {
      const drop = prev.wall - current;
      const pace = !current ? "已破墙, 无法反推超额破坏" : drop > 0 ?
        "按此速度还需 " + Math.ceil(current / drop) + " 回合" : "按此速度无法破墙";
      history.textContent = "T" + prev.turn + " → T" + source.turn + " 实测 " + prev.wall + " → " +
        current + " · " + (drop > 0 ? "减少 " + drop : drop < 0 ? "恢复 " + -drop : "无变化") + " · " + pace;
      history.title = "上一回合 " + prev.turn_hash;
      output.before(history);
    }

    if (fort.id) notes.append(element("small", "野外 " + (land.owner ? nationLabel(land.owner) : "未知") +
      " · 城内 " + (fort.owner ? nationLabel(fort.owner) : "未知") + " · 守卫按此要塞估算, 不含省防. 隐藏驻军须另估."));
    notes.append(element("small", "本省按 .trn 命令试算, 实际结算前可能变动. 已选名单按全员参与估算, 指挥官坐骑按无小队计, 可修墙但不破墙. 点上方按钮替换对应数值."));
    for (const text of new Set(warnings)) notes.append(element("small", text));
    const help = element("details");
    help.append(element("summary", "计算依据与限制"), element("p",
      "按力量平方、飞行、无心智、动物的手部槽位、纪律和攻守加成逐个计算. 骑手和有记录的坐骑分别计入. 围城军、驻军、自动守卫各自合计后向下取整. 修墙力为驻军与自动守卫之和."),
      element("p", "估算假定持续围城, 人员和命令不变. 修墙受上限约束. 回合文件未必显示所有敌军、法术和修正. 破墙后仍需另下强攻命令. 解除围城后城墙自动修复."));
    detail.append(help);

    function update() {
      output.replaceChildren();
      if (Object.values(values).some(input => !input.validity.valid)) {
        output.append("请输入非负整数, 上限和目标回合数须为正整数.");
        return;
      }
      const read = key => values[key].value === "" ? null : Number(values[key].value);
      const wall = read("wall"), maximum = read("maximum"), attack = read("attack");
      const g = read("repair"), f = read("guards"), deadline = read("deadline");
      const defense = g == null || f == null ? null : g + f;
      if (maximum != null && wall > maximum) {
        output.append(element("div", "剩余城墙高于上限, 请核对法术. 以下按结算时上限降至 " + maximum + " 试算, 先截至上限再计算损伤."));
      }
      if (wall === 0) output.append(element("strong", "已破墙 · 0 回合 · 强攻需另下命令"));
      if (wall === 0 && (attack == null || defense == null)) return;
      if (attack == null || defense == null) {
        const missing = [attack == null && "破墙力", g == null && "驻军", f == null && "自动守卫"].filter(Boolean);
        output.append(element("div", (defense == null ? "" : "总修墙力 " + defense + " · ") + "请补充" + missing.join("、") + "数值."));
        if (g == null && f != null && attack != null && wall > 0) {
          const fast = forecast(wall, maximum, attack, f, check.checked, deadline);
          output.append(element(history.textContent ? "div" : "strong", "若城内只有自动守卫, " + (fast.turns == null ? "仍无法破墙" : "还需 " + fast.turns + " 回合")));
        }
      } else {
        const r = forecast(wall, maximum, attack, defense, check.checked, deadline);
        if (wall !== 0) output.append(element("strong", r.damage <= 0 ? "按此速度无法破墙" :
          wall == null ? "填入剩余城墙后可估算回合数" : "预计还需 " + r.turns + " 回合破墙"));
        output.append(element("div", "破墙 " + attack + " − 修墙 " + defense + " = " + r.surplus +
          " · " + (r.damage < 0 ? "每回合净修复 " + -r.damage : "每回合净破坏 " + r.damage) +
          (r.next == null ? "" : " · 下回合城墙 " + r.next)));
        if (wall > 0 && r.extra != null) output.append(element("div", deadline + " 回合内破墙" +
          (r.extra ? "还需增加 " + r.extra + " 点破墙力" : "无需增兵")));
      }

      const slow = fort.siege_notice === "very_slowly";
      if (attack > 0 && slow) {
        const limit = Math.min(attack, 14), fastest = check.checked ? Math.floor(limit / 2) : limit;
        const pace = !prev && current && fastest ? " 若维持上次速度, 至少还需 " + Math.ceil(current / fastest) + " 回合." : "";
        output.append(element("div", "若上次破墙力为 " + attack + ", 极慢提示对应总修墙力 " +
          Math.max(0, attack - 14) + "–" + (attack - 1) + "." + pace));
      }
      const implied = infer(prev?.wall, current, maximum, attack, check.checked, slow);
      if (implied?.conflict) {
        output.append(element("div", "实测变化与极慢提示不相符, 请核对上次的法术和兵力假设."));
      } else if (implied && land.besieged) {
        const range = implied.low === implied.high ? implied.low : implied.low + "–" + implied.high;
        output.append(element("div", "若上次破墙力也是 " + attack + " 且无其他变化, 实测差值反推总修墙力 " + range + "."));
        if (f != null && implied.high < f)
          output.append(element("div", "反推值低于自动守卫估值, 请核对此前的参战部队、守卫和法术."));
        if (implied.low === implied.high && f != null && implied.low >= f && implied.low - f !== g) {
          output.append(button("采用反推驻军 " + (implied.low - f), () => {
            values.repair.value = implied.low - f;
            labels.repair.textContent = "上次反推值";
            update();
          }));
        } else if (implied.low === implied.high && f == null && g != null && implied.low >= g) {
          output.append(button("采用反推守卫 " + (implied.low - g), () => {
            values.guards.value = implied.low - g;
            labels.guards.textContent = "上次反推值";
            update();
          }));
        }
      }
    }
    update();
  }
  return {open, defaults, forecast, infer, aggregate, wallLabel};
})();

if (typeof module !== "undefined") module.exports = globalThis.Siege;
else on(id("siege"), "click", () => Siege.open());
