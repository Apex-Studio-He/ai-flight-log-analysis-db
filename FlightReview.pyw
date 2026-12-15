"""Windows desktop front end. A single worker keeps Tk responsive."""
import os
import queue
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
import webbrowser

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
        root.title("飞行复盘  ·  Betaflight / ArduPilot")
        root.geometry("780x585")
        root.minsize(680,540)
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
        label(head,"Betaflight  /  ArduPilot Copter      ·      本地分析      ·      v0.3",10,"#8fdbce")
        frame=tk.Frame(root,padx=22,pady=14,bg="#eef2f5")
        frame.pack(fill="both",expand=True)
        row=tk.Frame(frame,bg=frame["bg"])
        row.pack(fill="x")
        def button(parent,text,cmd,accent=False):
            b=tk.Button(parent,text=text,command=cmd,relief="flat",padx=15,pady=7,cursor="hand2",
                        font=("Microsoft YaHei UI",10),bg="#00796e" if accent else "#ffffff",
                        fg="white" if accent else "#153448")
            b.pack(side="left",padx=(0,8))
            return b
        self.buttons=[button(row,"选择日志",self.pick,True),button(row,"添加文件夹",self.folder),
                      button(row,"清空",lambda:self.show([]))]
        button(row,"历史报告",self.reports)
        self.list=tk.Listbox(frame,relief="flat",font=("Microsoft YaHei UI",10),height=7,
                             activestyle="none",bg="white",fg="#223c52",selectbackground="#19756e")
        self.list.pack(fill="both",expand=True,pady=12)
        label(frame,"支持 BF 的 BBL、BFL、Blackbox TXT / LOG 和 AP 的 DataFlash BIN。可多选。",9)
        modelrow=tk.Frame(frame,bg=frame["bg"])
        modelrow.pack(fill="x",pady=8)
        tk.Label(modelrow,bg=frame["bg"],text="本地 Ollama 模型（可选）",font=("Microsoft YaHei UI",10)).pack(side="left")
        self.model=ttk.Entry(modelrow,width=27)
        self.model.pack(side="left",padx=7)
        label(frame,"留空使用本地孤立森林和信号分析。填写模型名后会将选取的数值摘要发给本机 Ollama。",9)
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
        for p in self.paths:
            self.list.insert("end", "   "+str(p.name))
        self.status.configure(text=f"已选 {len(self.paths)} 项")

    def pick(self):
        paths=filedialog.askopenfilenames(title="选择飞行日志",filetypes=[
            ("BF / AP","*.bbl *.bfl *.txt *.log *.bin"),("全部文件","*.*")])
        self.show(self.paths+list(map(Path,paths)))

    def folder(self):
        path=filedialog.askdirectory(title="选择日志文件夹")
        if path:
            self.show([*self.paths,Path(path)])

    def start(self):
        if self.busy or not self.paths:
            return
        self.busy=True
        for b in self.buttons+[self.latest]:
            b.configure(state="disabled")
        self.progress.configure(value=0)
        self.status.configure(text="正在读取日志…")
        threading.Thread(target=self.work,args=(self.paths,self.model.get().strip()),daemon=True).start()

    def work(self, paths, model):
        try:
            from contextlib import closing
            import flightlog, auto_analysis
            with closing(flightlog.db_open(ROOT/"data/flightlog.sqlite3")) as db:
                result=auto_analysis.batch(db,paths,ROOT/"reports",model=model,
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
                    open_path(self.report)
        self.root.after(150,self.poll)


if __name__=="__main__":
    if sys.argv[1:2]==["--batch"]:
        from contextlib import closing
        import flightlog,auto_analysis
        with closing(flightlog.db_open(ROOT/"data/flightlog.sqlite3")) as db:
            result=auto_analysis.batch(db,list(map(Path,sys.argv[2:])),ROOT/"reports")
        raise SystemExit(int(bool(result["errors"])))
    win=tk.Tk()
    app=App(win)
    if len(sys.argv)>1:
        app.show(list(map(Path,sys.argv[1:])))
        win.after(200,app.start)
    win.mainloop()
