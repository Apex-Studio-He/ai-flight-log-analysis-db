"""Portable report. Data is escaped on output. No remote assets."""
from html import escape

HEAD = """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'">
<title>飞行复盘 · BF / AP</title>
<style>
*{box-sizing:border-box}body{margin:0;font:15px/1.65 "Segoe UI","Microsoft YaHei",sans-serif;background:#eef2f5;color:#203448}
main{max-width:1130px;margin:auto;padding:32px 22px 100px}header{background:#112d40;color:white;padding:22px 28px;border-radius:13px}
header small{color:#6ed7c8;letter-spacing:2px;font-weight:700}h1,h2,h3,p{margin:0}h1{font-size:27px}header p{color:#d9e6ee}
nav{display:flex;gap:12px;margin:20px 0;flex-wrap:wrap}select,input,button{padding:11px 13px;color:inherit;background:white;border:1px solid #cfdae1;border-radius:7px;font:inherit}
input{flex:1;min-width:150px}button{cursor:pointer}button:hover{border-color:#00887d}
details{background:white;border:1px solid #d7e0e6;border-radius:10px;margin:11px 0;overflow:hidden}
summary{padding:17px;cursor:pointer;list-style:none}summary:hover,details[open]>summary{background:#f7fbfc}
summary b{font-size:17px;overflow-wrap:anywhere}summary:after{content:'＋';float:right;color:#008578}details[open]>summary:after{content:'－'}
i{font-style:normal;font-weight:bold;font-size:12px;color:#006c65;background:#d9f5ee;padding:5px 8px;border-radius:5px;margin-right:9px}
small{display:block;color:#597083;font-size:13px}section{padding:0 22px 22px}.box{padding:13px 15px;border-left:4px solid #14877d;background:#ecf8f5;margin:12px 0}
.flag{border-color:#d58530;background:#fff4e6;color:#783e0e}.minor{color:#5a7184;font-size:13px;overflow-wrap:anywhere}
h3{margin:20px 0 7px;font-size:16px}.table{overflow:auto;margin:8px 0 12px}
table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}td,th{text-align:right;padding:8px 10px;white-space:nowrap;border-bottom:1px solid #e5edf0}
th{color:#597083;font-size:13px;background:#f5f8fa}td:first-child,th:first-child{text-align:left}svg{vertical-align:middle;max-width:220px}
article{padding:12px 17px;overflow-wrap:anywhere}code{display:inline-block;margin:3px 4px;padding:3px 6px;background:#f0f4f6}
@media(max-width:670px){main{padding:12px}section{padding:0 12px 16px}header{padding:15px}input{flex-basis:100%}h1{font-size:22px}}
</style><main>"""
END = """</main><script>
const cards=[...document.querySelectorAll('.case')],q=document.querySelector('input'),fw=document.querySelector('select');
function filter(){for(const c of cards)c.hidden=!!((fw.value&&fw.value!==c.dataset.fw)||!q.value.trim().toLowerCase().split(/\\s+/).every(w=>c.textContent.toLowerCase().includes(w)))}
q.oninput=filter;fw.onchange=filter;document.querySelector('button').onclick=()=>{
const shown=cards.filter(c=>!c.hidden),expand=shown.some(c=>!c.open);for(const c of shown)c.open=expand};
</script></html>"""


def e(s):
    return "—" if s is None else escape(str(s))


def spark(curve):
    top=max(y for x,y in curve) or 1
    points=" ".join(f"{180*i/(len(curve)-1):.1f},{30-29*y/top:.1f}" for i,(x,y) in enumerate(curve))
    return f'<svg width="180" height="32" viewBox="0 0 180 32"><polyline points="{points}" stroke="#087f77" stroke-width="1.4" fill="none"/></svg>'


def table(headers,rows):
    s='<div class="table"><table><thead><tr>'+''.join(f"<th>{e(h)}</th>" for h in headers.split())+'</tr></thead><tbody>'
    for row in rows:
        s+='<tr>'+''.join(f"<td>{spark(v) if isinstance(v,list) else e(v)}</td>" for v in row)+'</tr>'
    return s+'</tbody></table></div>'


def card(r,active):
    sig=r["signal"]
    fw=r["firmware"]
    name={"bf":"Betaflight","ap":"ArduPilot","inav":"INAV"}[fw]
    summary=f'{name} {r["version"]} · {r["vehicle"]} · 第 {r["segment"]} 段 · {r["duration_s"]} s'
    if sig:
        summary+=f' · {sig["rate_hz"]} Hz · {sig["samples"]} 帧'
    s=f'<details class="case" data-fw="{fw}" {"open" if active else ""}><summary><i>{fw.upper()} · #{r["report_id"]}</i><b>{e(r["file"])}</b><small>{e(summary)}</small></summary><section>'
    if "plan" in r:
        from coach_page import report
        s+=report(r,table)
    if "low_command" in r:
        d=r["low_command"]
        s+=f'<p class="box flag">优先复核 {d["first"]} s 附近。首次出现油门指令 {d["command"]} 且至少一路电机触顶。整段共 {d["samples"]} 帧满足指令 ≤ 1200 且输出触顶，需区分起降、姿态纠正和碰撞。</p>'
    for imu,d in r.get("clipping",{}).items():
        if d["increase"]:
            s+=f'<p class="box flag">IMU {e(imu)} 削波计数增加 {d["increase"]}，第一次增加在 {d["first_rise_s"]} s。</p>'
    tracking=sig.get("tracking",{})
    if tracking:
        axis=max(tracking,key=lambda k:tracking[k]["peak"])
        v=tracking[axis]
        s+=f'<p class="box">跟踪偏差最大的一帧在 <b>{v["at"]} s</b>，{axis}目标 {v["target"]} °/s，实测 {v["actual"]} °/s。'
        if v["at"]<0.3 or r["duration_s"]-v["at"]<0.3:
            s+='该点靠近记录边界，需先核对起降或冲击。'
        s+='</p>'
    if "横滚误差" in sig.get("spectra",{}):
        choices=[(v["band_rms"],k,v["peak_hz"]) for k,v in sig["spectra"].items() if k.endswith("误差")]
        mag,label,peak=max(choices)
        s+=f'<p class="box">10–60 Hz 内，{label}的频带 RMS 最大，为 {mag} °/s，峰值频率 {peak} Hz。先区分持续振荡与单次动作，再对照滤前和滤后频谱。</p>'
    if r.get("vibration"):
        which,v=max(r["vibration"].items(), key=lambda item:item[1]["peak"])
        s+=f'<p class="box">峰值振动来自 IMU {e(which)} 的 {v["axis"]} 轴，{v["at"]} s 处为 {v["peak"]} m/s²。结合各轴 P95 和削波增量区分瞬时冲击与持续振动。</p>'
    if "llm" in r:
        s+=f'<h3>本地语言模型 · {e(r["model"])} · 待核实</h3><article>{e(r["llm"])}</article>'
    if sig:
        s+=f'<small>时间缺口 {sig["gaps"]} 处 · 最大采样间隔 {sig["max_interval_s"]} 秒 · 统计范围为完整记录段</small>'
    if tracking:
        s+='<h3>三轴跟踪 · °/s</h3>'+table("轴 误差RMS 绝对误差P95 最大偏差 时刻(s) 目标 实测",
            [[k,v["rms"],v["p95"],v["peak"],v["at"],v["target"],v["actual"]] for k,v in tracking.items()])
        s+='<h3>AI 复核片段 · 孤立森林</h3>'
        if sig.get("windows"):
            s+=table("时间(s) 相对分值 窗内偏离特征 特征RMS 本段中位数",
                 [[f'{w["start"]} – {w["end"]}',w['score'],w['feature'],w['value'],w['median']] for w in sig["windows"]])
            s+='<small>按同段罕见程度排序，分值不代表故障概率。特征为相对中位数偏离较大的量，可能来自主动打杆。变化指相邻帧角速度差，D 项用日志原值。</small>'
        else:
            s+='<small>有效窗口少于 16 个或特征无变化，未给出模型排名。</small>'
    if sig.get("spectra"):
        s+='<h3>频谱 · 分段加窗平均</h3>'+table("信号 频带(Hz) 主峰(Hz) 频带RMS 窗数 低频→高频",
                 [[k,"–".join(map(str,v["band_hz"])),v["peak_hz"],v["band_rms"],v["windows"],v["curve"]] for k,v in sig["spectra"].items()])
        s+='<small>每行曲线独立缩放。误差为目标与实测之差的低频部分。D 项用日志原值，其余 RMS 为 °/s。请勿根据单一主峰确定故障原因。</small>'
    if r.get("motors"):
        s+='<h3>电机指令</h3>'+table("电机 最小 最大 日志上限 触顶占比(%) 首次触顶(s) 高指令零转速帧",
            [[k,v["min"],v["max"],v["upper"],v["top_pct"],v["first_top"],v.get("erpm_zero_while_above_mid")] for k,v in r["motors"].items()])
        s+='<small>高指令指高于日志输出范围中点。零转速仅统计记录到的 eRPM 零值，横线表示没有相应记录。</small>'
    if r.get("attitude_rms_deg"):
        s+='<h3>姿态角跟踪 RMS · °</h3>'+e("　".join(f"{k} {v}" for k,v in r["attitude_rms_deg"].items()))
    if r.get("vibration"):
        s+='<h3>加速度计振动 · m/s²</h3>'+table("IMU X·P95 Y·P95 Z·P95 峰值轴 峰值 时刻(s)",
                [[k,*v["p95"],v["axis"],v["peak"],v["at"]] for k,v in r["vibration"].items()])
    if r.get("clipping"):
        s+=table("计数器 首次读数 累计增量 回退次数 采样数",
                 [[k,v["initial"],v["increase"],v["resets"],v["samples"]] for k,v in r["clipping"].items()])
    if r.get("batteries"):
        s+='<h3>供电</h3>'+table("电池 最低正电压(V) 时刻(s)",[[k,v["min_v"],v["at"]] for k,v in r["batteries"].items()])
    if r.get("events"):
        s+='<h3>事件记录</h3>'+table("时刻(s) 消息 状态或编号 ECode",[[*v,None] if len(v)==3 else v for v in r["events"]])
        s+='<small>MODE 为模式编号，ARM 为解锁状态，ERR 为子系统与事件码，0 也可能是恢复记录。</small>'
    if r.get("history") or r.get("related"):
        s+='<h3>案例库对照</h3>'
        for a in r["history"]:
            s+=f'<p>本段已关联 · {e(a["title"])}（{e(a["id"])}）</p>'
        for a in r["related"]:
            s+=f'<p>报告 #{a["report_id"]} · {e(" / ".join(a["history"]) or a["sha"])} · 跟踪特征距离 {a["distance"]}</p>'
        s+='<small>仅对照同固件版本和同目标标识的其他文件。距离越小表示跟踪统计越接近，无法确定同机、相同工况或同一根因。</small>'
    s+='<details><summary>查看记录参数</summary><article>'+''.join(f'<code>{e(k)} = {e(v)}</code>' for k,v in r["parameters"].items())+'</article></details>'
    s+=''.join(f'<p class="minor">{e(n)}</p>' for n in r["notes"])
    return s+f'<small>SHA-256 · {e(r["source_sha256"][:16])}…　{e(r["ruleset"])}</small></section></details>'


def render(data):
    count=len(data["results"])
    s=HEAD+f'''<header><small>FLIGHT REVIEW　 /　0.6 · OFFLINE REPORT</small><h1>飞行日志复盘</h1>
    <p>{data["inputs"]} 个输入　·　{count} 段已分析　·　{data["duplicates"]} 个重复文件　·　{len(data["errors"])} 项未完成</p></header>
    <nav><input type="search" placeholder="搜索文件名、固件、机型或案例" aria-label="搜索">
    <select aria-label="固件"><option value="">所有固件</option><option value="bf">Betaflight</option><option value="ap">ArduPilot</option><option value="inav">INAV</option></select>
    <button>展开 / 收起全部</button></nav>'''
    for err in data["errors"]:
        s+=f'<p class="box flag">{e(err["file"])} · {e(err["reason"])}</p>'
    return s+''.join(card(r,i==0) for i,r in enumerate(data["results"]))+END
