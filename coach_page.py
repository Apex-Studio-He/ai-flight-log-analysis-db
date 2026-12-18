"""Read-only review panels, separate from the model narrative."""
from aircraft import display
from html import escape as e


def cli(name,lines):
    if not lines:
        return ""
    return (f'<details><summary>{e(name)} · 点击展开</summary><article>'
            '<button type="button" onclick="const t=this.nextElementSibling;t.select();this.textContent=document.execCommand(\'copy\')?\'已复制\':\'请按 Ctrl+C\'">复制</button>'
            f'<textarea readonly rows="{min(16,len(lines)+1)}" style="width:100%;font:14px/1.5 Consolas,monospace;background:#112d40;color:#d6f6ed;padding:12px;margin-top:8px" aria-label="{e(name)}">'+
            e("\n".join(lines))+'</textarea></article></details>')


def report(r,table):
    plan=r["plan"]
    p=plan["aircraft"]
    s='<h3>'+e(display(p))+'</h3>'
    for line in p["tips"]:
        s+=f'<p>{e(line)}</p>'
    s+=advanced(r,table)
    from evidence_page import panels
    s+=panels(r,table)
    if r.get("comparison"):
        c=r["comparison"]
        s+='<h3>复飞对比 · 基准 '+e(c.get("before",""))+'</h3><p class="box">'+e(c["notice"])+'</p>'
        if c.get("changes"):
            s+=table("已记录的差异 基准 复飞", [[k,a,b] for k,(a,b) in c["changes"].items()])
        elif "changes" in c:
            s+='<small>双方共有的已提取参数未见差异。</small>'
        if c.get("metrics"):
            s+=table("指标 基准 复飞 变化",c["metrics"])
    s+='<h3>当前调参判断</h3>'
    s+=''.join('<p>'+e(line)+'</p>' for line in plan["observations"])
    if plan["reference"]:
        s+='<small>ArduCopter 首次配置参考，单位 Hz</small>'+table("滤波项 记录值 初始参考",[[k,r["parameters"].get(k),v] for k,v in plan["reference"].items()])
    if plan["blocks"]:
        s+='<div class="box flag"><b>暂不生成改值命令</b>'+''.join('<p>'+e(line)+'</p>' for line in plan["blocks"])+'</div>'
    if plan["candidate"]:
        s+='<p class="box flag"><b>受控试调草案 · 未执行</b>　'+e(plan["reason"])+' 请先拆桨、保持未解锁，核对同一机体、版本、配置组和原值，保留备份。飞控配置改变后须重新分析。</p>'
    s+=''.join('<p>'+e(line)+'</p>' for line in plan["checks"])
    title={"bf":"BF CLI","inav":"INAV CLI","ap":"MAVProxy"}[r["firmware"]]
    s+=cli(title+" 查询与备份",plan["query"])
    s+=cli(title+" 受控试调",plan["candidate"])+cli(title+" 恢复原值",plan["rollback"])
    if r.get("quiet"):
        s+='<h3>低指令、稳定油门 · 每窗 1 秒</h3>'+table("轴 秒数 跟踪RMS 慢摆2–10Hz 滤前高频 滤后高频 D项高频 最差窗起点(s)",
            [[k,v["seconds"],v["rms"],v["slow"],v.get("raw"),v["hf"],v.get("d"),v["worst"]["at"]] for k,v in r["quiet"].items()])
        s+='<small>各列为窗口中位数，角速度单位 °/s，D 项为记录值。低指令不等同于悬停。</small>'
    if r.get("releases"):
        s+='<h3>大指令回中后 · 35–380 ms</h3>'+table("轴 次数 反向误差占原指令中位数(%) 最大反向误差(°/s) 对应回中时间(s)",
            [[k,v["count"],v["median_pct"],v["worst"]["opposite"],v["worst"]["at"]] for k,v in r["releases"].items()])
    if r.get("pid_terms"):
        keys=sorted(set().union(*(v.keys() for v in r["pid_terms"].values())))
        if keys:
            s+='<h3>控制器各项 RMS · 原始输出单位</h3>'+table("轴或消息 "+" ".join(keys),[[k,*[v.get(x) for x in keys]] for k,v in r["pid_terms"].items()])
            s+='<small>反映控制器在本段的输出强度。不同固件使用的输出单位可能不同。</small>'
    if r.get("gyro_batches"):
        s+='<h3>AP 陀螺仪批次 · ISBH / ISBD</h3>'+table("IMU 阶段 轴 非零批次 采样率(Hz) 主峰分布(Hz) 频带RMS中位数(°/s)",
            [[v["sensor"],v["stage"],v["axis"],v["batches"],v["rate"],v["peak_band"],v["median_rms"]] for v in r["gyro_batches"]])
        s+=f'<small>按各批次主峰所在的 5 Hz 区间累计能量。滤前和滤后批次可能不同时。跳过 {r["dropped_batches"]} 个不完整批次。</small>'
    if r.get("outputs"):
        s+='<h3>AP 输出通道 · RCOU</h3>'+table("通道 功能编号 最小值 最大值 P95减P5",[[k,v["function"],v["min"],v["max"],v["span95"]] for k,v in r["outputs"].items()])
        s+='<small>显示记录到的非零指令，不直接当作实际转速、推力或电机编号。</small>'
    return s


def advanced(r,table):
    if "safety_gate" not in r:
        return ""
    gate=r["safety_gate"]
    status,color={"HARDWARE_STOP":("停飞排障","#a73521"),"DIAGNOSTIC_ONLY":("只读诊断","#8a5609"),
                  "CONTROLLED_TUNING":("受控草案 · 需要人工复核","#006857")}[gate["level"]]
    s=f'<div class="box" style="border-left:5px solid {color}"><b style="color:{color}">{status}</b>　{e(gate["level"])}'
    s+=''.join('<p>'+e(v)+'</p>' for v in gate["reasons"][:3])+'</div>'
    model=r.get("airframe_model")
    if model:
        s+='<p>机型参考 · '+e(model["name"])+'　'+e("、".join(model["common_issues"]))+'。仅为排查假设。</p>'
    for tree in r.get("trees",[]):
        s+='<p><i>'+e(tree["symptom"])+'</i>'+e(tree["check"]+" → "+tree["branch"])+'</p>'
    if r.get("step_response"):
        s+='<h3>实测证据 · 三轴阶跃估计</h3>'
        rows=[]
        for axis,v in r["step_response"].items():
            if not v.get("curve"):
                s+=f'<small>{e(axis)} · {e(v["reason"])}</small> '
                continue
            rows.append([axis,"频域" if v["method"]=="wiener" else "独立阶跃",v["events"],v["response_delay_ms"],v["rise_time_ms"],v["peak_time_ms"],v["overshoot_pct"],v["settling_time_ms"],v["steady_gain"]])
            points=" ".join(f"{30+x*1.6:.1f},{135-y*84:.1f}" for x,y in v["curve"])
            s+=f'''<svg viewBox="0 0 450 165" width="450" style="max-width:100%" role="img" aria-label="{e(axis)}阶跃响应">
            <rect width="450" height="165" fill="#f0f7f7" rx="9"/><rect x="30" y="46.8" width="400" height="8.4" fill="#b6e4d5"/>
            <path d="M30 20V135H430 M30 51H430" stroke="#7e99a3" fill="none" stroke-dasharray="4 3"/>
            <polyline points="{points}" stroke="#006d70" stroke-width="2.4" fill="none"/>
            <g fill="#234554" font-size="12"><text x="36" y="17">{e(axis)} · 归一化响应</text><text x="7" y="55">1</text>
            <text x="25" y="153">0</text><text x="220" y="153">125</text><text x="384" y="153">250 ms</text></g></svg>'''
        if rows:
            s+=table("轴 方法 窗数 延迟ms 上升ms 达峰ms 超调% 收敛ms 稳态增益",rows)
            s+='<small>独立阶跃取中位曲线。频域估算受激励带宽限制，延迟和超调只作参考。延迟为达到稳态幅度 10% 的时间，收敛要求进入目标 ±5% 带并保持至少 30 ms。— 表示观察期内未确认。</small>'
    if r.get("noise_sources"):
        s+='<h3>噪声线索 · 需要复核</h3>'
        rows=[]
        for axis,v in r["noise_sources"].items():
            burst=v["propwash_candidate"] or {}
            rows.append([axis,v.get("pre_to_post_attenuation_db"),v.get("dterm_noise_ratio"),burst.get("at_s"),burst.get("share_pct"),burst.get("peak_hz")])
            for band in v["bands"]:
                points=" · ".join(f"{k}% 档 {v} Hz" for k,v in band["peaks_by_throttle"].items())
                match=band["rpm_match_pct"]
                check="无有效转速对照" if not match else "1/2/3 倍频匹配率 "+" / ".join(str(x)+"%" for x in match.values())
                s+=f'<p><i>{e(axis+" · "+band["label"])}</i>{e(points)}　{e(check)}</p>'
        s+=table("轴 高频衰减dB D/陀螺RMS 动作窗s 20–70Hz占比% 峰Hz",rows)
        s+='<small>高频比采用稳定窗中位数，D 与陀螺单位不同。动作窗选中带内误差最大的 1 秒，仅作桨洗候选。</small>'
    if r.get("motor_balance"):
        b=r["motor_balance"]
        s+='<h3>稳定窗电机输出 · 原始单位</h3>'+table("电机 均值 相对四路均值偏差",[[i+1,m,d] for i,(m,d) in enumerate(zip(b["means"],b["bias"]))])
        s+=f'<small>{b["seconds"]} 秒 · 极差 {b["span"]}。输出偏置还可能源自风、重心或姿态修正。</small>'
    if r.get("batteries"):
        s+=table("电池 最低V 按串数折算V/芯 低减高油门V",[[k,b["min_v"],b.get("min_per_cell_v"),r.get("voltage_sag_v")] for k,b in r["batteries"].items()])
        s+='<small>按最低总电压折算，单芯真实最低值未知。跨油门档的压差也受放电时间影响。</small>'
    if r.get("arm_intervals"):
        s+='<h3>解锁区间 · 不等同于在空时间</h3>'+table("开始s 结束s 时长s",[[x["start_s"],x["end_s"],x["duration_s"]] for x in r["arm_intervals"]])
    if r.get("notch_review"):
        s+=table("IMU 轴 阶段 主峰Hz 中心Hz 带宽Hz 低通Hz 陷波核对",[[b[k] for k in ("sensor","axis","stage","band","freq","bw","gyro_filter","coverage")] for b in r["notch_review"]])
    if r.get("autotune_checks"):
        s+='<h3>AutoTune 前置核对 · 仅多旋翼</h3>'+table("核对项 日志证据",[[k,"符合" if v else "待核查"] for k,v in r["autotune_checks"].items()])
    if r.get("knowledge"):
        s+='<details><summary>本地检索 · 规则与案例</summary><article>'
        for x in r["knowledge"]:
            s+='<b>'+e(x["title"])+'</b><p>'+e(x["body"])+'</p><small>'+e(str(x["source"]))+'</small><br>'
        s+='</article></details>'
    if a:=r.get("expert"):
        s+='<h3>AI 诊断 · 需与实测核对</h3><div class="box"><b>'+e(a["summary"])+'</b>'
        if "confidence" in a:
            s+='<p>模型自评置信度 '+e(a["confidence"])+' · '+e(str(a["usage"]["seconds"]))+' s · Token '+e(str(a["usage"]["tokens"]))+'</p>'
            s+=table("引用指标 数值 窗口 模型解释",[[v[k] for k in ("metric","value_with_unit","time_or_window","interpretation")] for v in a["evidence_chain"]])
            s+="<details><summary>诊断理由与反证检查</summary><article>"
            for v in a["diagnosis_ranked"]:
                s+='<p><b>'+e(str(v["rank"])+" · "+v["title"])+'</b>　'+e(v["reasoning"])+'　复核 · '+e(v["counter_check"])+'</p>'
            s+="</article></details>"
            for key in ("filter_and_noise_analysis","step_response_and_pid_analysis"):
                s+='<p>'+e(a[key])+'</p>'
            s+='<b>分阶段路线 · 后续阶段待复核</b>'
            for stage in a["tuning_roadmap"]:
                s+='<p>'+e(" · ".join([stage["stage"],stage["goal"],*stage["actions"],stage["success_criteria"]]))+'</p>'
            for key,label in (("next_flight_test_plan","验证计划"),("missing_evidence","缺少证据")):
                s+='<p><b>'+label+'</b>　'+e(" / ".join(a[key]))+'</p>'
        for change in a.get("approved",[]):
            s+="<p>"+e(f'{change["param"]} · {change["delta_pct"]:+g}% · {change["reason"]} · 风险 {change["risk"]}')+"</p>"
        s+=''.join('<p class="box flag">'+e(x)+'</p>' for x in a["blocked"])+'</div>'
    return s
