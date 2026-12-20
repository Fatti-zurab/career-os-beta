#!/usr/bin/env python3
"""Check outreach drafts against plan_b/OUTREACH_STYLE.md.

Usage:
  python3 plan_b/lint_outreach.py FILE.json          # list or dict of records
  python3 plan_b/lint_outreach.py FILE.json --kind followup1
  python3 plan_b/lint_outreach.py --text "Hi Ana, ..." --subject "two words" [--kind first]

A record may carry: company, subject, body, kind (first | followup1 | followup2),
li_note, li_msg1, li_msg2. Missing fields are skipped.
Exit code 1 when any draft has a FAIL. WARN lines are advice.
"""
import json, re, sys, argparse

BANNED = [
    "i hope this", "hope you're", "hope you are", "finds you well", "i came across", "my name is", "i am writing to",
    "reaching out", "i wanted to", "just checking", "checking in", "following up", "follow up on my", "bumping",
    "circle back", "touch base", "leverage", "synergy", "best-in-class", "best in class", "cutting-edge", "cutting edge",
    "innovative", "game-chang", "game chang", "seamless", "robust", "delve", "passionate", "excited to", "thrilled",
    "would love to", "quick question", "here's the thing", "i'll be honest", "unlock", "in today's", "pick your brain",
    "thanks in advance", "looking forward to hearing", "impressed by", "admire", "resonate", "did you see my",
    "never heard back", "kindly", "respected sir", "please find attached", "hardworking", "hard-working",
]
MEET = re.compile(
    r"\b(\d+|ten|fifteen|twenty|thirty)[\s-]?min(ute)?s?\b"
    r"|\b(quick|short|brief|intro|discovery)\s+(call|chat)\b"
    r"|\b(a|on a|for a|the)\s+call\b(?![-\w])"
    r"|\bhop on\b|\bjump on\b|\bcould we (speak|talk|chat|meet)\b|\bspeak for\b|\bchat next week\b"
    r"|\bset up a (time|meeting|call)\b|\bbook a (time|slot|call)\b|\bcalendly\b|\bzoom\b|\bgoogle meet\b", re.I)
PITCH = re.compile(r"\b(intern|internship|internships|cv|resume|résumé|hire|hiring me|job|role|opportunit\w*|position)\b", re.I)
DASH = re.compile(r"[—–]| - ")
def _load_sig_re():
    try:
        _fd = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "profile", "form_defaults.json")
        if os.path.exists(_fd):
            _nm = str(json.load(open(_fd, encoding="utf-8")).get("full_name", "")).strip()
            if _nm:
                return re.compile(r"\n\s*" + re.escape(_nm) + r"\s*\n.*", re.S | re.I)
    except Exception:
        pass
    return None

SIG = _load_sig_re()
GREET = re.compile(r"^\s*(hi|hello|dear|hey)\b[^\n]*\n", re.I)
WORD = re.compile(r"[A-Za-z0-9][\w'’.%&/+-]*")

LIMITS = {"first": (45, 90), "followup1": (15, 60), "followup2": (15, 50)}
LI_LIMITS = {"li_note": 200, "li_msg1": 200, "li_msg2": 400}


def core(body):
    b = SIG.sub("", "\n" + str(body or "")).strip() if SIG else str(body or "").strip()
    return GREET.sub("", b + "\n", count=1).strip()


def sentences(text):
    text = re.sub(r"\b(e\.g|i\.e|etc|vs|approx|no)\.", lambda m: m.group(0).replace(".", "․"), text, flags=re.I)
    return [s.strip() for s in re.split(r"(?<=[.?!])\s+|\n+", text) if s.strip()]


def common(text, out, label):
    low = text.lower()
    hits = [b for b in BANNED if b in low]
    if hits:
        out.append(("FAIL", label, "banned phrases: " + ", ".join(hits[:4])))
    if DASH.search(text):
        out.append(("FAIL", label, "dash (use a comma or full stop)"))
    if "!" in text:
        out.append(("FAIL", label, "exclamation mark"))
    if text.count("?") > 1:
        out.append(("FAIL", label, "%d questions (max 1)" % text.count("?")))
    if re.search(r"\bnot (just|only)\b|\bit'?s not (about )?\w+[^.]{0,60}, it'?s\b", low):
        out.append(("WARN", label, "contrast reveal ('not just X', 'it's not X, it's Y')"))
    if "harvard" in low and not re.search(r"harvard-founded aspire|founded by harvard business school professors", low):
        out.append(("FAIL", label, "Harvard wording: only 'Harvard-founded Aspire Institute' or 'founded by Harvard Business School professors' (see fact bank aspire_harvard)"))
    if re.search(r"\bno \w+, no \w+", low):
        out.append(("FAIL", label, "negation list ('no X, no Y')"))
    if re.search(r"(?<!\d):(?!\d)", text):
        out.append(("WARN", label, "colon (possible colon reveal)"))


def check_email(rec, kind, out):
    body, subject = str(rec.get("body") or ""), str(rec.get("subject") or "")
    if not body:
        return
    label = kind
    text = core(body)
    n = len(WORD.findall(text))
    lo, hi = LIMITS.get(kind, LIMITS["first"])
    if n > hi:
        out.append(("FAIL", label, "%d words (max %d)" % (n, hi)))
    elif n < lo:
        out.append(("WARN", label, "%d words (aim for at least %d)" % (n, lo)))
    common(text, out, label)
    for s in sentences(text):
        w = len(WORD.findall(s))
        if w > 30:
            out.append(("FAIL", label, "sentence of %d words: %s..." % (w, s[:60])))
        elif w > 25:
            out.append(("WARN", label, "sentence of %d words: %s..." % (w, s[:60])))
    if re.search(r"https?://|www\.", text):
        out.append(("FAIL" if kind == "first" else "WARN", label, "link in the body"))
    if re.search(r"^\s*([-*•]|\d+[.)])\s", text, re.M):
        out.append(("FAIL", label, "list in the body"))
    m = MEET.search(text)
    if m:
        out.append(("FAIL" if kind == "first" else "WARN", label, "meeting ask in a %s email: '%s'" % (kind, m.group(0))))
    i_n = len(re.findall(r"\b(i|i'm|i've|i'd|i'll|my|me)\b", text.lower()))
    you_n = len(re.findall(r"\b(you|your|you're|yours|you've)\b", text.lower()))
    if i_n > you_n + 3:
        out.append(("WARN", label, "about him more than them (I/my %d, you/your %d)" % (i_n, you_n)))
    if kind == "first" or subject:
        sw = subject.split()
        if not sw:
            out.append(("FAIL", "subject", "missing"))
        else:
            if not 2 <= len(sw) <= 5:
                out.append(("FAIL", "subject", "%d words (use 2 to 5): %s" % (len(sw), subject)))
            if re.match(r"\s*(re|fwd?)\s*:", subject, re.I) or re.search(r"[!?]", subject):
                out.append(("FAIL", "subject", "Re:/Fwd: or ! ? in subject"))
            _self_words = ["intern", "internship"]
            try:
                _fd_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "profile", "form_defaults.json")
                if os.path.exists(_fd_path):
                    _nm = str(json.load(open(_fd_path, encoding="utf-8")).get("full_name", "")).lower()
                    _self_words += [w for w in re.findall(r"[a-z]{3,}", _nm)]
            except Exception:
                pass
            if re.search(r"\b(" + "|".join(re.escape(w) for w in _self_words) + r")\b", subject, re.I):
                out.append(("WARN", "subject", "about the sender, not their thing: " + subject))
            if DASH.search(subject):
                out.append(("FAIL", "subject", "dash in subject"))


def check_li(rec, out):
    for f, cap in LI_LIMITS.items():
        t = str(rec.get(f) or "").strip()
        if not t:
            continue
        if len(t) > cap:
            out.append(("FAIL", f, "%d characters (max %d)" % (len(t), cap)))
        common(t, out, f)
        if f in ("li_note", "li_msg1") and PITCH.search(t):
            out.append(("FAIL" if f == "li_msg1" else "WARN", f, "pitch in a first touch: '%s'" % PITCH.search(t).group(0)))
        if MEET.search(t) and f != "li_msg2":
            out.append(("FAIL", f, "meeting ask: '%s'" % MEET.search(t).group(0)))


def lint(rec, kind=None):
    out = []
    check_email(rec, kind or rec.get("kind") or "first", out)
    check_li(rec, out)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("file", nargs="?")
    ap.add_argument("--kind", choices=["first", "followup1", "followup2"])
    ap.add_argument("--text")
    ap.add_argument("--subject", default="")
    ap.add_argument("--quiet", action="store_true", help="only print drafts with a FAIL")
    a = ap.parse_args()
    if a.text is not None:
        recs = [dict(company="(text)", subject=a.subject, body=a.text)]
    else:
        data = json.load(open(a.file, encoding="utf-8"))
        if isinstance(data, dict):
            data = [dict(v, company=v.get("company", k)) if isinstance(v, dict) else {} for k, v in data.items()]
        recs = [r for r in data if isinstance(r, dict)]
    bad = 0
    for r in recs:
        res = lint(r, a.kind)
        fails = [x for x in res if x[0] == "FAIL"]
        bad += bool(fails)
        if a.quiet and not fails:
            continue
        print("%s %s" % ("FAIL" if fails else "PASS", r.get("company") or r.get("key") or "?"))
        for lvl, where, msg in res:
            print("   %s [%s] %s" % (lvl, where, msg))
    print("\n%d of %d drafts need fixing" % (bad, len(recs)))
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
