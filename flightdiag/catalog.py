"""Local airframe catalog. No network or model settings are needed."""

import json
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "knowledge" / "crafts"
CONFIDENCE = ("official_spec", "community_typical", "archetype_baseline")
BRANDS = {
    "翼飞": "iFlight",
    "格普": "GEPRC",
    "贝塔": "BetaFPV",
    "飞屋": "Flywoo",
    "迅蜂": "SpeedyBee",
    "小蜜蜂": "SpeedyBee",
    "嗨模型": "Happymodel",
    "达尔文": "DarwinFPV",
    "轴飞": "AxisFlying",
    "五三三": "Five33",
    "大疆": "DJI",
}
GENERIC = {"死猫", "圈机", "涵道", "小蜜蜂", "deadcat", "whoop", "fpv", "x8", "bf", "ap", "inav"}
FIELDS = {"prop", "cells", "wheelbase_mm", "kv", "layout", "source"}
CORE = {"brand", "name", "aliases", "confidence", "id", "class_id", "firmware"}


def normalize(text):
    from aircraft import _number

    s = unicodedata.normalize("NFKC", text.replace("″", '"')).casefold().strip()
    s = s.replace("fpfv", "fpv").replace("穿跃机", "穿越机").replace("穿越鸡", "穿越机")
    s = re.sub(
        r"[一二两三四五六七八九]?十[一二三四五六七八九]?|[一二两三四五六七八九](?=\s*(?:英?寸|吋|[s串]))",
        _number,
        s,
    )
    s = re.sub(r"(?<=暗影)五|(?<=马)五|(?<=马克)五", "5", s)
    s = re.sub(r"(\d+)\s*(?:英寸|吋)", r"\1寸", s)
    return re.sub(r"\s+", " ", s)


def compact(text):
    return re.sub(r"[\W_]+", "", normalize(text))


def validated(data, classes):
    if not isinstance(data, dict) or data.keys() - CORE - FIELDS:
        raise ValueError("机型文件含未知字段或不是 JSON 对象")
    m = dict(data)
    class_id = m.get("class_id")
    if not isinstance(class_id, str) or class_id not in classes:
        raise ValueError("未知原型，使用 craft-list --classes 查询")
    cls = classes[class_id]
    m.setdefault("confidence", "archetype_baseline")
    m.setdefault("firmware", cls["firmware"])
    for key in ("id", "brand", "name"):
        val = m.get(key)
        if not isinstance(val, str) or not val.strip() or not val.isprintable() or len(val) > 80:
            raise ValueError("请提供有效的 id、brand 和 name")
        m[key] = val.strip()
    if not compact(m["brand"]) or not compact(m["name"]):
        raise ValueError("品牌和型号不能为空或纯标点")
    if not re.fullmatch(r"[a-zA-Z0-9_.-]+", m["id"]):
        raise ValueError("机型 id 只允许字母、数字、点、横线与下划线")
    if m["confidence"] not in CONFIDENCE or m["firmware"] not in ("bf", "ap", "inav", "dji"):
        raise ValueError("未知置信度或固件")
    if m["firmware"] != cls["firmware"] and not (m["firmware"] == "inav" and cls["firmware"] == "bf"):
        raise ValueError("固件与原型生态不匹配")
    if m.get("layout") is not None and m["layout"] not in cls["layouts"]:
        raise ValueError("构型不属于选定原型")
    for key, low, high in (
        ("cells", 1, 12),
        ("prop", 0.5, 80),
        ("wheelbase_mm", 20, 5000),
        ("kv", 1, 99999),
    ):
        v = m.get(key)
        if v is not None and (
            type(v) not in (int, float)
            or not low <= v <= high
            or (key in ("cells", "kv") and type(v) != int)
        ):
            raise ValueError(f"{key} 数值不合法")
    if "source" in m or m["confidence"] == "official_spec":
        source = m.get("source")
        if not isinstance(source, str) or not re.fullmatch(r"https://[^?\s@#]{3,400}", source):
            raise ValueError("官方规格需提供无凭据、无查询串的 HTTPS 来源")
    aliases = m.get("aliases")
    if not isinstance(aliases, list) or not 3 <= len(aliases) <= 8:
        raise ValueError("每个型号需要 3–8 个不同别名")
    if any(
        not isinstance(a, str)
        or not a.isprintable()
        or len(a) > 80
        or len(compact(a)) < 2
        or compact(a) in GENERIC
        for a in aliases
    ):
        raise ValueError("请使用具体型号别名，避免通用品类词")
    if len(set(map(compact, aliases))) != len(aliases):
        raise ValueError("别名归一化后重复")
    return m


@lru_cache(maxsize=1)
def builtin():
    classes, models = {}, []
    for path in sorted(ROOT.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        cls = data["airframe_class"]
        if cls["id"] != path.stem:
            raise ValueError(f"原型文件名与 ID 不符 {path.name}")
        classes[path.stem] = cls
        models.extend(validated(dict(row, class_id=path.stem), classes) for row in data["models"])
    if not classes:
        raise ValueError("找不到 knowledge/crafts 数据")
    return classes, models


def catalog(conn=None):
    if conn is None:
        return builtin()
    classes = {k: json.loads(v) for k, v in conn.execute("SELECT id,profile_json FROM airframe_classes")}
    models = {}
    for key, brand, name, class_id, fw, confidence, specs, internal in conn.execute(
        "SELECT id,brand,name,class_id,firmware,confidence,specs_json,builtin FROM craft_models ORDER BY id"
    ):
        models[key] = dict(
            id=key,
            brand=brand,
            name=name,
            class_id=class_id,
            firmware=fw,
            confidence=confidence,
            aliases=[],
            builtin=bool(internal),
            **json.loads(specs),
        )
    for key, alias in conn.execute("SELECT model_id,alias FROM craft_aliases ORDER BY rowid"):
        models[key]["aliases"].append(alias)
    return classes, list(models.values())


def insert(conn, m, internal):
    specs = {k: m[k] for k in sorted(FIELDS) if k in m}
    conn.execute(
        "INSERT INTO craft_models VALUES(?,?,?,?,?,?,?,?)",
        (
            m["id"],
            m["brand"],
            m["name"],
            m["class_id"],
            m["firmware"],
            m["confidence"],
            json.dumps(specs, ensure_ascii=False),
            int(internal),
        ),
    )
    conn.executemany(
        "INSERT INTO craft_aliases VALUES(?,?,?)", [(compact(a), a, m["id"]) for a in m["aliases"]]
    )


def seed(conn):
    classes, rows = builtin()
    for k, c in classes.items():
        conn.execute(
            """INSERT INTO airframe_classes VALUES(?,?,?,?) ON CONFLICT(id) DO UPDATE SET
            label=excluded.label, firmware=excluded.firmware, profile_json=excluded.profile_json
            WHERE profile_json<>excluded.profile_json""",
            (k, c["label"], c["firmware"], json.dumps(c, ensure_ascii=False)),
        )
    existing = {}
    for model in catalog(conn)[1]:
        if model.pop("builtin"):
            existing[model["id"]] = model
    wanted = {m["id"]: m for m in rows}
    if len(wanted) != len(rows):
        raise ValueError("内置机型 ID 重复")
    for key, m in existing.items():
        if wanted.get(key) != m:
            conn.execute("DELETE FROM craft_models WHERE id=? AND builtin=1", (key,))
    for m in rows:
        if m != existing.get(m["id"]):
            insert(conn, m, True)


def register(sub):
    p = sub.add_parser("identify", help="仅用本机数据库识别机型与改装")
    p.add_argument("description")
    p = sub.add_parser("craft-list", help="列出机型或原型")
    p.add_argument("--classes", action="store_true")
    p.add_argument("--class", "--class-id", dest="class_id")
    p.add_argument("--brand")
    p = sub.add_parser("craft-add", help="从 JSON 或命令行添加本机型号")
    p.add_argument("file", type=Path, nargs="?")
    for k in ("id", "brand", "name", "source", "layout"):
        p.add_argument("--" + k)
    p.add_argument("--class", "--class-id", dest="class_id")
    p.add_argument("--firmware", choices=("bf", "ap", "inav", "dji"))
    p.add_argument("--alias", dest="aliases", action="append")
    p.add_argument("--confidence", choices=CONFIDENCE)
    p.add_argument("--prop", type=float)
    p.add_argument("--cells", type=int)
    p.add_argument("--kv", type=int)
    p.add_argument("--wheelbase-mm", type=float)


def run(conn, args):
    if args.action == "identify":
        from .profile import recognize

        if not args.description.strip():
            raise ValueError("请输入机型或描述")
        return recognize(args.description, conn=conn)
    classes, models = catalog(conn)
    if args.action == "craft-list":
        if args.classes:
            return list(classes.values())
        return [
            m
            for m in models
            if (not args.class_id or m["class_id"] == args.class_id)
            and (not args.brand or compact(BRANDS.get(args.brand, args.brand)) in compact(m["brand"]))
        ]
    raw = {k: v for k, v in vars(args).items() if k in CORE | FIELDS and v is not None}
    if args.file:
        if raw or args.file.stat().st_size > 262144:
            raise ValueError("请选择单独的 JSON 文件，最大 256 KiB")
        raw = json.loads(args.file.read_text(encoding="utf-8-sig"))
    records = raw if isinstance(raw, list) else [raw]
    if not records:
        raise ValueError("机型列表为空")
    taken = {compact(label) for m in models for label in [m["brand"] + " " + m["name"], *m["aliases"]]}
    with conn:
        for record in records:
            m = validated(record, classes)
            if m["firmware"] != "dji" and any(
                is_closed(a) for a in [m["brand"] + " " + m["name"], *m["aliases"]]
            ):
                raise ValueError("DJI 闭源机型不可登记到其他生态")
            labels = {compact(label) for label in [m["brand"] + " " + m["name"], *m["aliases"]]}
            if taken & labels:
                raise ValueError("型号全名或别名已存在，本批未写入")
            taken.update(labels)
            insert(conn, m, False)
    return dict(added=len(records))


def match_key(text):
    # An air unit or goggles do not identify the flight controller.
    s = re.sub(
        r"(?:大疆|dji)\s*fpv\s*(?:眼镜|图传|遥控器|goggles|air\s*unit|remote)", " ", normalize(text)
    )
    s = re.sub(r"(?<![a-z])neo(?![a-z])", "djineo", s)
    return compact(s)


def alias_matches(key, alias):
    if alias == "neo":
        return "djineo" in key
    if alias[-1].isdigit():
        # A suffix digit may be the next size or battery specification.
        return bool(re.search(re.escape(alias) + r"(?=$|[^\d]|\d{1,2}(?:s|寸))", key))
    return alias in key


@lru_cache(maxsize=1)
def closed_aliases():
    return tuple(compact(a) for m in builtin()[1] if m["firmware"] == "dji" for a in m["aliases"])


def is_closed(text):
    key = match_key(text)
    return any(alias_matches(key, a) for a in closed_aliases())
