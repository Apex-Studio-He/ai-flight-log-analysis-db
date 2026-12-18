"""Read-only BF upstream references. No includes, option expansion or execution."""

import re
from urllib.parse import quote

from . import online

TREE = "https://api.github.com/repos/betaflight/firmware-presets/git/trees/master?recursive=1"
RAW = "https://raw.githubusercontent.com/betaflight/firmware-presets/"
VERSIONS = ("4.4", "4.5", "2025.12")
TAGS = {
    "freestyle": r"freestyle|basher",
    "race": r"rac(?:e|ing)",
    "long": r"long.?range|(?:^|_)lr\d",
    "cine": r"cine|duct",
    "whoop": r"whoop|tiny|65mm|75mm|85mm",
}
SETTING = re.compile(
    r"set ((?:p|i|d|f|d_min|d_max)_(?:pitch|roll|yaw)|(?:dyn_notch|rpm_filter|gyro_lpf[12]|dterm_lpf[12]|simplified)_[a-z0-9_]+) = (-?\d{1,5}|ON|OFF|RP|RPY)"
)


def version(value):
    match = re.fullmatch(r"(4\.[45]|2025\.12)(?:\.\d+)?", value)
    return match[1] if match else None


def index(raw):
    if raw.get("truncated"):
        raise ValueError
    rows = []
    for entry in raw["tree"]:
        path = entry["path"]
        parts = path.split("/")
        if (
            entry["type"] == "blob"
            and len(parts) >= 4
            and parts[0] == "presets"
            and parts[1] in VERSIONS
            and parts[2] in ("tune", "filters")
            and path.endswith(".txt")
            and ".." not in parts
            and re.fullmatch(r"[A-Za-z0-9 _./+-]{1,260}", path)
        ):
            sha = entry["sha"]
            if not isinstance(sha, str) or not re.fullmatch("[a-fA-F0-9]{1,64}", sha):
                raise ValueError
            rows.append(dict(path=path, sha=sha))
    if not rows:
        raise ValueError
    return rows


def score(path, profile):
    filename = path.rsplit("/", 1)[1].lower()
    kind = profile["kind"]
    prop = profile.get("prop")
    size = re.search(r"(?:^|_|lr|ul|hs|t)(\d(?:\.\d)?|10)(?:_?(?:in(?:ch)?|inch)|_|\.txt)", filename)
    cine = re.search(r"cine(\d\d)", filename)
    mm = re.search(r"(\d\d)mm", filename)
    cells = re.search(r"(\d+)s(?:_|\.txt)", filename)
    if cells and profile.get("cells") and int(cells[1]) != profile["cells"]:
        return 0
    if mm and profile.get("wheelbase_mm") and int(mm[1]) != profile["wheelbase_mm"]:
        return 0
    inches = int(cine[1]) / 10 if cine else float(size[1]) if size else None
    interval = re.search(r"(\d)[_-](\d)_?in", filename)
    if interval and prop:
        if not int(interval[1]) <= prop <= int(interval[2]):
            return 0
        inches = prop
    if inches and prop and inches != prop:
        return 0
    uses = {k for k, pat in TAGS.items() if re.search(pat, filename)}
    if uses and kind in TAGS and kind not in uses:
        return 0
    if "5in_freestyle_" in filename:
        heavy = "载荷" in profile.get("modifiers", [])
        if ("650-750" in filename and not heavy) or ("575-650" in filename and heavy):
            return 0
    return (
        4 * int(kind in uses)
        + 3 * int(bool(inches and prop))
        + 2 * int(bool(mm and profile.get("wheelbase_mm")))
    )


def extract(text, release, category):
    meta = {}
    releases = set()
    lines = []
    for raw in text.splitlines():
        line = raw.strip()
        if m := re.fullmatch(r"#\$\s*(TITLE|FIRMWARE_VERSION|CATEGORY|STATUS|KEYWORDS):\s*(.*)", line):
            meta[m[1]] = m[2][:200]
            if m[1] == "FIRMWARE_VERSION":
                releases.update(re.findall(r"\d+\.\d+", m[2]))
        # Optional blocks may be mutually exclusive. Do not merge them.
        if re.match(r"#\$\s*OPTION", line):
            break
        if SETTING.fullmatch(line) and len(lines) < 10:
            lines.append(line)
    if release not in releases or meta.get("CATEGORY", "").lower() != category or not lines:
        raise ValueError
    return dict(
        title=meta.get("TITLE", ""),
        category=category.upper(),
        upstream_status=meta.get("STATUS", "UNKNOWN"),
        reference_cli=lines,
    )


def get_index(conn, cfg, fetch):
    return online.cached(conn, "bf_index", TREE, cfg, lambda: index(fetch(TREE, {})))


def references(conn, release, profile, cfg, fetch, tree=None):
    rows, status, when = tree or get_index(conn, cfg, fetch)
    selected = [m for m in rows or [] if m["path"].startswith(f"presets/{release}/")]
    info = dict(
        status=status,
        url=TREE,
        fetched=when,
        version=release,
        count=len(selected),
        items=[],
        note="仅为上游预设片段。未解析选项与依赖，不作为可执行补丁。",
    )
    if not profile:
        return info
    for category in ("tune", "filters"):
        ranked = sorted(
            (
                (score(m["path"], profile), m["path"], m["sha"])
                for m in selected
                if m["path"].split("/")[2] == category
            ),
            key=lambda x: (-x[0], x[1]),
        )
        for rank, path, sha in ranked[:2]:
            if not rank:
                break
            url = RAW + "master/" + quote(path)

            def load(url=url, category=category):
                return extract(fetch(url, {}, text=True), release, category)

            snippet, origin, _ = online.cached(conn, "bf_preset", url + "#" + sha, cfg, load)
            if snippet:
                info["items"].append(dict(**snippet, sha=sha, url=url, origin=origin))
                break
            if origin == "unavailable":
                info["partial"] = True
    return info
