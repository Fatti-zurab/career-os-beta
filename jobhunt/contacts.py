"""Founder email lookup with a fallback chain. Providers are described in config/lookup_providers.json and tried in order;
a provider is skipped when its key is missing from .env or when it has run out for the month."""
import json, os, re, datetime
from .util import http, path
from . import db

def providers():
    p = path("config", "lookup_providers.json")
    if not os.path.exists(p):
        return []
    return [x for x in json.load(open(p, encoding="utf-8")) if x.get("finder", {}).get("verified")]

def _dig(d, dotted):
    for part in [x for x in str(dotted or "").split(".") if x]:
        if isinstance(d, list):
            try:
                d = d[int(part)]
            except Exception:
                return None
        elif isinstance(d, dict):
            d = d.get(part)
        else:
            return None
    return d

def domain_of(website):
    d = re.sub(r"^https?://", "", str(website or "").strip().lower()).split("/")[0]
    return re.sub(r"^www\.", "", d)

def _ensure(con):
    con.execute("CREATE TABLE IF NOT EXISTS contacts(target TEXT, name TEXT, domain TEXT, email TEXT, provider TEXT, confidence TEXT, found_at TEXT, PRIMARY KEY(name, domain))")

def status(con, env):
    """List of (provider, state) so the run log shows which services are usable."""
    _ensure(con)
    month = datetime.date.today().strftime("%Y-%m")
    out = []
    for p in providers():
        if p.get("disabled"):
            out.append((p["name"], "switched off: " + p["disabled"]))
        elif not env.get(p["env_var"]):
            out.append((p["name"], "no key in .env (%s)" % p["env_var"]))
        elif con.execute("SELECT 1 FROM kv WHERE k=? AND v=?", ("lookup_out:" + p["name"], month)).fetchone():
            out.append((p["name"], "used up for %s" % month))
        else:
            out.append((p["name"], "ready"))
    return out

MANUAL_FIX = ("Try, in this order: the founder's own site, GitHub or X bio; the company's shared inbox or contact form; a LinkedIn message. "
              "If you find the address, add it to config\\known_emails.csv (name,website,email) and it will be used from then on.")

def _known(full_name, dom):
    try:
        import csv
        with open(path("config", "known_emails.csv"), encoding="utf-8-sig") as f:
            for r in csv.DictReader(f):
                if (r.get("name") or "").strip().lower() == full_name.lower() and domain_of(r.get("website")) == dom and "@" in (r.get("email") or ""):
                    return r["email"].strip()
    except FileNotFoundError:
        pass
    return ""

def _auth_headers(f, env, key):
    h = {}
    if f.get("key_in") == "header":
        h[f.get("key_header_name") or "Authorization"] = (f.get("key_prefix") or "") + key
    elif f.get("key_in") == "basic":                       # any user name, the key as the password
        import base64
        h["Authorization"] = "Basic " + base64.b64encode(("api:" + key).encode("utf-8")).decode("ascii")
    for hname, envname in (f.get("extra_headers_env") or {}).items():
        h[hname] = env.get(envname, "")
    return h

def _request(f, auth, vals):
    """Start one lookup. Returns (status, body, error)."""
    from urllib.parse import urlencode
    params = {v: vals[k2] for k2, v in (f.get("params") or {}).items() if k2 in vals and v and (k2 != "key" or f.get("key_in") == "query")}
    url = f["url"]
    if str(f.get("method", "GET")).upper() == "GET":
        return http(url + ("&" if "?" in url else "?") + urlencode(params), headers=auth, timeout=40)
    if f.get("body_format") == "form":
        return http(url, data=urlencode(params).encode("utf-8"), headers=dict(auth, **{"Content-Type": "application/x-www-form-urlencoded"}), timeout=40)
    return http(url, data=({f["body_wrapper"]: params} if f.get("body_wrapper") else params), headers=auth, timeout=40)

def _poll(f, auth, pid):
    """Wait for a search that answers later. Returns (outcome, status, body, error); outcome is 'done' or 'pending'."""
    import time
    from urllib.parse import quote
    pp = f["poll"]
    st, d, err = 0, None, ""
    post = str(pp.get("method", "GET")).upper() == "POST"
    for i in range(int(pp.get("tries", 10))):
        if i:
            time.sleep(float(pp.get("wait", 3)))
        if post:
            body = json.loads(json.dumps(pp.get("body") or {}).replace("{id}", str(pid).replace("\\", "\\\\").replace('"', '\\"')))
            st, d, err = http(pp["url"], data=body, headers=auth, timeout=40)
        else:
            st, d, err = http(pp["url"].replace("{id}", quote(str(pid), safe="")), headers=auth, timeout=40)
        if st in (401, 402, 403, 429):
            return "done", st, d, err
        if st == 200 and isinstance(d, dict):
            if pp.get("status_json_path"):
                s = _dig(d, pp["status_json_path"])
                if s is not None and str(s).upper() not in [str(x).upper() for x in pp.get("pending_values", [])]:
                    return "done", st, d, ""
            elif pp.get("pending_json_path"):
                if not _dig(d, pp["pending_json_path"]):
                    return "done", st, d, ""
            elif _dig(d, f.get("email_json_path")) or (pp.get("done_json_path") and _dig(d, pp["done_json_path"]) is not None):
                return "done", st, d, ""
    return "pending", st, d, err

def find_email(con, env, full_name, website, target_key=""):
    """Return (email, provider, confidence) or ('', reason, '').
    Each service is asked at most once per person per month. A later run carries on from the next service that has not been asked,
    so nothing is asked twice and no credit is spent twice. Whatever is still unfinished is written to the ledger with the reason and the fix."""
    from . import ledger
    _ensure(con)
    con.execute("CREATE TABLE IF NOT EXISTS contact_tries(name TEXT, domain TEXT, provider TEXT, month TEXT, result TEXT, PRIMARY KEY(name, domain, provider, month))")
    full_name = str(full_name or "").strip()
    parts = [x for x in re.split(r"\s+", full_name) if x]
    dom = domain_of(website)
    ref = "%s @ %s" % (full_name, dom)
    title = "%s%s" % (full_name, (" (" + target_key + ")") if target_key else "")
    if len(parts) < 2 or not dom:
        ledger.note(con, "email", ref, title, "blocked", "A full name and a company website are both needed for a lookup.", "Add the missing one to config\\lookup_queue.csv (name,website,company).")
        return "", "need a full name and a website", ""
    first, last = parts[0], parts[-1]
    row = con.execute("SELECT email, provider, confidence FROM contacts WHERE name=? AND domain=?", (full_name, dom)).fetchone()
    if row and is_bad(con, row[0]):
        print("      %s for %s was rejected by the verifier; asking the next lookup service" % (row[0], full_name))
        month0 = datetime.date.today().strftime("%Y-%m")
        con.execute("CREATE TABLE IF NOT EXISTS contact_tries(name TEXT, domain TEXT, provider TEXT, month TEXT, result TEXT, PRIMARY KEY(name, domain, provider, month))")
        con.execute("INSERT OR REPLACE INTO contact_tries VALUES(?,?,?,?,?)", (full_name, dom, row[1], month0, "invalid address"))
        con.execute("DELETE FROM contacts WHERE name=? AND domain=?", (full_name, dom)); con.commit()
        row = None
    if row:
        ledger.done(con, "email", ref)
        return row[0], row[1], row[2]
    k = _known(full_name, dom)
    if k:
        con.execute("INSERT OR REPLACE INTO contacts VALUES(?,?,?,?,?,?,?)", (target_key, full_name, dom, k, "your list", "", db.now())); con.commit()
        ledger.done(con, "email", ref)
        return k, "your list", ""
    month = datetime.date.today().strftime("%Y-%m")
    asked = {r[0]: r[1] for r in con.execute("SELECT provider, result FROM contact_tries WHERE name=? AND domain=? AND month=?", (full_name, dom, month))}
    no_key, out, errors, still, unverified = [], [], [], [], []
    for p in providers():
        name = p["name"]
        if p.get("disabled"):
            continue  # switched off in the config (for example no API access on the plan)
        if name in asked:
            continue  # already asked this service about this person this month
        key = env.get(p["env_var"])
        if not key:
            no_key.append(name)
            continue
        if con.execute("SELECT 1 FROM kv WHERE k=? AND v=?", ("lookup_out:" + name, month)).fetchone():
            out.append(name)
            continue
        f = p["finder"]
        vals = {"first_name": first, "last_name": last, "domain": dom, "full_name": full_name, "key": key}
        pk = "lookup_poll:%s:%s" % (name, ref)
        saved = con.execute("SELECT v FROM kv WHERE k=?", (pk,)).fetchone()
        auth = _auth_headers(f, env, key)
        if saved:                                   # an earlier run started this search and it had not finished: collect it, do not start (and pay for) a new one
            outcome, st, d, err = _poll(f, auth, saved[0])
        else:
            st, d, err = _request(f, auth, vals)
            outcome = "done"
            if st == 200 and isinstance(d, dict) and f.get("poll"):
                pp = f["poll"]
                finished = bool(_dig(d, f.get("email_json_path"))) or (pp.get("pending_json_path") and _dig(d, pp["pending_json_path"]) is False)
                if not finished:
                    pid = _dig(d, pp.get("id_json_path", "id"))
                    if pid in (None, ""):
                        errors.append("%s: the search was accepted but no search id came back" % name)
                        continue
                    con.execute("INSERT OR REPLACE INTO kv VALUES(?,?)", (pk, str(pid))); con.commit()
                    outcome, st, d, err = _poll(f, auth, pid)
        if st in (401, 402, 403, 429) or (st == 400 and re.search(r"credit|quota|limit", str(err), re.I)):
            con.execute("INSERT OR REPLACE INTO kv VALUES(?,?)", ("lookup_out:" + name, month)); con.commit()
            out.append(name)
            print("      lookup service %s is out of credits or refused the key (status %s); moving to the next" % (name, st))
            continue  # not recorded as asked: this person is tried again on this service when it comes back
        if outcome == "pending":
            still.append(name)
            print("      %s is still searching for %s; the answer is collected on the next run" % (name, full_name))
            break     # do not ask the next service while this one may still answer (and charge)
        if st != 200 or d is None:
            errors.append("%s: status %s %s" % (name, st, str(err)[:80]))
            continue  # a fault, not an answer: try again next run
        con.execute("DELETE FROM kv WHERE k=?", (pk,))
        email = _dig(d, f.get("email_json_path"))
        conf = str(_dig(d, f.get("confidence_json_path")) or "")
        if email and "@" in str(email):
            weak = False
            if f.get("min_confidence") is not None:
                try:
                    weak = float(conf) < float(f["min_confidence"])
                except Exception:
                    weak = True
            if f.get("require_confidence") and conf.lower() != str(f["require_confidence"]).lower():
                weak = True
            if f.get("accept_confidence") and conf.lower() not in [str(x).lower() for x in f["accept_confidence"]]:
                weak = True
            if not weak and is_bad(con, str(email)):
                weak = True                                    # this exact address was already rejected by the verifier
            if not weak:
                con.execute("INSERT OR REPLACE INTO contact_tries VALUES(?,?,?,?,?)", (full_name, dom, name, month, "found"))
                con.execute("INSERT OR REPLACE INTO contacts VALUES(?,?,?,?,?,?,?)", (target_key, full_name, dom, str(email), name, conf, db.now())); con.commit()
                ledger.done(con, "email", ref)
                return str(email), name, conf
            unverified.append(name)   # the service could not confirm the address, so it is not used
        con.execute("INSERT OR REPLACE INTO contact_tries VALUES(?,?,?,?,?)", (full_name, dom, name, month, "no result")); con.commit()
        asked[name] = "no result"
    said_no = sorted(n for n, v in asked.items() if v == "no result")
    bits = []
    if said_no:
        bits.append("no result from " + ", ".join(said_no))
    if unverified:
        bits.append("an address that could not be verified was ignored from " + ", ".join(unverified))
    if still:
        bits.append("still searching at %s (the search is saved, so the next run collects the answer without paying again)" % ", ".join(still))
    if out:
        bits.append("out of credits this month: " + ", ".join(out))
    if errors:
        bits.append("errors: " + "; ".join(errors))
    if no_key:
        bits.append("no key yet for " + ", ".join(no_key))
    reason = "; ".join(bits) or "no lookup service is set up"
    if out or errors or still:
        ledger.note(con, "email", ref, title, "waiting", reason, "Will be asked again on the services that were out or failing, starting from where it stopped. Nothing already asked is asked again.")
    elif no_key:
        ledger.note(con, "email", ref, title, "pending", reason, "Add a key for one of the remaining services to .env and run: python run.py lookup. Or: " + MANUAL_FIX)
    else:
        ledger.note(con, "email", ref, title, "blocked", reason + ". Every service has been asked.", MANUAL_FIX)
    return "", reason, ""


# ------------------------------------------------------------ checking found addresses before anything is sent
VERIFY_NOTE = {"valid": "the mail server confirmed this mailbox exists",
               "accept_all": "the company's server accepts every address, so the mailbox cannot be confirmed; it may bounce",
               "invalid": "the mail server says this mailbox does not exist; do not send",
               "webmail": "a personal webmail address", "disposable": "a throwaway address; do not send",
               "unknown": "the mail server did not answer; no credit was charged"}

def is_bad(con, email):
    """True when the verifier has said this mailbox does not exist (or is a throwaway)."""
    try:
        r = con.execute("SELECT status FROM verifications WHERE email=?", (str(email or "").strip().lower(),)).fetchone()
    except Exception:
        return False
    return bool(r) and r[0] in ("invalid", "disposable")

def verify_all(con, env, recheck_days=30, extra=()):
    """Check every found address once with Hunter's Email Verifier (0.5 credit each; 'unknown' is free).
    Results are kept, so an address is not paid for twice within recheck_days. Returns {email: (status, result, score)}."""
    import time
    from urllib.parse import urlencode
    _ensure(con)
    con.execute("CREATE TABLE IF NOT EXISTS verifications(email TEXT PRIMARY KEY, status TEXT, result TEXT, score TEXT, checked_at TEXT, by TEXT)")
    key = env.get("HUNTER_API_KEY")
    cut = (datetime.datetime.now() - datetime.timedelta(days=recheck_days)).isoformat(timespec="seconds")
    done = {r[0]: r for r in con.execute("SELECT email, status, result, score, checked_at FROM verifications")}
    out, stop = {}, ""
    todo = [r[0] for r in con.execute("SELECT DISTINCT email FROM contacts WHERE email LIKE '%@%'").fetchall()] + [e for e in extra if "@" in e]
    for email in todo:
        email = email.strip().lower()
        prev = done.get(email)
        if prev and prev[1] not in ("unknown", "pending") and (prev[4] or "") >= cut:
            out[email] = prev[1:4]; continue
        if not key or stop:
            if prev: out[email] = prev[1:4]
            continue
        st, d, err = 0, None, ""
        for i in range(3):
            st, d, err = http("https://api.hunter.io/v2/email-verifier?" + urlencode({"email": email, "api_key": key}), timeout=60)
            if st != 202:
                break
            time.sleep(10)                                     # Hunter is still checking; ask again shortly
        if st in (401, 402, 403, 429):
            stop = "Hunter refused (status %s): out of credits or rate-limited; the rest are checked on the next run" % st
            if prev: out[email] = prev[1:4]
            continue
        if st == 202:
            row = ("pending", "", "")
        elif st == 200 and isinstance(d, dict):
            dd = d.get("data") or {}
            row = (str(dd.get("status") or "unknown"), str(dd.get("result") or ""), str(dd.get("score") if dd.get("score") is not None else ""))
        else:
            print("      verify %s: status %s %s" % (email, st, str(err)[:80]))
            continue
        con.execute("INSERT OR REPLACE INTO verifications VALUES(?,?,?,?,?,?)", (email,) + row + (db.now(), "Hunter")); con.commit()
        out[email] = row
    if stop:
        print("      " + stop)
    return out
