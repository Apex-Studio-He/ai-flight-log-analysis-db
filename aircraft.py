"""Parse a short description, and route read-only queries by controller and airframe."""
import re
import unicodedata

KIND = {"whoop":"微型涵道 / Whoop","cine":"圈圈机 / Cinewhoop","race":"竞速多旋翼",
        "freestyle":"花飞多旋翼","long":"长航程多旋翼","camera":"航拍多旋翼",
        "quad":"四轴","hexa":"六轴","octo":"八轴","tri":"三轴","multi":"多旋翼",
        "wing":"固定翼 / 飞翼","vtol":"垂直起降固定翼","heli":"传统直升机","unknown":"未确定构型"}
PATTERNS=[
    ("vtol",r"垂起|垂直起降|倾转|quad\s*plane|vtol|tailsitter|尾座"),
    ("heli",r"直升机|直机|helicopter|\bheli\b"),
    ("wing",r"固定翼|飞翼|滑翔|fixed.?wing|arduplane|airplane|\bplane\b|\bwing\b"),
    ("octo",r"八轴|八旋翼|8轴|octo|x8(?!\d)"),
    ("hexa",r"六轴|六旋翼|6轴|hexa"),("tri",r"三轴机|三旋翼|tricopter"),
    ("cine",r"圈圈|涵道|cine.?whoop|ducted|保护圈|穿越拍摄"),
    ("whoop",r"whoop|小无刷|微型|蚊子机"),
    ("race",r"竞速|比赛|race|racing"),
    ("freestyle",r"花飞|花式|freestyle"),
    ("long",r"长航|远航|long.?range"),
    ("camera",r"航拍|cinematic|拍摄"),
    ("quad",r"四轴|四旋翼|4轴|quad"),
    ("multi",r"穿越机|fpv|多旋翼|copter")]
MULTI=set(KIND)-{"heli","vtol","wing","unknown"}
TIPS={
    "whoop":"小桨转速高。先核对采样率和奈奎斯特频率，超出频带的峰不能用当前日志排除。",
    "cine":"保护圈、相机座和线束会改变振动。复飞保持相同挂载，分别看横滚与俯仰滤前峰。",
    "race":"先分离大指令和低指令片段。冲刺时的输出上限与稳态振动要分别复核。",
    "freestyle":"重点比较急停后误差和 D 项。大角速度的单个峰值不代表巡航噪声。",
    "long":"按油门区间比较低频振动与电压，注意长机臂、桨和载荷变化。",
    "camera":"比较相同相机、减震座和油门下的低指令片段。图像果冻还需视频时间点。",
    "wing":"滚转与俯仰分别看速率目标、实际响应和前馈。结合空速、舵面和配平，不能套多旋翼 D 值。",
    "vtol":"把固定翼巡航和垂起阶段分开。Q_A_RAT 是垂起侧，RLL_RATE 和 PTCH_RATE 是固定翼侧。过渡阶段只作参考。",
    "heli":"先按旋翼转速与谐波核对振动，检查机械状态和舵机。禁用多旋翼初值模板。",
    "unknown":"补充构型、桨径与用途，例如 BF 3.5 寸圈圈机 6S。只输入尺寸不能确定构型。"}
SYMPTOMS=[("上冲或失控","一箭冲天|上冲|失控|翻车|炸机|起飞翻|飞走|飞丢|坠机|飞脱|flyaway|crash|desync|runaway"),
          ("失步","失步|电机不同步"),("发热","很热|过热|烫手|发烫|发热|过烫|电机烫|微烫|电机温度高|过温|overheat|hot motors?|motors? hot|烧电机"),("异响","滋滋|杂音|异响|抽搐|噪声|噪音"),
          ("回弹","回弹|松杆|急停|回中"),("振荡","激荡|振荡|震荡|抖动|震动|振动|共振|晃动"),
          ("桨洗","桨洗|洗桨|prop.?wash"),("偏航","甩尾|偏航|yaw"),("果冻","果冻|慢摆|jello"),("漂移","抗风|漂移|画圈|重心"),("跟踪","跟踪|跟手|迟钝|拖沓|响应慢|tracking")]
DIGITS="零一二三四五六七八九"
def _number(m):
    s=m[0].replace("两","二")
    if "十" in s:
        l,r=s.split("十",1)
        return str((DIGITS.find(l) if l else 1)*10+(DIGITS.find(r) if r else 0))
    return str(DIGITS.find(s))


def describe(text):
    s=unicodedata.normalize("NFKC",text).lower().strip()
    s=re.sub(r"[一二两三四五六七八九]?十[一二三四五六七八九]?|[一二两三四五六七八九](?=\s*(?:英?寸|吋))",_number,s)
    bf=bool(re.search(r"betaflight|(?<![a-z])bf(?![a-z])",s))
    ap=bool(re.search(r"ardupilot|arducopter|arduplane|(?<![a-z])ap(?![a-z])",s))
    nav="inav" in s
    fw="conflict" if sum([bf,ap,nav])>1 or "px4" in s else "inav" if nav else "bf" if bf else "ap" if ap else ""
    from flightdiag.catalog import is_closed
    if is_closed(text):
        fw = "dji"
    kind=next((key for key,pattern in PATTERNS if re.search(pattern,s)),"unknown")
    match=re.search(r'(?<![.\d])(\d{1,2}(?:\.\d+)?)\s*(?:英?寸|吋|["″]|inch(?:es)?|in\b)',s)
    prop=float(match[1]) if match else None
    if prop and kind in ("wing","vtol","heli") and not re.search(r"桨|prop",s):
        prop=None
    mm=re.search(r"(\d+(?:\.\d+)?)\s*(?:mm|毫米)\s*(?:螺旋桨|桨|prop)",s)
    if mm and not prop:
        prop=round(float(mm[1])/25.4,2)
    if not prop or not 0.5<=prop<=80:
        prop=None
    if kind=="unknown" and prop and fw in ("bf","inav"):
        kind="multi"
    cell=re.search(r"(?<!\d)([1-9]|1\d|2[0-4])\s*s(?![a-z])",s)
    mass=re.search(r"(\d+(?:\.\d+)?)\s*(kg|千克|公斤|g|克)(?![a-z])",s)
    kv=re.search(r"(?:(\d{2,5})\s*kv|kv\s*(\d{2,5}))",s)
    length=re.search(r"(轴距|翼展)\s*(\d+(?:\.\d+)?)\s*(mm|毫米|cm|厘米|米|m)?",s)
    size=None if not prop else ("微型" if prop<=2.5 else "小型" if prop<4 else "常规" if prop<=6 else "中型" if prop<10 else "大桨" if prop<18 else "超大桨")
    tips=[TIPS.get(kind,"按相似指令和油门对比三轴跟踪。先核对机械状态、重心和传感器安装。")]
    if kind in MULTI and prop:
        if prop>=10:
            tips.append("大桨还需检查 2–10 Hz 慢摆、机臂刚度与载荷，避免只看高频谱。")
        elif prop<=3.5:
            tips.append("小桨优先核对滤前高频、转速遥测及电机温度。频谱图上限之外仍可能有振动。")
    symptoms=[label for label,pattern in SYMPTOMS
              if any(not re.search(r"(?:没有|没|不|无|不存在|未见)(?:明显|严重)?$",s[:m.start()]) for m in re.finditer(pattern,s))]
    return dict(kind=kind,flying_wing=bool(re.search("飞翼|flying.?wing",s)),label=KIND[kind],firmware=fw,prop=prop,size=size,
                cells=int(cell[1]) if cell else None,kv=int(kv[1] or kv[2]) if kv else None,
                grams=round(float(mass[1])*(1 if mass[2] in ('g','克') else 1000),1) if mass else None,
                dimension=length[0] if length else None,symptoms=symptoms,tips=tips)


def display(p):
    fields=[p["label"],p.get("dimension")]
    if p.get("prop"):
        fields.append(f'{p["prop"]:g} 寸桨 · {p["size"]}')
    for key,unit in (("cells","S"),("kv"," KV"),("grams"," g")):
        if p.get(key):
            fields.append(f'{p[key]:g}{unit}')
    return "  /  ".join(x for x in fields+list(p['symptoms']) if x)


def query(fw,kind,version=""):
    if fw=="bf":
        commands=["version","status","profile","get dyn_notch","get gyro_lpf","get dterm_lpf",
                  "get rpm_filter","get simplified_pids_mode","get d_roll","get d_pitch"]
        if version:
            commands+=["get d_min" if version.startswith("4.") else "get d_max"]
        return commands+["get blackbox","dump all"]
    if fw=="inav":
        return ["version","status","mixer_profile","profile","get platform_type","get gyro_main_lpf",
                "get dterm_lpf","get dynamic_gyro_notch","get rpm_gyro_filter","get mc_","get fw_",
                "get ez_enabled","get ez_","dump all"]
    if fw!="ap":
        return []
    keys=["INS_GYRO_FILTER","INS_HNTCH*","INS_HNTC2*","INS_LOG_BAT*","INS_RAW_LOG_OPT","LOG_BITMASK"]
    if kind in ("wing","vtol","unknown"):
        keys+=["RLL_RATE*","PTCH_RATE*","YAW_RATE*","Q_ENABLE"]
    if kind in ("vtol","unknown"):
        keys+=["Q_A_RAT*","Q_FRAME_CLASS"]
    if kind not in ("wing","vtol"):
        keys+=["FRAME_CLASS","ATC_RAT*"]
    return ["param show "+k for k in keys]+["param save flightreview_before.param"]


def guide(text):
    p=describe(text)
    if p["firmware"] == "dji":
        return "DJI 闭源机型，仅核对官方应用与机体状态。"
    lines=[display(p),*p["tips"],""]
    if p["firmware"]=="conflict":
        return "请只指定一种固件。本版本处理 BF、INAV 或 ArduPilot。"
    for fw in ([p["firmware"]] if p["firmware"] else ["bf","ap","inav"]):
        lines+=["INAV CLI · 配置组从 1 开始，另存 dump all" if fw=="inav" else "Betaflight CLI · 将 dump all 完整输出另存为文本" if fw=="bf" else
                "ArduPilot · 在 MAVProxy 中运行，param save 保存到电脑，注意同名文件","",
                *query(fw,p["kind"]),""]
    return "\n".join(lines+["将日志与同机配置备份导入后再分析。查询不会写飞控。"])
