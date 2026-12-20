"""Outbound: rank target companies, research each, draft a short email, check it, and queue it for approval."""
import json, re, urllib.parse
from .util import http, to_text, path

AI_WORDS = re.compile(r"\b(ai|artificial intelligence|llm|llms|agent|agents|generative|machine learning|gpt|copilot)\b", re.I)

def _list(s):
    try:
        v = json.loads(s) if isinstance(s, str) else (s or [])
        return v if isinstance(v, list) else [str(v)]
    except Exception:
        return [str(s)] if s else []

def funding_line(t):
    if not t["funding_date"]:
        return ""
    amt = ("$%gM" % t["funding_usd_m"]) if t["funding_usd_m"] else "an undisclosed amount"
    return "%s %s, reported %s" % (amt, (t["funding_round"] or "round").strip(), t["funding_date"])

def founder_first_name(t):
    try:
        f = json.loads(t["founders"] or "[]")
        name = str(f[0].get("name", "")).strip()
        return name.split()[0] if name else ""
    except Exception:
        return ""

def score_target(t, S):
    """t: row from targets. Returns (score, reasons). Recent funding and an alumni founder (if configured) weigh most."""
    import datetime
    s, why = 0.0, []
    alumni_label = (S.get("alumni_school") or "Alumni").strip()
    if t["iitr_alum"]:
        s += 6; why.append("%s founder (%s)" % (alumni_label, t["iitr_evidence"] or "listed"))
    if t["funding_date"]:
        try:
            days = (datetime.date.today() - datetime.date.fromisoformat(t["funding_date"][:10])).days
        except Exception:
            days = 9999
        if days <= S.get("funding_recent_days", 120):
            decent = t["funding_usd_m"] is None or t["funding_usd_m"] >= S.get("funding_decent_usd_m", 1.0)
            s += 5 if decent else 3
            if days <= 30:
                s += 1
            if days <= S.get("funding_window_days", 7):
                s += 3
            why.append("raised " + funding_line(t))
        elif days <= 365:
            s += 1
    ts = t["team_size"]
    if ts is None:
        s += 1
    elif 2 <= ts <= 30:
        s += 3; why.append("team of %d" % ts)
    elif ts <= 60:
        s += 2; why.append("team of %d" % ts)
    elif ts <= 150:
        s += 1
    elif ts > 200:
        s -= 5
    regions = str(t["regions"] or "") + " " + str(t["country"] or "")
    if re.search(r"\bindia\b", regions, re.I) or t["source"] == "alumni_list":
        s += 3; why.append("India presence")
    if re.search(r"partly remote", regions, re.I):
        s += 1; why.append("partly remote")
    elif re.search(r"\bremote\b", regions, re.I):
        s += 2; why.append("remote")
    blob = str(t["tags"] or "") + " " + str(t["one_liner"] or "")
    if AI_WORDS.search(blob):
        s += 2; why.append("AI-focused")
    m = re.search(r"(20\d\d)|[A-Za-z](\d\d)\b", str(t["batch"] or ""))
    if m:
        year = int(m.group(1)) if m.group(1) else 2000 + int(m.group(2))
        bonus = {2026: 3, 2025: 2, 2024: 1}.get(year, 0)
        s += bonus
        if bonus:
            why.append("YC %s" % t["batch"])
    if str(t["stage"] or "").lower().startswith("early"):
        s += 1
    return s, why

def _page_text(url, cap):
    """Readable text of a page. A direct request first; a reading service when the page is blocked or built by scripts."""
    from . import web
    t, src, err = web.fetch_ctx(url, cap=cap)
    return t

def research(t):
    """Collect checkable text about the company: description, funding news, homepage."""
    parts = []
    try:  # your own notes about a company (config/company_notes.csv: company,note) count as research
        import csv
        with open(path("config", "company_notes.csv"), encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                if (row.get("company") or "").strip().lower() == str(t["name"]).strip().lower() and (row.get("note") or "").strip():
                    parts.append("Note from the sender's own reading of the company: " + row["note"].strip())
    except FileNotFoundError:
        pass
    if t["one_liner"]:
        parts.append("One-liner: " + str(t["one_liner"]))
    if t["description"]:
        parts.append("Description: " + str(t["description"])[:2500])
    if t["funding_date"]:
        parts.append("Funding: %s raised %s. Headline: %s" % (t["name"], funding_line(t), t["funding_title"] or ""))
        if t["funding_url"]:
            art = _page_text(t["funding_url"], 3000)
            if art:
                parts.append("Funding article text: " + art)
    home = _page_text(str(t["website"] or "").strip(), 5000)
    if home:
        parts.append("Homepage text: " + home)
    return "\n\n".join(parts)

def hooks(t, research_text=""):
    h = []
    if re.search(r"\baspire (institute|leaders)|\bcayu\b", research_text or "", re.I):
        h.append("Programme link: the research mentions the Aspire Institute, the Aspire Leaders Program or Cayu AI in connection with %s. The sender is an Aspire Leaders Program graduate, so one short clause noting the shared programme is allowed, only if the research states the link." % t["name"])
    if t["iitr_alum"]:
        from .util import load_settings
        _school = (load_settings().get("alumni_school") or "your university").strip()
        h.append("Alumni link: a founder of %s studied at %s (%s). One short clause noting the shared school is allowed." % (t["name"], _school, t["iitr_evidence"] or ""))
    if t["funding_date"]:
        h.append("Timing: %s raised %s. One short clause tying the proposed work to what the new money is for is allowed, if the research says what it is for." % (t["name"], funding_line(t)))
    return "\n".join("- " + x for x in h) or "- none"

BANNED = ["hope this", "finds you well", "passionate", "excited to", "thrilled", "leverage", "delve", "synergy", "game-chang", "cutting-edge",
          "i came across", "impressed by", "admire", "resonate", "align", "innovative", "revolution", "fast-paced", "unique opportunity",
          "pick your brain", "quick question", "reaching out", "touch base", "circle back", "value add", "seamless", "robust", "passion",
          "i hope", "my name is", "i am writing", "i wanted to", "would love to", "here's the thing", "unlock", "thanks in advance",
          "looking forward to hearing", "kindly", "following up", "checking in", "not just"]
# Style rules from plan_b/OUTREACH_STYLE.md (23 Nov 2026): no call or meeting ask in a first email.
MEETING = re.compile(r"\b(\d+|ten|fifteen|twenty|thirty)[\s-]?min(ute)?s?\b|\b(quick|short|brief|intro)\s+(call|chat)\b|\b(a|on a|for a|the)\s+call\b(?![-\w])|\bhop on\b|\bcould we (speak|talk|chat|meet)\b|\bspeak for\b|\bzoom\b|\bcalendly\b", re.I)

PROMPT = """Write a short cold email from a student to a startup founder asking for a paid internship or contract project.

SENDER FACTS (the only facts about the sender you may use; do not add or change any number, title, date or name)
{facts}
Availability: {availability}

COMPANY: {company}
COMPANY RESEARCH (the only facts about the company you may use)
{research}

HOOKS (optional; use at most one, and only if listed here; never invent one)
{hooks}

Write the email body in this order, as plain text:
1. "{greeting}" on its own line.
2. One sentence with a specific, checkable observation about what the company does or just shipped, taken from the research. No praise.
3. One sentence proposing ONE concrete, small piece of work the sender could deliver in a day or two, tied to that observation and to a skill shown in the sender facts. Pick the strongest single deliverable; do not list several.
4. One sentence of proof using the ONE sender fact that best matches the proposal.
5. One short question that can be answered in one line, usually permission to send the work (for example "Want me to send the first 10?"). Never ask for a call, a meeting or a number of minutes. Add availability in a few words only if there is room.
Do not add a sign-off or signature; it is added later.

Hard rules:
- At most {max_words} words in the body.
- Plain, direct sentences a busy person can read on a phone in 20 seconds. No sentence over 25 words. At most one question mark. No flattery, no buzzwords, no exclamation marks, no dashes, no colons, no lists.
- Write like a peer: say "you" and "your" more than "I" and "my". Never use "it's not X, it's Y", "not just", or "no X, no Y".
- Every claim about the company must come from the research. If the research is too thin to say something specific, set "usable" to false.
- If the company clearly would not use a non-engineering intern (for example deep hardware or biotech lab work), set "usable" to false.

Return JSON only:
{{"usable": true|false, "why_not": "", "subject": "2 to 5 words about their product or problem, lower case except names, never the word internship", "body": "...",
  "observation_quote": "the exact phrase from the research that the observation is based on (8 to 25 words, copied exactly)",
  "idea": "the proposed work in under 12 words", "facts_used": ["fact ids"]}}"""

def _norm(s):
    return re.sub(r"[^a-z0-9 ]", "", re.sub(r"\s+", " ", str(s).lower())).strip()

def check_draft(d, research_text, facts_text, max_words):
    """Quality gates. Returns list of problems (empty means it passes)."""
    problems = []
    body, subject = str(d.get("body") or ""), str(d.get("subject") or "")
    words = len(body.split())
    if words > max_words + 10:
        problems.append("too long (%d words)" % words)
    if words < 35:
        problems.append("too short")
    if not body.lower().startswith("hi "):
        problems.append("missing greeting")
    low = body.lower()
    hit = [b for b in BANNED if b in low]
    if hit:
        problems.append("stock phrases: " + ", ".join(hit[:3]))
    if "!" in body or "—" in body or "–" in body:
        problems.append("exclamation mark or dash")
    allowed = set(re.findall(r"\d[\d,.]*", facts_text + " " + research_text))
    allowed = {a.strip(".,") for a in allowed} | {"15", "2", "two"}
    for n in re.findall(r"\d[\d,.]*", body + " " + subject):
        if n.strip(".,") not in allowed:
            problems.append("number not found in the facts or research: " + n)
    q = _norm(d.get("observation_quote"))
    if len(q.split()) < 5 or q not in _norm(research_text):
        problems.append("observation is not backed by a quote from the research")
    if not subject or not 2 <= len(subject.split()) <= 5:
        problems.append("subject must be 2 to 5 words")
    m = MEETING.search(body)
    if m:
        problems.append("asks for a call or meeting ('%s'); ask permission to send the work instead" % m.group(0))
    if body.count("?") > 1:
        problems.append("more than one question")
    for s in re.split(r"(?<=[.?!])\s+|\n+", body):
        if len(s.split()) > 30:
            problems.append("sentence over 30 words: " + s[:50])
            break
    return problems

def write_draft(con, c, research_text, bank, settings, env, feedback=""):
    """Returns (draft dict or None, error, model). error 'wait' means every writing model is used up."""
    from . import llm
    facts = "\n".join("- [%s] %s%s" % (f["id"], f["text"], (" (Use only when: %s)" % f["use_when"]) if f.get("use_when") else "") for f in bank["facts"])
    first = founder_first_name(c)
    prompt = PROMPT.format(facts=facts, availability=bank.get("availability", ""), company=c["name"], research=research_text[:9000],
                           max_words=settings.get("outreach_max_words", 95), hooks=hooks(c, research_text), greeting="Hi %s," % (first or "[First name]"))
    if feedback:
        prompt += "\n\nYour previous attempt failed these checks. Fix them: " + feedback
    res, model, err, _ = llm.ask(con, env, "write", prompt, timeout=150)
    if isinstance(res, dict):
        return res, "", model
    return None, (err or "the model did not return a draft"), model

def gmail_link(settings, subject, body, to=""):
    q = {"view": "cm", "fs": "1", "su": subject, "body": body}
    if to:
        q["to"] = to
    if settings.get("outreach_from_email"):
        q["authuser"] = settings["outreach_from_email"]
    return "https://mail.google.com/mail/?" + urllib.parse.urlencode(q, quote_via=urllib.parse.quote)

def load_bank():
    with open(path("profile", "fact_bank.json"), encoding="utf-8") as f:
        return json.load(f)

# ------------------------------------------------------------ one record of who has been written to, shared by plan A and plan B
_SUFFIX = {"ai", "labs", "lab", "technologies", "technology", "tech", "inc", "pvt", "private", "ltd", "limited", "hq", "io", "app", "co", "the"}

def company_id(name):
    """A company name reduced so 'Bolna AI', 'bolna' and 'Bolna Labs Pvt Ltd' all match."""
    words = [w for w in re.sub(r"[^a-z0-9 ]", " ", str(name or "").lower()).split() if w]
    core = [w for w in words if w not in _SUFFIX] or words
    return "".join(core)

def slug_forms(key):
    k = str(key or "").strip()
    return {k, k[3:] if k.startswith("yc:") else "yc:" + k} if k else set()

def contacted(con=None):
    """(keys, company ids) not to draft for: already drafted, sent or replied to by either plan, or dropped by plan B after research. Plan A's database and plan B's outreach.jsonl are both read."""
    import json as _j, os as _os
    from .util import path as _p
    keys, ids = set(), set()
    if con is not None:
        try:
            for slug, company in con.execute("SELECT yc_slug, company FROM outreach WHERE status IN ('drafted','sent','replied')"):
                keys |= slug_forms(slug); ids.add(company_id(company))
        except Exception:
            pass
    pb = _p("plan_b", "outreach.jsonl")
    if _os.path.exists(pb):
        for line in open(pb, encoding="utf-8"):
            try:
                r = _j.loads(line)
            except Exception:
                continue
            if r.get("status") in ("drafted", "dropped", "sent", "replied"):  # "dropped" = plan B researched it and judged it unsuitable
                keys |= slug_forms(r.get("key")); ids.add(company_id(r.get("company")))
    ids.discard("")
    return keys, ids
