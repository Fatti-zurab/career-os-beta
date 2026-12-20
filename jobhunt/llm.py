"""Model router. For each kind of work it tries the best available model first and falls back down a chain
(config/models.json). A model that has run out is skipped until its allowance returns. When the whole chain is out,
the caller gets error 'wait' and leaves the item queued, so the next run resumes from the same item."""
import datetime, json, os, re, time
from .util import http, path

_cfg = None
def cfg():
    global _cfg
    if _cfg is None:
        _cfg = json.load(open(path("config", "models.json"), encoding="utf-8"))
    return _cfg

def _now():
    return datetime.datetime.utcnow()

def _next_reset():
    """Gemini's daily allowance returns at midnight US Pacific time, about 08:00 UTC (13:30 India time)."""
    n = _now()
    r = n.replace(hour=8, minute=5, second=0, microsecond=0)
    return r if r > n else r + datetime.timedelta(days=1)

def _kv(con):
    con.execute("CREATE TABLE IF NOT EXISTS kv(k TEXT PRIMARY KEY, v TEXT)")

def _out_until(con, model_id):
    row = con.execute("SELECT v FROM kv WHERE k=?", ("model_out:" + model_id,)).fetchone()
    if not row:
        return None
    try:
        until = datetime.datetime.fromisoformat(row[0].split("|")[0])
    except Exception:
        return None
    return until if until > _now() else None

def mark_out(con, model_id, until, why):
    con.execute("INSERT OR REPLACE INTO kv VALUES(?,?)", ("model_out:" + model_id, until.isoformat(timespec="seconds") + "|" + why[:200]))
    con.commit()

def discover(con, env, force=False):
    """Return {provider: [model names]} for every provider with a key. Cached for a day."""
    _kv(con)
    today = datetime.date.today().isoformat()
    row = con.execute("SELECT v FROM kv WHERE k='models_cache'").fetchone()
    if row and not force:
        try:
            c = json.loads(row[0])
            if c.get("day") == today and c.get("keys") == sorted(p for p, v in cfg()["providers"].items() if env.get(v["env_var"])):
                return c["models"]
        except Exception:
            pass
    out = {}
    for name, p in cfg()["providers"].items():
        key = env.get(p["env_var"])
        if not key:
            continue
        if p["kind"] == "gemini":
            st, d, err = http("https://generativelanguage.googleapis.com/v1beta/models?pageSize=1000", headers={"x-goog-api-key": key}, timeout=40)
            if st == 200 and isinstance(d, dict):
                out[name] = [m["name"].split("/", 1)[-1] for m in d.get("models", []) if "generateContent" in (m.get("supportedGenerationMethods") or [])]
            else:
                out[name] = []
                print("  could not list %s models (status %s %s); using the names in config as written" % (name, st, err[:120]))
        else:
            st, d, err = http(p["base_url"].rstrip("/") + "/models", headers={"Authorization": "Bearer " + key}, timeout=40)
            out[name] = [m.get("id", "") for m in (d.get("data", []) if isinstance(d, dict) else []) if m.get("id")] if st == 200 else []
    con.execute("INSERT OR REPLACE INTO kv VALUES('models_cache', ?)", (json.dumps({"day": today, "keys": sorted(out), "models": out}),))
    con.commit()
    return out

def _resolve(entry, models):
    """Turn 'provider:pattern' into a real model name the key can reach, or None."""
    prov, pat = entry.split(":", 1)
    names = models.get(prov)
    if names is None:
        return None, prov  # no key for this provider
    if not names:
        return (pat if cfg()["providers"][prov]["kind"] == "gemini" else None), prov  # listing failed: trust config for Gemini only
    if pat in names:
        return pat, prov
    cand = [n for n in names if n.startswith(pat)] or [n for n in names if pat in n]
    cand = [n for n in cand if not re.search(r"tts|image|audio|live|embed|guard|whisper|vision-preview", n)]
    return (sorted(cand, key=len)[0] if cand else None), prov

def chain(con, env, task):
    """Usable models for a task right now, best first: list of (model_id, provider, name)."""
    models = discover(con, env)
    out, seen = [], set()
    for entry in cfg()["tasks"][task]["chain"]:
        name, prov = _resolve(entry, models)
        if not name or (prov, name) in seen:
            continue
        seen.add((prov, name))
        out.append((prov + ":" + name, prov, name))
    return out

def status(con, env):
    """For `python run.py models`: per task, each model and whether it is ready."""
    rep = {}
    for task, t in cfg()["tasks"].items():
        rows = []
        for mid, prov, name in chain(con, env, task):
            u = _out_until(con, mid + ("#search" if task == "search" else ""))
            rows.append((mid, "ready" if not u else "out until %s UTC" % u.strftime("%d %b %H:%M")))
        rep[task] = (t["what"], rows)
    return rep

def _extract_text(kind, d):
    try:
        if kind == "gemini":
            parts = d["candidates"][0]["content"]["parts"]
            return "".join(p.get("text", "") for p in parts if not p.get("thought"))
        return d["choices"][0]["message"]["content"] or ""
    except Exception:
        return ""

def _parse_json(text):
    text = re.sub(r"^```(?:json)?|```$", "", (text or "").strip(), flags=re.M).strip()
    try:
        return json.loads(text)
    except Exception:
        m = re.search(r"(\{.*\}|\[.*\])", text, re.S)
        if m:
            try:
                return json.loads(m.group(1))
            except Exception:
                return None
    return None

def _call(env, prov, name, prompt, json_mode, search, timeout):
    p = cfg()["providers"][prov]
    key = env.get(p["env_var"], "")
    if p["kind"] == "gemini":
        body = {"contents": [{"role": "user", "parts": [{"text": prompt}]}]}
        if search:
            body["tools"] = [{"google_search": {}}]
        elif json_mode:
            body["generationConfig"] = {"responseMimeType": "application/json"}
        url = "https://generativelanguage.googleapis.com/v1beta/models/%s:generateContent" % name
        st, d, err = http(url, data=body, headers={"x-goog-api-key": key}, timeout=timeout)
        if st == 400 and json_mode and not search and re.search(r"mime|json mode|response_mime|responseMimeType", err, re.I):
            body.pop("generationConfig", None)  # some models (for example Gemma) do not take JSON mode; the prompt already asks for JSON
            st, d, err = http(url, data=body, headers={"x-goog-api-key": key}, timeout=timeout)
        return st, d, err, "gemini"
    body = {"model": name, "messages": [{"role": "user", "content": prompt}]}
    st, d, err = http(p["base_url"].rstrip("/") + "/chat/completions", data=body, headers={"Authorization": "Bearer " + key}, timeout=timeout)
    return st, d, err, "openai"

def ask(con, env, task, prompt, json_mode=True, search=False, timeout=120):
    """Run one request down the task's chain.
    Returns (result, model_id, error, sources). error is '' on success, 'wait' when every model in the chain is used up
    (leave the item queued), or a description of a failure that is not about allowances."""
    _kv(con)
    usable = [c for c in chain(con, env, task)]
    if search:
        usable = [c for c in usable if c[1] == "gemini"]
    last_err = ""
    tried_any = False
    sfx = "#search" if search else ""
    for mid, prov, name in usable:
        if _out_until(con, mid + sfx):
            continue
        for attempt in range(2):
            tried_any = True
            st, d, err, kind = _call(env, prov, name, prompt, json_mode, search, timeout)
            if st == 200 and d is not None:
                text = _extract_text(kind, d)
                res = _parse_json(text) if json_mode else text
                if res is None or res == "":
                    last_err = "%s gave an unreadable answer" % mid
                    break  # try the next model for this item
                srcs = []
                try:
                    for ch in d["candidates"][0].get("groundingMetadata", {}).get("groundingChunks", []) or []:
                        t = (ch.get("web") or {}).get("title")
                        if t:
                            srcs.append(t)
                except Exception:
                    pass
                return res, mid, "", sorted(set(srcs))
            if st == 429:
                per_day = bool(re.search(r"PerDay|per day|daily|RPD", err, re.I))
                per_min = bool(re.search(r"PerMinute|per minute|RPM|TPM", err, re.I))
                if per_min and not per_day and attempt == 0:
                    time.sleep(40)
                    continue
                if per_day or prov != "gemini":
                    until = _next_reset() if prov == "gemini" else _now() + datetime.timedelta(hours=6)
                else:
                    until = _now() + datetime.timedelta(minutes=30)
                mark_out(con, mid + sfx, until, "allowance used up")
                print("  model %s is out of allowance; falling back (it returns %s UTC)" % (mid, until.strftime("%d %b %H:%M")))
                last_err = "%s: allowance used up" % mid
                break
            if st in (500, 502, 503, 504, 0):
                if attempt == 0:
                    time.sleep(8)
                    continue
                mark_out(con, mid + sfx, _now() + datetime.timedelta(minutes=15), "service unavailable")
                print("  model %s is unavailable right now (status %s); falling back" % (mid, st))
                last_err = "%s: service unavailable (status %s)" % (mid, st)
                break
            if st in (400, 403, 404):
                # this model cannot do this request with this key (not found, not allowed, or the feature is refused)
                mark_out(con, mid + sfx, _now() + datetime.timedelta(hours=12), "refused: " + err[:120])
                print("  model %s refused the request (status %s); falling back" % (mid, st))
                last_err = "%s refused: status %s %s" % (mid, st, err[:160])
                break
            last_err = "%s: status %s %s" % (mid, st, err[:160])
            break
    if not usable:
        return None, "", "no model is available for this work (no key, or no matching model on your keys)", []
    still = [m for m in usable if not _out_until(con, m[0] + sfx)]
    if not still:
        return None, "", "wait", []
    return None, "", (last_err or "no model produced an answer"), []

def wait_message(con, env, task):
    t = cfg()["tasks"][task]
    soon = None
    for mid, prov, name in chain(con, env, task):
        u = _out_until(con, mid + ("#search" if task == "search" else ""))
        if u and (soon is None or u < soon):
            soon = u
    when = (" The first one returns about %s UTC." % soon.strftime("%d %b %H:%M")) if soon else ""
    return "Every model for this work is used up.%s %s" % (when, t.get("when_empty", ""))
