"""Independent vehicle and firmware sources. Only fresh official AP data opens the gate."""

import re

import kb_retriever

from . import online, presets, search
from .config import settings as settings
from .online import clean as clean
from .online import fetch as fetch
from .online import redact as redact

AP = "https://autotest.ardupilot.org/Parameters/{}/apm.pdef.json"
VEHICLES = ("ArduCopter", "ArduPlane", "Rover")
FIELDS = {
    "Type",
    "Range",
    "Values",
    "Bitmask",
    "ReadOnly",
    "RebootRequired",
    "Increment",
    "Units",
    "DisplayName",
}


def project(raw, kind):
    if kind == "params":
        data = {}
        for group in raw.values():
            if isinstance(group, dict):
                for name, spec in group.items():
                    if isinstance(spec, dict) and re.fullmatch("[A-Z][A-Z0-9_]{0,15}", name):
                        if name in data:
                            raise ValueError
                        data[name] = {k: v for k, v in spec.items() if k in FIELDS}
        if not data:
            raise ValueError
        return data
    if kind == "presets":
        return [
            dict(name=x["name"], sha=x["sha"], url=x["html_url"])
            for x in raw
            if x["type"] == "file" and x["name"].endswith(".txt")
        ]
    return search.project(raw, "brave")


def cached(conn, kind, url, cfg):
    # Legacy public API used by the batch reviewer.
    headers = {"X-Subscription-Token": cfg["search_key"]} if kind == "search" else {}
    return online.cached(conn, kind, url, cfg, lambda: project(fetch(url, headers), kind))


def parameters(conn, vehicle, cfg):
    if vehicle not in VEHICLES:
        raise ValueError("未知载具")
    url = AP.format(vehicle)
    dictionary, status, when = cached(conn, "params", url, cfg)
    info = dict(status=status, vehicle=vehicle, url=url, fetched=when)
    if not dictionary:
        info.update(status="builtin", fallback_reason=status, reference_only=True)
        dictionary = kb_retriever.read("ap_core")[vehicle]
    info["count"] = len(dictionary)
    return dictionary, info


def register(sub):
    p = sub.add_parser("sync-specs", help="同步 AP 参数和 BF 预设索引，传 --craft 可提取匹配的参考片段")
    p.add_argument("--firmware", choices=("bf", "ap", "all"))
    p.add_argument("--vehicle", choices=VEHICLES, action="append")
    p.add_argument("--bf-version", "--firmware-version", "--version", dest="versions", action="append")
    p.add_argument("--craft")
    options = p.add_mutually_exclusive_group()
    options.add_argument("--offline", action="store_true")
    options.add_argument("--refresh", action="store_true", help="强制刷新，忽略有效缓存")


def sync(conn, args):
    from .profile import recognize

    if args.firmware == "bf" and args.vehicle or args.firmware == "ap" and args.versions:
        raise ValueError("请核对载具与固件")
    versions = [presets.version(v) for v in args.versions or presets.VERSIONS]
    if None in versions:
        raise ValueError("仅支持 BF 4.4、4.5、2025.12")
    profile = recognize(args.craft, conn=conn) if args.craft else None
    cfg = {"online": not args.offline, "refresh": args.refresh}
    out = {}
    if args.firmware in ("all", "ap") or not args.firmware and (args.vehicle or not args.versions):
        out["ap"] = {v: parameters(conn, v, cfg)[1] for v in dict.fromkeys(args.vehicle or VEHICLES)}
    if args.firmware in ("all", "bf") or not args.firmware and (args.versions or not args.vehicle):
        if profile and (profile["firmware"] != "bf" or profile["conflicts"]):
            profile = None
        tree = presets.get_index(conn, cfg, fetch)
        out["bf"] = {
            v: presets.references(conn, v, profile, cfg, fetch, tree) for v in dict.fromkeys(versions)
        }
    return out


def enrich(conn, r, args, cfg):
    p, fw = r["profile"], r["firmware"]
    sources = r["sources"] = {}
    verified = {}
    if fw in ("dji", "conflict"):
        return verified
    release = presets.version(r["version"])
    if fw == "bf" and release:
        sources["presets"] = presets.references(
            conn, release, p if not p["conflicts"] else None, cfg, fetch
        )
    if fw == "ap" and p["vehicle"] in VEHICLES:
        data, info = parameters(conn, p["vehicle"], cfg)
        current = set(r["parameters"])
        keys = sorted(current.intersection(data)) or sorted(
            set(data).intersection(kb_retriever.read("ap_core")[p["vehicle"]])
        )
        info["definitions"] = {k: data[k] for k in keys[:40]}
        if info.get("reference_only"):
            info["definitions"] = data
        else:
            verified = data
        sources["params"] = info
    if (
        not p.get("model")
        or p.get("match_type") == "archetype_synthesized"
        or args.search
        or args.problem.strip()
        or p["symptoms"]
    ):
        results = search.lookup(conn, p, args, cfg, fetch)
        if results is not None:
            sources["search"] = results
    return verified
