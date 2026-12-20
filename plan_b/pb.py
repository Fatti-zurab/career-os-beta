"""Plan B helper. Reads plan A's scan database (read-only) and keeps plan B's own records in this folder.
Run from the project folder inside Claude's shell:  python3 plan_b/pb.py <command>

  roles [N]              write up to N unread roles to plan_b/work/roles_*.json in batches of 15 (default N=60)
  record-roles FILE      save verdicts: a JSON list of {id, verdict: apply|maybe|reject, fit, pay_usd_month, reason}
  targets [N]            write the N best outreach targets to plan_b/work/targets.json (default 12)
  record-outreach FILE   save outreach results: JSON list of {key, company, status, subject, body, founder, sources, notes}
  summary                print counts and the current shortlist
"""
import json, os, sqlite3, sys, datetime
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
from jobhunt import rules, outreach
from jobhunt.util import load_settings

def con():
    c = sqlite3.connect("file:%s?mode=ro&immutable=1" % os.path.join(ROOT, "data", "jobhunt.db"), uri=True, timeout=60)
    c.row_factory = sqlite3.Row
    return c

def load(name):
    p = os.path.join(HERE, name)
    out = []
    if os.path.exists(p):
        for line in open(p, encoding="utf-8"):
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out

def append(name, rows):
    with open(os.path.join(HERE, name), "a", encoding="utf-8") as f:
        for r in rows:
            r["recorded"] = datetime.datetime.now().isoformat(timespec="seconds")
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

def cmd_roles(n):
    done = {r["id"] for r in load("screened.jsonl")}
    rows = con().execute("""SELECT id,company,title,location,emp_type,pay,url,description,loc_class,first_seen FROM jobs
                            WHERE rule_verdict IN ('pass','maybe') ORDER BY (rule_verdict='pass') DESC, first_seen DESC""").fetchall()
    try:
        closed = {x[0] for x in con().execute("SELECT id FROM jobs WHERE closed_at IS NOT NULL")}
    except Exception:
        closed = set()
    picked = []
    for r in rows:
        if r["id"] in closed:
            continue
        if r["id"] in done or rules.judge(r["title"], r["emp_type"], r["location"])[0] == "reject":
            continue
        d = " ".join((r["description"] or "").split())
        picked.append({"id": r["id"], "company": r["company"], "title": r["title"], "location": " ".join((r["location"] or "").split())[:160],
                       "type": r["emp_type"], "listed_pay": r["pay"], "url": r["url"], "description": d[:4500]})
        if len(picked) >= n:
            break
    work = os.path.join(HERE, "work")
    os.makedirs(work, exist_ok=True)
    for f in os.listdir(work):
        if f.startswith("roles_"):
            os.remove(os.path.join(work, f)) if False else open(os.path.join(work, f), "w").write("[]")
    files = []
    for i in range(0, len(picked), 15):
        p = os.path.join(work, "roles_%02d.json" % (i // 15 + 1))
        json.dump(picked[i:i + 15], open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        files.append(p)
    print("unread roles written: %d in %d file(s)" % (len(picked), len(files)))
    for p in files:
        print(" ", p)

def cmd_targets(n):
    S = load_settings()
    c = con()
    done, done_ids = outreach.contacted(c)    # both plans: plan A's database and this folder's outreach.jsonl
    rows = c.execute("SELECT * FROM targets").fetchall()
    scored = sorted(((outreach.score_target(t, S), t) for t in rows if t["key"] not in done and outreach.company_id(t["name"]) not in done_ids), key=lambda x: -x[0][0])[:n]
    out = []
    for (score, why), t in scored:
        out.append({"key": t["key"], "company": t["name"], "website": t["website"], "one_liner": t["one_liner"],
                    "description": (t["description"] or "")[:1500], "team_size": t["team_size"], "yc_batch": t["batch"], "yc_url": t["yc_url"],
                    "regions": (t["regions"] or "")[:200], "funding": outreach.funding_line(t), "funding_url": t["funding_url"],
                    "iitr_note": t["iitr_evidence"], "score": score, "why_ranked": why})
    os.makedirs(os.path.join(HERE, "work"), exist_ok=True)
    p = os.path.join(HERE, "work", "targets.json")
    json.dump(out, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("targets written: %d -> %s" % (len(out), p))

def cmd_contacted():
    """Every company either plan has already drafted for. Plan B skips all of these, whatever source the company came from."""
    keys, ids = outreach.contacted(con())
    print("already contacted (%d): %s" % (len(ids), ", ".join(sorted(ids))))

def cmd_summary():
    s, o = load("screened.jsonl"), load("outreach.jsonl")
    print("roles read by plan B: %d | apply %d | maybe %d | reject %d" % (len(s), sum(r.get("verdict") == "apply" for r in s),
          sum(r.get("verdict") == "maybe" for r in s), sum(r.get("verdict") == "reject" for r in s)))
    print("outreach records: %d | drafted %d" % (len(o), sum(r.get("status") == "drafted" for r in o)))
    ids = {r["id"]: r for r in s if r.get("verdict") in ("apply", "maybe")}
    if ids:
        c = con()
        for i, r in sorted(ids.items(), key=lambda x: -(x[1].get("fit") or 0))[:40]:
            j = c.execute("SELECT company,title,url FROM jobs WHERE id=?", (i,)).fetchone()
            if j:
                print("%s | fit %s | %s | %s | %s | %s" % (r["verdict"], r.get("fit"), j["company"], j["title"][:60], r.get("reason", "")[:80], j["url"]))

if __name__ == "__main__":
    a = sys.argv[1:]
    if not a:
        print(__doc__)
    elif a[0] == "roles":
        cmd_roles(int(a[1]) if len(a) > 1 else 60)
    elif a[0] == "targets":
        cmd_targets(int(a[1]) if len(a) > 1 else 12)
    elif a[0] == "record-roles":
        rows = json.load(open(a[1], encoding="utf-8"))
        try:  # keep company, title and link with each verdict (the board needs them); the database is opened read-only
            import sqlite3
            _db = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "jobhunt.db").replace("\\", "/")
            _c = sqlite3.connect("file:%s?mode=ro&immutable=1" % _db, uri=True, timeout=30)
            for _r in rows:
                if not (_r.get("company") and _r.get("title") and _r.get("url")):
                    _j = _c.execute("SELECT company, title, url FROM jobs WHERE id=?", (_r.get("id"),)).fetchone()
                    if _j:
                        _r.setdefault("company", _j[0]); _r.setdefault("title", _j[1]); _r.setdefault("url", _j[2])
                        _r["company"] = _r["company"] or _j[0]; _r["title"] = _r["title"] or _j[1]; _r["url"] = _r["url"] or _j[2]
        except Exception as _e:
            print("could not add company names: %s" % _e)
        append("screened.jsonl", rows); print("saved %d role verdicts" % len(rows))
        try:
            import subprocess
            subprocess.run([sys.executable, os.path.join(HERE, "refresh_board.py")], cwd=ROOT, timeout=60)
        except Exception:
            pass
    elif a[0] == "record-outreach":
        rows = json.load(open(a[1], encoding="utf-8")); append("outreach.jsonl", rows); print("saved %d outreach records" % len(rows))
        try:
            import subprocess
            subprocess.run([sys.executable, os.path.join(HERE, "refresh_board.py")], cwd=ROOT, timeout=60)
        except Exception:
            pass
    elif a[0] == "contacted":
        cmd_contacted()
    elif a[0] == "summary":
        cmd_summary()
    else:
        print(__doc__)
