"""motor test 4.1 — PX4 serial/UDP motor tests and original-timestamp ULog replay."""
import tkinter as tk
from tkinter import ttk, messagebox, filedialog
import threading, queue, time, math, csv, datetime, sys
from pathlib import Path
from motor_connection import ConnectionConfig, open_connection, VERSION
from motor_replay_ui import ReplayPane
from motor_native import run_native

APP_DIR = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent


def positive_seconds(text):
    try:
        value = float(text)
    except (TypeError, ValueError):
        raise ValueError('时间请输入大于0的秒数') from None
    if not math.isfinite(value) or value <= 0:
        raise ValueError('时间必须为大于0的有限数值，没有预设时长上限')
    return value


class App:
    BG='#f3f6fa'; WHITE='#ffffff'; INK='#172b4d'; MUTED='#61738b'; BLUE='#2563eb'
    def __init__(self, root):
        self.root=root;root.title(f'motor test {VERSION} · 单电机测试');root.geometry('1080x900');root.minsize(820,620)
        root.configure(bg=self.BG)
        try:root.iconbitmap(str(Path(__file__).with_name('motor_test.ico')))
        except tk.TclError:pass
        self.commands=queue.Queue();self.events=queue.Queue();self.abort=threading.Event()
        self.connected=False;self.running=False;self.worker=None;self.active_motor=None;self.active_cap=None
        self.active_kind=None
        self.phase_end=None;self.phase_start=None;self.total_duration=0;self.current_phase='待机'
        self.port=tk.StringVar();self.motor=tk.StringVar(value='1');self.value=tk.StringVar(value='0.10')
        self.transport=tk.StringVar(value='UDP 网口');self.udp_mode=tk.StringVar(value='直连飞控')
        self.local_ip=tk.StringVar(value='0.0.0.0');self.local_port=tk.StringVar(value='14550')
        self.remote_ip=tk.StringVar();self.remote_port=tk.StringVar(value='14550')
        self.low=tk.StringVar(value='0.10');self.high=tk.StringVar(value='0.15')
        self.lowtime=tk.StringVar(value='2');self.hightime=tk.StringVar(value='0.5');self.duration=tk.StringVar(value='2')
        self.cap=tk.StringVar(value='0.20');self.confirm=tk.BooleanVar();self.status=tk.StringVar(value='未连接')
        self.live_motor=tk.StringVar(value='—');self.live_output=tk.StringVar(value='—')
        self.live_phase=tk.StringVar(value='待机');self.live_time=tk.StringVar(value='—')
        style=ttk.Style(root);style.theme_use('clam')
        style.configure('.',font=('Microsoft YaHei UI',10))
        style.configure('TFrame',background=self.BG);style.configure('TLabel',background=self.BG,foreground=self.INK)
        style.configure('TButton',padding=(12,7),background='#e8eef7',foreground=self.INK,borderwidth=0)
        style.configure('Primary.TButton',background=self.BLUE,foreground='white')
        style.map('Primary.TButton',background=[('active','#1d4ed8'),('disabled','#c4d1e8')])
        style.configure('TEntry',padding=6);style.configure('TCombobox',padding=5)
        style.configure('TNotebook',background=self.WHITE,borderwidth=0)
        style.configure('TNotebook.Tab',padding=(18,9));style.map('TNotebook.Tab',background=[('selected','#e8efff')])
        style.configure('Horizontal.TProgressbar',background=self.BLUE,troughcolor='#e8eef7')
        # Scrollable content keeps controls reachable with Windows display scaling.
        outer=ttk.Frame(root);outer.pack(fill='both',expand=True)
        self.canvas=tk.Canvas(outer,bg=self.BG,highlightthickness=0)
        scrollbar=ttk.Scrollbar(outer,orient='vertical',command=self.canvas.yview)
        scrollbar.pack(side='right',fill='y');self.canvas.pack(side='left',fill='both',expand=True)
        self.canvas.configure(yscrollcommand=scrollbar.set)
        body=ttk.Frame(self.canvas,padding=22);wid=self.canvas.create_window((0,0),window=body,anchor='nw')
        body.bind('<Configure>',lambda e:self.canvas.configure(scrollregion=self.canvas.bbox('all')))
        self.canvas.bind('<Configure>',lambda e:self.canvas.itemconfigure(wid,width=e.width))
        root.bind_all('<MouseWheel>',self.wheel)
        title=ttk.Frame(body);title.pack(fill='x')
        ttk.Label(title,text='单电机测试',font=('Microsoft YaHei UI',23,'bold')).pack(side='left')
        ttk.Label(title,text=f'MOTOR TEST  /  {VERSION}',foreground=self.MUTED).pack(side='right')
        ttk.Label(body,text='USB串口 / UDP网口   ·   一次控制一路   ·   正常测试时长不设上限',foreground=self.MUTED).pack(anchor='w',pady=(4,16))
        conn=self.card(body,'连接飞控')
        conn_top=tk.Frame(conn,bg=self.WHITE);conn_top.pack(fill='x')
        ttk.Label(conn_top,text='连接方式',background=self.WHITE).pack(side='left',padx=(0,8))
        self.transport_select=ttk.Combobox(conn_top,textvariable=self.transport,values=['USB 串口','UDP 网口'],state='readonly',width=12)
        self.transport_select.pack(side='left');self.transport_select.bind('<<ComboboxSelected>>',lambda e:self.connection_view())
        self.connect_button=ttk.Button(conn_top,text='连接',style='Primary.TButton',command=self.connect);self.connect_button.pack(side='left',padx=8)
        self.disconnect_button=ttk.Button(conn_top,text='断开',command=self.disconnect);self.disconnect_button.pack(side='left')
        self.badge=tk.Label(conn_top,textvariable=self.status,bg='#eef2f7',fg=self.MUTED,padx=12,pady=7,font=('Microsoft YaHei UI',10,'bold'));self.badge.pack(side='right')
        self.serial_panel=tk.Frame(conn,bg=self.WHITE)
        ttk.Label(self.serial_panel,text='COM串口',background=self.WHITE).pack(side='left',padx=(0,8))
        self.ports=ttk.Combobox(self.serial_panel,textvariable=self.port,width=17,state='readonly');self.ports.pack(side='left',padx=(0,8))
        self.refresh_button=ttk.Button(self.serial_panel,text='刷新串口',command=self.refresh);self.refresh_button.pack(side='left')
        self.udp_panel=tk.Frame(conn,bg=self.WHITE)
        ttk.Label(self.udp_panel,text='UDP方式',background=self.WHITE).grid(row=0,column=0,sticky='w',pady=5)
        self.udp_select=ttk.Combobox(self.udp_panel,textvariable=self.udp_mode,values=['直连飞控','等待飞控上报'],state='readonly',width=16)
        self.udp_select.grid(row=0,column=1,sticky='ew',padx=(8,20));self.udp_select.bind('<<ComboboxSelected>>',lambda e:self.buttons())
        self.udp_entries=[]
        for label,var,row,col in [('电脑绑定IP',self.local_ip,1,0),('电脑监听端口',self.local_port,1,2),
                                  ('飞控IP',self.remote_ip,2,0),('飞控UDP端口',self.remote_port,2,2)]:
            ttk.Label(self.udp_panel,text=label,background=self.WHITE).grid(row=row,column=col,sticky='w',pady=5)
            field=ttk.Entry(self.udp_panel,textvariable=var,width=18);field.grid(row=row,column=col+1,sticky='ew',padx=(8,20),pady=5)
            self.udp_entries.append(field)
        self.udp_panel.columnconfigure(1,weight=1);self.udp_panel.columnconfigure(3,weight=1)
        self.udp_help=ttk.Label(self.udp_panel,text='',background=self.WHITE,foreground=self.MUTED,wraplength=900)
        self.udp_help.grid(row=3,column=0,columnspan=4,sticky='w',pady=(6,0))
        ttk.Label(conn,text='测试前关闭QGC及其他电机控制软件；连接成功后才会允许启动测试。',background=self.WHITE,foreground=self.MUTED).pack(anchor='w',pady=(10,0),side='bottom')
        target=self.card(body,'选择电机')
        self.motor_buttons=[]
        for n in range(1,5):
            b=tk.Radiobutton(target,text=f'Motor {n}',variable=self.motor,value=str(n),indicatoron=False,
                bg='#edf2fa',fg=self.INK,selectcolor='#dbe8ff',activebackground='#dbe8ff',relief='flat',
                font=('Microsoft YaHei UI',11,'bold'),padx=16,pady=9,bd=0)
            b.pack(side='left',padx=(0,8));self.motor_buttons.append(b)
        ttk.Label(target,text='输出上限',background=self.WHITE).pack(side='left',padx=(12,6))
        self.cap_entry=ttk.Entry(target,textvariable=self.cap,width=7);self.cap_entry.pack(side='left')
        ttk.Label(target,text='0—1',background=self.WHITE,foreground=self.MUTED).pack(side='left',padx=6)
        check=ttk.Frame(body);check.pack(fill='x',pady=(0,12))
        ttk.Label(check,text='Motor 1—4是QGC逻辑电机编号，须核对它对应的物理输出口。',foreground=self.MUTED).pack(anchor='w',pady=(0,5))
        ttk.Checkbutton(check,text='已核对电机映射、台架固定及独立断电；首次拆桨验证',variable=self.confirm).pack(anchor='w')
        live=self.card(body,'运行状态  指令值不等于实测推力或转速')
        for label,var in [('当前电机',self.live_motor),('最近确认输出',self.live_output),('当前阶段',self.live_phase),('阶段剩余秒',self.live_time)]:
            cell=tk.Frame(live,bg=self.WHITE);cell.pack(side='left',fill='x',expand=True)
            tk.Label(cell,text=label,bg=self.WHITE,fg=self.MUTED,font=('Microsoft YaHei UI',9)).pack(anchor='w')
            tk.Label(cell,textvariable=var,bg=self.WHITE,fg=self.INK,font=('Microsoft YaHei UI',17,'bold')).pack(anchor='w',pady=(4,0))
        self.progress=ttk.Progressbar(body,maximum=100);self.progress.pack(fill='x',pady=(0,12))
        tabs=ttk.Notebook(body);tabs.pack(fill='x',pady=(0,12));self.tabs=tabs
        manual=ttk.Frame(tabs,padding=16);auto=ttk.Frame(tabs,padding=16)
        tabs.add(manual,text='定时输出');tabs.add(auto,text='自动阶跃')
        self.entry(manual,'目标输出  0—上限',self.value,0,0);self.entry(manual,'持续时间  秒',self.duration,0,2)
        controls=ttk.Frame(manual);controls.grid(row=1,column=0,columnspan=4,sticky='w',pady=(12,0))
        self.manual_button=ttk.Button(controls,text='开始定时输出',style='Primary.TButton',command=self.manual);self.manual_button.pack(side='left')
        self.update_button=ttk.Button(controls,text='应用新的输出值',command=self.update);self.update_button.pack(side='left',padx=10)
        ttk.Label(manual,text='运行中修改目标输出后点击应用；结束时间保持不变。',foreground=self.MUTED).grid(row=2,column=0,columnspan=4,sticky='w',pady=(10,0))
        self.entry(auto,'第一阶段输出',self.low,0,0);self.entry(auto,'第一阶段时间  秒',self.lowtime,0,2)
        self.entry(auto,'第二阶段输出',self.high,1,0);self.entry(auto,'第二阶段时间  秒',self.hightime,1,2)
        self.step_button=ttk.Button(auto,text='开始自动阶跃',style='Primary.TButton',command=self.step);self.step_button.grid(row=2,column=0,columnspan=4,sticky='w',pady=(10,0))
        ttk.Label(auto,text='两段时间均可自由输入，例如30、120、600秒。',foreground=self.MUTED).grid(row=3,column=0,columnspan=4,sticky='w',pady=(8,0))
        self.replay_panel=ReplayPane(tabs,self);tabs.add(self.replay_panel,text='日志回放')
        # Stop remains visible even when content scrolls.
        bottom=tk.Frame(root,bg=self.BG,padx=22,pady=10);bottom.pack(side='bottom',fill='x',before=outer)
        tk.Button(bottom,text='停止输出并断开    Esc',command=self.stop,bg='#c53030',fg='white',activebackground='#9b2525',activeforeground='white',
                  relief='flat',font=('Microsoft YaHei UI',13,'bold'),pady=10).pack(fill='x')
        tk.Label(bottom,text='短指令超时保护持续生效；软件停止不替代独立断电。',bg=self.BG,fg=self.MUTED,font=('Microsoft YaHei UI',9)).pack(anchor='w',pady=(5,0))
        logs=self.card(body,'运行记录')
        toolbar=tk.Frame(logs,bg=self.WHITE);toolbar.pack(fill='x')
        ttk.Button(toolbar,text='保存窗口记录',command=self.save_log).pack(side='right')
        ttk.Label(toolbar,text='CSV在程序目录自动保存',background=self.WHITE,foreground=self.MUTED).pack(side='left')
        self.log=tk.Text(logs,height=7,font=('Microsoft YaHei UI',9),bg='#f8fafc',fg=self.INK,relief='flat',wrap='word',state='disabled')
        self.log.pack(fill='both',expand=True,pady=(8,0))
        root.bind('<Escape>',lambda e:self.stop());root.protocol('WM_DELETE_WINDOW',self.close)
        self.refresh();self.connection_view();self.poll()
    def connection_view(self):
        self.serial_panel.pack_forget();self.udp_panel.pack_forget()
        panel=self.udp_panel if self.transport.get()=='UDP 网口' else self.serial_panel
        panel.pack(fill='x',pady=(10,0));self.buttons()
    def card(self,parent,title):
        shell=tk.Frame(parent,bg=self.WHITE,padx=15,pady=12,highlightbackground='#dfe6ef',highlightthickness=1)
        shell.pack(fill='x',pady=(0,12))
        tk.Label(shell,text=title,bg=self.WHITE,fg=self.INK,font=('Microsoft YaHei UI',10,'bold')).pack(anchor='w',pady=(0,10))
        content=tk.Frame(shell,bg=self.WHITE);content.pack(fill='both',expand=True);return content
    def wheel(self,event):
        if event.widget is not self.log:self.canvas.yview_scroll(int(-event.delta/120),'units')
    def entry(self,parent,label,var,r,c):
        ttk.Label(parent,text=label).grid(row=r,column=c,sticky='w',pady=5,padx=(0,8))
        ttk.Entry(parent,textvariable=var,width=12).grid(row=r,column=c+1,padx=(0,22),sticky='ew')
        parent.columnconfigure(c+1,weight=1)
    def emit(self,text):self.events.put(('log',text))
    def refresh(self):
        try:
            from serial.tools import list_ports
            ports=[p.device for p in list_ports.comports()];self.ports['values']=ports
            if ports and self.port.get() not in ports:self.port.set(ports[0])
        except ImportError:self.emit('请先安装：py -m pip install pymavlink pyserial')
    def connect(self):
        if self.worker and self.worker.is_alive():return
        try:
            if self.transport.get()=='USB 串口':config=ConnectionConfig.serial(self.port.get())
            else:config=ConnectionConfig.udp('direct' if self.udp_mode.get()=='直连飞控' else 'listen',
                self.local_ip.get(),self.local_port.get(),self.remote_ip.get(),self.remote_port.get())
        except ValueError as e:messagebox.showerror('连接设置',str(e));return
        self.abort.clear();self.commands=queue.Queue()
        self.emit('正在连接：'+config.describe())
        self.worker=threading.Thread(target=self.backend,args=(config,),daemon=True);self.worker.start();self.status.set('连接中');self.buttons()
    def disconnect(self):self.stop()
    def number(self,var,lo,hi,name):
        try:v=float(var.get())
        except (ValueError,TypeError):raise ValueError(f'{name}请输入数字') from None
        if not math.isfinite(v) or not lo<=v<=hi:raise ValueError(f'{name}必须在{lo}—{hi}之间')
        return v
    def validate(self):
        if not self.connected:raise ValueError('请先连接飞控')
        if self.abort.is_set():raise ValueError('正在断开，请重新连接后测试')
        if not self.confirm.get():raise ValueError('请确认电机映射、台架和独立断电')
        return self.number(self.cap,0,1,'输出上限')
    def output(self,var,cap):return self.number(var,0,cap,'输出值')
    def start(self,kind):
        try:
            if self.running:raise ValueError('请先停止当前测试')
            cap=self.validate();motor=int(self.motor.get())
            if motor not in range(1,5):raise ValueError('只能选择Motor 1—4')
            if kind=='manual':phases=[(self.output(self.value,cap),positive_seconds(self.duration.get()))]
            else:phases=[(self.output(self.low,cap),positive_seconds(self.lowtime.get())),(self.output(self.high,cap),positive_seconds(self.hightime.get()))]
            detail='\n'.join(f'阶段{i+1}：输出 {v:g}，持续 {s:g} 秒' for i,(v,s) in enumerate(phases))
            if not messagebox.askokcancel('确认启动',f'Motor {motor}\n{detail}\n确认后倒计时3秒。'):return
            self.running=True;self.active_motor=motor;self.active_cap=cap
            self.active_kind=kind
            self.live_motor.set(f'Motor {motor}');self.live_phase.set('倒计时');self.commands.put(('run',motor,phases));self.buttons()
        except ValueError as e:messagebox.showerror('输入检查',str(e))
    def manual(self):self.start('manual')
    def step(self):self.start('step')
    def start_replay(self):
        try:
            if self.running:raise ValueError('请先停止当前测试')
            cap=self.validate();motor=int(self.motor.get())
            if motor not in range(1,5):raise ValueError('台架只能选择Motor 1—4')
            plan=self.replay_panel.plan()
            details=(f'日志：{Path(plan.path).name}\n来源：{plan.source}\n台架目标：逻辑Motor {motor}\n'
                     f'时间：{plan.start:.3f}—{plan.end:.3f}秒，持续{plan.duration:.3f}秒\n'
                     f'原始约{plan.source_hz:.1f}Hz；{plan.timing_label}\n'
                     f'原始峰值{plan.source_peak:.4f} / 回放峰值{plan.replay_peak:.4f}\n'
                     f'日志THR_MDL_FAC：{plan.log_thrust_factor if plan.log_thrust_factor is not None else "未记录"}，请核对台架配置\n'
                     + ('逐条原始时间戳；异步检查ACK数量，不保证逐点确认或电调实际执行。\n' if plan.timing=='native' else
                        '仅回放此通道，快速变化可能被重采样遗漏。\n') +
                     '确认拆桨验证过映射、台架可承受选段峰值且可独立断电。\n确认后倒计时3秒。')
            if not messagebox.askokcancel('确认日志回放',details):return
            self.running=True;self.active_motor=motor;self.active_cap=cap;self.active_kind='replay'
            self.live_motor.set(f'Motor {motor}');self.live_phase.set('回放倒计时')
            self.commands.put(('replay',motor,plan));self.buttons()
        except (ValueError,MemoryError) as e:messagebox.showerror('日志回放检查',str(e))
    def update(self):
        try:
            if self.active_kind=='replay':raise ValueError('日志回放期间不能手动更改输出；请停止后调整回放设置')
            if not self.running or self.phase_end is None:raise ValueError('请在输出阶段更新，倒计时期间不能更新')
            self.validate();self.commands.put(('update',self.output(self.value,self.active_cap)));self.emit('已提交更新；不会延长原定结束时间')
        except ValueError as e:messagebox.showerror('更新',str(e))
    def stop(self):
        if self.worker and self.worker.is_alive():self.abort.set();self.status.set('正在停止并断开')
    def close(self):
        self.abort.set();self._closing=True
        def wait():
            importing=self.replay_panel.loader_thread
            if (self.worker and self.worker.is_alive()) or (importing and importing.is_alive()):self.root.after(100,wait)
            else:self.root.destroy()
        self.status.set('正在停止，等待连接结束');wait()
    def save_log(self):
        path=filedialog.asksaveasfilename(defaultextension='.txt',filetypes=[('文本文件','*.txt')],initialfile='运行记录.txt')
        if path:
            try:Path(path).write_text(self.log.get('1.0','end-1c'),encoding='utf-8')
            except OSError as e:messagebox.showerror('保存失败',str(e))
    def buttons(self):
        ready=self.connected and not self.running and not self.abort.is_set()
        for b in [self.manual_button,self.step_button]:b.configure(state='normal' if ready else 'disabled')
        self.update_button.configure(state='normal' if self.running and self.active_kind!='replay' and self.phase_end is not None and not self.abort.is_set() else 'disabled')
        self.replay_panel.state(self.running,ready)
        for b in self.motor_buttons:b.configure(state='disabled' if self.running else 'normal')
        self.cap_entry.configure(state='disabled' if self.running else 'normal')
        busy=self.worker is not None and self.worker.is_alive()
        self.connect_button.configure(state='disabled' if busy else 'normal')
        self.disconnect_button.configure(state='normal' if busy else 'disabled')
        self.transport_select.configure(state='disabled' if busy else 'readonly')
        self.ports.configure(state='disabled' if busy else 'readonly')
        self.refresh_button.configure(state='disabled' if busy else 'normal')
        self.udp_select.configure(state='disabled' if busy else 'readonly')
        for field in self.udp_entries:field.configure(state='disabled' if busy else 'normal')
        listening=self.udp_mode.get()=='等待飞控上报'
        if listening:self.udp_entries[-1].configure(state='disabled')
        self.udp_help.configure(text=('飞控须向电脑IP和监听端口持续发送MAVLink。飞控IP可选填；收到首个有效PX4心跳后锁定来源，飞控UDP端口自动识别。' if listening else
            '电脑绑定IP通常保持0.0.0.0；填写厂家给的飞控IP和UDP监听端口（不是网关）。程序会主动发送心跳，等待飞控回复。'))
        self.badge.configure(bg='#e5f5ec' if self.connected else '#eef2f7',fg='#167347' if self.connected else self.MUTED)
    def poll(self):
        if getattr(self,'_closing',False):return
        while True:
            try:k,v=self.events.get_nowait()
            except queue.Empty:break
            if k=='log':
                self.log.configure(state='normal');self.log.insert('end',datetime.datetime.now().strftime('%H:%M:%S')+'  '+v+'\n')
                if int(self.log.index('end-1c').split('.')[0])>2000:self.log.delete('1.0','500.0')
                self.log.see('end');self.log.configure(state='disabled')
            elif k=='connected':self.connected=v;self.status.set('已连接 · 未解锁' if v else '未连接')
            elif k=='phase':
                self.current_phase,self.phase_start,self.phase_end=v;self.live_phase.set(self.current_phase)
            elif k=='output':self.live_output.set(f'{v:.3f}' if math.isfinite(v) else '停机请求')
            elif k=='countdown':self.live_phase.set(f'启动倒计时 {v}')
            elif k=='replay_loaded':self.replay_panel.loaded(*v)
            elif k=='done':
                self.running=False;self.active_motor=None;self.active_cap=None;self.phase_end=None;self.phase_start=None
                self.active_kind=None
                self.live_phase.set('测试已结束');self.live_time.set('—');self.live_output.set('—');self.progress['value']=0
        if self.phase_end is not None:
            now=time.monotonic();remaining=max(0,self.phase_end-now);self.live_time.set(f'{remaining:.1f}')
            self.progress['value']=min(100,max(0,(now-self.phase_start)/(self.phase_end-self.phase_start)*100))
        self.buttons();self.root.after(80,self.poll)
    def backend(self,config):
        m=None;target=None;motor=None;touched=False;last_hb=0;last_own_hb=0;record=None
        path=APP_DIR/('motor_gui_'+datetime.datetime.now().strftime('%Y%m%d_%H%M%S_%f')+'.csv')
        try:
            from pymavlink import mavutil
            with path.open('w',newline='',encoding='utf-8-sig') as f:
                w=csv.writer(f);w.writerow(['monotonic_s','kind','detail'])
                def record(k,v):w.writerow([f'{time.monotonic():.6f}',k,str(v)]);f.flush()
                record('CONNECTION',{'version':VERSION,**config.to_dict()})
                m=open_connection(config)
                def heartbeat():
                    nonlocal last_own_hb
                    if time.monotonic()-last_own_hb>=1:
                        m.mav.heartbeat_send(mavutil.mavlink.MAV_TYPE_GCS,mavutil.mavlink.MAV_AUTOPILOT_INVALID,
                                             0,0,mavutil.mavlink.MAV_STATE_ACTIVE)
                        last_own_hb=time.monotonic()
                def receive(timeout=0.01):
                    nonlocal last_hb
                    heartbeat()
                    msg=m.recv_match(blocking=False) if timeout==0 else m.recv_match(blocking=True,timeout=timeout)
                    if not msg:return None
                    if target and (msg.get_srcSystem(),msg.get_srcComponent())!=target:return None
                    if msg.get_type()=='COMMAND_ACK' and (getattr(msg,'target_system',0) not in (0,245) or
                                                          getattr(msg,'target_component',0) not in (0,190)):return None
                    if target and msg.get_type()=='HEARTBEAT':
                        last_hb=time.monotonic()
                        if msg.base_mode & mavutil.mavlink.MAV_MODE_FLAG_SAFETY_ARMED:raise RuntimeError('飞控已解锁，终止测试')
                    if msg.get_type() in ['STATUSTEXT','BATTERY_STATUS','SYS_STATUS','SERVO_OUTPUT_RAW','ESC_STATUS']:record(msg.get_type(),msg.to_dict())
                    return msg
                command=mavutil.mavlink.MAV_CMD_ACTUATOR_TEST
                def send(v,timeout):
                    m.mav.command_long_send(*target,command,0,v,timeout,0,0,1100+motor,0,0);record('SEND',{'motor':motor,'value':v,'timeout':timeout})
                def release():
                    nonlocal touched
                    if touched:
                        send(float('nan'),0.5);time.sleep(0.03);send(float('nan'),0);touched=False
                        self.emit('已请求停机和释放控制；请确认实际停止')
                def update(v):
                    nonlocal touched
                    if self.abort.is_set():raise InterruptedError('停止请求')
                    if time.monotonic()-last_hb>2.5:raise RuntimeError('心跳超时')
                    touched=True;send(v,0.5);deadline=time.monotonic()+0.35
                    while time.monotonic()<deadline:
                        if self.abort.is_set():raise InterruptedError('停止请求')
                        msg=receive()
                        if msg and msg.get_type()=='COMMAND_ACK' and msg.command==command:
                            record('ACK',msg.to_dict())
                            if msg.result!=mavutil.mavlink.MAV_RESULT_ACCEPTED:raise RuntimeError(f'飞控拒绝指令 result={msg.result}')
                            self.events.put(('output',v))
                            return
                    raise RuntimeError('未收到指令确认，停止且不重试')
                deadline=time.monotonic()+10
                while time.monotonic()<deadline and not self.abort.is_set():
                    hb=receive(0.1)
                    if hb and hb.get_type()=='HEARTBEAT' and hb.autopilot==mavutil.mavlink.MAV_AUTOPILOT_PX4:
                        target=(hb.get_srcSystem(),hb.get_srcComponent());last_hb=time.monotonic()
                        if hb.base_mode & mavutil.mavlink.MAV_MODE_FLAG_SAFETY_ARMED:raise RuntimeError('请保持未解锁')
                        if config.transport=='udp':
                            peer=m.lock_peer();record('UDP_PEER',peer);self.emit(f'已锁定飞控网络来源 {peer[0]}:{peer[1]}')
                        break
                if self.abort.is_set():raise InterruptedError('已取消连接')
                if not target:
                    hint='；请检查IP、双方UDP端口、飞控MAVLink网络配置及Windows防火墙' if config.transport=='udp' else ''
                    raise RuntimeError('10秒内没有收到PX4心跳'+hint)
                self.events.put(('connected',True));self.emit(f'已连接 {target}；{config.describe()}；日志 {path.name}')
                while not self.abort.is_set():
                    receive()
                    if time.monotonic()-last_hb>2.5:raise RuntimeError('心跳丢失')
                    try:cmd=self.commands.get_nowait()
                    except queue.Empty:continue
                    if cmd[0] not in ('run','replay'):continue
                    motor,payload=cmd[1:]
                    try:
                        for i in range(3,0,-1):
                            self.events.put(('countdown',i));self.emit(f'{i}秒后启动 Motor {motor}');end=time.monotonic()+1
                            while time.monotonic()<end:
                                if self.abort.is_set():raise InterruptedError('停止请求')
                                receive()
                        if cmd[0]=='replay':
                            plan=payload;record('REPLAY',{'motor':motor,**plan.metadata()})
                            self.emit(f'开始日志回放：{plan.source} → Motor {motor}；{plan.duration:.3f}秒，{plan.timing_label}')
                            phase_start=time.monotonic();end=phase_start+plan.duration
                            self.events.put(('phase',('日志回放',phase_start,end)))
                            if plan.timing=='native':
                                def check_native():
                                    if self.abort.is_set():raise InterruptedError('停止请求')
                                    if time.monotonic()-last_hb>2.5:raise RuntimeError('回放心跳丢失')
                                def send_native(value,timeout):
                                    nonlocal touched
                                    touched=True;send(value,timeout)
                                run_native(plan,send_native,receive,check_native,record,
                                           lambda value:self.events.put(('output',value)),started=phase_start)
                                self.emit('原始时间戳选段已发送完成，正在请求停机；请核对实际发送时序')
                                continue
                            max_lag=max(0.1,2/plan.hz)
                            def wait_replay(deadline):
                                while time.monotonic()<deadline:
                                    if self.abort.is_set():raise InterruptedError('停止请求')
                                    if time.monotonic()-last_hb>2.5:raise RuntimeError('回放心跳丢失')
                                    receive(min(.01,max(0,deadline-time.monotonic())))
                            for index,(offset,value) in enumerate(zip(plan.offsets,plan.values)):
                                wait_replay(phase_start+float(offset))
                                actual=time.monotonic()-phase_start;lag=actual-float(offset)
                                if lag>max_lag:
                                    raise RuntimeError(f'回放时序落后{lag:.3f}秒，已中止；请降低发送频率或检查链路')
                                update(float(value))
                                record('REPLAY_SAMPLE',{'index':index,'scheduled_s':float(offset),
                                       'log_s':plan.start+float(offset),'sent_s':actual,'lag_s':lag,
                                       'ack_s':time.monotonic()-phase_start,'value':float(value)})
                                if time.monotonic()-phase_start>plan.duration+max_lag:
                                    raise RuntimeError('回放确认明显超出选段结束时间，已中止；请检查链路时延')
                            wait_replay(end)
                            self.emit('日志选段回放完成，正在请求停机')
                            continue
                        for phase_index,(value,duration) in enumerate(payload,1):
                            record('PHASE',{'value':value,'seconds':duration});self.emit(f'Motor {motor} 输出 {value}，计划 {duration}秒')
                            phase_start=time.monotonic();end=phase_start+duration;next_send=0
                            self.events.put(('phase',(f'阶段 {phase_index}',phase_start,end)))
                            while time.monotonic()<end:
                                if self.abort.is_set():raise InterruptedError('停止请求')
                                try:
                                    c=self.commands.get_nowait()
                                    if c[0]=='update':value=c[1];next_send=0;self.emit(f'更新输出 {value}');record('UPDATE',value)
                                except queue.Empty:pass
                                if time.monotonic()>=next_send:update(value);next_send=time.monotonic()+0.1
                                else:receive()
                    finally:
                        release()
                        while True:
                            try:self.commands.get_nowait()
                            except queue.Empty:break
                        self.events.put(('done',True))
        except Exception as e:
            self.emit('结束：'+str(e))
            try:
                with path.open('a',newline='',encoding='utf-8') as error_file:
                    csv.writer(error_file).writerow([f'{time.monotonic():.6f}','ERROR',str(e)])
            except OSError:pass
        finally:
            if m:
                if target and touched:
                    try:
                        for timeout in [0.5,0]:m.mav.command_long_send(*target,310,0,float('nan'),timeout,0,0,1100+motor,0,0)
                    except Exception:pass
                m.close()
            self.events.put(('connected',False));self.events.put(('done',True));self.emit('连接已关闭。若电机未停止，请使用独立断电。')


if __name__=='__main__':
    root=tk.Tk();App(root);root.mainloop()
