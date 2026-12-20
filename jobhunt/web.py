"""Web page reading and web search with fallback chains (config/web_providers.json).

fetch(): a direct request first; when that is blocked or the page is built by scripts, each reading service with a key is tried in order.
search(): each search service with a key is tried in order.
A service that refuses the key or runs out is skipped until it resets (next day or next month), and the next one takes over.
"""
import datetime, json, os, re
from urllib.parse import quote, urlencode
from .util import http, path, to_text

def cfg():
    with open(path("config", "web_providers.json"), encoding="utf-8") as f:
        return json.load(f)

def _today():
    return datetime.datetime.now(datetime.timezone.utc).date()

def _is_out(con, name):
    r = con.execute("SELECT v FROM kv WHERE k=?", ("web_out:" + name,)).fetchone()
    return bool(r and r[0] > _today().isoformat())

def _mark_out(con, p, status):
    t = _today()
    until = (t + datetime.timedelta(days=1)) if p.get("resets") == "day" else (t.replace(day=1) + datetime.timedelta(days=32)).replace(day=1)
    con.execute("INSERT OR REPLACE INTO kv VALUES(?,?)", ("web_out:" + p["name"], until.isoformat())); con.commit()
    print("      %s is out of allowance or refused the key (status %s); skipped until %s" % (p["name"], status, until.isoformat()))

def status(con, env):
    """[(chain, service, state)] for the run log and the board."""
    out = []
    for chain in ("fetch", "search"):
        for p in cfg()[chain]:
            state = "no key in .env (%s)" % p["env_var"] if not env.get(p["env_var"]) else "used up for now" if _is_out(con, p["name"]) else "ready"
            out.append((chain, p["name"], state))
    return out

def _clean(html_text):
    h = re.sub(r"(?is)<(script|style|noscript|svg)[^>]*>.*?</\1>", " ", html_text or "")
    return to_text(h)

def _ask_fetch(p, key, url, want):
    """One reading service. Returns (status, text, error). text is HTML when want == 'html', otherwise readable text."""
    k = p["kind"]
    if k == "tinyfish_fetch":
        st, d, err = http("https://api.fetch.tinyfish.ai", data={"urls": [url], "format": "html" if want == "html" else "markdown", "per_url_timeout_ms": 45000},
                          headers={"X-API-Key": key}, timeout=150)
        if st == 200 and isinstance(d, dict):
            res = d.get("results") or []
            if res and res[0].get("text"):
                return 200, str(res[0]["text"]), ""
            e = (d.get("errors") or [{}])[0].get("error", "empty")
            return 204, "", "the page could not be read (%s)" % e
        return st, "", err
    if k == "scrapedo":
        st, body, err = http("https://api.scrape.do/?" + urlencode({"token": key, "url": url, "render": "true"}), raw=True, timeout=120, headers={"Accept": "text/html,*/*"})
        if st == 200 and body:
            return 200, body if want == "html" else _clean(body), ""
        return st, "", err
    if k == "firecrawl_scrape":
        st, d, err = http("https://api.firecrawl.dev/v2/scrape", data={"url": url, "formats": ["html" if want == "html" else "markdown"]},
                          headers={"Authorization": "Bearer " + key}, timeout=120)
        if st == 200 and isinstance(d, dict) and isinstance(d.get("data"), dict):
            t = d["data"].get("html" if want == "html" else "markdown") or ""
            return (200, str(t), "") if t else (204, "", "the page came back empty")
        return st, "", err
    return 0, "", "unknown kind " + str(k)

CTX = {"con": None, "env": None}     # set once by run.py so callers deep in the code need not pass these around

def fetch_ctx(url, want="text", cap=6000, min_chars=200, max_services=9):
    return fetch(CTX["con"], CTX["env"], url, want, cap, min_chars, max_services)

def fetch(con, env, url, want="text", cap=6000, min_chars=200, max_services=9):
    """Read a page. Returns (text, source, error). source is 'direct', a service name, or '' when nothing worked.
    A page the site itself says does not exist (404, 410) is not retried through a service, so no allowance is spent on it."""
    if not url:
        return "", "", "no address"
    if not url.startswith("http"):
        url = "https://" + url
    st, body, err = http(url, raw=True, timeout=20, headers={"Accept": "text/html,*/*"})
    if st == 200 and body:
        t = body if want == "html" else _clean(body)
        if len(t) >= min_chars:
            return t[:cap], "direct", ""
    why = ["direct: status %s" % st if st != 200 else "direct: page has almost no text (built by scripts)"]
    if st in (404, 410) or con is None or env is None:
        return "", "", why[0]
    tried = 0
    for p in cfg()["fetch"]:
        if tried >= max_services:
            break
        key = env.get(p["env_var"])
        if not key or _is_out(con, p["name"]):
            continue
        tried += 1
        st2, t, e = _ask_fetch(p, key, url, want)
        if st2 in (401, 402, 403, 429):
            _mark_out(con, p, st2)
            continue
        if st2 == 200 and len(t) >= min_chars:
            return t[:cap], p["name"], ""
        why.append("%s: %s" % (p["name"], e or "status %s" % st2))
    return "", "", "; ".join(why)

def _ask_search(p, key, query, news, days, limit):
    k = p["kind"]
    if k == "tinyfish_search":
        q = {"query": query, "location": "IN", "language": "en"}
        if news:
            q["domain_type"] = "news"
        if days:
            q["recency_minutes"] = int(days * 1440)
        st, d, err = http("https://api.search.tinyfish.ai?" + urlencode(q), headers={"X-API-Key": key}, timeout=60)
        if st == 200 and isinstance(d, dict):
            return 200, [{"title": r.get("title") or "", "url": r.get("url") or "", "snippet": r.get("snippet") or "", "date": r.get("date") or ""} for r in (d.get("results") or [])][:limit], ""
        return st, [], err
    if k == "firecrawl_search":
        body = {"query": query, "limit": limit, "country": "IN", "sources": ["news"] if news else ["web"]}
        if days:
            body["tbs"] = "qdr:d" if days <= 1 else "qdr:w" if days <= 7 else "qdr:m"
        st, d, err = http("https://api.firecrawl.dev/v2/search", data=body, headers={"Authorization": "Bearer " + key}, timeout=90)
        if st == 200 and isinstance(d, dict):
            data = d.get("data") or {}
            rows = (data.get("news") or []) + (data.get("web") or []) if isinstance(data, dict) else (data if isinstance(data, list) else [])
            return 200, [{"title": r.get("title") or "", "url": r.get("url") or "", "snippet": r.get("description") or r.get("snippet") or "", "date": r.get("date") or ""} for r in rows if isinstance(r, dict)][:limit], ""
        return st, [], err
    return 0, [], "unknown kind " + str(k)

def search(con, env, query, news=False, days=None, limit=10):
    """Web search. Returns (results, service, error). error 'wait' = every search service is out or has no key."""
    usable, faults = 0, []
    for p in cfg()["search"]:
        key = env.get(p["env_var"])
        if not key or _is_out(con, p["name"]):
            continue
        usable += 1
        st, rows, err = _ask_search(p, key, query, news, days, limit)
        if st in (401, 402, 403, 429):
            _mark_out(con, p, st)
            usable -= 1
            continue
        if st == 200:
            return rows, p["name"], ""
        faults.append("%s: status %s %s" % (p["name"], st, str(err)[:80]))
    if faults:
        return [], "", "; ".join(faults)
    return [], "", "wait"
