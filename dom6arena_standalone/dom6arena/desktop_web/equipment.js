"use strict";

// Always show five positions. A non-spell order is different from missing data.
function battleScript(script, turn) {
  if (!script) return element("small", "施法脚本未知");
  const details = element("details"), list = element("ol");
  const source = {orders: "本回合命令 .2h", turn: "回合文件 .trn", report: "战报记录", custom: "自建军"}[script.source];
  const count = script.slots.filter(slot => slot.id != null).length;
  details.className = "battle-script";
  details.append(element("summary", `施法脚本 · 指定 ${count}/5 · T${turn} ${source}`));
  if (typeof script.conservative === "boolean")
    details.append(element("small", "保守使用宝石 · " + (script.conservative ? "开" : "关")));
  for (const slot of script.slots) {
    const row = element("li");
    if (slot.id != null) {
      row.append(window.FieldGuide?.link("spell",slot.id,slot.name || "未知法术") ?? element("span",slot.name || "未知法术"),
        element("span", "#" + slot.id));
    } else {
      row.className = "no-spell";
      row.textContent = slot.marker === 65535 ? "空" : "未指定法术";
    }
    list.append(row);
  }
  details.append(list, element("small", "只读 · 名称按原版编号显示。实际施法由游戏决定。"));
  return details;
}

function gearLabel(unit, change) {
  const items = change?.items || unit.equipment?.items;
  const count = items?.length ? items.filter(Boolean).length : "?";
  return "装备 " + count + (change?.items ? " · 已改" : "");
}

function setupPretender(side, label, field) {
  const panel = field.querySelector(".pretender"), toggle = panel.querySelector(".pretender-toggle");
  const gear = panel.querySelector(".pretender-gear"), detail = panel.querySelector(".pretender-info");
  panel.querySelector("label span").textContent = "加入" + label + "神明";
  let source, nation, god, changes, version = 0;

  function describe() {
    if (!god) return;
    const paths = god.paths.map((level, i) => level ? "FAWESDNGBH"[i] + level : "").filter(Boolean);
    const parts = [god.commander, god.name, `T${source.turn} · 省 ${god.province}`, ...paths];
    const included = selections[side].some(p => p.nation === nation &&
      p.units.some(u => Strategy.sameGod(u, god) && !p.excluded.includes(u.key)));
    const note = toggle.checked ? "使用主回合记录，测试时可独自进攻。" :
      included ? "已在部队中，移除请用「筛选」。勾选后改用主回合记录。" : "勾选后可独自出战。";
    detail.textContent = parts.filter(Boolean).join(" · ") + "　" + note;
    if (!panel.querySelector(".battle-script")) panel.append(battleScript(god.script, source.turn));
    gear.hidden = !toggle.checked;
    gear.disabled = !god.equipment;
    gear.textContent = gearLabel(god, changes);
    gear.classList.toggle("changed", Boolean(changes?.items));
  }

  async function refresh(info, country) {
    const selected = country === "" ? null : Number(country);
    if (source === info && nation === selected) return describe();
    const revision = ++version;
    source = info;
    nation = selected;
    god = changes = null;
    panel.querySelector(".battle-script")?.remove();
    toggle.checked = false;
    toggle.disabled = gear.hidden = true;
    panel.hidden = !info || nation === 0;
    if (panel.hidden) return;
    if (!nation) {
      detail.textContent = "选择国家后查看该国神明。";
      return;
    }
    detail.textContent = "正在查找主回合的神明…";
    try {
      const data = await api("pretender", null, {id: info.id, side, nation});
      if (version !== revision) return;
      god = data.god;
      if (god) rosterVersions.set(god, data.orders_hash || null);
      if (!god) {
        detail.textContent = data.reason || "当前回合无法确认这位神明的参战记录。";
        return;
      }
      if (data.stale_orders) status("无法核实 .2h，神明使用 .trn 回合初命令。");
      toggle.disabled = false;
      describe();
    } catch (error) {
      if (version === revision) detail.textContent = error.message;
    }
  }

  toggle.addEventListener("change", refreshArmies);
  gear.addEventListener("click", () => {
    const revision = version;
    editGear(side, god, source, changes, true, change => {
      if (revision !== version) return;
      changes = change;
      refreshArmies();
    });
  });
  return {
    refresh,
    updateOrders(record, reason) {
      if (toggle.checked && (!record || record.uid !== god.uid || record.id !== god.id))
        throw Error("无法核实主回合神明, 已保留原选择");
      const {edit, reset} = Strategy.refreshGear(changes, record?.equipment);
      changes = edit;
      ++version;
      god = record;
      panel.querySelector(".battle-script")?.remove();
      toggle.disabled = !god;
      if (god) describe();
      else detail.textContent = reason || "暂无神明资料";
      return reset;
    },
    restore(info, choice, record) {
      ++version;
      source = info;
      nation = choice.nation;
      god = record;
      changes = choice.items ? {items: choice.items, original: choice.original} : null;
      panel.querySelector(".battle-script")?.remove();
      toggle.checked = true;
      panel.hidden = toggle.disabled = false;
      describe();
    },
    get selected() { return toggle.checked ? god : null; },
    request() {
      if (!this.selected) return null;
      const originalScript = god.script.slots.map(slot => slot.id ?? slot.marker);
      return {uid: god.uid, nation, originalScript, ...changes};
    }
  };
}

// Keep the selected value visible even when the user searches for another
// item. Filters must never silently change an existing loadout.
function gearChoices(slot, gear, items, catalog, query, limit) {
  if (slot.locked) return catalog.has(gear.items[slot.index]) ? [catalog.get(gear.items[slot.index])] : [];
  const hands = gear.slots.filter(s => s.index < 8 && s.types.length);
  const handCost = item => item?.type === "2-h wpn" ? 2 : 1;
  const occupied = hands.reduce((n, s) => s.index === slot.index || !items[s.index] ?
    n : n + handCost(catalog.get(items[s.index])), 0);
  return [...catalog.values()].filter(item => {
    if (item.id === items[slot.index]) return true;
    if (item.unsupported || gear.blocked.includes(item.id) || !slot.types.includes(item.type)) return false;
    if (slot.index < 8 && occupied + handCost(item) > hands.length) return false;
    if (item.unique && items.includes(item.id)) return false;
    if (limit && item.level > Number(limit)) return false;
    return !query || String(item.id) === query || item.name.toLowerCase().includes(query);
  });
}

function editGear(side, unit, source, initial, pretender, apply) {
  const dialog = id("gear-dialog"), list = id("gear-slots"), gear = unit.equipment;
  const query = id("gear-query"), limit = id("gear-level");
  const original = gear.items;
  let items = [...(initial?.items || original)];
  const catalog = new Map(source.catalog.map(item => [item.id, item]));
  const editable = gear.slots.filter(slot => !slot.locked);
  const readOnly = Boolean(gear.reason) || !editable.length;
  for (const slot of gear.slots) if (slot.locked) items[slot.index] = original[slot.index];
  const listeners = new AbortController();
  const bind = (node, type, fn) => node.addEventListener(type, fn, {signal: listeners.signal});
  const name = [armies[side].label, `T${source.turn}`, unit.commander, unit.name, `ID ${unit.uid}`];
  id("gear-person").textContent = name.join(" · ");
  id("gear-filters").hidden = readOnly;
  query.value = limit.value = "";
  const changed = () => items.some((value, i) => value !== original[i]);

  function draw() {
    list.replaceChildren();
    const text = query.value.trim().toLowerCase();
    const notices = [];
    let matches = 0;
    for (const slot of gear.slots) {
      const index = slot.index;
      const label = element("label", slot.label), select = element("select");
      select.dataset.index = index;
      select.setAttribute("aria-label", slot.label);
      const choices = gearChoices(slot, gear, items, catalog, text, limit.value);
      const values = choices.map(item => {
        const details = ["#" + item.id, "构造 " + item.level];
        if (item.unique) details.push("唯一");
        if (item.cursed) details.push("诅咒");
        if (item.hp) details.push("HP " + (item.hp > 0 ? "+" : "") + item.hp);
        return [item.id, item.name + " · " + details.join(" · ")];
      });
      const current = items[index];
      if (current && !catalog.has(current)) values.unshift([current, "未知装备 #" + current]);
      matches += values.length - (current ? 1 : 0);
      options(select, [[0, "空"], ...values]);
      select.value = current;
      select.disabled = readOnly || Boolean(slot.locked) || !values.length;
      select.addEventListener("change", () => {
        items[index] = Number(select.value);
        draw();
        list.querySelector(`select[data-index="${index}"]`).focus();
      });
      label.append(select);
      if (slot.locked) label.append(element("small", "特殊装备或位置未知，保留原值"));
      if (current !== original[index]) {
        const old = original[index];
        label.className = "changed";
        label.append(element("small", "原有 · " + (old ? catalog.get(old)?.name || "#" + old : "空")));
      }
      if (current && window.FieldGuide) {
        const holder = element("div");
        holder.className = "guide-gear";
        holder.append(label, FieldGuide.link("item", current, catalog.get(current)?.name || "#" + current, true));
        list.append(holder);
      } else list.append(label);
    }
    if (readOnly) notices.push(gear.reason || "该单位没有可用的装备位置。");
    else {
      if ((text || limit.value) && !matches) notices.push("没有其他匹配装备，已保留当前选择。");
      if (items.some(i => catalog.get(i)?.type === "2-h wpn")) notices.push("双手装备占用两个手位。");
      notices.push("仅调整测试局。构造等级只用于筛选。默认保留当前生命值。");
    }
    if (!pretender) notices.push("返回名单后点「应用选择」保存。");
    id("gear-note").textContent = notices.join(" ");
    id("gear-clear").disabled = readOnly || !editable.some(slot => items[slot.index]);
    id("gear-reset").disabled = !changed();
  }

  bind(query, "input", draw);
  bind(limit, "change", draw);
  bind(id("gear-clear"), "click", () => {
    for (const slot of editable) items[slot.index] = 0;
    draw();
  });
  bind(id("gear-reset"), "click", () => { items = [...original]; draw(); });
  bind(id("gear-cancel"), "click", () => dialog.close());
  bind(id("gear-apply"), "click", () => {
    const change = changed() ? {items, original} : {};
    dialog.close();
    apply(change);
  });
  bind(dialog, "close", () => { listeners.abort(); list.replaceChildren(); });
  draw();
  dialog.showModal();
  if (!readOnly) query.focus();
}

function gearReport(leaders, itemNames) {
  const details = element("details"), list = element("ul");
  const sent = leaders.filter(c => c.participated).length;
  const item = key => key ? itemNames.get(key) || "#" + key : "空";
  details.className = "gear-report";
  details.append(element("summary", `所选神明与调整过的指挥官 · ${sent} 人参战 · ${leaders.length - sent} 人留守`));
  for (const c of leaders) {
    const changes = c.items.flatMap((key, i) => key === c.original[i] ? [] : [item(c.original[i]) + " → " + item(key)]);
    const who = (c.pretender ? "神明 " : "") + c.name + " · 来源 ID " + c.source_uid;
    const row = element("li", who + (c.participated ? " · 参战" : " · 留守"));
    row.append(element("small", changes.length ? changes.join("，") : "装备未改动"));
    if (c.hp_delta) row.append(element("small", "按装备调整当前生命值 " + (c.hp_delta > 0 ? "+" : "") + c.hp_delta));
    if (c.opening_luck) {
      const flag = value => value ? "有" : "无";
      const views = Object.entries(c.opening_luck).map(([n, v]) => "#" + n + " 视角 " + flag(v));
      row.append(element("small", "幸运标记 · 准备后 " + flag(c.prepared_luck) + " · 开战 " + views.join("，")));
    }
    list.append(row);
  }
  details.append(list);
  return details;
}
