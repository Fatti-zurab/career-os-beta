"""Job hunt runner. Standard library only.

  python run.py seed      build the company list (once, or to refresh)
  python run.py scan      read company careers feeds + Himalayas, apply rules
  python run.py screen    have the model read the roles that passed the rules
  python run.py report    write output/report.md   (add --telegram to send a digest)
  python run.py all       scan + screen + report --telegram
  python run.py outreach  pick today's target companies, draft emails, send them to Telegram for approval
  python run.py models    show which model does each kind of work, in fallback order, and which are used up
  python run.py pending   write output/pending.md: everything unfinished, why, and what fixes it
  python run.py lookup    find founder emails for everyone in config/lookup_queue.csv -> output/lookup_results.csv (then checks them)
  python run.py verify    check every found address with Hunter's verifier -> output/verify_results.csv
  python run.py funding   read funding news and write output/funding_table.md (no emails)
  python run.py resume    build a tailored one-page resume for each role worth applying to -> output/resumes
                          (--job ID or posting link for one role, --master for the general resume, --plan FILE for a prepared plan)
  python run.py listen    keep running to record your Telegram button taps (Sent / Skip / Bad draft)
Options: --max N (limit companies or roles this run), --hot (scan only companies that have posted relevant roles)
"""
import csv, hashlib, io, json, sys, time
from concurrent.futures import ThreadPoolExecutor, as_completed
from jobhunt import db, rules, sources, screen, notify, tg, outreach, signals, contacts, llm, ledger, resume, web
from jobhunt.util import http, load_env, load_settings, path

ARGS = sys.argv[1:]
def opt(name, default=None):
    if name in ARGS:
        i = ARGS.index(name)
        return ARGS[i + 1] if i + 1 < len(ARGS) and not ARGS[i + 1].startswith("--") else True
    return default

def jid(ats, slug, native_id, url):
    return hashlib.sha1(("%s|%s|%s" % (ats, slug, native_id or url)).encode("utf-8")).hexdigest()[:16]

# ---------------------------------------------------------------- seed
def cmd_seed(con, S):
    added = 0
    print("Downloading company directory...")
    st, text, err = http(S["company_directory_csv"], raw=True, timeout=120)
    if st == 200 and text:
        rows = list(csv.DictReader(io.StringIO(text)))
        print("  rows:", len(rows), "| columns:", list(rows[0].keys()) if rows else [])
        for r in rows:
            ats = (r.get("ats_vendor") or "").strip().lower()
            slug = (r.get("board_slug") or "").strip()
            if ats in sources.FETCH and slug:
                cur = con.execute("INSERT OR IGNORE INTO companies(ats,slug,name,source) VALUES(?,?,?,?)",
                                  (ats, slug, (r.get("company_name") or slug).strip(), "directory"))
                added += cur.rowcount
    else:
        print("  FAILED to download directory: status %s %s" % (st, err))
    print("Downloading YC hiring list...")
    st, yc, err = http(S["yc_hiring_json"], timeout=120)
    if st == 200 and isinstance(yc, list):
        print("  companies:", len(yc))
        for c in yc:
            slug = (c.get("slug") or "").strip().lower()
            if not slug:
                continue
            j = lambda k: json.dumps(c.get(k) or [])
            con.execute("INSERT OR REPLACE INTO yc_companies VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (slug, c.get("name"), c.get("website"), c.get("one_liner"), c.get("long_description"),
                         c.get("team_size") if isinstance(c.get("team_size"), int) else None, c.get("batch"), c.get("stage"),
                         j("regions"), c.get("all_locations") if isinstance(c.get("all_locations"), str) else j("all_locations"),
                         j("tags"), j("industries"), c.get("url"), db.now()))
            for ats in sources.FETCH:  # guess the feed name; wrong guesses are marked missing and never retried
                cur = con.execute("INSERT OR IGNORE INTO companies(ats,slug,name,source) VALUES(?,?,?,?)", (ats, slug, c.get("name"), "yc_guess"))
                added += cur.rowcount
    else:
        print("  FAILED to download YC list: status %s %s" % (st, err))
    con.commit()
    n = con.execute("SELECT ats, COUNT(*) c FROM companies GROUP BY ats").fetchall()
    print("New company feeds added: %d | totals: %s" % (added, ", ".join("%s %d" % (r["ats"], r["c"]) for r in n)))

# ---------------------------------------------------------------- scan
def store_job(con, ats, slug, company, j, stats):
    verdict, reason, loc = rules.judge(j["title"], j["emp_type"], j["location"])
    i = jid(ats, slug, j["native_id"], j["url"])
    now = db.now()
    row = con.execute("SELECT id FROM jobs WHERE id=?", (i,)).fetchone()
    if row:
        con.execute("UPDATE jobs SET last_seen=?, closed_at=NULL WHERE id=?", (now, i))
        return verdict
    stats["new"] += 1
    stats[verdict] += 1
    # keep descriptions only for roles that may matter; saves a lot of disk
    desc = j["description"] if verdict != "reject" else ""
    con.execute("""INSERT INTO jobs(id,ats,slug,company,native_id,title,location,emp_type,pay,url,description,published,
                   first_seen,last_seen,rule_verdict,rule_reason,loc_class) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (i, ats, slug, company, j["native_id"], j["title"], j["location"], j["emp_type"], j["pay"], j["url"], desc,
                 j["published"], now, now, verdict, reason, loc))
    return verdict

def cmd_scan(con, S):
    stats = {"new": 0, "pass": 0, "maybe": 0, "reject": 0, "feeds_ok": 0, "feeds_missing": 0, "feeds_error": 0, "closed": 0}
    scan_start = db.now()
    extra = path("config", "extra_feeds.csv")
    try:
        with open(extra, encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                a, s = (row.get("ats") or "").strip().lower(), (row.get("slug") or "").strip()
                if a in sources.FETCH and s:
                    con.execute("INSERT OR IGNORE INTO companies(ats,slug,name,source) VALUES(?,?,?,?)", (a, s, (row.get("name") or s).strip(), "extra"))
        con.commit()
    except FileNotFoundError:
        pass
    where = "status IN ('new','ok','error')" + (" AND hot=1" if opt("--hot") else "")
    rows = con.execute("SELECT ats,slug,name,source FROM companies WHERE %s ORDER BY (last_checked IS NOT NULL), last_checked" % where).fetchall()
    mx = opt("--max")
    if mx and mx is not True:
        rows = rows[:int(mx)]
    print("Scanning %d company feeds with %d threads..." % (len(rows), S.get("scan_threads", 6)))

    def work(r):
        time.sleep(0.15)
        st, jobs, err = sources.FETCH[r["ats"]](r["slug"])
        return r, st, jobs, err

    done, t0 = 0, time.time()
    with ThreadPoolExecutor(max_workers=S.get("scan_threads", 6)) as ex:
        futs = [ex.submit(work, r) for r in rows]
        for f in as_completed(futs):
            try:
                r, st, jobs, err = f.result()
            except Exception as e:
                stats["feeds_error"] += 1
                continue
            done += 1
            now = db.now()
            if st == 200:
                hot = 0
                for j in jobs:
                    if not j["title"]:
                        continue
                    if store_job(con, r["ats"], r["slug"], r["name"] or r["slug"], j, stats) != "reject":
                        hot = 1
                # a full feed came back, so any role of this company not in it has been taken down
                cur = con.execute("UPDATE jobs SET closed_at=? WHERE ats=? AND slug=? AND last_seen<? AND closed_at IS NULL", (now, r["ats"], r["slug"], scan_start))
                stats["closed"] += cur.rowcount
                status = "ok" if (jobs or r["source"] != "yc_guess") else "missing"
                con.execute("UPDATE companies SET status=?, jobs_count=?, last_checked=?, last_error=NULL, hot=MAX(hot,?) WHERE ats=? AND slug=?",
                            (status, len(jobs), now, hot, r["ats"], r["slug"]))
                stats["feeds_ok" if jobs else "feeds_missing"] += 1
            elif st == 404:
                con.execute("UPDATE companies SET status='missing', last_checked=? WHERE ats=? AND slug=?", (now, r["ats"], r["slug"]))
                stats["feeds_missing"] += 1
            else:
                con.execute("UPDATE companies SET status='error', last_checked=?, last_error=? WHERE ats=? AND slug=?",
                            (now, "status %s %s" % (st, err[:150]), r["ats"], r["slug"]))
                stats["feeds_error"] += 1
            if done % 200 == 0:
                con.commit()
                print("  %d/%d feeds | new roles %d | pass %d | maybe %d | errors %d | %.0fs" %
                      (done, len(rows), stats["new"], stats["pass"], stats["maybe"], stats["feeds_error"], time.time() - t0))
    con.commit()

    if not opt("--no-himalayas"):
        print("Reading Himalayas filtered searches...")
        sources.HIMALAYAS_KEY = load_env().get("HIMALAYAS_API_KEY", "")
        for i, q in enumerate(S.get("himalayas_queries", [])):
            if i:
                time.sleep(10)   # a pause between searches keeps under Himalayas' rate limit
            n = 0
            for j, err in sources.himalayas(q):
                if j is None:
                    print("  query failed (%s): %s" % (q, err))
                    break
                n += 1
                store_job(con, "himalayas", j["slug"] or j["company"], j["company"], j, stats)
            con.commit()
            print("  %s -> %d roles read" % (q, n))

    # Greenhouse lists come without descriptions; fetch them only for roles that passed the rules
    need = con.execute("SELECT id,slug,native_id FROM jobs WHERE ats='greenhouse' AND rule_verdict IN ('pass','maybe') AND (description IS NULL OR description='')").fetchall()
    if need:
        print("Fetching %d Greenhouse descriptions..." % len(need))
        for r in need:
            d, pay = sources.greenhouse_detail(r["slug"], r["native_id"])
            con.execute("UPDATE jobs SET description=?, pay=CASE WHEN ?<>'' THEN ? ELSE pay END WHERE id=?", (d or "(description unavailable)", pay, pay, r["id"]))
            time.sleep(0.2)
        con.commit()
    summary = json.dumps(stats)
    con.execute("INSERT INTO runs VALUES(?,?,?)", (db.now(), "scan", summary))
    con.commit()
    print("Scan done:", summary)

# ---------------------------------------------------------------- screen
def cmd_screen(con, S, env):
    rejudge(con)
    fixed = 0
    for row in con.execute("SELECT id,pay,screen_json,tier FROM jobs WHERE screened_at IS NOT NULL AND pay IS NOT NULL AND pay<>''").fetchall():
        try:
            res = json.loads(row["screen_json"])
        except Exception:
            continue
        res["_pay_hint"] = screen.pay_hint(row["pay"], S.get("inr_per_usd", 85))
        tier, fit, why = screen.decide_tier(res, S)
        if tier != row["tier"]:
            con.execute("UPDATE jobs SET tier=?, tier_reason=?, notified_at=NULL WHERE id=?", (tier, why + " (pay recalculated)", row["id"]))
            fixed += 1
    con.commit()
    if fixed:
        print("Pay recalculated: %d roles changed tier." % fixed)
    cap = int(opt("--max") or S.get("screen_daily_cap", 450))
    rows = con.execute("""SELECT * FROM jobs WHERE rule_verdict IN ('pass','maybe') AND screened_at IS NULL AND closed_at IS NULL
                          ORDER BY (rule_verdict='pass') DESC, (loc_class IN ('ncr','india_remote','global_remote')) DESC, first_seen DESC LIMIT ?""", (cap,)).fetchall()
    first = (llm.chain(con, env, "screen") or [("none", "", "")])[0][0]
    print("Screening %d roles, starting with %s (about %d min)..." % (len(rows), first, len(rows) * S.get("screen_seconds_between_calls", 7) // 60 + 1))
    tiers = {"A": 0, "B": 0, "U": 0, "X": 0}
    used, waiting, failed = {}, False, 0
    for n, r in enumerate(rows, 1):
        res, err, model = screen.screen_job(con, r, S, env)
        if res is None:
            if err == "wait" or err.startswith("no model"):
                left = con.execute("SELECT COUNT(*) FROM jobs WHERE rule_verdict IN ('pass','maybe') AND screened_at IS NULL AND closed_at IS NULL").fetchone()[0]
                why = llm.wait_message(con, env, "screen") if err == "wait" else err
                ledger.note(con, "screen", "queue", "%d roles not read yet (stopped at: %s, %s)" % (left, r["title"][:50], r["company"]), "waiting", why,
                            "Nothing to do: the next run resumes from this role. To avoid the wait, add a free key for another provider in .env (see config\\models.json).")
                print("  Stopped at role %d of %d: %s" % (n, len(rows), why))
                waiting = True
                break
            failed += 1
            print("  skipped for now (%s): %s" % (r["title"][:40], err))
            if failed >= 5 and failed > n // 2:
                ledger.note(con, "screen", "queue", "Screening keeps failing", "pending", err, "Run: python run.py models  to see which models respond, and check GEMINI_API_KEY in .env.")
                print("  Stopping: most calls are failing. See output\\pending.md.")
                waiting = True
                break
            continue
        used[model] = used.get(model, 0) + 1
        res["_pay_hint"] = screen.pay_hint(r["pay"], S.get("inr_per_usd", 85))
        res["_model"] = model
        tier, fit, why = screen.decide_tier(res, S)
        tiers[tier] += 1
        con.execute("UPDATE jobs SET screened_at=?, screen_json=?, tier=?, fit=?, tier_reason=? WHERE id=?",
                    (db.now(), json.dumps(res), tier, fit, why, r["id"]))
        con.commit()
        if n % 20 == 0:
            print("  %d/%d | A %d | B %d | pay unknown %d | rejected %d" % (n, len(rows), tiers["A"], tiers["B"], tiers["U"], tiers["X"]))
        time.sleep(S.get("screen_seconds_between_calls", 7))
    if not waiting:
        ledger.done(con, "screen", "queue")
    con.execute("INSERT INTO runs VALUES(?,?,?)", (db.now(), "screen", json.dumps({"tiers": tiers, "models": used})))
    con.commit()
    print("Screen done:", tiers, "| models used:", used)

# ---------------------------------------------------------------- report
TIER_NAME = {"A": "Tier A: pay at or above $1,000/month", "B": "Tier B: second pay tier", "U": "Pay not stated"}

def cmd_report(con, S, env):
    q = lambda sql, *a: con.execute(sql, a).fetchall()
    c = lambda sql, *a: con.execute(sql, a).fetchone()[0]
    L = ["# Job scan report", "", "Generated: " + db.now(), "", "## Funnel", "",
         "| Stage | Count |", "|---|---|",
         "| Company feeds known | %d |" % c("SELECT COUNT(*) FROM companies"),
         "| Feeds with open jobs | %d |" % c("SELECT COUNT(*) FROM companies WHERE status='ok' AND jobs_count>0"),
         "| Feeds with errors | %d |" % c("SELECT COUNT(*) FROM companies WHERE status='error'"),
         "| Roles seen | %d |" % c("SELECT COUNT(*) FROM jobs"),
         "| Passed rules (strong) | %d |" % c("SELECT COUNT(*) FROM jobs WHERE rule_verdict='pass'"),
         "| Passed rules (maybe) | %d |" % c("SELECT COUNT(*) FROM jobs WHERE rule_verdict='maybe'"),
         "| Read by the model | %d |" % c("SELECT COUNT(*) FROM jobs WHERE screened_at IS NOT NULL"),
         "| Still waiting for the model | %d |" % c("SELECT COUNT(*) FROM jobs WHERE rule_verdict IN ('pass','maybe') AND screened_at IS NULL"),
         "| Tier A | %d |" % c("SELECT COUNT(*) FROM jobs WHERE tier='A'"),
         "| Tier B | %d |" % c("SELECT COUNT(*) FROM jobs WHERE tier='B'"),
         "| Pay not stated | %d |" % c("SELECT COUNT(*) FROM jobs WHERE tier='U'"),
         "| Rejected by the model | %d |" % c("SELECT COUNT(*) FROM jobs WHERE tier='X'"),
         "| Roles taken down since first seen | %d |" % c("SELECT COUNT(*) FROM jobs WHERE closed_at IS NOT NULL"), ""]
    L += ["## Roles by source", "", "| Source | Roles | Passed rules |", "|---|---|---|"]
    for r in q("SELECT ats, COUNT(*) n, SUM(rule_verdict IN ('pass','maybe')) p FROM jobs GROUP BY ats"):
        L.append("| %s | %d | %d |" % (r["ats"], r["n"], r["p"] or 0))
    L += ["", "## Why roles were rejected by the rules", "", "| Reason | Count |", "|---|---|"]
    for r in q("SELECT rule_reason, COUNT(*) n FROM jobs WHERE rule_verdict='reject' GROUP BY rule_reason ORDER BY n DESC"):
        L.append("| %s | %d |" % (r["rule_reason"], r["n"]))
    for t in ("A", "B", "U"):
        rows = q("SELECT * FROM jobs WHERE tier=? AND closed_at IS NULL ORDER BY fit DESC, first_seen DESC LIMIT 60", t)
        L += ["", "## %s (%d shown)" % (TIER_NAME[t], len(rows)), ""]
        if rows:
            L += ["| Fit | Company | Title | Location | Pay | Why | Link |", "|---|---|---|---|---|---|---|"]
        for r in rows:
            why = ""
            try:
                why = json.loads(r["screen_json"]).get("why", "")
            except Exception:
                pass
            cell = lambda s: str(s or "").replace("|", "/").replace("\n", " ")[:90]
            L.append("| %s | %s | %s | %s | %s | %s %s | %s |" % (r["fit"], cell(r["company"]), cell(r["title"]), cell(r["location"]),
                                                               cell(r["pay"]), cell(r["tier_reason"]), cell(why), r["url"]))
    rows = q("SELECT tier_reason, COUNT(*) n FROM jobs WHERE tier='X' GROUP BY tier_reason ORDER BY n DESC LIMIT 15")
    if rows:
        L += ["", "## Why the model rejected roles", "", "| Reason | Count |", "|---|---|"] + ["| %s | %d |" % (r["tier_reason"], r["n"]) for r in rows]
    rows = q("SELECT company, title, location, rule_verdict, url FROM jobs WHERE rule_verdict IN ('pass','maybe') AND screened_at IS NULL ORDER BY (rule_verdict='pass') DESC LIMIT 40")
    if rows:
        L += ["", "## Passed the rules, not yet read by the model (first 40)", "", "| Company | Title | Location | Rules | Link |", "|---|---|---|---|---|"]
        L += ["| %s | %s | %s | %s | %s |" % (r["company"], r["title"], str(r["location"])[:60], r["rule_verdict"], r["url"]) for r in rows]
    with open(path("output", "report.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")
    print("Report saved to output\\report.md")

    if opt("--telegram"):
        fresh = q("SELECT * FROM jobs WHERE tier IN ('A','B','U') AND notified_at IS NULL AND closed_at IS NULL ORDER BY (tier='A') DESC, (tier='B') DESC, fit DESC LIMIT ?", S.get("digest_max_roles", 8))
        if not fresh:
            print("No new roles to send.")
            return
        e = notify.esc
        blocks = ["<b>Job digest</b> - %d new role(s)" % len(fresh)]
        for r in fresh:
            blocks.append("<b>[%s] %s</b>\n%s\n%s\nPay: %s\nFit %s - %s\n%s" % (r["tier"], e(r["title"]), e(r["company"]), e(str(r["location"])[:80]),
                          e(r["pay"] or "not stated"), r["fit"], e(r["tier_reason"]), e(r["url"])))
        ok, err = notify.send(env, "\n\n".join(blocks))
        if ok:
            con.executemany("UPDATE jobs SET notified_at=? WHERE id=?", [(db.now(), r["id"]) for r in fresh])
            con.commit()
            print("Telegram digest sent: %d roles." % len(fresh))
        else:
            print("Telegram send failed:", err)

# ---------------------------------------------------------------- outreach
def make_links_for(S, bank, con=None):
    def links_for(row):
        full = (row["body"] or "") + "\n\n" + bank.get("signature", "")
        to = (row["notes"] or "")[3:] if str(row["notes"] or "").startswith("to:") else ""
        if to and con is not None and contacts.is_bad(con, to):
            to = ""                                            # the verifier says this mailbox does not exist: leave the recipient blank
        return [("Open in Gmail", outreach.gmail_link(S, row["subject"] or "", full, to)), ("Company page", row["yc_url"]), ("Website", row["website"] if str(row["website"] or "").startswith("http") else None)]
    return links_for

# ---------------------------------------------------------------- resumes
def _resume_report(rec, err, send, env):
    where = rec["pdf"] or rec["html"]
    print("  %s | %s -> %s%s" % (rec["company"], rec["title"], where.replace(path(), "").lstrip("\\/"), "" if rec["pdf"] else "   (no PDF: %s)" % rec["pdf_error"]))
    if rec.get("missing"):
        print("      posting asks for, resume does not show: " + ", ".join(rec["missing"]))
    if send and rec["pdf"]:
        cap = "Resume for <b>%s</b> at %s.%s%s" % (notify.esc(rec["title"]), notify.esc(rec["company"]),
              ("\nNot shown on it: " + notify.esc(", ".join(rec["missing"]))) if rec.get("missing") else "", ("\n" + rec["url"]) if rec.get("url") else "")
        ok, e = tg.send_document(env, rec["pdf"], cap)
        if not ok:
            print("      Telegram: " + e)

def cmd_resume_files(S, env):
    """Parts of the resume command that need no database: --master and --plan FILE."""
    bank = resume.load_bank()
    send = "--telegram" in ARGS
    if "--master" in ARGS:
        rec, err = resume.master(bank)
        _resume_report(rec, err, send, env)
    planfile = opt("--plan")
    if planfile and planfile is not True:
        with open(planfile, encoding="utf-8") as f:
            items = json.load(f)
        for it in (items if isinstance(items, list) else [items]):
            rec, err = resume.make(bank, it["job"], proposal=it.get("plan") or {}, by=it.get("by", "a prepared plan"))
            _resume_report(rec, err, send, env)
    print("Index: output\\resumes\\README.md")

def cmd_resume(con, S, env, auto=False):
    """Tailored resumes for roles worth applying to. Uses a model to choose lines; keyword rules when none is free."""
    from jobhunt.util import to_text
    bank, done = resume.load_bank(), resume.load_index()
    cap = int(opt("--max", S.get("resumes_per_day", 5)))
    send = "--telegram" in ARGS
    want = opt("--job")
    if want and want is not True:
        rows = con.execute("SELECT * FROM jobs WHERE id=? OR url=?", (want, want)).fetchall()
        if not rows and str(want).startswith("http"):
            st, body, err = http(want, raw=True)
            if st != 200:
                print("Could not read that posting (%s %s). Paste its text into a file and use --plan instead." % (st, err))
                return
            t = to_text(body)
            rows = [{"id": hashlib.sha1(want.encode()).hexdigest()[:16], "company": opt("--company", "Company"), "title": opt("--title", "Role"), "url": want, "description": t}]
        if not rows:
            print("No role with that id or link is in the database.")
            return
    else:
        rows = con.execute("""SELECT * FROM jobs WHERE closed_at IS NULL AND COALESCE(user_status,'') NOT IN ('rejected','skip')
                              AND (tier IN ('A','B') OR (tier='U' AND fit>=?))
                              ORDER BY (tier='A') DESC, (tier='B') DESC, fit DESC, first_seen DESC LIMIT 80""", (S.get("resume_min_fit_when_pay_unstated", 85),)).fetchall()
        # new roles first, then ones that only have a rule-based version
        rows = [r for r in rows if r["id"] not in done] + [r for r in rows if r["id"] in done and done[r["id"]].get("mode") == "keyword rules"]
        rows = rows[:cap]
    if not rows:
        print("Resumes: nothing new to build.")
        return
    print("Resumes: building %d" % len(rows))
    waiting = False
    for r in rows:
        job = {"id": r["id"], "company": r["company"], "title": r["title"], "url": r["url"], "text": to_text(r["description"])}
        had = done.get(r["id"])
        if waiting:                                  # the model chain is used up: do not ask again this run
            if had:
                continue
            rec, err = resume.make(bank, job)
        else:
            rec, err = resume.make(bank, job, con, env)
        if err:
            waiting = waiting or err == "wait"
            ledger.note(con, "resume", r["id"], "%s | %s" % (r["company"], r["title"]), "waiting" if err == "wait" else "pending", err if err != "wait" else llm.wait_message(con, env, "resume"),
                        "A version chosen by keyword rules is in output\\resumes and is safe to send. It is redone automatically when a model is free.")
        else:
            ledger.done(con, "resume", r["id"])
        _resume_report(rec, err, send and not had, env)
    print("Index: output\\resumes\\README.md")


def funding_search(con, S, env):
    """Daily web searches for funding news, on top of the feeds. Skipped quietly when no search service has a key."""
    n, svc, err = signals.search_funding(con, S, env)
    if err == "wait":
        if any(st == "used up for now" for ch, nm, st in web.status(con, env) if ch == "search"):
            ledger.note(con, "websearch", "queue", "Daily funding searches", "waiting", "Every search service with a key is used up for now.", "Runs again by itself after the daily reset. The news feeds still cover most rounds.")
        return
    if err:
        ledger.note(con, "websearch", "queue", "Daily funding searches", "pending", err, "Retried on the next run. The news feeds still cover most rounds.")
    else:
        ledger.done(con, "websearch", "queue")
    print("  funding web search (%s) -> %d new headlines%s" % (svc or "none", n, (" (" + err + ")") if err else ""))

def cmd_outreach(con, S, env):
    bank = outreach.load_bank()
    links_for = make_links_for(S, bank, con)
    tg.poll_once(con, env, links_for)
    facts_text = " ".join(f["text"] for f in bank["facts"]) + " " + bank.get("availability", "")
    want = int(opt("--max") or S.get("outreach_per_day", 10))
    budget = int(S.get("outreach_model_calls_per_day", 18))
    e = notify.esc

    def card(row, c=None, n=0, why=None, extra="", todo=""):
        text = ("<b>Outreach%s: %s</b>\n%s%s\n\n<b>Subject:</b> %s\n\n%s\n\n%s\n\n<i>%s</i>") % (
            (" %d" % n) if n else "", e(row["company"]), ("<i>Picked because: %s</i>" % e(row["score_why"])) if row["score_why"] else "", extra,
            e(row["subject"]), e(row["body"]), e(bank.get("signature", "")), todo or "Confirm the founder and address before sending.")
        return tg.send_card(env, text, tg.outreach_keyboard(row["id"], links_for(row)))

    # 0. resume: drafts that were written but never reached Telegram
    for row in con.execute("SELECT * FROM outreach WHERE status='drafted' AND tg_message_id IS NULL").fetchall():
        mid, err = card(row)
        if mid:
            con.execute("UPDATE outreach SET tg_message_id=? WHERE id=?", (mid, row["id"])); con.commit()
            ledger.done(con, "telegram", row["yc_slug"])
            print("  resent to Telegram: %s" % row["company"])
        else:
            ledger.note(con, "telegram", row["yc_slug"], row["company"], "pending", err, "Check TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in .env. The draft is safe in output\\outreach_log.md and will be resent next run.")

    # 1. signals: funding news and your alumni list
    signals.sync_targets(con)
    for u, v in signals.refresh_news(con, S).items():
        print("  feed %s -> %s" % (u, ("%d new funding headlines" % v) if isinstance(v, int) else v))
        if isinstance(v, int):
            ledger.done(con, "feed", u)
        else:
            ledger.note(con, "feed", u, u, "pending", v, "If this keeps failing, remove the feed from funding_feeds in config\\settings.json.")
    funding_search(con, S, env)
    n, err = signals.extract_funding(con, S, env)
    print("  funding rounds recognised: %d %s" % (n, ("(" + err + ")") if err else ""))
    if err:
        ledger.note(con, "extract", "queue", "Funding headlines not read yet", "waiting" if err in ("wait",) else "pending",
                    llm.wait_message(con, env, "extract") if err == "wait" else err, "Headlines stay queued and are read on the next run.")
    else:
        ledger.done(con, "extract", "queue")
    if con.execute("SELECT COUNT(*) FROM targets").fetchone()[0] == 0:
        print("No target companies yet. Run: python run.py seed")
        return
    print("  funding table: %d rounds in the window -> output\\funding_table.md" % signals.write_funding_table(con, S))

    def pool():
        rows = con.execute("""SELECT * FROM targets WHERE key NOT IN (SELECT yc_slug FROM outreach WHERE status<>'pending')
                              AND key NOT IN (SELECT 'yc:' || yc_slug FROM outreach WHERE status<>'pending')""").fetchall()
        b_keys, b_ids = outreach.contacted(None)   # companies plan B has already drafted for: never draft them twice
        a_ids = {outreach.company_id(x[0]) for x in con.execute("SELECT company FROM outreach WHERE status<>'pending'")}
        rows = [t for t in rows if t["key"] not in b_keys and outreach.company_id(t["name"]) not in (b_ids | a_ids)]
        retry = {x[0] for x in con.execute("SELECT yc_slug FROM outreach WHERE status='pending'")}
        # companies whose draft is pending are retried first, then the rest by score
        return sorted(((outreach.score_target(t, S), t) for t in rows), key=lambda x: (x[1]["key"] not in retry, -x[0][0]))

    # 2. look up founders and funding for the best-looking companies (web search)
    k, done = int(S.get("enrich_per_day", 25)), 0
    if not opt("--no-enrich"):
        stopped = False
        for (score, why), t in pool():
            if done >= k:
                break
            if t["enriched_at"]:
                continue
            err = signals.enrich(con, t, S, env)
            print("    lookup %s -> %s" % (t["name"], err or "ok"))
            if err == "wait":
                ledger.note(con, "lookup", "queue", "Founder lookups stopped at %s" % t["name"], "waiting", llm.wait_message(con, env, "search"),
                            "Resumes from this company on the next run. Plan B also does this step with Claude.")
                stopped = True
                break
            done += 1
            time.sleep(4)
        if not stopped:
            ledger.done(con, "lookup", "queue")
        print("  founder and funding lookups done: %d" % done)

    # 2b. add the careers feeds of the best targets to the daily scan
    added = 0
    for (score, why), t in pool()[:15]:
        if con.execute("SELECT 1 FROM kv WHERE k=?", ("ats:" + t["key"],)).fetchone():
            continue
        if signals.detect_ats(con, t):
            added += 1
    if added:
        print("  careers feeds added to the scan list: %d" % added)

    # 3. draft for the top of the re-ranked pool (pending retries first)
    scored = pool()
    print("Target pool: %d companies. Drafting up to %d emails (model calls allowed this run: %d)..." % (len(scored), want, budget))
    made, calls, waiting = 0, 0, False
    for (score, why), c in scored:
        if made >= want or calls >= budget:
            break
        print("    drafting for %s (score %.1f)..." % (c["name"], score))
        res = outreach.research(c)
        def record(status, d=None, notes=""):
            d = d or {}
            con.execute("DELETE FROM outreach WHERE yc_slug=? AND status='pending'", (c["key"],))
            cur = con.execute("""INSERT OR IGNORE INTO outreach(yc_slug,company,website,yc_url,score,score_why,research,subject,body,idea,facts_used,gate_notes,status,created)
                                 VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                              (c["key"], c["name"], c["website"], c["yc_url"] or c["funding_url"], score, ", ".join(why), res[:6000], d.get("subject"), d.get("body"),
                               d.get("idea"), json.dumps(d.get("facts_used") or []), notes, status, db.now()))
            con.commit()
            return cur.lastrowid
        if len(res) < 150:
            record("failed", notes="not enough public information")
            ledger.note(con, "draft", c["key"], c["name"], "blocked", "Not enough public information to say anything specific (no description, and the website gave no readable text).",
                        "Open %s yourself. If it is worth writing to, add one line about it to config\\company_notes.csv (company,note) and run outreach again; otherwise ignore it." % (c["website"] or "the company"))
            continue
        check_text = res + " " + outreach.hooks(c)
        d, err, model = outreach.write_draft(con, c, res, bank, S, env); calls += 1
        if d is None:
            if err == "wait" or err.startswith("no model"):
                why_wait = llm.wait_message(con, env, "write") if err == "wait" else err
                ledger.note(con, "draft", "queue", "Drafting stopped at %s (%d written this run)" % (c["name"], made), "waiting", why_wait,
                            "Resumes from this company on the next run. To avoid the wait, add a free key for another provider in .env (see config\\models.json).")
                print("  Stopped: %s" % why_wait)
                waiting = True
                break
            print("      model call failed: %s" % err)
            ledger.note(con, "draft_call", c["key"], c["name"], "pending", err, "Retried on the next run with the next model in the chain.")
            continue
        if not d.get("usable", True):
            record("failed", notes="model: " + str(d.get("why_not", ""))[:200])
            ledger.note(con, "draft", c["key"], c["name"], "blocked", "The writing model judged it unsuitable: " + str(d.get("why_not", ""))[:300],
                        "Skip it, or write this one by hand if you disagree.")
            print("      skipped by the model: %s" % str(d.get("why_not", ""))[:120])
            continue
        problems = outreach.check_draft(d, check_text, facts_text, S.get("outreach_max_words", 95))
        if problems and calls < budget:
            d2, err, model2 = outreach.write_draft(con, c, res, bank, S, env, feedback="; ".join(problems)); calls += 1
            if isinstance(d2, dict) and d2.get("usable", True):
                d, model = d2, model2
                problems = outreach.check_draft(d, check_text, facts_text, S.get("outreach_max_words", 95))
        if problems:
            tries = ledger.attempts(con, "draft", c["key"]) + 1
            final = tries >= 3
            record("failed" if final else "pending", d, "failed checks: " + "; ".join(problems))
            ledger.note(con, "draft", c["key"], c["name"], "blocked" if final else "pending", "Draft failed the quality checks (%s, try %d of 3): %s" % (model, tries, "; ".join(problems)),
                        ("Three tries failed. The last draft is in output\\outreach_log.md; edit it by hand or skip the company." if final else "Retried first on the next run."))
            print("      draft held back (%s)" % "; ".join(problems)[:100])
            continue
        ledger.done(con, "draft", c["key"]); ledger.done(con, "draft_call", c["key"])
        rid = record("drafted", d, "written by " + model)
        made += 1
        row = con.execute("SELECT * FROM outreach WHERE id=?", (rid,)).fetchone()
        extra = ""
        if c["funding_date"]:
            extra += "\n<b>Funding:</b> %s%s" % (e(outreach.funding_line(c)), (" - " + e(c["funding_url"])) if c["funding_url"] else " (from web search, check it)")
        if c["iitr_alum"]:
            extra += "\n<b>Alumni link:</b> %s. Check it before you mention it." % e(c["iitr_evidence"])
        first = outreach.founder_first_name(c)
        try:
            full = str(json.loads(c["founders"] or "[]")[0].get("name", "")).strip()
        except Exception:
            full = ""
        if full and c["website"]:
            to_addr, prov, conf = contacts.find_email(con, env, full, c["website"], c["name"])
            if to_addr:
                con.execute("UPDATE outreach SET notes=? WHERE id=?", ("to:" + to_addr, rid)); con.commit()
                row = con.execute("SELECT * FROM outreach WHERE id=?", (rid,)).fetchone()
                extra += "\n<b>To:</b> %s (found by %s%s; confirm before sending)" % (e(to_addr), e(prov), (", score " + e(conf)) if conf else "")
            else:
                extra += "\n<b>To:</b> not found yet (%s)" % e(prov[:120])
        else:
            ledger.note(con, "email", c["name"], "%s (founder name unknown)" % c["name"], "pending", "No founder name is known yet, so no address can be looked up.",
                        "Open the company page, find the founder, and add a line to config\\lookup_queue.csv (name,website,company).")
        todo = ("Confirm the founder name %s, then check the address in Gmail." % e(first)) if first else "Find the founder, then add the name and address in Gmail."
        mid, err = card(row, c, made, why, extra, todo)
        if mid:
            con.execute("UPDATE outreach SET tg_message_id=? WHERE id=?", (mid, rid)); con.commit()
            print("  %d. %s -> sent to Telegram (written by %s)" % (made, c["name"], model))
        else:
            ledger.note(con, "telegram", c["key"], c["name"], "pending", err, "Check TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in .env. The draft is saved and will be resent next run.")
            print("  %d. %s -> drafted, but Telegram send failed: %s" % (made, c["name"], err))
    if not waiting:
        ledger.done(con, "draft", "queue")
    con.execute("INSERT INTO runs VALUES(?,?,?)", (db.now(), "outreach", json.dumps({"drafted": made, "model_calls": calls, "lookups": done})))
    con.commit()
    st = con.execute("SELECT status, COUNT(*) n FROM outreach GROUP BY status").fetchall()
    print("Outreach done: %d new drafts, %d writing calls. Totals: %s" % (made, calls, ", ".join("%s %d" % (x["status"], x["n"]) for x in st)))
    with open(path("output", "outreach_log.md"), "w", encoding="utf-8") as f:
        f.write("# Outreach log\n\n| Date | Company | Status | Why picked | Subject | Idea | Notes |\n|---|---|---|---|---|---|---|\n")
        for x in con.execute("SELECT * FROM outreach ORDER BY id DESC"):
            f.write("| %s | %s | %s | %s | %s | %s | %s |\n" % (str(x["created"])[:10], x["company"], x["status"], (x["score_why"] or "").replace("|", "/"), x["subject"] or "", x["idea"] or "", (x["gate_notes"] or "").replace("|", "/")))
    with open(path("output", "targets_top.md"), "w", encoding="utf-8") as f:
        f.write("# Top 60 target companies still in the pool\n\n| Score | Company | Source | Why | Funding | Alumni link | Website |\n|---|---|---|---|---|---|---|\n")
        for (score, why), t in pool()[:60]:
            f.write("| %.1f | %s | %s | %s | %s | %s | %s |\n" % (score, t["name"], t["source"], ", ".join(why).replace("|", "/"), outreach.funding_line(t), (t["iitr_evidence"] or "").replace("|", "/"), t["website"] or ""))

def finish(con, env, tell=False):
    """Write output/pending.md and auto-refresh plan_b/pages/index.html after commands."""
    w, p_, b = ledger.write_report(con)
    print("Unfinished work: %d waiting, %d pending, %d blocked -> output\\pending.md" % (w, p_, b))
    try:
        import subprocess
        r = subprocess.run([sys.executable, path("plan_b", "refresh_board.py")], cwd=path(), capture_output=True, text=True, timeout=60)
        if r.stdout.strip():
            print(r.stdout.strip())
    except Exception as ex:
        print("Board auto-refresh skipped: %s" % ex)
    if tell and (p_ or b):
        rows = con.execute("SELECT kind,title,reason,solution FROM ledger WHERE status IN ('blocked','pending') ORDER BY status LIMIT 8").fetchall()
        msg = "<b>Unfinished work</b>: %d blocked, %d pending, %d waiting\n\n" % (b, p_, w) + "\n\n".join(
            "<b>%s</b>: %s\nWhy: %s\nFix: %s" % (notify.esc(ledger.KIND_NAME.get(x["kind"], x["kind"])), notify.esc(x["title"]), notify.esc(x["reason"][:200]), notify.esc(x["solution"][:250])) for x in rows)
        notify.send(env, msg)

def cmd_models(con, S, env):
    llm.discover(con, env, force=True)
    for task, (what, rows) in llm.status(con, env).items():
        print("%s (%s):" % (what, task))
        if not rows:
            print("    no model available")
        for i, (mid, state) in enumerate(rows, 1):
            print("    %d. %-42s %s" % (i, mid, state))
    for name, state in contacts.status(con, env):
        print("lookup service %-16s %s" % (name, state))
    for chain, name, state in web.status(con, env):
        print("%-22s %-18s %s" % ("page reader" if chain == "fetch" else "web search", name, state))

def cmd_lookup(con, S, env):
    """Work through config/lookup_queue.csv (name, website, company) and write every known contact to output/lookup_results.csv."""
    for name, state in contacts.status(con, env):
        print("  lookup service %s: %s" % (name, state))
    q = path("config", "lookup_queue.csv")
    found = missed = 0
    try:
        rows = list(csv.DictReader(open(q, encoding="utf-8-sig")))
    except FileNotFoundError:
        rows = []
    for r in rows:
        name, site = (r.get("name") or "").strip(), (r.get("website") or "").strip()
        if not name or not site:
            continue
        email, prov, conf = contacts.find_email(con, env, name, site, (r.get("company") or "").strip())
        if email:
            found += 1
            print("    %s at %s -> %s (%s %s)" % (name, contacts.domain_of(site), email, prov, conf))
        else:
            missed += 1
            print("    %s at %s -> not found (%s)" % (name, contacts.domain_of(site), prov))
    with open(path("output", "lookup_results.csv"), "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f); w.writerow(["company", "name", "domain", "email", "service", "confidence", "found_at"])
        for c in con.execute("SELECT target,name,domain,email,provider,confidence,found_at FROM contacts ORDER BY found_at DESC"):
            w.writerow(list(c))
    print("Lookup done: %d found, %d not found. Results in output\\lookup_results.csv" % (found, missed))

def cmd_verify(con, S, env):
    """Check every found founder address with Hunter's Email Verifier and write output/verify_results.csv."""
    extra = [a.strip().lower() for a in ARGS[1:] if "@" in a]     # python run.py verify a@x.com b@x.com checks guesses too
    res = contacts.verify_all(con, env, extra=extra)
    for a in extra:
        st, rs, sc = res.get(a, ("not checked", "", ""))
        print("    guess %-36s %s %s" % (a, st, ("(" + rs + ")") if rs else ""))
    rows = con.execute("SELECT target, name, email, provider, confidence FROM contacts WHERE email LIKE '%@%' ORDER BY found_at DESC").fetchall()
    n = {}
    with open(path("output", "verify_results.csv"), "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f); w.writerow(["company", "name", "email", "found_by", "finder_confidence", "status", "result", "verifier_score", "meaning"])
        for t in rows:
            st, rs, sc = res.get(t[2].strip().lower(), ("not checked", "", ""))
            n[st] = n.get(st, 0) + 1
            w.writerow(list(t) + [st, rs, sc, contacts.VERIFY_NOTE.get(st, "")])
            print("    %-28s %-32s %s %s" % (t[0], t[2], st, ("(" + rs + ")") if rs else ""))
    print("Verify done: %s. Results in output\\verify_results.csv" % ", ".join("%d %s" % (v, k) for k, v in sorted(n.items())))

def cmd_listen(con, S, env):
    tg.listen(con, env, make_links_for(S, outreach.load_bank(), con))

class Tee(object):
    """Copy everything printed to output/run_log.txt so problems can be read later."""
    def __init__(self, stream, f):
        self.stream, self.f = stream, f
    def write(self, s):
        try:
            self.stream.write(s)
        except Exception:
            pass
        try:
            self.f.write(s); self.f.flush()
        except Exception:
            pass
    def flush(self):
        try:
            self.stream.flush()
        except Exception:
            pass

def rejudge(con):
    """Re-apply the current rules to roles that passed earlier and are not yet read by the model."""
    changed = 0
    for r in con.execute("SELECT id,title,emp_type,location FROM jobs WHERE rule_verdict IN ('pass','maybe') AND screened_at IS NULL").fetchall():
        v, reason, loc = rules.judge(r["title"], r["emp_type"], r["location"])
        con.execute("UPDATE jobs SET rule_verdict=?, rule_reason=?, loc_class=? WHERE id=?", (v, reason, loc, r["id"]))
        changed += v == "reject"
    con.commit()
    if changed:
        print("Rules update: %d earlier survivors are now rejected." % changed)

def main():
    if not ARGS or ARGS[0] not in ("seed", "scan", "screen", "report", "all", "outreach", "listen", "funding", "lookup", "models", "pending", "resume", "verify"):
        print(__doc__)
        return
    import os, traceback
    os.makedirs(path("output"), exist_ok=True)
    logf = open(path("output", "run_log.txt"), "a", encoding="utf-8", errors="replace")
    sys.stdout = Tee(sys.stdout, logf)
    print("\n===== %s  python run.py %s =====" % (db.now(), " ".join(ARGS)))
    try:
        _main()
    except KeyboardInterrupt:
        print("Stopped by you.")
    except Exception:
        print("CRASHED:\n" + traceback.format_exc())
        raise

def _main():
    if ARGS[0] == "resume" and ("--master" in ARGS or "--plan" in ARGS):
        cmd_resume_files(load_settings(), load_env())
        try:
            import subprocess
            r = subprocess.run([sys.executable, path("plan_b", "refresh_board.py")], cwd=path(), capture_output=True, text=True, timeout=60)
            if r.stdout.strip():
                print(r.stdout.strip())
        except Exception:
            pass
        return
    S, env, con = load_settings(), load_env(), db.connect()
    web.CTX.update(con=con, env=env)
    cmd = ARGS[0]
    if cmd == "seed":
        cmd_seed(con, S)
    if cmd in ("scan", "all"):
        if con.execute("SELECT COUNT(*) FROM companies").fetchone()[0] == 0:
            cmd_seed(con, S)
        cmd_scan(con, S)
    if cmd in ("screen", "all"):
        if S.get("screen_by", "plan_a") == "plan_b" and cmd == "all":
            rejudge(con)
            print("Screening: done by Claude in plan B (12:12), not by Gemini here. Set \"screen_by\": \"plan_a\" in config\\settings.json to switch back.")
        else:
            cmd_screen(con, S, env)
    if cmd in ("report", "all"):
        if cmd == "all" and "--telegram" not in ARGS:
            ARGS.append("--telegram")
        cmd_report(con, S, env)
    if cmd in ("resume", "all"):
        cmd_resume(con, S, env)
    if cmd == "outreach":
        cmd_outreach(con, S, env)
    if cmd == "listen":
        cmd_listen(con, S, env)
    if cmd == "models":
        cmd_models(con, S, env)
    if cmd == "lookup":
        cmd_lookup(con, S, env)
    if cmd in ("lookup", "verify"):
        cmd_verify(con, S, env)
    if cmd == "funding":
        signals.sync_targets(con)
        for u, v in signals.refresh_news(con, S).items():
            print("  feed %s -> %s" % (u, ("%d new funding headlines" % v) if isinstance(v, int) else v))
        funding_search(con, S, env)
        n, err = signals.extract_funding(con, S, env)
        print("  funding rounds recognised: %d %s" % (n, ("(" + err + ")") if err else ""))
        print("  funding table: %d rounds -> output\\funding_table.md" % signals.write_funding_table(con, S))
    if cmd not in ("listen", "models"):
        finish(con, env, tell=cmd in ("outreach", "all"))

if __name__ == "__main__":
    main()
