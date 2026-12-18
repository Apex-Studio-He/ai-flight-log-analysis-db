"""Windows desktop front end. A single worker keeps Tk responsive."""
import os
import queue
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
import webbrowser
import aircraft

ROOT = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent
os.chdir(ROOT)


def open_path(path):
    if os.name=="nt":
        os.startfile(str(path))
    else:
        webbrowser.open(Path(path).resolve().as_uri())


class App:
    def __init__(self, root):
        self.root=root
        root.title("飞行复盘  ·  Betaflight / ArduPilot / INAV")
        root.geometry("885x780")
        root.minsize(680,545)
        root.configure(bg="#eef2f5")
        self.paths=[]
        self.events=queue.Queue()
        self.busy=False
        head=tk.Frame(root,bg="#122e40",padx=25,pady=17)
        head.pack(fill="x")
        def label(parent,text,size,color="#18384a",bold=False):
            w=tk.Label(parent,text=text,font=("Microsoft YaHei UI",size,"bold" if bold else "normal"),
                       fg=color,bg=parent["bg"],anchor="w")
            w.pack(fill="x")
            return w
        label(head,"飞行日志复盘",18,"#ffffff",True)
        label(head,"Betaflight  /  ArduPilot  /  INAV      ·      本地分析      ·      v0.6.0",10,"#8fdbce")
        panel=tk.Canvas(root,bg="#eef2f5",highlightthickness=0)
        scroll=ttk.Scrollbar(root,orient="vertical",command=panel.yview)
        panel.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right",fill="y")
        panel.pack(fill="both",expand=True)
        frame=tk.Frame(panel,padx=22,pady=12,bg="#eef2f5")
        win=panel.create_window(0,0,window=frame,anchor="nw")
        frame.bind("<Configure>",lambda ev:panel.configure(scrollregion=panel.bbox("all")))
        panel.bind("<Configure>",lambda ev:panel.itemconfigure(win,width=ev.width))
        root.bind("<MouseWheel>",lambda ev:panel.yview_scroll(-int(ev.delta/120),"units") if frame.winfo_height()>panel.winfo_height() else None)
        row=tk.Frame(frame,bg=frame["bg"])
        row.pack(fill="x")
        def button(parent,text,cmd,accent=False):
            b=tk.Button(parent,text=text,command=cmd,relief="flat",padx=15,pady=7,cursor="hand2",
                        font=("Microsoft YaHei UI",10),bg="#00796e" if accent else "#ffffff",
                        fg="white" if accent else "#153448")
            b.pack(side="left",padx=(0,8))
            return b
        label(frame,"机型与症状　例如 BF 3.5 寸圈圈机 6S 滚转杂音，或 AP 24 寸四轴 12S 悬停振动",10)
        row0=tk.Frame(frame,bg=frame["bg"])
        row0.pack(fill="x",pady=(4,10))
        self.description=tk.StringVar()
        self.entry=ttk.Entry(row0,textvariable=self.description,font=("Microsoft YaHei UI",11))
        self.entry.pack(side="left",fill="x",expand=True,padx=(0,8))
        button(row0,"生成查询 CLI",self.guide,True)
        self.preview=label(frame,"可仅填写机型查看命令。导入日志后可生成详细报告。",9)
        self.description.trace_add("write",lambda *_:self.preview.configure(text=aircraft.display(aircraft.describe(self.description.get()))))
        row.pack_forget()
        row.pack(fill="x",pady=(10,0))
        self.buttons=[button(row,"选择日志",self.pick,True),button(row,"添加文件夹",self.folder),
                      button(row,"清空",lambda:self.show([]))]
        self.buttons.append(button(row,"交换顺序",lambda:self.show(self.paths[::-1])))
        button(row,"历史报告",self.reports)
        self.list=tk.Listbox(frame,relief="flat",font=("Microsoft YaHei UI",10),height=4,
                             activestyle="none",bg="white",fg="#223c52",selectbackground="#19756e")
        self.list.pack(fill="both",expand=True,pady=12)
        label(frame,"支持 BF / INAV 的 BBL、BFL、Blackbox TXT / LOG 和 AP 的 DataFlash BIN。可多选。",9)
        self.config=None
        self.comparison=tk.BooleanVar()
        self.initial=tk.BooleanVar()
        configrow=tk.Frame(frame,bg=frame["bg"])
        configrow.pack(fill="x",pady=(8,3))
        self.buttons.extend([button(configrow,"选择配置备份",self.backup),button(configrow,"移除备份",lambda:self.backup(True))])
        self.configlabel=label(configrow,"未选择 · 支持 BF / INAV dump all 或 AP .param",9)
        flags=tk.Frame(frame,bg=frame["bg"])
        flags.pack(fill="x")
        for labeltext,var in (("同机复飞对比（只选两份，先旧后新）",self.comparison),("AP 首次配置复核",self.initial)):
            tk.Checkbutton(flags,text=labeltext,variable=var,bg=frame["bg"],font=("Microsoft YaHei UI",10)).pack(side="left")
        modelrow=tk.Frame(frame,bg=frame["bg"])
        modelrow.pack(fill="x",pady=8)
        import coach_dialog
        coach_dialog.install(self,frame,modelrow,ROOT/"data/flightlog.sqlite3")
        self.progress=ttk.Progressbar(frame,mode="determinate")
        self.progress.pack(fill="x",pady=10)
        self.status=label(frame,"等待选择日志",10)
        self.actions=tk.Frame(frame,bg=frame["bg"])
        self.actions.pack(fill="x",pady=8)
        self.buttons.append(button(self.actions,"开始分析",self.start,True))
        self.latest=button(self.actions,"打开报告",lambda: open_path(self.report))
        self.latest.configure(state="disabled")
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.after(150,self.poll)

    def backup(self,remove=False):
        name="" if remove else filedialog.askopenfilename(title="同机配置文本",filetypes=[("配置文件","*.txt *.param *.params *.cfg *.config"),("所有文件","*.*")])
        if not name and not remove:
            return
        self.config=Path(name) if name else None
        self.configlabel.configure(text=self.config.name if name else "未选择配置备份")

    def guide(self):
        w=tk.Toplevel(self.root)
        w.title("机型核对与 CLI · 不会写入飞控")
        p=aircraft.describe(self.description.get())
        widget=tk.Text(w,font=("Microsoft YaHei UI",10),width=75,height=25,wrap="word",padx=14,pady=12)
        widget.insert("1.0",aircraft.guide(self.description.get()))
        widget.configure(state="disabled")
        widget.pack(fill="both",expand=True)
        def copy(fw):
            w.clipboard_clear()
            w.clipboard_append(chr(10).join(aircraft.query(fw,p["kind"])))
            w.title("查询命令已复制")
        for fw,title in [("bf","复制 BF 查询"),("inav","复制 INAV 查询"),("ap","复制 MAVProxy 查询")]:
            if p["firmware"] in ("",fw):
                ttk.Button(w,text=title,command=lambda key=fw:copy(key)).pack(side="left",padx=10,pady=10)

    def reports(self):
        folder=ROOT/"reports"
        folder.mkdir(exist_ok=True)
        open_path(folder)

    def close(self):
        if self.busy:
            messagebox.showinfo("处理中","分析仍在运行，请等待本批次结束。")
        else:
            self.root.destroy()

    def show(self,paths):
        self.paths=list(dict.fromkeys(paths))
        self.list.delete(0,"end")
        for i,p in enumerate(self.paths,1):
            self.list.insert("end", f" {i}.   {p.name}")
        self.status.configure(text=f"已选 {len(self.paths)} 项")

    def pick(self):
        paths=filedialog.askopenfilenames(title="选择飞行日志",filetypes=[
            ("BF / AP / INAV","*.bbl *.bfl *.txt *.log *.bin"),("全部文件","*.*")])
        self.show(self.paths+list(map(Path,paths)))

    def folder(self):
        path=filedialog.askdirectory(title="选择日志文件夹")
        if path:
            self.show([*self.paths,Path(path)])

    def start(self):
        if self.busy:
            return
        if not self.paths:
            self.guide()
            return
        self.busy=True
        for b in self.buttons+[self.latest]:
            b.configure(state="disabled")
        self.progress.configure(value=0)
        self.status.configure(text="正在读取日志…")
        self.reviews=[]
        options=dict(fleet_id=self.fleet.get(),ai=self.selected_ai(),retain=self.reviews,description=self.description.get(),initial=self.initial.get(),comparison=self.comparison.get(),config=self.config)
        threading.Thread(target=self.work,args=(self.paths,None,options),daemon=True).start()

    def work(self, paths, model, options):
        try:
            from contextlib import closing
            import flightlog, auto_analysis
            with closing(flightlog.db_open(ROOT/"data/flightlog.sqlite3")) as db:
                result=auto_analysis.batch(db,paths,ROOT/"reports",model=model,**options,
                         progress=lambda *args:self.events.put(("step",args)))
            self.events.put(("done",result))
        except Exception as exc:
            self.events.put(("fail",str(exc)))

    def poll(self):
        while not self.events.empty():
            action,payload=self.events.get()
            if action=="step":
                n,total,file=payload
                self.progress.configure(maximum=total,value=n-1)
                self.status.configure(text=f"正在分析 {n}/{total}   {file[:48]}")
            else:
                self.busy=False
                for b in self.buttons:
                    b.configure(state="normal")
                if action=="fail":
                    self.status.configure(text="分析未完成")
                    messagebox.showerror("分析未完成",payload)
                else:
                    self.progress.configure(maximum=1,value=1)
                    self.status.configure(text=f"完成 {payload['segments']} 段，重复 {payload['duplicates']} 项，未完成 {len(payload['errors'])} 项")
                    self.report=Path(payload["report"])
                    self.latest.configure(state="normal")
                    import fleet
                    self.fleet.configure(values=fleet.names(ROOT/"data/flightlog.sqlite3"))
                    if error:=next((x.get("_ui_error") for x in self.reviews if x.get("_ui_error")),None):
                        messagebox.showwarning("已保留本地诊断",error)
                    open_path(self.report)
        self.root.after(150,self.poll)


if __name__=="__main__":
    if sys.argv[1:2]==["--batch"]:
        import argparse
        parser=argparse.ArgumentParser()
        parser.add_argument("paths",nargs="+",type=Path)
        parser.add_argument("--craft",default="")
        parser.add_argument("--config",type=Path)
        parser.add_argument("--compare",action="store_true")
        parser.add_argument("--initial",action="store_true")
        import llm_settings
        llm_settings.flags(parser)
        parser.add_argument("--inav-decoder")
        parser.add_argument("--fleet",default="")
        args=parser.parse_args(sys.argv[2:])
        from contextlib import closing
        import flightlog,auto_analysis
        with closing(flightlog.db_open(ROOT/"data/flightlog.sqlite3")) as db:
            result=auto_analysis.batch(db,args.paths,ROOT/"reports",description=args.craft,config=args.config,comparison=args.compare,initial=args.initial,ai=llm_settings.options(args),fleet_id=args.fleet,inav_decoder=args.inav_decoder)
        raise SystemExit(int(bool(result["errors"])))
    win=tk.Tk()
    app=App(win)
    if len(sys.argv)>1:
        app.show(list(map(Path,sys.argv[1:])))
        win.after(200,app.start)
    win.mainloop()
