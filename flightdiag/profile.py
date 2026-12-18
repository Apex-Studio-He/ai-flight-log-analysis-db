"""Resolve a craft offline. Measurements, model specs and class priors stay separate."""

import re

import aircraft

from .catalog import BRANDS, alias_matches, catalog, compact, match_key, normalize

MULTI = aircraft.MULTI
LAYOUTS = (
    ("x8", r"(?<![a-z])x[\s-]*8(?!\d)|共轴|同轴八"),
    ("deadcat", r"死猫|dead[\s-]*cat|(?<![a-z])dc5"),
    ("wide_x", r"宽x|wide[\s-]*x"),
    ("true_x", r"正x|真x|true[\s-]*x"),
    ("stretched_x", r"拉伸x|stretch(?:ed)?[\s-]*x"),
)


def lookup(text, models, issues):
    key = match_key(text)
    hits = []
    for m in models:
        names = [m["brand"] + " " + m["name"], *m["aliases"]]
        for alias in names:
            token = compact(alias)
            if not alias_matches(key, token):
                continue
            hits.append(((m["firmware"] == "dji", len(token)), alias, m))
    if not hits:
        return None, None
    _, alias, model = max(hits, key=lambda x: x[0])
    # e.g. "Pavo20" is a submatch of "Pavo20 Pro", while "MARK5 + Pavo20" is ambiguous.
    if any(
        other["id"] != model["id"] and compact(name) not in compact(alias) for _, name, other in hits
    ):
        issues.append("检测到多个机型，请按单机分别识别")
        if model["firmware"] != "dji":
            return None, None
    return model, alias


def slots(s, p, model, issues):
    layout = next((k for k, pattern in LAYOUTS if re.search(pattern, s)), None)
    if model and model.get("layout") == "wing":
        layout = "wing"
    layout = layout or (model or {}).get("layout")
    orientation = (
        "pusher"
        if re.search(r"倒置|倒装|反装|pusher|下置", s)
        else "upright"
        if re.search(r"正置|正装|上置", s)
        else None
    )
    ducted = bool(re.search(r"涵道|圈圈?机|保护圈|whoop|ducted|pusher", s))
    if model and model["class_id"] in ("whoop_65_85", "cinewhoop_ducted"):
        ducted = True
    wb = re.search(r"(?:轴距|wheel\s*base)\s*[:=]?\s*(\d+(?:\.\d+)?)\s*(cm|厘米|mm|毫米)?", s)
    if not wb:
        wb = re.search(r"(?<![\d.])(\d{2,4}(?:\.\d+)?)\s*(mm|毫米)(?!\s*(?:螺旋桨|桨|prop|翼展))", s)
        if wb and ("翼展" in s or p["kind"] in ("wing", "vtol")) and "轴距" not in s:
            wb = None
    wheelbase = float(wb[1]) * (10 if wb[2] in ("cm", "厘米") else 1) if wb else None
    if not wheelbase:
        small = re.search(r"(?<!\d)(65|75|85)(?=\s*(?:圈|whoop|室内))", s)
        wheelbase = int(small[1]) if small else None
    # Separate a directly attached cell count from a numeric model suffix ("Mark56S").
    if model:
        for label in [model["brand"] + " " + model["name"], *model["aliases"]]:
            token = normalize(label)
            if token[-1].isdigit():
                s = re.sub(re.escape(token) + r"(?=\d{1,2}(?:s|串))", lambda match: match[0] + " ", s)
    cells = re.findall(r"(?<![\d.])(\d{1,2})\s*(?:s(?![a-z])|串)", s)
    if len(set(cells)) > 1:
        issues.append("多种电芯串数，需确认当前电池")
    p["cells"] = int(cells[-1]) if cells else None
    if p["cells"] is not None and not 1 <= p["cells"] <= 12:
        issues.append("电芯串数超出 1S–12S 识别范围")
        p["cells"] = None
    kv = re.search(r"(?:(?<!\d)(\d{2,5})\s*kv|kv\s*(\d{2,5})(?!\d))", s)
    if kv:
        p["kv"] = int(kv[1] or kv[2])
    battery = (
        "li_ion"
        if re.search(r"li[\s-]*ion|锂离子|锂电芯|18650|21700", s)
        else "lipo"
        if re.search(r"li[\s-]*po|聚合物", s)
        else None
    )
    payload = []
    if re.search(r"裸狗|裸机狗|naked\s*(?:go\s*pro|gp)", s):
        payload.append("naked_gopro")
    elif re.search(r"go\s*pro|运动相机|(?<![a-z])gp\d+|挂狗", s):
        payload.append("gopro")
    for key in ("o3", "o4"):
        if re.search(rf"(?<!pr)(?:{key}|0{key[1]}图传)(?!\d)", s):
            payload.append(key)
    return dict(
        prop=p["prop"],
        wheelbase_mm=wheelbase,
        cells=p["cells"],
        kv=p["kv"],
        layout=layout,
        ducted=ducted,
        orientation=orientation,
        battery=battery,
        payload=payload,
        sub250=bool(
            re.search(r"sub[\s-]*250|250\s*(?:g|克)以内", s) or p.get("grams") and p["grams"] < 250
        ),
    )


def classify(s, fw, kind, x):
    prop = x["prop"] or 0
    if fw == "dji":
        return "dji_closed_fpv"
    if fw == "ap":
        return "ap_fixedwing" if kind in ("wing", "vtol") else "ap_multirotor"
    if fw == "conflict" or kind in ("wing", "vtol", "heli"):
        return None
    if x["layout"] == "x8" or prop >= 8 or re.search("电影机|重载电影|cinelifter", s):
        return "cinelifter_heavy"
    if (
        (65 <= (x["wheelbase_mm"] or 0) <= 85 and not prop and (x["cells"] or 1) <= 2)
        or re.search(r"tiny\s*whoop|室内圈|室内.*whoop|蚊子机", s)
        or (kind == "whoop" and prop <= 2 and (x["cells"] or 1) <= 2)
    ):
        return "whoop_65_85"
    if x["ducted"] or kind == "cine" or x["orientation"] == "pusher":
        return "cinewhoop_ducted"
    if x["sub250"] and kind == "long" and not prop:
        return "longrange_4inch"
    if 6 <= prop <= 7.5 or re.search("山脊|冲浪|长程", s) or (kind == "long" and not prop):
        return "longrange_6_7inch"
    if prop == 4 or (x["sub250"] and kind == "long"):
        return "longrange_4inch"
    if 2.5 <= prop <= 3.5 or re.search(r"牙签|toothpick|轻量花飞", s):
        return "freestyle_micro_3inch"
    if kind == "race":
        return "racing_5inch"
    if 4.5 <= prop <= 5.5 or kind == "freestyle" or x["layout"] in ("deadcat", "true_x", "wide_x"):
        return "freestyle_5inch"
    return None


def modify(s, x, tips, prior):
    tags = []
    if x["layout"] == "deadcat":
        tags.append("非对称机架")
        tips.append("先核对前后力臂与重心，再判断电机输出差异。")
    if x["layout"] == "x8":
        tags.append("共轴")
        tips.append("核对同臂上下电机的映射和推力差，不能套用平面四轴均衡判断。")
    if set(x["payload"]) & {"gopro", "naked_gopro"} or re.search(r"挂载|载重|背负|挂相机", s):
        tags.append("载荷")
        tips.append("用相同挂载对照悬停油门，检查相机座刚度和重心。")
        if prior:
            prior = [prior[0] + 5, prior[1] + 10]
    if x["ducted"]:
        tags.append("护圈")
    if x["orientation"] == "pusher":
        tags.append("倒置")
        tips.append("倒置结构需核对桨叶朝向与保护圈间隙。")
    if x["battery"] == "li_ion":
        tags.append("锂离子")
        tips.append("按电池实际放电能力核对压降，不套用 LiPo 负载基线。")
    if re.search(r"换桨|改装|换电机|改为|改成", s):
        tags.append("改装")
    return tags, prior


def recognize(craft, problem="", firmware="", vehicle="", *, conn=None):
    assumed = not (firmware or vehicle)
    s = normalize(craft)
    classes, models = catalog(conn)
    issues = []
    row, alias = lookup(s, models, issues)
    p = aircraft.describe(s)
    p["symptoms"] = aircraft.describe(s + " " + problem)["symptoms"]
    x = slots(s, p, row, issues)
    origins = {k: "description" for k in ("prop", "cells", "kv", "wheelbase_mm") if x[k] is not None}
    declared = p["firmware"]
    assumed = assumed and not declared
    if (firmware and declared and firmware != declared) or declared == "conflict":
        issues.append("飞控生态声明冲突")
    fw = declared or firmware or ("ap" if vehicle else "")
    kind = p["kind"]
    if row:
        if row["firmware"] == "dji":
            fw = "dji"
        fw = fw or row["firmware"]
        if kind in ("multi", "unknown", "quad") or row.get("layout") == "wing":
            kind = classes[row["class_id"]]["kind"]
        for k in ("prop", "cells", "wheelbase_mm", "kv"):
            value = row.get(k)
            if value and x[k] and value != x[k]:
                issues.append(f"目录 {k}={value} 与声明 {x[k]} 不同，核对改装")
            if x[k] is None and value is not None:
                x[k] = value
                origins[k] = "catalog"
    if kind == "unknown" and vehicle in ("ArduCopter", "ArduPlane"):
        kind = "wing" if vehicle == "ArduPlane" else "multi"
    if kind == "unknown" and (x["prop"] or x["kv"]):
        kind = "multi"
    class_id = row["class_id"] if row else classify(s, fw, kind, x)
    if row and row["firmware"] == "ap" and fw != "ap":
        issues.append("目录的 AP 载具与固件声明不一致")
        class_id = classify(s, fw, kind, x)
    if row and fw == "ap" and row["firmware"] != "ap":
        class_id = classify(s, fw, kind, x)
    if class_id is None and not fw and kind in ("wing", "vtol"):
        class_id = "ap_fixedwing"
    cls = classes.get(class_id, {})
    fw = fw or cls.get("firmware") or ("bf" if kind in MULTI else "unknown")
    if kind in ("unknown", "multi", "camera") and cls:
        kind = cls["kind"]
    if x["layout"] == "x8":
        kind = "octo"
    if class_id == "whoop_65_85":
        kind = "whoop"
        x["ducted"] = True
    if class_id == "cinewhoop_ducted":
        kind = "cine"
        x["ducted"] = True
    if class_id == "dji_closed_fpv" and row and row["name"] in ("FPV", "Mavic", "Mini", "Air"):
        kind = "multi" if row["name"] == "FPV" else "camera"
    if fw == "ap":
        expected = "ArduPlane" if kind in ("wing", "vtol") else "ArduCopter" if kind != "unknown" else ""
        if vehicle and expected and vehicle != expected:
            issues.append("AP 载具与声明构型不一致")
        vehicle = vehicle or expected
    elif vehicle:
        issues.append("AP 载具与固件不匹配")
    role = next(
        (
            name
            for name, pattern in (
                ("survey", "航测|测绘|测量"),
                ("cargo", "载重|重载"),
                ("cinelifter", "cinelifter|电影机"),
                ("long", "远航|山脊|冲浪|long.?range"),
                ("indoor", "室内"),
                ("industrial", "行业|巡检"),
            )
            if re.search(pattern, s)
        ),
        kind,
    )
    x.update(purpose=role, firmware_hint=declared or firmware or None)
    if not x["layout"] and kind in ("wing", "vtol", "quad", "hexa", "octo"):
        x["layout"] = kind
    tips = [aircraft.TIPS.get(kind, p["tips"][0])]
    if cls.get("cell_options") and x["cells"] and x["cells"] not in cls["cell_options"]:
        tips.append("电池串数不在该品类常见范围内，核对实际改装。")
    mods, prior = modify(s, x, tips, cls.get("hover_prior_pct"))
    hint = next((brand for label, brand in BRANDS.items() if label in s and brand != "DJI"), None)
    if hint and row and hint.lower() != row["brand"].lower():
        tips.append(f"描述中的品牌 {hint} 与目录 {row['brand']} 不同，请核对整机铭牌。")
    if hint and not row:
        tips.append("品牌简称不足以确定市售型号，请补充系列或尺寸。")
    p.update(x)
    p.update(
        match_type="model" if row else "archetype_synthesized" if cls else "unknown",
        spec_sources=origins,
        model=row["brand"] + " " + row["name"] if row else None,
        model_id=row["id"] if row else None,
        brand=row["brand"] if row else hint,
        matched_alias=alias,
        class_id=class_id,
        prototype=class_id or kind,
        confidence=row["confidence"] if row else "archetype_baseline",
        source=row.get("source") if row else None,
        slots=x,
        kind=kind,
        firmware=fw,
        vehicle=vehicle,
        assumed=assumed,
        modifiers=mods,
        conflicts=issues,
        label=aircraft.KIND[kind],
        tips=tips,
        resonance_search_hz=cls.get("resonance_search_hz"),
        hover_prior_pct=prior,
        limits="品类启发式搜索范围，非实测共振或安全阈值。载荷修正仅供对照。",
    )
    if p["prop"]:
        p["size"] = aircraft.describe(f"{p['prop']}寸")["size"]
    p["airframe_class"] = cls or None
    return p
