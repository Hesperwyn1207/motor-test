"""The ULog replay notebook page; importing never sends motor commands."""
import math
import threading
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from pathlib import Path
import numpy as np
from motor_replay import load_flight_log, normalized_values, RawConversion, build_plan, export_plan


class ReplayPane(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent, padding=16)
        self.app = app
        self.flight_log = None
        self.loading = False
        self.loader_thread = None
        self.file_label = tk.StringVar(value='尚未导入.ulg日志')
        self.summary = tk.StringVar(value='导入后只分析和预览；每次只回放一个通道。')
        self.source = tk.StringVar()
        self.start_time = tk.StringVar()
        self.end_time = tk.StringVar()
        self.rate = tk.StringVar(value='20')
        self.timing = tk.StringVar(value='固定频率')
        self.timing_note = tk.StringVar()
        self.raw_min = tk.StringVar(value='1000')
        self.raw_max = tk.StringVar(value='2000')
        self.raw_stop = tk.StringVar(value='1000')
        self.raw_factor = tk.StringVar(value='0')
        self.raw_confirm = tk.BooleanVar(value=False)
        self.edits = []
        toolbar = ttk.Frame(self); toolbar.pack(fill='x')
        self.import_button = ttk.Button(toolbar, text='导入 .ulg 日志', command=self.choose_file)
        self.import_button.pack(side='left')
        ttk.Label(toolbar, textvariable=self.file_label, wraplength=680).pack(side='left', padx=12)
        ttk.Label(self, text='记录的是电机控制指令，不是实测转速；日志电机与台架电机分别选择。',
                  foreground=app.MUTED, wraplength=900).pack(anchor='w', pady=(8, 6))
        self.table = ttk.Treeview(self, columns=('source', 'samples', 'hz', 'range', 'active'), show='headings', height=4)
        for key, title, width in [('source', '日志通道 / 数据来源', 350), ('samples', '样本数', 80),
                                  ('hz', '约Hz', 65), ('range', '记录范围', 140), ('active', '正向指令样本', 110)]:
            self.table.heading(key, text=title); self.table.column(key, width=width, minwidth=55, stretch=key == 'source')
        self.table.pack(fill='x'); self.table.bind('<<TreeviewSelect>>', self.table_selected)
        options = ttk.Frame(self); options.pack(fill='x', pady=(10, 0))
        ttk.Label(options, text='日志来源').grid(row=0, column=0, sticky='w')
        self.source_select = ttk.Combobox(options, textvariable=self.source, state='readonly', width=42)
        self.source_select.grid(row=0, column=1, columnspan=3, sticky='ew', padx=8)
        self.source_select.bind('<<ComboboxSelected>>', lambda e: self.select_track())
        self.edits.append(self.source_select)
        for label, var, row, col in [('开始秒（距日志开始）', self.start_time, 1, 0),
                                      ('结束秒', self.end_time, 1, 2)]:
            ttk.Label(options, text=label).grid(row=row, column=col, sticky='w', pady=6)
            field = ttk.Entry(options, textvariable=var, width=13)
            field.grid(row=row, column=col + 1, sticky='ew', padx=8, pady=6); self.edits.append(field)
        ttk.Label(options, text='回放方式').grid(row=2, column=0, sticky='w')
        self.timing_select = ttk.Combobox(options, textvariable=self.timing, values=['固定频率', '原始时间戳'], state='readonly', width=14)
        self.timing_select.grid(row=2, column=1, sticky='w', padx=8); self.edits.append(self.timing_select)
        self.timing_select.bind('<<ComboboxSelected>>', self.timing_changed)
        ttk.Label(options, text='固定频率 Hz').grid(row=3, column=0, sticky='w', pady=6)
        self.rate_select = ttk.Combobox(options, textvariable=self.rate, values=['10', '20', '50', '100'], state='readonly', width=12)
        self.rate_select.grid(row=3, column=1, sticky='w', padx=8); self.edits.append(self.rate_select)
        ttk.Label(options, text='台架电机：使用上方Motor选择；原始时间轴1倍速回放。',
                  foreground=app.MUTED, wraplength=430).grid(row=2, column=2, rowspan=2, columnspan=2, sticky='w')
        options.columnconfigure(1, weight=1); options.columnconfigure(3, weight=1)
        self.raw_panel = ttk.LabelFrame(self, text='原始输出换算：先核对日志单位，不能按PWM/DShot名称猜范围', padding=8)
        for column, (label, var) in enumerate([('有效下端', self.raw_min), ('有效上端', self.raw_max),
                                              ('停机阈值', self.raw_stop), ('THR_MDL_FAC', self.raw_factor)]):
            ttk.Label(self.raw_panel, text=label).grid(row=0, column=column * 2, padx=(0, 4))
            field = ttk.Entry(self.raw_panel, textvariable=var, width=9)
            field.grid(row=0, column=column * 2 + 1, padx=(0, 12)); self.edits.append(field)
        self.raw_check = ttk.Checkbutton(self.raw_panel, variable=self.raw_confirm,
            text='我已核对原始输出单位、端点、停机阈值及台架推力模型，确认进行换算')
        self.raw_check.grid(row=1, column=0, columnspan=8, sticky='w', pady=(6, 0)); self.edits.append(self.raw_check)
        self.graph = tk.Canvas(self, height=175, background='white', highlightbackground='#dfe6ef', highlightthickness=1)
        self.graph.pack(fill='x', pady=(10, 4)); self.graph.bind('<Configure>', lambda e: self.draw())
        ttk.Label(self, textvariable=self.summary, foreground=app.MUTED, wraplength=930).pack(anchor='w', pady=(2, 8))
        actions = ttk.Frame(self); actions.pack(fill='x')
        self.preview_button = ttk.Button(actions, text='预览选段', command=self.preview)
        self.preview_button.pack(side='left')
        self.export_button = ttk.Button(actions, text='导出回放曲线CSV', command=self.export)
        self.export_button.pack(side='left', padx=8)
        self.replay_button = ttk.Button(actions, text='开始单电机回放', style='Primary.TButton', command=app.start_replay)
        self.replay_button.pack(side='left')
        ttk.Label(self, textvariable=self.timing_note,
                  foreground=app.MUTED, wraplength=930).pack(anchor='w', pady=(8, 0))

    def timing_changed(self, event=None):
        self.state(self.app.running, self.app.connected and not self.app.abort.is_set())
        if self.flight_log is not None:
            self.summary.set('回放方式已切换，请点击“预览选段”重新检查计划。')
        self.draw()

    def choose_file(self):
        if self.app.running or self.loading:
            return
        path = filedialog.askopenfilename(title='导入PX4飞行日志', filetypes=[('PX4 ULog', '*.ulg')])
        if path:
            self.load_path(path)

    def load_path(self, path):
        self.loading = True
        self.file_label.set('正在解析：' + Path(path).name)
        self.state(self.app.running, self.app.connected)
        def parse():
            try:
                result = load_flight_log(path)
                self.app.events.put(('replay_loaded', (result, None)))
            except Exception as error:
                self.app.events.put(('replay_loaded', (None, str(error))))
        self.loader_thread=threading.Thread(target=parse, daemon=True)
        self.loader_thread.start()

    def loaded(self, result, error):
        self.loading = False
        if error:
            self.file_label.set('导入失败；此前已导入的日志保持不变')
            self.app.emit('日志导入失败：' + error)
            messagebox.showerror('日志导入失败', error)
            return
        self.flight_log = result
        self.raw_confirm.set(False)
        self.file_label.set(Path(result.path).name)
        self.source_select['values'] = [track.label for track in result.tracks]
        self.table.delete(*self.table.get_children())
        for index, track in enumerate(result.tracks):
            finite = track.values[np.isfinite(track.values)]
            value_range = f'{float(np.min(finite)):.3f}—{float(np.max(finite)):.3f}' if len(finite) else '停机/无效'
            active = int(np.count_nonzero(np.isfinite(track.values) & (track.values > 0))) if track.kind == 'normalized' else '需换算'
            self.table.insert('', 'end', iid=str(index), values=(track.label, len(track.times), f'{track.sample_hz:.1f}', value_range, active))
        self.raw_factor.set(str(result.parameters.get('THR_MDL_FAC', 0)))
        selected = next((i for i, track in enumerate(result.tracks)
                         if np.any(np.isfinite(track.values) & (track.values > 0))), 0)
        self.source_select.current(selected)
        self.select_track()
        self.app.emit(f'已导入 {Path(result.path).name}：{len(result.tracks)}个通道；未启动任何输出')
        for warning in result.warnings:
            self.app.emit(warning)

    def track(self):
        if self.flight_log is None or self.source_select.current() < 0:
            raise ValueError('请先导入.ulg并选择日志通道')
        return self.flight_log.tracks[self.source_select.current()]

    def table_selected(self, event=None):
        selected = self.table.selection()
        if selected and not self.app.running and not self.loading:
            index = int(selected[0])
            if index != self.source_select.current():
                self.source_select.current(index)
                self.select_track()

    def select_track(self):
        try:
            track = self.track()
        except ValueError:
            return
        if track.kind == 'raw':
            self.raw_panel.pack(fill='x', pady=(8, 0), before=self.graph)
            self.raw_confirm.set(False)
        else:
            self.raw_panel.pack_forget()
        valid = np.flatnonzero(np.isfinite(track.values) & (track.values > 0)) if track.kind == 'normalized' else np.array([])
        start = float(track.times[valid[0]]) if len(valid) else float(track.times[0])
        end = min(track.end, float(track.times[valid[-1]]) + (1 / track.sample_hz if track.sample_hz else .05)) if len(valid) else track.end
        self.start_time.set(f'{start:.6f}'); self.end_time.set(f'{end:.6f}')
        self.table.selection_set(str(self.source_select.current()))
        self.summary.set(f'{track.label}；时间范围 {track.times[0]:.3f}—{track.end:.3f}秒；约{track.sample_hz:.1f}Hz。'
                         + ('已按原日志解锁状态屏蔽停机区间。' if track.armed_known else '没有解锁状态，不能确认实际转动。'))
        self.draw()

    def conversion(self):
        if self.track().kind == 'normalized':
            return None
        if not self.raw_confirm.get():
            raise ValueError('请先核对原始输出单位、换算参数和台架推力模型，并勾选确认')
        try:
            conversion = RawConversion(*(float(var.get()) for var in
                                         (self.raw_min, self.raw_max, self.raw_stop, self.raw_factor)))
        except ValueError:
            raise ValueError('原始输出换算参数请输入数字') from None
        conversion.validate()
        return conversion

    def plan(self, for_export=False):
        try:
            return build_plan(self.flight_log, self.track(), float(self.start_time.get()), float(self.end_time.get()),
                              self.rate.get(), 1.0 if for_export else float(self.app.cap.get()), self.conversion(),
                              timing='native' if self.timing.get()=='原始时间戳' else 'fixed')
        except (ValueError, TypeError) as error:
            if 'could not convert' in str(error):
                raise ValueError('时间、频率和上限请输入有效数字') from None
            raise

    def preview(self):
        try:
            plan = self.plan(for_export=True)
            self.summary.set(f'选段 {plan.start:.3f}—{plan.end:.3f}秒，持续{plan.duration:.3f}秒；'
                             f'原始约{plan.source_hz:.1f}Hz；{plan.timing_label}；'
                             f'原始峰值{plan.source_peak:.4f}，回放峰值{plan.replay_peak:.4f}，{len(plan.values)}个发送点。'
                             '蓝色为记录包络，橙色为回放计划；停机点不作为零推力。')
            self.draw(plan)
            return plan
        except (ValueError, MemoryError) as error:
            messagebox.showerror('回放预览', str(error))
            return None

    def export(self):
        plan = self.preview()
        if plan is None:
            return
        path = filedialog.asksaveasfilename(title='导出回放曲线（不会输出电机指令）', defaultextension='.csv',
                                          initialfile='motor_replay_curve.csv', filetypes=[('CSV', '*.csv')])
        if path:
            try:
                export_plan(plan, path)
                self.app.emit('已导出回放计划CSV；未启动输出：' + path)
            except OSError as error:
                messagebox.showerror('导出失败', str(error))

    def state(self, running, ready):
        enabled = not running and not self.loading
        self.import_button.configure(state='normal' if enabled else 'disabled')
        for field in self.edits:
            field.configure(state=('readonly' if isinstance(field, ttk.Combobox) else 'normal') if enabled else 'disabled')
        native = self.timing.get()=='原始时间戳'
        if native:self.rate_select.configure(state='disabled')
        self.timing_note.set(('逐条保留原始记录时间和指令（含必要停机边沿），不受固定100Hz选项限制。'
                             '连续发送并异步检查ACK数量；ACK不能逐点对应。跟不上时序会中止，不补发积压点。' if native else
                             '按所选频率保持前值重采样；快速峰值可能遗漏。') +
                            '电脑回放不是硬实时，实际发送延迟会记录。NaN/未解锁区间发送停机请求。')
        loaded = enabled and self.flight_log is not None
        for button in (self.preview_button, self.export_button):
            button.configure(state='normal' if loaded else 'disabled')
        self.replay_button.configure(state='normal' if loaded and ready else 'disabled')
        self.table.configure(selectmode='browse' if enabled else 'none')

    def draw(self, plan=None):
        if not hasattr(self, 'graph'):
            return
        canvas = self.graph
        canvas.delete('all')
        width, height = max(300, canvas.winfo_width()), 175
        canvas.create_text(12, 12, anchor='nw', text='日志指令曲线预览（导入不会启动电机）', fill=self.app.MUTED)
        if self.flight_log is None:
            return
        try:
            track = self.track()
            start, end = float(self.start_time.get()), float(self.end_time.get())
            if not math.isfinite(start + end) or end <= start:
                return
            try:
                values = normalized_values(track, self.conversion())
                normalized = True
            except ValueError:
                values, normalized = track.values, track.kind == 'normalized'
            first = max(0, np.searchsorted(track.times, start, side='right') - 1)
            last = np.searchsorted(track.times, end, side='right')
            times, values = track.times[first:last], values[first:last]
            finite = values[np.isfinite(values)]
            low, high = (0.0, 1.0) if normalized else (float(np.min(finite)), float(np.max(finite))) if len(finite) else (0, 1)
            high = max(high, low + 1e-6)
            left, right, top, bottom = 50, width - 15, 36, height - 28
            def x(t): return left + min(1, max(0, (t - start) / (end - start))) * (right - left)
            def y(v): return bottom - min(1, max(0, (v - low) / (high - low))) * (bottom - top)
            canvas.create_line(left, top, left, bottom, right, bottom, fill='#bbc8d9')
            for level in (low, (low + high) / 2, high):
                canvas.create_text(left - 5, y(level), anchor='e', text=f'{level:.2f}', fill=self.app.MUTED)
            canvas.create_text(left, bottom + 6, anchor='nw', text=f'{start:.3f}s', fill=self.app.MUTED)
            canvas.create_text(right, bottom + 6, anchor='ne', text=f'{end:.3f}s', fill=self.app.MUTED)
            # Per-bucket extrema preserve narrow peaks in the preview envelope.
            for indexes in np.array_split(np.arange(len(times)), min(700, max(1, len(times)))):
                good = indexes[np.isfinite(values[indexes])]
                if len(good):
                    centre = x(float(times[indexes[len(indexes) // 2]]))
                    canvas.create_line(centre, y(float(np.min(values[good]))), centre + 1,
                                       y(float(np.max(values[good]))), fill='#2563eb', width=2)
                elif len(indexes):
                    centre = x(float(times[indexes[0]]))
                    canvas.create_oval(centre - 1, bottom - 1, centre + 1, bottom + 1, fill='#167347', outline='')
            if plan is not None:
                stride = max(1, len(plan.values) // 1000)
                for i in range(0, len(plan.values), stride):
                    value = plan.values[i]
                    if math.isfinite(value):
                        px, py = x(plan.start + plan.offsets[i]), y(value)
                        canvas.create_oval(px - 1.5, py - 1.5, px + 1.5, py + 1.5, fill='#ea8a23', outline='')
        except (ValueError, IndexError):
            return
