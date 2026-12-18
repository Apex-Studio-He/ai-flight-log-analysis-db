"""Provider-specific request formats. No fetching arbitrary result URLs."""

import re
from html import unescape
from urllib.parse import urlencode, urlsplit

from . import online

ENDPOINTS = {
    "brave": "https://api.search.brave.com/res/v1/web/search",
    "tavily": "https://api.tavily.com/search",
    "serper": "https://google.serper.dev/search",
}
SYMPTOMS = {
    "桨洗": "propwash",
    "振荡": "oscillation vibration",
    "发热": "hot motors",
    "回弹": "bounce back",
    "跟踪": "rate tracking",
    "失步": "desync",
    "偏航": "yaw",
    "漂移": "drift",
    "异响": "motor noise",
    "果冻": "jello",
    "上冲或失控": "runaway",
}


def project(raw, provider):
    results = (
        raw["web"]["results"]
        if provider == "brave"
        else raw["organic" if provider == "serper" else "results"]
    )
    if not isinstance(results, list):
        raise ValueError

    def plain(s, n):
        return " ".join(re.sub("<[^>]*>", "", unescape(s)).split())[:n]

    items = []
    for item in results[:5]:
        link = item.get("url") or item.get("link")
        if not link:
            continue
        u = urlsplit(link)
        if u.scheme != "https" or not u.hostname or u.username is not None:
            continue
        snippet = item.get("content") or item.get("description") or item.get("snippet") or ""
        items.append(
            dict(
                title=plain(item["title"], 120),
                snippet=plain(snippet, 400),
                url=u._replace(query="", fragment="").geturl()[:400],
            )
        )
    return items


def request(provider, url, key, query):
    if provider == "tavily":
        return (
            url,
            {"Authorization": "Bearer " + key},
            {"query": query, "max_results": 5, "include_answer": False},
        )
    if provider == "serper":
        return url, {"X-API-KEY": key}, {"q": query, "num": 5}
    if provider == "brave":
        return url + "?" + urlencode({"q": query, "count": 5}), {"X-Subscription-Token": key}, None
    return url + "?" + urlencode({"q": query, "format": "json"}), {}, None


def lookup(conn, p, args, cfg, fetch):
    provider = cfg.get("search_provider", "none")
    url = ENDPOINTS.get(provider)
    if provider == "none":
        return None
    if provider == "searxng":
        url = cfg.get("searxng_url")
        if not url:
            return dict(status="missing_url", url="", count=0)
        if not url.endswith("/search"):
            url += "/search"
    label = online.redact(p["model"] or args.craft, cfg)[:100]
    problem = online.redact(args.problem, cfg)[:100]
    tags = " ".join(SYMPTOMS.get(k, "") for k in p["symptoms"])
    query = " ".join(
        f"{label} {p['firmware']} 规格 通病 {problem} {tags} specs tuning known issues".split()
    )
    key = cfg.get("search_key", "")
    target, headers, body = request(provider, url, key, query)

    def load():
        return project(fetch(target, headers, payload=body), provider)

    items, status, ts = online.cached(
        conn,
        "search",
        provider + "\n" + url + "\n" + query,
        cfg,
        load,
        ttl=7 * online.DAY,
        disabled="no_search_key" if not key and provider != "searxng" else None,
    )
    return dict(
        status=status,
        provider=provider,
        url=url if provider != "searxng" else "",
        fetched=ts,
        count=len(items or []),
        items=items or [],
    )
