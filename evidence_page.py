"""No scripts or remote dependencies. Shared axes for paired spectra."""
from html import escape


def graph(title,series,scatter=False):
    top=max(y for line in series for x,y in line) or 1
    right=100 if scatter else max(x for line in series for x,y in line)
    def pos(x,y):
        return 52+530*x/right,155-115*y/top
    s=f'<svg viewBox="0 0 620 192" width="620" style="max-width:100%" role="img" aria-label="{escape(title)}">'
    s+='<rect width="620" height="192" rx="10" fill="#f3f7fa"/><g font-size="12" fill="#244759">'
    s+=f'<text x="12" y="21" font-weight="bold">{escape(title)}</text>'
    for i in range(5):
        y=155-i*115/4
        s+=f'<path d="M52 {y}H582" stroke="#d6e1e7"/><text x="46" y="{y+4}" text-anchor="end">{i*top/4:.2g}</text>'
    for i in range(6):
        s+=f'<text x="{52+i*106}" y="177" text-anchor="middle">{right*i/5:.0f}{"%" if scatter else " Hz"}</text>'
    for line,color,label,x0 in zip(series,("#b55426","#027777"),("滤前","滤后"),(440,520)):
        pts=[]
        for x,y in line:
            a,b=pos(x,y)
            if scatter:
                s+=f'<circle cx="{a:.1f}" cy="{b:.1f}" r="4" fill="{color}"><title>{x:g}% 档 · {y:g} Hz</title></circle>'
            else:
                pts.append(f"{a:.1f},{b:.1f}")
        if not scatter:
            s+=f'<text fill="{color}" x="{x0}" y="21">● {label}</text><polyline points="{" ".join(pts)}" fill="none" stroke="{color}" stroke-width="1.7"/>'
    return s+'</g></svg>'


def panels(r,table):
    s=""
    if r.get("fleet_id"):
        s+='<h3>机队 · '+escape(r["fleet_id"])+'</h3>'
        d=r["fleet_delta"]
        if d["changes"]:
            s+=table("参数 上次记录 本次记录",[[k,*v] for k,v in d["changes"].items()])
        if d["delta_rms_pct"]:
            s+=table("轴 相对上次跟踪RMS变化%",list(d["delta_rms_pct"].items()))
            s+='<small>与同机上次分析比较，风况、模式、载荷和时间窗未匹配。不能单独归因。</small>'
    if r.get("incident_timeline"):
        s+='<h3>异常与供电时间线</h3>'+table("段内秒数 实测事件",[[v["at_s"],v["event"]] for v in r["incident_timeline"]])
    curves={}
    for name,item in r["signal"].get("spectra",{}).items():
        if name.endswith(("滤前","滤后")):
            curves.setdefault(name[:-2],{})[name[-2:]]=item["curve"]
    for b in r.get("gyro_batches",[]):
        curves.setdefault(f'IMU {b["sensor"]} · {b["axis"]}',{})[b["stage"]]=b.get("curve")
    for label,p in curves.items():
        if p.get("滤前") and p.get("滤后"):
            s+=graph(label+" · 频带 RMS（°/s）",[p["滤前"],p["滤后"]])
    for axis,data in r.get("noise_sources",{}).items():
        bands=[[(float(k),v) for k,v in band["peaks_by_throttle"].items()] for band in data["bands"]]
        if any(len(line)>1 for line in bands):
            s+=graph(axis+" · 油门档与峰位（Hz）",bands,True)
    if r.get("noise_sources"):
        s+='<small>横轴为油门档。近水平分布提示固定峰，斜向分布需核对转速。橙、绿点按频段分组，悬停可查看数值。</small>'
    if r.get("mode_intervals"):
        s+='<h3>INAV 模式与导航状态</h3>'+table("开始s 结束s 模式 navState",[[b[k] for k in ("start_s","end_s","mode","nav_state")] for b in r["mode_intervals"]])
    if r.get("servos"):
        s+=table("舵机 最低µs 最高µs 行程µs 偏离1500µs 名义端点占比%",[[k,*v.values()] for k,v in r["servos"].items()])
    if r.get("primary"):
        s+='<h3>AP · '+escape(r["analysis_scope"])+'</h3>'
        rows=r.get("armed_stats") or [r["primary"]]
        for episode in rows:
            s+=f'<p>{episode["start_s"]} – {episode["end_s"] if episode["end_s"] is not None else "记录末尾"} s</p>'
            if episode.get("tracking"):
                s+=table("轴 误差RMS(°/s) P95(°/s) 滞后ms 相关系数",
                  [[axis,v["rms"],v["p95"],episode["lag"].get(axis,{}).get("lag_ms"),episode["lag"].get(axis,{}).get("correlation")] for axis,v in episode["tracking"].items()])
            if episode["vibration"]:
                s+=table("IMU X·P95 Y·P95 Z·P95",[[k,*v] for k,v in episode["vibration"].items()])
            s+='<small>最低电压 V · '+escape(str(episode["min_v"]))+'　悬停油门 · '+str(episode.get("hover","—"))+'</small>'
        s+='<small>同轴相关峰在 0–300 ms 内搜索，低于 25 Hz 或有采样缺口时不估算。其余总览保留全段。</small>'
    if r.get("attenuation"):
        s+=table("IMU 轴 上界Hz 衰减dB 前级峰Hz 残留%",[[b[k] for k in ("sensor","axis","band_max_hz","attenuation_db","peak_hz","peak_residual_pct")] for b in r["attenuation"]])
    if a:=r.get("notch_source"):
        s+='<p class="box">陷波跟踪 · '+escape(a["advice"])+'　连续性筛查 · '+("通过" if a["observed_continuous"] else "未确认")+'　悬停与参考差值 · '+str(a["hover_minus_ref"] if a["hover_minus_ref"] is not None else "—")+'</p>'
    if r.get("controller_stats"):
        s+=table("回路 P% I% D% FF% 限幅% Dmod下降%",[[k,*[v["share_pct"].get(x) for x in ("P","I","D","FF")],v["limit_pct"],v["dmod_reduced_pct"]] for k,v in r["controller_stats"].items()])
        s+='<small>占比为各项 RMS 除以四项 RMS 之和。限幅参考 Flags 位 0，缺失时留空。</small>'
    if r.get("aux"):
        s+='<details><summary>ESC · FFT · 油门 · 空速 · 主循环</summary>'+table("字段 样本 中位数 峰值 正值% 最大间隔s",[[k,v["samples"],v["median"],v["peak"],v["positive_pct"],v["max_gap_s"]] for k,v in r["aux"].items()])+'</details>'
    return s
