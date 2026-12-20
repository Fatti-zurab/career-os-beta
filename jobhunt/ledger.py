"""A record of every piece of work that could not be finished, why, and what would fix it.
Nothing fails silently: an item is 'waiting' (will retry by itself), 'pending' (will retry, may need you) or 'blocked' (needs you)."""
from . import db
from .util import path

def _ensure(con):
    con.execute("""CREATE TABLE IF NOT EXISTS ledger(kind TEXT, ref TEXT, title TEXT, status TEXT, attempts INTEGER DEFAULT 0,
                   reason TEXT, solution TEXT, first_seen TEXT, updated TEXT, PRIMARY KEY(kind, ref))""")

def note(con, kind, ref, title, status, reason, solution):
    """Record or update an unfinished item. status: waiting | pending | blocked."""
    _ensure(con)
    row = con.execute("SELECT attempts FROM ledger WHERE kind=? AND ref=?", (kind, str(ref))).fetchone()
    now = db.now()
    if row:
        con.execute("UPDATE ledger SET title=?, status=?, attempts=attempts+1, reason=?, solution=?, updated=? WHERE kind=? AND ref=?",
                    (title, status, str(reason)[:600], solution, now, kind, str(ref)))
    else:
        con.execute("INSERT INTO ledger VALUES(?,?,?,?,?,?,?,?,?)", (kind, str(ref), title, status, 1, str(reason)[:600], solution, now, now))
    con.commit()

def attempts(con, kind, ref):
    _ensure(con)
    row = con.execute("SELECT attempts FROM ledger WHERE kind=? AND ref=?", (kind, str(ref))).fetchone()
    return row[0] if row else 0

def status_of(con, kind, ref):
    _ensure(con)
    row = con.execute("SELECT status FROM ledger WHERE kind=? AND ref=?", (kind, str(ref))).fetchone()
    return row[0] if row else ""

def done(con, kind, ref):
    _ensure(con)
    con.execute("DELETE FROM ledger WHERE kind=? AND ref=?", (kind, str(ref)))
    con.commit()

KIND_NAME = {"draft": "Outreach email", "draft_call": "Outreach email (model call)", "email": "Founder email address", "lookup": "Founder lookup (web search)", "screen": "Reading job postings",
             "extract": "Reading funding headlines", "telegram": "Telegram message", "feed": "Funding feed", "model": "Model", "resume": "Tailored resume", "websearch": "Web search for funding news"}

def write_report(con):
    """Write output/pending.md and return (waiting, pending, blocked) counts."""
    _ensure(con)
    rows = con.execute("SELECT * FROM ledger ORDER BY CASE status WHEN 'blocked' THEN 0 WHEN 'pending' THEN 1 ELSE 2 END, kind, updated DESC").fetchall()
    counts = {"waiting": 0, "pending": 0, "blocked": 0}
    L = ["# Unfinished work", "", "Written " + db.now() + ". Items leave this list by themselves once they succeed.", "",
         "- **Blocked** needs you.", "- **Pending** will be retried; it may need you if it keeps failing.", "- **Waiting** will resume by itself, usually when a model or service allowance resets.", ""]
    cur = None
    for r in rows:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
        if r["status"] != cur:
            cur = r["status"]
            L += ["## " + cur.capitalize(), "", "| What | Item | Tries | Why it did not work | What fixes it | Last tried |", "|---|---|---|---|---|---|"]
        c = lambda s: str(s or "").replace("|", "/").replace("\n", " ")
        L.append("| %s | %s | %d | %s | %s | %s |" % (KIND_NAME.get(r["kind"], r["kind"]), c(r["title"]), r["attempts"], c(r["reason"]), c(r["solution"]), r["updated"]))
    if not rows:
        L.append("Nothing is unfinished.")
    with open(path("output", "pending.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")
    return counts["waiting"], counts["pending"], counts["blocked"]
