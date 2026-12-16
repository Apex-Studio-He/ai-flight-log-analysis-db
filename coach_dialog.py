"""Tk front end for profile management, private knowledge and case-bound follow-ups."""
from contextlib import closing
import json
from pathlib import Path
import queue
import threading
import tkinter as tk
from tkinter import ttk, messagebox, filedialog
from tkinter.scrolledtext import ScrolledText
import llm_settings as settings
import llm_providers as providers
import llm_prompts
import kb_retriever
import flightlog


def run(window,button,job,done,status,render=None,finished=None):
    messages=queue.Queue()
    button.configure(state="disabled")
    status.set("正在请求…")
    def work():
        try:
            result=job(lambda s:messages.put(("progress",s)))
            messages.put(("ok",result))
        except providers.Failure as exc:
            messages.put(("error",str(exc)))
        except Exception:
            messages.put(("error","操作失败，请核对接口设置或检查数据格式"))
    def poll():
        while not messages.empty():
            kind,value=messages.get()
            if kind=="progress":
                if isinstance(value,tuple) and render:
                    render(value[1])
                else:
                    status.set(value)
                continue
            button.configure(state="normal")
            if finished:
                finished()
            status.set("完成" if kind=="ok" else value)
            if kind=="ok":
                done(value)
            return
        window.after(120,poll)
    threading.Thread(target=work,daemon=True).start()
    window.after(120,poll)


def install(app,parent,row,db):
    import fleet
    fleetbar=ttk.Frame(parent)
    fleetbar.pack(fill="x")
    ttk.Label(fleetbar,text="机队编号或名称（可选）").pack(side="left")
    app.fleet=ttk.Combobox(fleetbar,values=fleet.names(db),width=25)
    app.fleet.pack(side="left",padx=5)
    def timeline():
        name=app.fleet.get().strip()
        win=tk.Toplevel(app.root)
        win.title("调参时间线 · "+name)
        view=ScrolledText(win,width=80,height=28,wrap="word")
        view.pack(fill="both",expand=True)
        view.insert("end","".join(fleet.timeline(db,name)) if name else "先选择机队编号。")
        view.configure(state="disabled")
    ttk.Button(fleetbar,text="调参时间线",command=timeline).pack(side="left")
    cfg=settings.load()
    app.ai=cfg
    app.reviews=[]
    names=["离线本地" if k=="offline" else k for k in settings.REGISTRY]
    provider=ttk.Combobox(row,values=names,state="readonly",width=17)
    provider.current(list(settings.REGISTRY).index(cfg["provider"]))
    provider.pack(side="left",padx=3)
    app.model=ttk.Combobox(row,width=25)
    app.model.pack(side="left",padx=4)
    status=tk.StringVar()
    ttk.Label(parent,textvariable=status,wraplength=720).pack(anchor="w")
    def display(config):
        app.ai=config
        name=config["provider"]
        app.model.configure(values=settings.REGISTRY[name]["models"],state="disabled" if name=="offline" else "normal")
        app.model.set(config["model"])
        status.set("离线分析 · 不上传日志或摘要" if name=="offline" else
                   f"{name} · 仅发送脱敏指标、内置规则和主动提交的问题 · "+("只读" if config["readonly"] else "受控草案"))
    display(cfg)
    provider.bind("<<ComboboxSelected>>",lambda _:display(settings.load(list(settings.REGISTRY)[provider.current()])))
    def selected():
        return dict(app.ai,model=app.model.get().strip())
    app.selected_ai=selected
    def fetch():
        c=selected()
        if c["provider"]=="offline":
            return status.set("请先选择模型厂商")
        def show(values):
            app.model.configure(values=values)
            if values and not app.model.get():
                app.model.set(values[0])
            status.set(f"已获取 {len(values)} 个模型 · 仅发送脱敏摘要和主动提交的问题")
        run(app.root,pull,lambda _:providers.request(c,listing=True),show,status)
    pull=ttk.Button(row,text="拉取模型",command=fetch)
    pull.pack(side="left",padx=3)
    ttk.Button(row,text="API 设置…",command=lambda:configure(app.root,selected(),display)).pack(side="left",padx=3)
    bar=ttk.Frame(parent)
    bar.pack(fill="x",pady=5)
    ttk.Button(bar,text="AI 调参教练",command=lambda:chat(app.root,app.reviews,selected(),db)).pack(side="left",padx=3)
    ttk.Button(bar,text="模型与知识库",command=lambda:library(app.root,db)).pack(side="left",padx=3)
    ttk.Button(bar,text="保存当前模式",command=lambda:persist(selected(),display,status)).pack(side="left",padx=3)


def persist(cfg,callback,status):
    try:
        if cfg["provider"]!="offline":
            settings.effective(cfg)
        settings.save(cfg)
        callback(cfg)
        return True
    except Exception:
        status.set("配置未保存，请检查地址、请求头或 Windows 密钥保护")
        return False


def configure(parent,base,callback):
    if base["provider"]=="offline":
        return messagebox.showinfo("离线模式","请先在主窗口选择一个模型厂商。",parent=parent)
    w=tk.Toplevel(parent)
    w.title(base["provider"]+" · API 设置")
    w.transient(parent)
    w.grab_set()
    fields={}
    for i,(k,label,choices) in enumerate([("url","Base URL",None),("protocol","协议",settings.PROTOCOLS),
        ("model","模型 ID",None),("key","API Key",None),("proxy","代理（可留空）",None),
        ("headers","请求头 JSON",None),("timeout","超时秒数",None),("temperature","温度",None),("mode","分析模式",settings.MODES)]):
        ttk.Label(w,text=label).grid(row=i,column=0,padx=12,pady=6,sticky="w")
        fields[k]=tk.StringVar(value=json.dumps(base[k]) if k=="headers" else base[k])
        widget=(ttk.Combobox(w,textvariable=fields[k],values=choices,state="readonly") if choices
                else ttk.Entry(w,textvariable=fields[k],show="*" if k in ("key","headers","proxy") else "",width=54))
        widget.grid(row=i,column=1,padx=12,pady=6,sticky="ew")
    for i,(k,label) in enumerate([("readonly","仅诊断只读（取消后允许受控试调草案）"),
                                 ("advanced","进阶 · 同阶段关联项最多 3 个"),("stream","流式接收，校验后显示")],9):
        fields[k]=tk.BooleanVar(value=base[k])
        ttk.Checkbutton(w,text=label,variable=fields[k]).grid(row=i,columnspan=2,pady=3)
    status=tk.StringVar(value="密钥随当前 Windows 账户加密保存。测试会请求所选模型，可能计费。")
    ttk.Label(w,textvariable=status,wraplength=510).grid(row=12,columnspan=2,padx=10,pady=10)
    def get():
        try:
            c=dict(base,**{k:v.get() for k,v in fields.items()})
            c.update(timeout=int(c["timeout"]),temperature=float(c["temperature"]),headers=json.loads(c["headers"] or "{}"))
            settings.effective(c)
            return c
        except Exception:
            status.set("配置无效，请检查 HTTPS 地址、超时、温度和 JSON 请求头")
    def test():
        if c:=get():
            run(w,probe,lambda _:providers.request(c,"Return JSON","Return only {\"ok\":true}"),
                lambda result:status.set(f'已响应 · {result[1]["seconds"]} 秒' if result[0] else "模型未返回正文"),status)
    def save():
        if (c:=get()) and persist(c,callback,status):
            w.destroy()
    probe=ttk.Button(w,text="测试连接",command=test)
    probe.grid(row=13,column=0,pady=12)
    ttk.Button(w,text="保存并应用",command=save).grid(row=13,column=1,pady=12)


def library(parent,db):
    w=tk.Toplevel(parent)
    w.title("机型档案与本地知识库")
    bar=ttk.Frame(w)
    bar.pack(fill="x",padx=8,pady=8)
    query=tk.StringVar()
    ttk.Entry(bar,textvariable=query,width=24).pack(side="left")
    fw=ttk.Combobox(bar,state="readonly",values=("bf","ap","inav"),width=6)
    fw.current(0)
    fw.pack(side="left",padx=6)
    version=ttk.Entry(bar,width=12)
    version.insert(0,"*")
    version.pack(side="left")
    view=ScrolledText(w,font=("Microsoft YaHei UI",10),wrap="word",width=88,height=28)
    view.pack(fill="both",expand=True)
    def search(*_):
        view.configure(state="normal")
        view.delete("1.0","end")
        text=query.get().lower()
        for m in kb_retriever.read("airframe_models"):
            if text in str(m).lower():
                view.insert("end",f'◆ {m["name"]} · {m["id"]}\n'+json.dumps(m,ensure_ascii=False)+"\n\n")
        with closing(flightlog.db_open(db)) as conn:
            for row in conn.execute("SELECT ecosystem,firmware_range,title,body FROM knowledge WHERE title LIKE ? OR body LIKE ? ORDER BY created_at DESC LIMIT 200",("%"+text+"%",)*2):
                view.insert("end"," · ".join(row[:3])+"\n"+row[3]+"\n\n")
    def add():
        path=filedialog.askopenfilename(parent=w,filetypes=[("知识条目","*.json *.md *.txt")])
        if not path:
            return
        try:
            with closing(flightlog.db_open(db)) as conn:
                kb_retriever.import_file(conn,Path(path),fw.get(),version.get())
            query.set("")
        except Exception:
            messagebox.showerror("导入失败","请核对文件大小、JSON 结构、固件与版本",parent=w)
    ttk.Button(bar,text="导入笔记或机队 JSON",command=add).pack(side="left",padx=5)
    ttk.Label(bar,text="固件与版本仅用于文本笔记").pack(side="left")
    query.trace_add("write",search)
    search()


def chat(parent,reviews,cfg,db):
    if not reviews:
        return messagebox.showinfo("AI 教练","请先完成一次日志分析。",parent=parent)
    w=tk.Toplevel(parent)
    w.title("AI 调参教练 · 仅限本轮日志")
    pick=ttk.Combobox(w,values=[f'{x["file"]} · 第 {x["segment"]} 段' for x in reviews],state="readonly",width=70)
    pick.current(len(reviews)-1)
    pick.pack(fill="x",padx=10,pady=8)
    output=ScrolledText(w,width=86,height=24,wrap="word",font=("Microsoft YaHei UI",10))
    output.pack(fill="both",expand=True,padx=10)
    status=tk.StringVar()
    ttk.Label(w,textvariable=status,wraplength=680).pack(anchor="w",padx=10)
    quick=ttk.Frame(w)
    quick.pack(fill="x",padx=10)
    bar=ttk.Frame(w)
    bar.pack(fill="x",padx=10,pady=8)
    prompt=ttk.Entry(bar,width=44)
    prompt.pack(side="left",fill="x",expand=True)
    turns=[]
    def show(text):
        output.configure(state="normal")
        output.insert("end",text)
        output.see("end")
        output.configure(state="disabled")
    def refresh(*_):
        turns.clear()
        output.configure(state="normal")
        output.delete("1.0","end")
        r=reviews[pick.current()]
        show(r["safety_gate"]["level"]+"\n"+"\n".join(r["safety_gate"]["reasons"])+"\n")
        show(r.get("expert",{}).get("summary","")+"\n")
        status.set(cfg["provider"]+" · 问题和最近对话会发送至所选服务，请勿填写路径、地点或凭据。")
    def finish():
        pick.configure(state="readonly")
        for button in buttons:
            button.configure(state="normal")
    def send(extract=False):
        import aircraft
        r=reviews[pick.current()]
        q=prompt.get().strip()[:600]
        if cfg["provider"]=="offline":
            return status.set("当前离线，请选择厂商后重新打开教练。")
        if extract:
            if not turns or r["safety_gate"]["level"]!="CONTROLLED_TUNING" or cfg["readonly"]:
                return status.set("没有可提取的对话，或当前门禁禁止改值。")
            q="从上轮答案提取参数草案并按证据复核。未明确建议时保持空数组。"
        elif not q:
            return
        if set(aircraft.describe(q)["symptoms"]) & {"上冲或失控","失步","发热"}:
            r["safety_gate"]={"level":"HARDWARE_STOP","reasons":["追问中补充了故障反馈"]}
            r["plan"].update(candidate=[],rollback=[])
            show("\n停飞排障 · 原草案不再适用，请勿使用之前导出的命令。断电、拆桨并更新主界面症状后重新分析。\n")
        history=turns[-6:]+[q]
        if llm_prompts.PRIVATE.search(q):
            return status.set("请勿输入文件名、路径、坐标或密钥")
        prompt.delete(0,"end")
        show("\n我 · "+q+"\n")
        pick.configure(state="disabled")
        for button in buttons:
            button.configure(state="disabled")
        def job(progress):
            if extract:
                return llm_prompts.ask(r,cfg,history,progress)
            return llm_prompts.converse(r,cfg,history,progress,lambda s:progress(("text",s)))
        def done(a):
            if extract:
                show(a["summary"]+"\n"+"\n".join(a["blocked"])+"\n")
                if a["candidate"]:
                    show("拆桨、未解锁，核对精确版本、配置组和原值。不得叠加多轮建议。\n"+
                         "\n".join(a["candidate"])+"\n回退\n"+"\n".join(a["rollback"])+"\n")
            else:
                turns.extend([q,a[:1800]])
                show("\n")
        run(w,ask,job,done,status,show,finish)
    def save():
        import fleet
        r=reviews[pick.current()]
        if not turns:
            return
        with closing(flightlog.db_open(db)) as conn,conn:
            uid="coach."+r["source_sha256"][:20]+"."+str(r["segment"])
            rev=conn.execute("SELECT coalesce(max(revision),0)+1 FROM knowledge WHERE id=?",(uid,)).fetchone()[0]
            conn.execute("INSERT INTO knowledge VALUES(?,?,?,?,?,?,NULL,?)",
                         (uid,rev,r["firmware"],r["version"],"教练笔记 · "+turns[0][:45],
                          "\n".join(turns),flightlog.now()))
            if r.get("fleet_id"):
                fleet.add(conn,r["fleet_id"],r,"教练笔记",dict(note="\n".join(turns)))
        status.set("已保存到本地知识库")
    buttons=[]
    def add(parent,label,cmd):
        b=ttk.Button(parent,text=label,command=cmd)
        b.pack(side="left",padx=3)
        buttons.append(b)
        return b
    for item in ("一句话总结优先项","滑块怎么调","下次试飞计划","解释高频共振","复飞有改善吗"):
        def choose(text=item):
            prompt.delete(0,"end")
            prompt.insert(0,text)
            send()
        add(quick,item,choose)
    ask=add(bar,"发送",send)
    add(bar,"提取并送入沙箱校验",lambda:send(True))
    add(bar,"保存案例笔记",save)
    pick.bind("<<ComboboxSelected>>",refresh)
    refresh()
