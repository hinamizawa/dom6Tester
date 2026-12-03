"""Tkinter front end for ``arena_config.json``.

``python -m dom6arena.arena_build arena_config.json`` stays the command line
entry point; this window edits the same file and then runs exactly that
command in a console of its own (the build asks about battle reports on
stdin, so it needs a real console).

Every field is labelled with the ``_<key>说明`` text of the config, so the
GUI and the JSON stay in sync.  The save picker keeps a folder name for
direct children of ``savedgames`` and a full path for external folders.

The default flow is two independent battle columns.  Each column picks its
own save, province, optional ``.trn``, battle report, side and before/after
timing; the two chosen nations become the left/right arena players.  They can
be the two sides of one report, or come from different battles/saves.  Both
are read from their own observer ``.trn``, so neither nation needs a turn file
of its own.  The lower part of each column only holds its extras (pretender,
extra units, start/target province).  The legacy custom-source keys remain in
the JSON for hand editing; the GUI writes the per-side ``battle_*`` keys and
lets arena_build derive the rest.

Usage:  python -m dom6arena.arena_gui [arena_config.json]
"""

from __future__ import annotations

import json
import subprocess
import sys
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

if __package__ in (None, ''):
    # Started as a plain script (``python dom6arena/arena_gui.py`` or an
    # IDE's Run button): the relative import below needs the package parent.
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    __package__ = 'dom6arena'

from . import arena_build, config, gamedata, trn_parse

DESC = '说明'
# Same labels as the Dom6 Inspector's nation menu: "<era code> <name>"
# ("EA Arcoscephale", "LA Gath"), which is the inspector's shortname
# (``eracode + ' ' + name``).  Era 0 pseudo nations have no code.
ERA_CODES = {1: 'EA', 2: 'MA', 3: 'LA'}
# Nation ids are what the config stores, but typing an id is error prone, so
# these fields are a dropdown of nation names that keeps the id behind the
# label.
NATION_KEYS = {'own_nation', 'enemy_nation', 'nation'}
# Nation id 0 means "let the tool decide" (own_nation/enemy_nation detect the
# save's nation, enemy.nation detects the second save's nation).
AUTO_NATION = '（自动识别 / 未使用）'
# Shown for reference but not editable: the arena map is a fixed, hand made
# map folder and every config uses the same one.
READONLY_KEYS = {'map'}
# The debug mod exists in two variants that share monsters 9001/9002, so a
# game may load exactly one: the GUI offers them as radio buttons.
DEBUG_MOD_OPTIONS = [
    ('Debug6.dm', 'Debug6（全部法术研究等级 0）'),
    ('Debug6_normal_research.dm', 'Debug6_normal_research（保持正常研究）'),
]
# Battle-report timing is a per-side config value now, so the GUI can set it
# instead of answering the console prompt for every report.  Empty keeps the
# old interactive question.
TIMING_OPTIONS = [
    ('战斗前', 'before'),
    ('战斗后', 'after'),
]
TIMING_KEYS = {'timing'}
# In battle-replay mode the source/nation/province fields are derived from the
# selected report; hide them from the JSON "other" fallback section.
HIDDEN_SOURCE_KEYS = {
    ('arena', 'own_nation'), ('arena', 'enemy_nation'), ('arena', 'path'),
    ('player', 'trn'), ('player', 'provinces'), ('player', 'timing'),
    ('source', 'trn'), ('source', 'provinces'), ('source', 'timing'),
    ('enemy', 'path'), ('enemy', 'trn'), ('enemy', 'nation'),
    ('enemy', 'provinces'), ('enemy', 'timing'),
    # Legacy single shared battle block; the GUI now writes per-side keys.
    ('battle', 'trn'), ('battle', 'province'), ('battle', 'report'),
    ('battle', 'side'), ('battle', 'timing'),
}
# Identical hints on both columns; only the right "1. 存档" label adds
# "（留空 = 同左）".
SIDE_HINTS = {
    'save': '填写存档名或完整文件夹路径。选择后会检索该存档的 .trn。',
    'battle_trn': '从该栏存档的 .trn 列表中选择；默认用 lastnation '
                  '或唯一的 .trn。',
    'battle_province': '这一栏的战报所在省份编号。',
    'battle_report': '该省第几场战报，从 0 开始。',
    'battle_side': '这一栏取攻方还是守方。',
    'battle_timing': '战前或战后；默认战前。',
    'pretender': '可选：手动指定这一方的伪神底盘/魔法路径。',
    'extra_units': '这一方额外添加的单位。',
    'start_province': '这一方在新局的首都省份。',
    'target_province': '这一方军队在新局的落点省份。',
}


def _kind(key: str, value) -> str:
    """Which widget a config value needs."""
    if key == 'mods':
        return 'json'
    if isinstance(value, bool):
        return 'bool'
    if isinstance(value, int):
        return 'int'
    if isinstance(value, str):
        return 'str'
    if isinstance(value, list) and key != 'extra_units' and all(
            isinstance(v, int) and not isinstance(v, bool) for v in value):
        return 'ints'
    return 'json'


def _is_empty(value) -> bool:
    """Whether a two-column option counts as "not filled"."""
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, bool):
        return False
    if isinstance(value, (int, float)):
        return value == 0
    if isinstance(value, (list, tuple, dict)):
        return len(value) == 0
    return False


class ArenaGui:
    def __init__(self, root: tk.Tk, path: Path):
        self.root = root
        self.path = path
        self.raw = json.loads(path.read_text(encoding='utf-8'))
        self.fields: list[tuple[str | None, str, object]] = []
        self.vars: dict[tuple[str | None, str], tk.StringVar] = {}
        self.status = tk.StringVar()
        self.battle_state: dict[str, dict] = {}

        root.title(f'Dominions 6 arena - {path.name}')
        root.geometry('1180x900')
        root.minsize(1000, 700)
        root.columnconfigure(0, weight=1)
        root.rowconfigure(0, weight=0)
        root.rowconfigure(1, weight=1)
        root.rowconfigure(2, weight=0)

        head = ttk.Frame(root, padding=(12, 10, 12, 0))
        head.grid(row=0, column=0, sticky='ew')
        ttk.Label(head, text=f'配置文件: {path}',
                  font=('', 9, 'bold')).pack(anchor='w')
        if self.raw.get('_说明'):
            ttk.Label(head, foreground='#666', wraplength=860, justify='left',
                      text=str(self.raw['_说明'])).pack(anchor='w')

        foot = ttk.Frame(root, padding=(12, 8, 12, 10))
        # The footer owns a fixed grid row below the expanding body, so a
        # canvas whose content is taller than the window can never cover the
        # launch buttons.
        foot.grid(row=2, column=0, sticky='ew')
        ttk.Button(foot, text='启动', command=self.launch).pack(side='left')
        ttk.Button(foot, text='只保存配置',
                   command=self.save).pack(side='left', padx=6)
        ttk.Button(foot, text='退出', command=root.destroy).pack(side='right')
        ttk.Label(foot, textvariable=self.status,
                  foreground='#1a7f37').pack(side='left', padx=12)

        body = ttk.Frame(root, padding=(12, 6, 12, 0))
        body.grid(row=1, column=0, sticky='nsew')
        canvas = tk.Canvas(body, highlightthickness=0)
        bar = ttk.Scrollbar(body, orient='vertical', command=canvas.yview)
        inner = ttk.Frame(canvas)
        window = canvas.create_window((0, 0), window=inner, anchor='nw')
        inner.bind('<Configure>',
                   lambda e: canvas.configure(scrollregion=canvas.bbox('all')))
        canvas.bind('<Configure>',
                    lambda e: canvas.itemconfigure(window, width=e.width))
        canvas.configure(yscrollcommand=bar.set)
        canvas.pack(side='left', fill='both', expand=True)
        bar.pack(side='right', fill='y')
        canvas.bind_all('<MouseWheel>',
                        lambda e: canvas.yview_scroll(-e.delta // 120, 'units'))
        self.canvas = canvas

        # Which section holds the left column.  Old configs may spell it
        # ``source``; both are accepted by arena_build.
        self.player_section = ('player' if 'player' in self.raw
                               else 'source' if 'source' in self.raw
                               else 'player')
        self.rendered: set[tuple[str, str]] = set()
        self.top_rendered: set[str] = set()
        self._build_common(inner)
        self._build_sides(inner)
        # self._build_others(inner)
        canvas.update_idletasks()
        canvas.yview_moveto(0)

    # -- layout ----------------------------------------------------------
    def _build_common(self, inner: ttk.Frame) -> None:
        """Global options: game install, mods, arena map/name/era."""
        arena = self.raw.get('arena') or {}
        frame = ttk.LabelFrame(inner, text='公共设置（新对局）',
                               padding=(10, 6))
        frame.pack(fill='x', pady=(0, 8))
        for key in ('game_dir', 'mods', 'debug_mod'):
            value = self.raw.get(key, '' if key == 'game_dir' else
                                 ([] if key == 'mods' else DEBUG_MOD_OPTIONS[0][0]))
            self._field(frame, None, key, value, self._desc(None, key),
                        wrap=1120)
            self.top_rendered.add(key)
        for key, default in (('map', ''), ('name', ''), ('era', 2)):
            self._field(frame, 'arena', key, arena.get(key, default),
                        self._desc('arena', key), wrap=1120)
            self.rendered.add(('arena', key))

    def _build_sides(self, inner: ttk.Frame) -> None:
        cols = ttk.Frame(inner)
        cols.pack(fill='both', expand=True, pady=(0, 4))
        cols.columnconfigure(0, weight=1, uniform='side')
        cols.columnconfigure(1, weight=1, uniform='side')
        left = ttk.LabelFrame(cols, text='战斗方 1（左）', padding=(10, 6))
        right = ttk.LabelFrame(cols, text='战斗方 2（右）', padding=(10, 6))
        left.grid(row=0, column=0, sticky='nsew', padx=(0, 4))
        right.grid(row=0, column=1, sticky='nsew', padx=(4, 0))
        self._battle_column(left, 'player', '左栏', ('arena', 'save'), 1)
        self._battle_column(right, 'enemy', '右栏', ('enemy', 'save'), 5)
        self.rendered.update(HIDDEN_SOURCE_KEYS)
        for section in ('player', 'enemy'):
            self._refresh_trn_list(section, read=False)
        for section in ('player', 'enemy'):
            state = self.battle_state[section]
            try:
                province = int(state['province_var'].get() or 0)
            except ValueError:
                province = 0
            if province > 0:
                self.root.after(
                    100, lambda s=section: self._read_battles(s))

    def _battle_column(self, parent: ttk.LabelFrame, section: str,
                       label: str, save_key: tuple[str, str],
                       default_start: int) -> None:
        """One column: save -> province -> report/side -> timing -> extras."""
        data = self.raw.get(section) or {}
        save_section, save_field = save_key
        state: dict = {
            'section': section,
            'label': label,
            'reports': [],
            'report_map': {},
            'side_map': {},
            'info': tk.StringVar(),
            'summary': tk.StringVar(value='尚未选择战报'),
            'last_trn': '',
        }
        self.battle_state[section] = state

        save_label = ('1. 存档（留空 = 同左）' if section == 'enemy'
                      else '1. 存档')
        box = ttk.Frame(parent)
        box.pack(fill='x', pady=3)
        ttk.Label(box, text=save_label,
                  font=('', 9, 'bold')).pack(anchor='w')
        ttk.Label(box, text=SIDE_HINTS['save'], wraplength=500,
                  justify='left', foreground='#666').pack(anchor='w')
        row = ttk.Frame(box)
        row.pack(fill='x', pady=(2, 0))
        source = self.raw.get(save_section) or {}
        path = (source.get('path') or '').strip()
        save_var = tk.StringVar(value=str(Path(path).resolve()) if path
                                else source.get(save_field, ''))
        self.vars[(save_section, save_field)] = save_var
        save_entry = ttk.Entry(row, textvariable=save_var)
        save_entry.pack(side='left', fill='x', expand=True)
        save_entry.bind(
            '<Return>', lambda e, s=section: self._refresh_trn_list(s))
        save_entry.bind(
            '<FocusOut>', lambda e, s=section: self._refresh_trn_list(s))

        def pick_save(section=section, var=save_var) -> None:
            self._pick_save(var)
            self._refresh_trn_list(section)

        ttk.Button(row, text='选择文件夹...', command=pick_save).pack(
            side='left', padx=(6, 0))
        # _collect writes save and path together from this single field.
        self.rendered.add((save_section, save_field))

        box = ttk.Frame(parent)
        box.pack(fill='x', pady=3)
        ttk.Label(box, text='读取哪个 .trn（来自该存档）',
                  font=('', 9, 'bold')).pack(anchor='w')
        ttk.Label(box, text=SIDE_HINTS['battle_trn'], wraplength=500,
                  justify='left', foreground='#666').pack(anchor='w')
        row = ttk.Frame(box)
        row.pack(fill='x', pady=(2, 0))
        trn_var = tk.StringVar(value=str(data.get('battle_trn', '')))
        state['trn_var'] = trn_var
        self.vars[(section, 'battle_trn')] = trn_var
        trn_combo = ttk.Combobox(
            row, textvariable=trn_var, state='readonly', values=[])
        trn_combo.pack(side='left', fill='x', expand=True)
        state['trn_combo'] = trn_combo
        trn_combo.bind(
            '<<ComboboxSelected>>',
            lambda e, s=section: self._read_battles(s))
        ttk.Button(
            row, text='刷新',
            command=lambda s=section: self._refresh_trn_list(s)).pack(
            side='left', padx=(6, 0))
        self.fields.append(
            (section, 'battle_trn', lambda v=trn_var: v.get()))
        self.rendered.add((section, 'battle_trn'))

        box = ttk.Frame(parent)
        box.pack(fill='x', pady=3)
        ttk.Label(box, text='2. 省份编号',
                  font=('', 9, 'bold')).pack(anchor='w')
        desc = SIDE_HINTS['battle_province']
        if desc:
            ttk.Label(box, text=desc, wraplength=500, justify='left',
                      foreground='#666').pack(anchor='w')
        row = ttk.Frame(box)
        row.pack(fill='x', pady=(2, 0))
        province_var = tk.StringVar(
            value=str(data.get('battle_province', 0)))
        state['province_var'] = province_var
        self.vars[(section, 'battle_province')] = province_var
        province_entry = ttk.Entry(row, textvariable=province_var)
        province_entry.pack(side='left', fill='x', expand=True)
        province_entry.bind(
            '<Return>', lambda e, s=section: self._read_battles(s))
        province_entry.bind(
            '<FocusOut>', lambda e, s=section: self._read_battles(s))
        self.fields.append(
            (section, 'battle_province',
             lambda v=province_var: _int_value(v, 'battle_province')))
        self.rendered.add((section, 'battle_province'))

        row = ttk.Frame(parent)
        row.pack(fill='x', pady=3)
        ttk.Label(row, text='3. 具体战报 / 取哪一方',
                  font=('', 9, 'bold')).pack(anchor='w')
        desc = SIDE_HINTS['battle_report']
        if desc:
            ttk.Label(row, text=desc, wraplength=500, justify='left',
                      foreground='#666').pack(anchor='w')
        report_var = tk.StringVar()
        state['report_var'] = report_var
        report_combo = ttk.Combobox(
            row, textvariable=report_var, state='readonly', values=[])
        report_combo.pack(fill='x', pady=(2, 0))
        state['report_combo'] = report_combo
        report_combo.bind(
            '<<ComboboxSelected>>',
            lambda e, s=section: self._update_battle_side(s))
        self.fields.append(
            (section, 'battle_report',
             lambda st=state: st['report_map'].get(
                 st['report_var'].get(), 0)))
        self.rendered.add((section, 'battle_report'))

        side_var = tk.StringVar()
        state['side_var'] = side_var
        side_combo = ttk.Combobox(
            row, textvariable=side_var, state='readonly', values=[])
        side_combo.pack(fill='x', pady=(2, 0))
        ttk.Label(row, text=SIDE_HINTS['battle_side'], wraplength=500,
                  justify='left', foreground='#666').pack(anchor='w')
        state['side_combo'] = side_combo
        side_combo.bind(
            '<<ComboboxSelected>>',
            lambda e, s=section: self._set_battle_summary(s))
        self.fields.append(
            (section, 'battle_side',
             lambda st=state: st['side_map'].get(
                 st['side_var'].get(), 'attacker')))
        self.rendered.add((section, 'battle_side'))

        self._field(parent, section, 'battle_timing',
                    data.get('battle_timing', 'before'),
                    SIDE_HINTS['battle_timing'],
                    label='4. 战斗前 / 战斗后', wrap=500)
        self.rendered.add((section, 'battle_timing'))

        bar = ttk.Frame(parent)
        bar.pack(fill='x', pady=(4, 0))
        ttk.Button(bar, text='读取本栏战报',
                   command=lambda s=section: self._read_battles(s)).pack(
            side='left')
        ttk.Label(bar, textvariable=state['info'], foreground='#1a7f37',
                  wraplength=360, justify='left').pack(
            side='left', padx=6)

        ttk.Label(parent, textvariable=state['summary'], wraplength=500,
                  justify='left', foreground='#333').pack(
            anchor='w', pady=(6, 4))
        self._side_fields(parent, section, default_start)

    def _side_fields(self, parent: ttk.LabelFrame, section: str,
                     default_start: int) -> None:
        data = self.raw.get(section) or {}
        rows = [
            (section, 'pretender', '伪神（可选）',
             data.get('pretender', {})),
            (section, 'extra_units', '额外单位',
             data.get('extra_units', [])),
            (section, 'start_province', '新局首都省份',
             data.get('start_province', default_start)),
            (section, 'target_province', '新局军队落点省份',
             data.get('target_province', default_start)),
        ]
        for sec, key, label, value in rows:
            self._field(parent, sec, key, value,
                        SIDE_HINTS.get(key, self._desc(sec, key)),
                        label=label, wrap=500)
            self.rendered.add((sec, key))

    # -- battle report reading -------------------------------------------
    @staticmethod
    def _nat_name(nation: int) -> str:
        nat = gamedata.nations().get(nation)
        return nat.name if nat else str(nation)

    def _value(self, section: str, key: str, default: str = '') -> str:
        var = self.vars.get((section, key))
        return var.get().strip() if var is not None else str(default)

    def _save_source(self, section: str) -> dict:
        """Translate the visible selection for both preview and build."""
        value = self._value(section, 'save')
        if not Path(value).is_absolute():
            return {'save': value, 'path': ''}
        original = self.raw.get(section) or {}
        path = (original.get('path') or '').strip()
        name = Path(value).name
        if path and Path(path).resolve() == Path(value):
            name = original.get('save') or name
        return {'save': name, 'path': value}

    def _save_dir_for(self, section: str) -> Path:
        source = self._save_source('enemy' if section == 'enemy' else 'arena')
        if section == 'enemy' and not source['save'] and not source['path']:
            source = self._save_source('arena')
        if not source['save'] and not source['path']:
            raise ValueError('请先选择存档')
        return arena_build._source_dir(source)

    def _trn_names(self, section: str) -> list[str]:
        """The .trn files in this column's save folder."""
        try:
            save_dir = self._save_dir_for(section)
        except Exception:
            return []
        if not save_dir.is_dir():
            return []
        return sorted(path.name for path in save_dir.glob('*.trn'))

    def _default_trn_name(self, section: str, save_dir: Path,
                          names: list[str]) -> str:
        current = self._value(section, 'battle_trn')
        if current in names:
            return current
        try:
            auto = arena_build._battle_observer_trn(save_dir, {'trn': ''})
            if auto.name in names:
                return auto.name
        except Exception:
            pass
        return names[0] if names else ''

    def _refresh_trn_list(self, section: str, read: bool = True) -> None:
        state = self.battle_state.get(section)
        if state is None or 'trn_combo' not in state:
            return
        names = self._trn_names(section)
        state['trn_combo']['values'] = names
        current = state['trn_var'].get().strip()
        if current not in names:
            try:
                save_dir = self._save_dir_for(section)
            except Exception:
                save_dir = None
            chosen = (self._default_trn_name(section, save_dir, names)
                      if save_dir is not None else '')
            state['trn_var'].set(chosen)
        if read:
            try:
                province = int(state['province_var'].get() or 0)
            except ValueError:
                province = 0
            if province > 0:
                self._read_battles(section)
            if section == 'player' and not self._value('enemy', 'save'):
                self._refresh_trn_list('enemy')

    def _read_battles(self, section: str) -> None:
        state = self.battle_state.get(section)
        if state is None:
            return
        try:
            province = _int_value(
                state['province_var'], 'battle_province')
        except ValueError as exc:
            state['info'].set(f'省份读取失败：{exc}')
            return
        if province <= 0:
            state['reports'] = []
            state['report_map'] = {}
            state['report_combo']['values'] = []
            state['report_var'].set('')
            state['side_map'] = {}
            state['side_combo']['values'] = []
            state['side_var'].set('')
            state['info'].set('请填写省份编号')
            self._set_battle_summary(section)
            return
        try:
            save_dir = self._save_dir_for(section)
            if not save_dir.is_dir():
                raise FileNotFoundError(f'存档不存在：{save_dir}')
            trn = self._value(section, 'battle_trn')
            trn_path = arena_build._battle_observer_trn(
                save_dir, {'trn': trn})
            state['last_trn'] = trn_path.name
            trn_parse.set_map_provinces(trn_parse.map_provinces(save_dir))
            raw = trn_path.read_bytes()
            reports = trn_parse.battle_reports(raw, province)
            if not reports:
                raise ValueError(
                    f'{trn_path.name} 的省份 {province} 没有战报')
            state['reports'] = reports
            state['report_map'] = {}
            labels = []
            for i, rep in enumerate(reports):
                label = (f'{i}: 攻方 {self._nat_name(rep["attacker"])}'
                         f' vs 守方 {self._nat_name(rep["defender"])}')
                labels.append(label)
                state['report_map'][label] = i
            state['report_combo']['values'] = labels
            current = state['report_map'].get(state['report_var'].get())
            if current is None:
                try:
                    current = int(
                        (self.raw.get(section) or {}).get(
                            'battle_report') or 0)
                except (TypeError, ValueError):
                    current = 0
            if not 0 <= current < len(labels):
                current = 0
            state['report_var'].set(labels[current])
            state['info'].set(
                f'{trn_path.name} 省 {province}：{len(reports)} 场战斗')
            self._update_battle_side(section)
        except Exception as exc:
            state['reports'] = []
            state['report_map'] = {}
            state['report_combo']['values'] = []
            state['report_var'].set('')
            state['side_map'] = {}
            state['side_combo']['values'] = []
            state['side_var'].set('')
            state['info'].set(f'读取失败：{exc}')
            self._set_battle_summary(section)

    def _update_battle_side(self, section: str) -> None:
        state = self.battle_state.get(section)
        if state is None:
            return
        index = state['report_map'].get(state['report_var'].get())
        if index is None or not state['reports']:
            return
        rep = state['reports'][index]
        labels = [f'攻方：{self._nat_name(rep["attacker"])}',
                  f'守方：{self._nat_name(rep["defender"])}']
        # The displayed nation changes between reports. Preserve the role
        # selected in this session before replacing the old labels.
        current = state['side_map'].get(state['side_var'].get())
        state['side_map'] = {
            labels[0]: 'attacker', labels[1]: 'defender'}
        state['side_combo']['values'] = labels
        if current is None:
            current = str(
                (self.raw.get(section) or {}).get('battle_side')
                or 'attacker')
        state['side_var'].set(
            labels[1] if current == 'defender' else labels[0])
        self._set_battle_summary(section)

    def _set_battle_summary(self, section: str) -> None:
        state = self.battle_state.get(section)
        if state is None:
            return
        index = state['report_map'].get(state['report_var'].get())
        if index is None or not state['reports']:
            state['summary'].set('尚未选择战报')
            return
        rep = state['reports'][index]
        side = state['side_map'].get(state['side_var'].get(), 'attacker')
        province = state['province_var'].get().strip()
        trn_name = state['last_trn'] or '?'
        side_text = '攻方' if side == 'attacker' else '守方'
        state['summary'].set(
            f'国家：{self._nat_name(rep[side])}\n'
            f'阵营：{side_text}\n'
            f'来源：{trn_name} 省 {province}')

    def _build_others(self, inner: ttk.Frame) -> None:
        """Keep any key the fixed layout does not know about editable."""
        others = ttk.LabelFrame(inner, text='其它（未在上面显示的配置项）',
                                padding=(10, 6))
        packed = False

        def ensure() -> None:
            nonlocal packed
            if not packed:
                others.pack(fill='x', pady=4)
                packed = True

        for key, value in self.raw.items():
            if key.startswith('_') or key in self.top_rendered:
                continue
            if isinstance(value, dict):
                remaining = {sub: val for sub, val in value.items()
                             if not sub.startswith('_')
                             and (key, sub) not in self.rendered}
                if not remaining:
                    continue
                ensure()
                frame = ttk.LabelFrame(others, text=key, padding=(8, 4))
                frame.pack(fill='x', pady=2)
                for sub, val in remaining.items():
                    self._field(frame, key, sub, val,
                                self._desc(key, sub), wrap=1100)
            else:
                ensure()
                self._field(others, None, key, value,
                            self._desc(None, key), wrap=1100)
        if not packed:
            others.destroy()

    def _desc(self, section: str | None, key: str) -> str:
        if section:
            sec = self.raw.get(section) or {}
            text = sec.get(f'_{key}{DESC}')
            if text:
                return str(text)
            if key == 'save':
                text = sec.get(f'_{DESC}')
                if text:
                    return str(text)
        text = self.raw.get(f'_{key}{DESC}')
        return str(text) if text else ''

    # -- widgets ---------------------------------------------------------
    def _field(self, parent: ttk.Frame, section: str | None, key: str,
               value, desc: str, label: str | None = None,
               wrap: int = 840) -> None:
        box = ttk.Frame(parent)
        box.pack(fill='x', pady=3)
        ttk.Label(box, text=label or key,
                  font=('', 9, 'bold')).pack(anchor='w')
        if desc:
            ttk.Label(box, text=desc, wraplength=wrap, justify='left',
                      foreground='#666').pack(anchor='w')
        row = ttk.Frame(box)
        row.pack(fill='x', pady=(2, 0))
        kind = _kind(key, value)

        if section == 'arena' and key == 'map':
            self._map_combo(row, section, key, str(value))
            return

        if key in NATION_KEYS:
            self._nation_combo(row, section, key, int(value))
            return

        if key in TIMING_KEYS or key.endswith('_timing'):
            self._timing_combo(row, section, key, str(value))
            return

        if key == 'debug_mod':
            var = tk.StringVar(value=str(value))
            for name, label in DEBUG_MOD_OPTIONS:
                ttk.Radiobutton(row, text=label, value=name,
                                variable=var).pack(side='left', padx=(0, 14))
            self.fields.append((section, key, lambda v=var: v.get()))
            return

        if kind == 'bool':
            var = tk.BooleanVar(value=bool(value))
            ttk.Checkbutton(row, variable=var).pack(side='left')
            self.fields.append((section, key, lambda v=var: v.get()))
            return

        if kind == 'json':
            text = tk.Text(row, height=3, wrap='none')
            text.insert('1.0', json.dumps(value, ensure_ascii=False))
            text.pack(fill='x')
            empty = [] if isinstance(value, list) else {}
            self.fields.append(
                (section, key,
                 lambda w=text, k=key, e=empty: _json_value(w, k, e)))
            return

        shown = ', '.join(str(v) for v in value) if kind == 'ints' else str(value)
        var = tk.StringVar(value=shown)
        self.vars[(section, key)] = var
        entry = ttk.Entry(row, textvariable=var)
        if key in READONLY_KEYS:
            entry.configure(state='readonly')
        entry.pack(side='left', fill='x', expand=True)
        if key == 'save':
            ttk.Button(row, text='选择文件夹...',
                       command=lambda v=var: self._pick_save(v)).pack(
                side='left', padx=(6, 0))
        if key == 'trn' or key.endswith('_trn'):
            ttk.Button(row, text='选择 .trn...',
                       command=lambda v=var: self._pick_trn(v)).pack(
                side='left', padx=(6, 0))
        if kind == 'int':
            self.fields.append(
                (section, key, lambda v=var, k=key: _int_value(v, k)))
        elif kind == 'ints':
            self.fields.append(
                (section, key, lambda v=var, k=key: _ints_value(v, k)))
        else:
            self.fields.append((section, key, lambda v=var: v.get()))

    def _map_combo(self, row: ttk.Frame, section: str, key: str,
                   current: str) -> None:
        names = self._map_names()
        if current and current not in names:
            names.insert(0, current)
        var = tk.StringVar(value=current)
        combo = ttk.Combobox(row, textvariable=var, values=names,
                             state='readonly')
        combo.pack(side='left', fill='x', expand=True)
        ttk.Button(row, text='刷新',
                   command=lambda: self._refresh_maps(combo, var)).pack(
            side='left', padx=(6, 0))
        self.vars[(section, key)] = var
        self.fields.append((section, key, lambda: var.get()))

    @staticmethod
    def _map_names() -> list[str]:
        names: set[str] = set()
        for root in (config.maps_dir(), config.RESOURCES_DIR / 'maps'):
            if root.is_dir():
                for path in root.iterdir():
                    if path.is_dir() and (path / f'{path.name}.map').is_file():
                        names.add(path.name)
        return sorted(names)

    def _refresh_maps(self, combo: ttk.Combobox,
                      var: tk.StringVar) -> None:
        names = self._map_names()
        current = var.get()
        if current and current not in names:
            names.insert(0, current)
        combo['values'] = names
        self.status.set(f'地图列表已刷新（{len(names)} 个）')

    def _nation_combo(self, row: ttk.Frame, section: str | None, key: str,
                      current_id: int) -> None:
        """Dropdown of nation names; the config keeps the numeric id."""
        options: list[tuple[str, int]] = []
        for nation in sorted(gamedata.nations().values(),
                             key=lambda n: (n.era, n.name)):
            if nation.era == 0 and nation.id != current_id:
                continue          # Independents / Special Monsters
            options.append((_nation_label(nation), nation.id))
        labels = [label for label, _ in options]
        by_label = dict(options)
        current = next((label for label, nid in options if nid == current_id),
                       None)
        if current is None and current_id == 0:
            current = AUTO_NATION       # 0 = autodetect / not used
            labels.insert(0, current)
            by_label[current] = 0
        elif current is None:       # mod nation unknown to gamedata
            current = f'#{current_id}'
            labels.insert(0, current)
            by_label[current] = current_id
        var = tk.StringVar(value=current)
        self.vars[(section, key)] = var
        combo = ttk.Combobox(row, textvariable=var, values=labels,
                             state='readonly', height=24)
        combo.pack(side='left', fill='x', expand=True)
        self.fields.append(
            (section, key,
             lambda v=var, m=by_label: _combo_value(v, m)))

    def _timing_combo(self, row: ttk.Frame, section: str | None, key: str,
                      current: str) -> None:
        """Before/after battle selector; empty keeps the console prompt."""
        labels = [label for label, _ in TIMING_OPTIONS]
        by_label = dict(TIMING_OPTIONS)
        current_label = next((label for label, value in TIMING_OPTIONS
                              if value == current), TIMING_OPTIONS[0][0])
        var = tk.StringVar(value=current_label)
        self.vars[(section, key)] = var
        combo = ttk.Combobox(row, textvariable=var, values=labels,
                             state='readonly')
        combo.pack(side='left', fill='x', expand=True)
        self.fields.append(
            (section, key,
             lambda v=var, m=by_label: _text_combo_value(v, m)))

    def _pick_save(self, var: tk.StringVar) -> None:
        start = config.saved_games_dir()
        current = var.get().strip()
        initial = start / current if current and (start / current).is_dir() else start
        if not initial.is_dir():
            initial = config.APP_DIR
        chosen = filedialog.askdirectory(initialdir=str(initial),
                                         title='选择要拷贝的存档文件夹')
        if chosen:
            folder = Path(chosen)
            var.set(folder.name if folder.parent == start else str(folder))

    def _pick_trn(self, var: tk.StringVar) -> None:
        """Pick a .trn when the nation has no turn file of its own.

        The config prefers a bare file name (resolved inside that side's
        save); a file directly under ``savedgames/<save>/`` is therefore
        stored as just its name, anything else as an absolute path.
        """
        start = config.saved_games_dir()
        if not start.is_dir():
            start = config.APP_DIR
        chosen = filedialog.askopenfilename(
            initialdir=str(start), title='选择该国家要读取的 .trn 回合文件',
            filetypes=[('Dominions 回合文件', '*.trn'), ('所有文件', '*.*')])
        if not chosen:
            return
        path = Path(chosen)
        try:
            rel = path.relative_to(config.saved_games_dir())
        except ValueError:
            rel = None
        if rel is not None and len(rel.parts) == 2:
            var.set(rel.name)
        else:
            var.set(str(path))

    # -- actions ---------------------------------------------------------
    def _collect(self) -> dict:
        cfg = json.loads(json.dumps(self.raw))     # keeps the 说明 entries
        for section, key, getter in self.fields:
            try:
                value = getter()
            except ValueError as exc:
                where = f'{section}.{key}' if section else key
                raise ValueError(f'{where}: {exc}') from None
            if section is None:
                cfg[key] = value
            else:
                cfg.setdefault(section, {})[key] = value
        # Two independent battle selections: each column supplies one nation.
        arena = cfg.setdefault('arena', {})
        arena.update(self._save_source('arena'))
        enemy = cfg.setdefault('enemy', {})
        right_source = self._save_source('enemy')
        enemy.update(right_source)
        # A previous build's derived turn must not override a cleared source.
        enemy['trn'] = ''
        if not (arena.get('save') or '').strip() \
                and not (arena.get('path') or '').strip():
            raise ValueError('左栏请先选择存档')
        for section, label in (('player', '左栏'), ('enemy', '右栏')):
            state = self.battle_state.get(section) or {}
            if not state.get('reports') or state['report_map'].get(
                    state['report_var'].get()) is None:
                raise ValueError(f'{label}：请先读取战报并选择一场')
        if not arena_build._apply_side_battles(cfg):
            raise ValueError('左右两栏都要填写省份编号并选择战报')
        # The builder expands "same as left" for this run. Keep the user's
        # blank selection so the right column still follows future changes.
        enemy.update(right_source)
        return cfg

    def _apply_shared_defaults(self, cfg: dict) -> None:
        """Fill a blank side from the other one (the two-column contract).

        Save/path are copied right-to-left when the left is empty, but never
        left-to-right: an empty enemy save already means "same save as the
        left", and writing the left name into it would switch the build into
        cross-save mode.  ``trn`` is not copied (the two sides may need
        different turn files).  Nation is per-side too; copying it would ask
        the engine to create the same nation twice.  Start province is also
        per-side (the water/land check needs it).
        """
        left = self.player_section
        # If only the right save/path is filled, it supplies the left source
        # too.  The reverse is not done: an empty right save already means
        # "same save as the left", and writing the left name into it would
        # switch a single-save config into cross-save mode.
        for key in ('save', 'path'):
            left_value = cfg.get('arena', {}).get(key)
            right_value = cfg.get('enemy', {}).get(key)
            if _is_empty(left_value) and not _is_empty(right_value):
                cfg.setdefault('arena', {})[key] = json.loads(
                    json.dumps(right_value))
        pairs = [
            ((left, 'provinces'), ('enemy', 'provinces')),
            ((left, 'timing'), ('enemy', 'timing')),
            ((left, 'pretender'), ('enemy', 'pretender')),
            ((left, 'target_province'), ('enemy', 'target_province')),
            ((left, 'extra_units'), ('enemy', 'extra_units')),
        ]
        for left_key, right_key in pairs:
            left_value = cfg.get(left_key[0], {}).get(left_key[1])
            right_value = cfg.get(right_key[0], {}).get(right_key[1])
            if _is_empty(left_value) and not _is_empty(right_value):
                cfg.setdefault(left_key[0], {})[left_key[1]] = \
                    json.loads(json.dumps(right_value))
            elif _is_empty(right_value) and not _is_empty(left_value):
                cfg.setdefault(right_key[0], {})[right_key[1]] = \
                    json.loads(json.dumps(left_value))

    def save(self, quiet: bool = False) -> bool:
        try:
            cfg = self._collect()
        except ValueError as exc:
            messagebox.showerror('配置有误', str(exc), parent=self.root)
            return False
        self.path.write_text(
            json.dumps(cfg, ensure_ascii=False, indent=2) + '\n',
            encoding='utf-8')
        self.status.set(f'已保存 {self.path.name}')
        if not quiet:
            messagebox.showinfo('已保存', str(self.path), parent=self.root)
        return True

    def launch(self) -> None:
        try:
            if not self.save(quiet=True):
                return
            if config.FROZEN:
                # The GUI exe is windowed; the build needs a console for the
                # battle-report questions, so launch the separate console exe.
                build_exe = config.sibling_exe('Dom6ArenaBuild.exe')
                if build_exe is None:
                    raise FileNotFoundError(
                        '缺少 Dom6ArenaBuild.exe（应和 Dom6Arena.exe 在同一目录）；'
                        '请重新运行 build_exe.py')
                cmd = [str(build_exe), '--build', str(self.path)]
            else:
                cmd = [_console_python(), '-m', 'dom6arena.arena_build',
                       str(self.path)]
            kwargs = {'cwd': str(config.APP_DIR)}
            if sys.platform == 'win32':
                # cmd /k keeps the console (and any traceback) on screen after
                # the build ends, so a failure is never silent.
                # /s strips the outer pair. Keep the inner quotes around
                # both paths when the executable and config contain spaces.
                command = ' '.join(f'"{arg}"' for arg in cmd)
                cmd = f'cmd /d /s /k "{command}"'
                kwargs['creationflags'] = subprocess.CREATE_NEW_CONSOLE
            subprocess.Popen(cmd, **kwargs)
        except Exception as exc:                       # surfaced, never silent
            messagebox.showerror('无法启动', str(exc), parent=self.root)
            self.status.set('启动失败，见弹窗。')
            return
        self.status.set('已启动测试存档创建程序. 请在控制台中选择战报并查看进度.')


def _console_python() -> str:
    """A python.exe even when the window itself was started by pythonw.exe.

    The build reads the battle report choices from stdin, so it needs a real
    console; pythonw.exe has none and would fail or run invisibly.
    """
    exe = Path(sys.executable)
    if exe.name.lower() == 'pythonw.exe':
        plain = exe.with_name('python.exe')
        if plain.is_file():
            return str(plain)
    return str(exe)


def _int_value(var: tk.StringVar, key: str) -> int:
    text = var.get().strip()
    try:
        return int(text)
    except ValueError:
        raise ValueError(f'需要整数，当前是 {text!r}') from None


def _ints_value(var: tk.StringVar, key: str) -> list[int]:
    text = var.get().strip().strip('[]')
    out: list[int] = []
    for part in text.replace(';', ',').split(','):
        part = part.strip()
        if not part:
            continue
        try:
            out.append(int(part))
        except ValueError:
            raise ValueError(
                f'需要整数列表，例如 243, 244；当前是 {part!r}') from None
    return out


def _nation_label(nation) -> str:
    """The inspector's nation label: ``<era code> <name>`` (``LA Gath``)."""
    code = ERA_CODES.get(nation.era)
    return f'{code} {nation.name}' if code else nation.name


def _combo_value(var: tk.StringVar, mapping: dict[str, int]) -> int:
    text = var.get()
    if text not in mapping:
        raise ValueError('请从下拉列表里选择一个国家')
    return int(mapping[text])


def _text_combo_value(var: tk.StringVar, mapping: dict[str, str]) -> str:
    text = var.get()
    if text not in mapping:
        raise ValueError('请从下拉列表里选择一项')
    return mapping[text]


def _json_value(widget: tk.Text, key: str, empty) -> object:
    text = widget.get('1.0', 'end').strip()
    if not text:
        return empty
    try:
        value = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f'不是合法 JSON：{exc}') from None
    return arena_build._mod_list(value) if key == 'mods' else value


def main(argv: list[str] | None = None) -> None:
    argv = list(sys.argv[1:] if argv is None else argv)
    path = Path(argv[0]) if argv else Path(config.CONFIG_PATH.name)
    if not path.is_absolute():
        path = config.APP_DIR / path
    if not path.is_file():
        raise SystemExit(f'config not found: {path}')
    root = tk.Tk()
    ArenaGui(root, path)
    root.mainloop()


if __name__ == '__main__':
    main()
