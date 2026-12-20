"""Signals that make a company worth contacting: recent funding news and optional alumni founders."""
import csv, datetime, json, os, re, time
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from .util import http, to_text, path, load_settings
from . import db

FUNDING_WORDS = re.compile(r"\b(raises?|raised|secures?|secured|bags?|bagged|lands?|nets?|closes?|closed|funding|seed|pre-seed|series [a-f]|round|crore|\$\s?\d|mn\b|million)\b", re.I)

def _alumni_config():
    try:
        s = load_settings()
    except Exception:
        s = {}
    school = (s.get("alumni_school") or "").strip()
    pat = (s.get("alumni_regex") or "").strip()
    return school, (re.compile(pat, re.I) if pat else None)

_, IITR = _alumni_config()

def norm(name):
    return re.sub(r"[^a-z0-9]", "", str(name or "").lower())

def today():
    return datetime.date.today()

# ------------------------------------------------------------ funding news
def refresh_news(con, S):
    """Read funding news feeds into the news table. Returns {feed: count or error}."""
    out, cutoff = {}, today() - datetime.timedelta(days=int(S.get("funding_recent_days", 120)))
    for url in S.get("funding_feeds", []):
        st, text, err = http(url, raw=True, timeout=30, headers={"Accept": "application/rss+xml, application/xml, text/xml, */*"})
        if st != 200 or not text:
            out[url] = "failed: status %s %s" % (st, err[:60])
            continue
        try:
            root = ET.fromstring(text.encode("utf-8"))
        except Exception as e:
            out[url] = "failed: could not parse feed"
            continue
        n = 0
        for it in root.iter("item"):
            title = (it.findtext("title") or "").strip()
            link = (it.findtext("link") or "").strip()
            if not title or not link or not FUNDING_WORDS.search(title):
                continue
            try:
                d = parsedate_to_datetime(it.findtext("pubDate") or "").date()
            except Exception:
                d = today()
            if d < cutoff:
                continue
            summary = to_text(it.findtext("description") or "")[:500]
            cur = con.execute("INSERT OR IGNORE INTO news(link,source,title,summary,published) VALUES(?,?,?,?,?)",
                              (link, re.sub(r"^https?://(www\.)?", "", url).split("/")[0], title, summary, d.isoformat()))
            n += cur.rowcount
        out[url] = n
    con.commit()
    return out

EXTRACT_PROMPT = """Below are news headlines with short summaries. For each one, decide whether it reports a specific startup raising money.
Return JSON only: a list of objects {{"i": index, "is_raise": true|false, "company": "startup name exactly as written", "amount_usd_millions": number or null, "stage": "pre-seed" | "seed" | "pre-series A" | "series A" | "series B" | "series C or later" | "pre-IPO" | "debt" | "grant" | "undisclosed stage", "equity": true|false, "sector": "what they sell, 2 to 5 plain words", "city": "city if stated, else empty", "investors": "lead investors if stated, else empty", "what_they_do": "under 15 words, from the text only"}}.
Convert rupees to US dollars at {inr} rupees per dollar (1 crore = 10 million rupees). amount is null when undisclosed.
equity is false for debt-only rounds, venture debt, loans and grants.
Ignore funds, VC firms raising funds, IPOs, acquisitions, roundups and listicles (is_raise false).

{items}"""

EXCLUDED_STAGES = ("series c or later", "pre-ipo", "debt", "grant")

def _model_json(con, prompt, env, task="extract", search=False, timeout=120):
    """Returns (result, sources, error). error 'wait' means every model for this work is used up."""
    from . import llm
    res, model, err, srcs = llm.ask(con, env, task, prompt, json_mode=True, search=search, timeout=timeout)
    return res, srcs, err

def extract_funding(con, S, env):
    """Turn unprocessed headlines into funding facts on targets. Returns (count, error)."""
    rows = con.execute("SELECT * FROM news WHERE processed=0 ORDER BY published DESC LIMIT 60").fetchall()
    if not rows:
        return 0, ""
    items = "\n".join("[%d] %s -- %s" % (i, r["title"], r["summary"][:300]) for i, r in enumerate(rows))
    res, _, err = _model_json(con, EXTRACT_PROMPT.format(items=items, inr=S.get("inr_per_usd", 85)), env, task="extract")
    if not isinstance(res, list):
        return 0, err or "unexpected model output"
    n = 0
    for x in res:
        try:
            r = rows[int(x.get("i"))]
        except Exception:
            continue
        if not x.get("is_raise") or not x.get("company"):
            continue
        stage = str(x.get("stage") or x.get("round") or "").strip()
        if x.get("equity") is False or stage.lower() in EXCLUDED_STAGES:
            continue  # late-stage, debt and grants are out of scope
        x["round"] = stage
        name = str(x["company"]).strip()
        nm = norm(name)
        if len(nm) < 2:
            continue
        try:
            amt = float(x.get("amount_usd_millions")) if x.get("amount_usd_millions") is not None else None
        except Exception:
            amt = None
        t = con.execute("SELECT key, funding_date FROM targets WHERE norm=? ORDER BY (source='yc') DESC LIMIT 1", (nm,)).fetchone()
        if t:
            if not t["funding_date"] or t["funding_date"] < r["published"]:
                con.execute("UPDATE targets SET funding_usd_m=?, funding_round=?, funding_date=?, funding_url=?, funding_title=?, sector=?, city=?, investors=? WHERE key=?",
                            (amt, x.get("round") or "", r["published"], r["link"], r["title"], x.get("sector") or "", x.get("city") or "", x.get("investors") or "", t["key"]))
        else:
            con.execute("""INSERT OR IGNORE INTO targets(key,norm,name,source,one_liner,description,funding_usd_m,funding_round,funding_date,funding_url,funding_title,sector,city,investors,regions,added)
                           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        ("fn:" + nm, nm, name, "funding", x.get("what_they_do") or "", r["summary"], amt, x.get("round") or "", r["published"], r["link"], r["title"],
                         x.get("sector") or "", x.get("city") or "", x.get("investors") or "", "India" if "inc42" in r["source"] or "yourstory" in r["source"] or "entrackr" in r["source"] or "vccircle" in r["source"] or "startuptalky" in r["source"] or "indiatimes" in r["source"] else "", db.now()))
        n += 1
    con.executemany("UPDATE news SET processed=1 WHERE link=?", [(r["link"],) for r in rows])
    con.commit()
    return n, ""

# ------------------------------------------------------------ target pool
def sync_targets(con):
    """Bring YC companies and your own alumni list into the target pool."""
    for c in con.execute("SELECT * FROM yc_companies").fetchall():
        con.execute("""INSERT OR IGNORE INTO targets(key,norm,name,website,source,one_liner,description,team_size,batch,stage,regions,tags,yc_url,added)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    ("yc:" + c["slug"], norm(c["name"]), c["name"], c["website"], "yc", c["one_liner"], c["long_description"], c["team_size"], c["batch"], c["stage"],
                     (c["regions"] or "") + " " + (c["locations"] or ""), (c["tags"] or "") + " " + (c["industries"] or ""), c["yc_url"], db.now()))
    p = path("config", "alumni_companies.csv")
    school_label, _ = _alumni_config()
    if os.path.exists(p):
        with open(p, encoding="utf-8-sig", errors="replace") as f:
            for r in csv.DictReader(f):
                name = (r.get("company") or "").strip()
                if not name:
                    continue
                nm = norm(name)
                ev = "your alumni list" + ((": " + r["founder_name"].strip()) if (r.get("founder_name") or "").strip() else "") + ((" (" + r["note"].strip() + ")") if (r.get("note") or "").strip() else "")
                founders = json.dumps([{"name": r["founder_name"].strip(), "education": [school_label] if school_label else []}]) if (r.get("founder_name") or "").strip() else None
                t = con.execute("SELECT key FROM targets WHERE norm=? LIMIT 1", (nm,)).fetchone()
                if t:
                    con.execute("UPDATE targets SET iitr_alum=1, iitr_evidence=?, founders=COALESCE(founders, ?), website=COALESCE(website, ?) WHERE key=?",
                                (ev, founders, (r.get("website") or "").strip() or None, t["key"]))
                else:
                    con.execute("INSERT OR IGNORE INTO targets(key,norm,name,website,source,iitr_alum,iitr_evidence,founders,added) VALUES(?,?,?,?,?,?,?,?,?)",
                                ("al:" + nm, nm, name, (r.get("website") or "").strip() or None, "alumni_list", 1, ev, founders, db.now()))
    con.commit()

# ------------------------------------------------------------ enrichment with web search
ENRICH_PROMPT = """Use web search to find facts about this startup. Report only what sources state; use null when you cannot find something. Do not guess.

Startup: {name}
Website: {website}
What they do: {one_liner}

Return JSON only:
{{"founders": [{{"name": "", "role": "", "education": ["institution names as stated by a source"]}}],
  "last_funding": {{"amount_usd_millions": number or null, "round": "", "date": "YYYY-MM-DD or YYYY-MM or null", "investors": ""}},
  "team_size": number or null, "hq_country": "", "website": "", "is_startup": true|false}}"""

ENRICH_FROM_RESULTS = """Below are web search results and page extracts about a startup. Using ONLY this material, report facts about the startup. Use null when the material does not state something. Do not guess, and do not use anything you remember.

Startup: {name}
Website: {website}

MATERIAL
{material}

Return JSON only:""" + ENRICH_PROMPT.split("Return JSON only:", 1)[1]

SOCIAL = re.compile(r"linkedin\.com|twitter\.com|x\.com|facebook\.com|instagram\.com|youtube\.com", re.I)

def enrich_from_search(con, t, env):
    """Founders and funding from a search service plus a plain model. Returns (result or None, source links, error)."""
    from . import web
    name = t["name"]
    dom = re.sub(r"^https?://(www\.)?", "", str(t["website"] or "")).split("/")[0]
    lines, links = [], []
    for q in ('"%s" %s startup founders co-founder' % (name, dom), '"%s" startup raises funding round' % name):
        rows, svc, err = web.search(con, env, q.replace("  ", " "), limit=6)
        if err:
            if not lines:
                return None, [], err
            break
        for r in rows:
            if r["url"] and r["url"] not in links:
                links.append(r["url"])
                lines.append("- %s | %s | %s%s" % (r["title"][:140], r["snippet"][:400], r["url"], (" | " + r["date"]) if r["date"] else ""))
    if not lines:
        return None, [], "no search results"
    pages = []
    for u in [u for u in links if not SOCIAL.search(u)][:2]:
        txt, src, e = web.fetch(con, env, u, cap=2500, max_services=1)
        if txt:
            pages.append("PAGE %s\n%s" % (u, txt))
    material = "SEARCH RESULTS\n" + "\n".join(lines[:12]) + ("\n\n" + "\n\n".join(pages) if pages else "")
    res, _, err = _model_json(con, ENRICH_FROM_RESULTS.format(name=name, website=t["website"] or "unknown", material=material[:9000]), env, task="extract")
    return (res if isinstance(res, dict) else None), links[:6], err

def search_funding(con, S, env):
    """Run the daily funding searches and add matching headlines to the news table. Returns (new headlines, service, error)."""
    from . import web
    hours = int(S.get("funding_search_hours", 48))
    n, used = 0, ""
    for q in S.get("funding_search_queries", []):
        rows, svc, err = web.search(con, env, q, news=True, days=max(1, round(hours / 24)), limit=10)
        if err:
            return n, used, err
        used = svc
        for r in rows:
            if not r["url"] or not r["title"] or not FUNDING_WORDS.search(r["title"]):
                continue
            m = re.match(r"(\d{4}-\d{2}-\d{2})", str(r["date"]))
            cur = con.execute("INSERT OR IGNORE INTO news(link,source,title,summary,published) VALUES(?,?,?,?,?)",
                              (r["url"], "search: " + svc, r["title"][:300], r["snippet"][:500], m.group(1) if m else today().isoformat()))
            n += cur.rowcount
    con.commit()
    return n, used, ""

def enrich(con, t, S, env):
    """Look up founders, their education and latest funding. Returns error string ('' if fine, 'quota' to stop, 'unsupported' to stop)."""
    res, srcs, err = _model_json(con, ENRICH_PROMPT.format(name=t["name"], website=t["website"] or "unknown", one_liner=t["one_liner"] or t["funding_title"] or "unknown"),
                                 env, task="search", search=True, timeout=150)
    if res is None or not isinstance(res, dict):
        res2, srcs2, err2 = enrich_from_search(con, t, env)      # the models that can search are out: use a search service, then a plain model
        if isinstance(res2, dict):
            res, srcs, err = res2, srcs2, ""
    if res is None or not isinstance(res, dict):
        if err == "wait" or err.startswith("no model"):
            return "wait"
        con.execute("UPDATE targets SET enriched_at=? WHERE key=?", (db.now(), t["key"])); con.commit()
        return err or "no answer"
    founders = [f for f in (res.get("founders") or []) if isinstance(f, dict) and f.get("name")]
    alum = [f["name"] for f in founders if IITR and IITR.search(" ".join(str(e) for e in (f.get("education") or [])))]
    lf = res.get("last_funding") or {}
    sets, vals = ["enriched_at=?", "enrich_sources=?"], [db.now(), ", ".join(srcs)[:500]]
    if founders:
        sets.append("founders=COALESCE(founders, ?)"); vals.append(json.dumps(founders))
    if alum and not t["iitr_alum"]:
        sets += ["iitr_alum=1", "iitr_evidence=?"]; vals.append("web search: " + ", ".join(alum) + " (unverified)")
    if isinstance(res.get("team_size"), (int, float)) and not t["team_size"]:
        sets.append("team_size=?"); vals.append(int(res["team_size"]))
    if res.get("website") and not t["website"]:
        sets.append("website=?"); vals.append(str(res["website"]))
    if res.get("hq_country"):
        sets.append("country=?"); vals.append(str(res["hq_country"]))
    d = str(lf.get("date") or "")
    if re.match(r"^\d{4}-\d{2}$", d):
        d += "-15"
    if re.match(r"^\d{4}-\d{2}-\d{2}$", d) and (not t["funding_date"] or t["funding_date"] < d):
        try:
            amt = float(lf.get("amount_usd_millions")) if lf.get("amount_usd_millions") is not None else None
        except Exception:
            amt = None
        sets += ["funding_usd_m=?", "funding_round=?", "funding_date=?", "funding_title=?"]
        vals += [amt, str(lf.get("round") or ""), d, "web search (unverified): %s %s" % (lf.get("round") or "round", ("led by " + str(lf.get("investors"))) if lf.get("investors") else "")]
    vals.append(t["key"])
    con.execute("UPDATE targets SET %s WHERE key=?" % ", ".join(sets), vals)
    con.commit()
    return ""


# ------------------------------------------------------------ funding table
def write_funding_table(con, S):
    """Write output/funding_table.md: equity rounds seen in the last N days (default 7), newest first."""
    days = int(S.get("funding_window_days", 7))
    cutoff = (today() - datetime.timedelta(days=days)).isoformat()
    recent = (today() - datetime.timedelta(days=2)).isoformat()
    rows = con.execute("SELECT * FROM targets WHERE funding_date>=? ORDER BY funding_date DESC, funding_usd_m DESC", (cutoff,)).fetchall()
    L = ["# Funding radar", "", "Equity rounds reported in the last %d days. Series C and later, debt and grants are left out. Written %s." % (days, db.now()), "",
         "| Startup | Stage | Amount | Sector | City | Founders | Website | Reported | Source |", "|---|---|---|---|---|---|---|---|---|"]
    for t in rows:
        try:
            f = ", ".join(x.get("name", "") for x in json.loads(t["founders"] or "[]") if x.get("name"))
        except Exception:
            f = ""
        amt = ("$%gM" % t["funding_usd_m"]) if t["funding_usd_m"] else "undisclosed"
        cell = lambda s: str(s or "").replace("|", "/")
        L.append("| %s | %s | %s | %s | %s | %s | %s | %s%s | %s |" % (cell(t["name"]), cell(t["funding_round"]), amt, cell(t["sector"] if "sector" in t.keys() else ""),
                 cell(t["city"] if "city" in t.keys() else ""), cell(f) or "not looked up", cell(t["website"]), t["funding_date"], " (last 48h)" if t["funding_date"] >= recent else "", cell(t["funding_url"])))
    with open(path("output", "funding_table.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(L) + "\n")
    return len(rows)

# ------------------------------------------------------------ find a company's careers feed from its website
ATS_PATTERNS = (("greenhouse", re.compile(r"(?:boards|job-boards)\.greenhouse\.io/(?:embed/job_board\?for=)?([A-Za-z0-9_-]+)")),
                ("lever", re.compile(r"jobs\.lever\.co/([A-Za-z0-9_-]+)")),
                ("ashby", re.compile(r"jobs\.ashbyhq\.com/([A-Za-z0-9_.%-]+)")))

def detect_ats(con, t):
    """Look at a target's website for a link to its careers system and add that feed to the scan list. Returns 'ats/slug' or ''."""
    site = str(t["website"] or "").strip()
    if not site:
        return ""
    if not site.startswith("http"):
        site = "https://" + site
    site = site.rstrip("/")
    found = ""
    for u in (site, site + "/careers", site + "/jobs"):
        from . import web
        text, src, err = web.fetch_ctx(u, want="html", cap=600000, max_services=1)   # at most the first (free) reading service, so guesses like /jobs cost nothing
        if not text:
            continue
        for ats, pat in ATS_PATTERNS:
            m = pat.search(text)
            if m and m.group(1).lower() not in ("embed", "js", "api", "static"):
                con.execute("INSERT OR IGNORE INTO companies(ats,slug,name,source) VALUES(?,?,?,?)", (ats, m.group(1), t["name"], "detected"))
                found = "%s/%s" % (ats, m.group(1))
                break
        if found:
            break
    con.execute("INSERT OR REPLACE INTO kv VALUES(?,?)", ("ats:" + t["key"], found or "none"))
    con.commit()
    return found
