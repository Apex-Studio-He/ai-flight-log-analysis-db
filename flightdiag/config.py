"""Local-only configuration. Never serialize the effective settings."""

import os
import re
from pathlib import Path
from urllib.parse import urlsplit

PROVIDERS = ("none", "brave", "serper", "tavily", "searxng")
TEMPLATE = """# FlightLog 本地配置。建议通过环境变量提供凭据。
online = false

[llm]
base_url = ""
api_key = ""
model = ""
timeout = 15

[search]
provider = "none"
api_key = ""
searxng_url = ""
"""
# Internal name, section, TOML name, legacy environment name.
FIELDS = (
    ("base_url", "llm", "base_url", "BASE_URL"),
    ("api_key", "llm", "api_key", "API_KEY"),
    ("model", "llm", "model", "MODEL"),
    ("timeout", "llm", "timeout", None),
    ("search_provider", "search", "provider", None),
    ("search_key", "search", "api_key", "SEARCH_KEY"),
    ("searxng_url", "search", "searxng_url", None),
)


def path():
    return Path.home() / ".flightlog" / "config.toml"


def init():
    dst = path()
    dst.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        fd = os.open(dst, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return {"path": str(dst), "created": False, "status": "已存在，保留原文件"}
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(TEMPLATE)
    return {"path": str(dst), "created": True}


def endpoint(url):
    parsed = urlsplit(url)
    local = parsed.hostname in ("127.0.0.1", "localhost", "::1")
    if (
        not parsed.hostname
        or parsed.username is not None
        or parsed.query
        or parsed.fragment
        or "\\" in url
        or any(ord(c) <= 32 for c in url)
        or parsed.port == 0
        or not (parsed.scheme == "https" or local and parsed.scheme == "http")
    ):
        raise ValueError("仅允许 HTTPS 或本机回环 HTTP，禁止 URL 凭据与查询串")
    return url.rstrip("/")


def read(online=None):
    raw = {}
    if path().is_file():
        try:
            import tomllib

            with path().open("rb") as f:
                raw = tomllib.load(f)
        except (OSError, ImportError, ValueError):
            raise ValueError("无法读取本地 TOML 配置") from None
    if type(raw.get("online", False)) is not bool:
        raise ValueError("online 需为布尔值")
    result = {"online": raw.get("online", False) if online is None else online}
    supplied = set()
    original = {}
    for name, section, field, legacy in FIELDS:
        block = raw.get(section, {})
        if not isinstance(block, dict):
            raise ValueError("配置分组格式错误")
        key = "FLIGHTLOG_" + ("SEARXNG_URL" if name == "searxng_url" else f"{section}_{field}".upper())
        v = block.get(field, raw.get(name, raw.get(key.removeprefix("FLIGHTLOG_").lower(), "")))
        original[name] = v
        if key in os.environ or legacy and "FLIGHTLOG_" + legacy in os.environ:
            supplied.add(name)
        if legacy:
            v = os.getenv("FLIGHTLOG_" + legacy, v)
        v = os.getenv(key, v)
        if name == "timeout":
            if v == "":
                v = 15
            if not re.fullmatch(r"\d{1,3}", str(v)) or not 1 <= int(v) <= 300:
                raise ValueError("LLM 超时必须为 1–300 秒")
            result[name] = int(v)
            continue
        if not isinstance(v, str) or "\n" in v or "\r" in v:
            raise ValueError("配置值必须是单行文本")
        result[name] = v.strip()
    # Legacy search_key used Brave exclusively. A new generic key needs an explicit provider.
    provider = result["search_provider"].lower()
    if not provider:
        provider = "brave" if (os.getenv("FLIGHTLOG_SEARCH_KEY") or raw.get("search_key")) else "none"
    if provider not in PROVIDERS:
        raise ValueError("未知搜索服务")
    result["search_provider"] = provider
    # A destination override must not silently forward credentials from another profile.
    if (
        "base_url" in supplied
        and "api_key" not in supplied
        and original["base_url"]
        and str(original["base_url"]).rstrip("/") != result["base_url"].rstrip("/")
    ):
        result["api_key"] = ""
    if (
        "search_provider" in supplied
        and "search_key" not in supplied
        and (original["search_provider"] or "brave") != provider
    ):
        result["search_key"] = ""
    for name in ("base_url", "searxng_url"):
        if result[name]:
            try:
                result[name] = endpoint(result[name])
            except ValueError:
                raise ValueError("服务地址无效，仅允许 HTTPS 或本机 HTTP") from None
    return result


def settings(args):
    try:
        return read(args.online)
    except ValueError:
        return dict(
            online=False,
            base_url="",
            api_key="",
            model="",
            timeout=15,
            search_key="",
            search_provider="none",
            searxng_url="",
            invalid=True,
        )


def check():
    cfg = read()

    def present(k):
        return "已设置（已隐藏）" if cfg[k] else "未设置"

    return dict(
        file_exists=path().is_file(),
        online=cfg["online"],
        llm=dict(
            base_url=present("base_url"),
            api_key=present("api_key"),
            model=present("model"),
            timeout=cfg["timeout"],
        ),
        search=dict(
            provider=cfg["search_provider"],
            api_key=present("search_key"),
            searxng_url=present("searxng_url"),
        ),
    )


def register(sub):
    p = sub.add_parser("config", help="初始化或离线检查配置，不连接服务")
    p.add_argument("operation", choices=("init", "check"))
