"""Tailored resumes.

Everything that can appear on a resume lives in profile/resume_bank.json. For one posting, a model (or keyword
rules when no model is free) chooses which lines to use and in what order, and writes a two-sentence profile.
Whatever it returns is checked: unknown lines, skills that are not in the bank, new numbers or new tool names
are thrown out and the rule-based choice is used for that part instead. Output: .tex, .html and, when a PDF
tool is found (pdflatex, or Edge/Chrome), a one-page .pdf.
"""
import json, os, pathlib, re, shutil, subprocess, sys, tempfile
from html import escape as hesc
from .util import path

OUT = ("output", "resumes")
TAG_WORDS = {
    "product": r"\bproduct|roadmap|feature|user research|\bprd\b|\bspec\b|\bux\b|\bapm\b|ship",
    "founders_office": r"founder.?s? office|chief of staff|special projects|0 to 1|zero to one|ambigu|founding team|generalist|founders?\b",
    "operations": r"operation|\bops\b|process|workflow|bottleneck|efficien|playbook|revops|renewal|customer success|tracker|documentation",
    "gtm": r"go[- ]to[- ]market|\bgtm\b|business development|partnership|outreach|pipeline|\bleads?\b|\bcrm\b|account list|buyer",
    "sales": r"\bsales\b|prospect|cold (email|call)|follow[- ]up|quota|\bdeal",
    "marketing": r"marketing|brand|content|\bseo\b|campaign|social media|copy\b|launch",
    "analytics": r"analy[sz]|\bdata\b|dashboard|report|metric|forecast|\bsql\b|excel|spreadsheet|insight|numbers",
    "ai": r"\bai\b|\bllm|automation|automate|agent|claude|chatgpt|gpt|machine learning|genai|generative",
    "technical": r"python|\bapi|\bcode|script|\bgit\b|engineer|technical|build",
    "research": r"research|market (size|sizing|map)|competitor|competitive|benchmark|landscape",
    "writing": r"writ|communicat|document|memo|deck|presentation",
    "strategy": r"strateg|market entry|pricing|expansion|business model|consult|structured problem",
    "leadership": r"leader|ownership|initiative|ambassador",
}
FAMILY_ORDER = ["founders_office", "product", "gtm", "operations", "analytics"]
TOOLS = ["SQL", "Tableau", "Looker", "Power BI", "HubSpot", "Salesforce", "Google Sheets", "Excel", "Python", "Figma", "Zapier", "n8n", "Clay",
         "Apollo", "Notion", "Canva", "Git", "Claude Code", "Cursor", "Airtable", "Jira", "Google Analytics", "JavaScript", "Pivot tables", "VLOOKUP"]
BANNED = ["passionate", "results-driven", "result-oriented", "detail-oriented", "hard-working", "hardworking", "team player", "synergy", "leverage",
          "dynamic", "seasoned", "expert", "proven track record", "guru", "ninja", "rockstar", "world-class", "cutting-edge", "seeking", "looking for"]

def load_bank():
    with open(path("profile", "resume_bank.json"), encoding="utf-8") as f:
        return json.load(f)

def _norm(s):
    return (str(s or "").replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
            .replace("–", "-").replace("—", "-").replace(" ", " "))

def scoped(bank, job):
    """The bank as one posting may use it: lines marked only_for are dropped unless the company is named there."""
    co = _norm((job or {}).get("company", "")).lower()
    ok = lambda it: not it.get("only_for") or any(x.lower() in co for x in it["only_for"] if co)
    out = dict(bank)
    for k in ("experience", "projects", "honors", "certs"):
        out[k] = [it for it in bank[k] if ok(it)]
    return out

def corpus(bank):
    """Every piece of text that may appear on a resume, as one lower-case string."""
    parts = [json.dumps(bank.get(k, ""), ensure_ascii=False) for k in ("header", "headlines", "summaries", "experience", "projects", "education", "honors", "certs", "skills")]
    return " ".join(parts).lower()

def _has(c, term):
    """True when term appears in corpus c as a whole word (so SQL is not found inside SQLite)."""
    return bool(re.search(r"(?<![a-z0-9])%s(?![a-z0-9])" % re.escape(str(term).lower()), c))

def _index(bank):
    ix = {"bullet": {}, "entry": {}, "proj": {}, "honor": {}, "cert": {}}
    for e in bank["experience"]:
        ix["entry"][e["id"]] = e
        for b in e["bullets"]:
            ix["bullet"][b["id"]] = dict(b, entry=e["id"])
    for p in bank["projects"]:
        for b in p["bullets"]:
            ix["proj"][b["id"]] = dict(b, project=p["id"])
    for h in bank["honors"]:
        ix["honor"][h["id"]] = h
    for c in bank["certs"]:
        ix["cert"][c["id"]] = c
    return ix

def weights(title, text):
    t, body = _norm(title).lower(), _norm(text).lower()
    w = {}
    for tag, rx in TAG_WORDS.items():
        w[tag] = min(len(re.findall(rx, body)), 8) + (6 if re.search(rx, t) else 0)
    return w

def family_of(title, text, w=None):
    w = w or weights(title, text)
    t = _norm(title).lower()
    for fam in FAMILY_ORDER:                      # the title decides when it names a family
        if re.search(TAG_WORDS[fam], t):
            return fam
    best = max(FAMILY_ORDER, key=lambda f: (w[f], -FAMILY_ORDER.index(f)))
    return best if w[best] >= 3 else "general"

def missing_tools(bank, text):
    c, body = corpus(bank), _norm(text)
    out = []
    for tool in TOOLS:
        if re.search(r"(?<![A-Za-z])%s(?![A-Za-z])" % re.escape(tool), body, re.I if len(tool) > 1 else 0) and not _has(c, tool):
            out.append(tool)
    return out

def _score(item, w):
    return sum(w.get(t, 0) for t in item.get("tags", []))

def _best_per_group(items, w):
    """Keep the best line of each group, in the order the groups first appear."""
    best, order = {}, []
    for it in items:
        g = it.get("group", it["id"])
        if g not in best:
            order.append(g)
        if g not in best or _score(it, w) > _score(best[g], w):
            best[g] = it
    return [best[g] for g in order]

STRETCH_RX = {
    "power bi": r"power\s*bi",
    "tableau": r"\btableau\b",
    "a/b testing & funnel analysis": r"a/b\s*test|ab\s*test|funnel|experiment",
    "hubspot": r"\bhubspot\b|\bcrm\b",
    "rag": r"\brag\b|retrieval[- ]augmented",
    "mcp": r"\bmcp\b|model context protocol",
    "prd authoring": r"\bprd\b|product requirement",
    "jira": r"\bjira\b",
    "notion": r"\bnotion\b",
    "local llms (ollama, gguf)": r"ollama|gguf|local llm|open[- ]weight",
}
STRETCH_HOME = {
    "power bi": "Data & Analytics",
    "tableau": "Data & Analytics",
    "a/b testing & funnel analysis": "Data & Analytics",
    "hubspot": "Tools & Infra",
    "rag": "AI & Automation",
    "mcp": "AI & Automation",
    "prd authoring": "Product & Strategy",
    "jira": "Tools & Infra",
    "notion": "Tools & Infra",
    "local llms (ollama, gguf)": "AI & Automation",
}

def _matched_stretch(bank, jd_text):
    if not jd_text:
        return set()
    low = _norm(jd_text).lower()
    matched = set()
    for s in bank.get("skills", {}).get("Stretch_ATS", []):
        k = s.lower().strip()
        rx = STRETCH_RX.get(k, r"\b" + re.escape(k) + r"\b")
        if re.search(rx, low):
            matched.add(k)
    return matched

def _skill_lines(bank, labels, jd_text=""):
    stretch_set = {s.lower().strip() for s in bank.get("skills", {}).get("Stretch_ATS", [])}
    matched_stretch = _matched_stretch(bank, jd_text)
    stretch_canon = {s.lower().strip(): s for s in bank.get("skills", {}).get("Stretch_ATS", [])}
    seen, lines = set(), []
    for lab in labels:
        raw = bank["skills"].get(lab, [])
        items = []
        # Inject matched Stretch_ATS skills whose home is this category first
        if jd_text:
            for sk in matched_stretch:
                if STRETCH_HOME.get(sk) == lab and sk not in seen:
                    seen.add(sk)
                    items.append(stretch_canon[sk])
        for x in raw:
            k = x.lower().strip()
            if k in seen:
                continue
            # On tailored resumes, omit unmatched Stretch_ATS skills to avoid unprompted grilling
            if jd_text and k in stretch_set and k not in matched_stretch:
                continue
            seen.add(k)
            items.append(x)
        if items:
            lines.append({"label": lab, "items": items[:7]})
    return lines

def _jd_matched_terms(bank, jd_text):
    """Short list of concrete ATS terms present in both the JD and the candidate's bank."""
    if not jd_text:
        return []
    low = _norm(jd_text).lower()
    checks = [
        ("Python", r"\bpython\b"),
        ("SQL", r"\bsql\b"),
        ("Excel", r"\bexcel\b"),
        ("Power BI", r"power\s*bi"),
        ("Tableau", r"\btableau\b"),
        ("HubSpot", r"\bhubspot\b"),
        ("Jira", r"\bjira\b"),
        ("Notion", r"\bnotion\b"),
        ("Docker", r"\bdocker\b"),
        ("Git", r"\bgit\b|\bgithub\b"),
        ("RAG", r"\brag\b"),
        ("MCP", r"\bmcp\b"),
        ("n8n", r"\bn8n\b"),
        ("LLM", r"\bllm\b|large language model"),
        ("GTM", r"\bgtm\b|go[- ]to[- ]market"),
        ("KPI", r"\bkpi\b"),
        ("PRD", r"\bprd\b"),
    ]
    c = corpus(bank)
    out = []
    for label, rx in checks:
        if re.search(rx, low) and _has(c, label):
            out.append(label)
    return out[:6]

def rules_plan(bank, title, text):
    """A complete plan from keyword matching alone. Also the safe base that model output is laid over."""
    w = weights(title, text)
    fam = family_of(title, text, w)
    exp = []
    for e in bank["experience"]:
        chosen = _best_per_group(e["bullets"], w)
        ids = {b["id"] for b in chosen}
        chosen = [b for b in chosen if not b.get("needs") or b["needs"] in ids]
        head, rest = chosen[:1], sorted(chosen[1:], key=lambda b: -_score(b, w))
        exp.append({"id": e["id"], "bullets": [b["id"] for b in head + rest], "_s": max(_score(b, w) for b in chosen)})
    exp.sort(key=lambda x: -x["_s"])
    projects = []
    for p in sorted(bank["projects"], key=lambda p: -max(_score(b, w) for b in p["bullets"]))[:4]:
        projects.append(_best_per_group(p["bullets"], w)[0]["id"])
    hon = _best_per_group(bank["honors"], w)
    hon = [h for h in hon if not h.get("last")] + [h for h in hon if h.get("last")]
    certs = [c["id"] for c in bank["certs"] if (c.get("always") or _score(c, w) > 0) and c["id"] != "in_progress"]
    return {"family": fam, "headline": bank["headlines"].get(fam, bank["headlines"]["general"]),
            "summary": bank["summaries"].get(fam, bank["summaries"]["general"]),
            "experience": [{"id": e["id"], "bullets": e["bullets"]} for e in exp], "projects": projects,
            "honors": [h["id"] for h in hon], "certs": certs,
            "skills": _skill_lines(bank, bank["skill_sets"].get(fam, bank["skill_sets"]["general"]), jd_text=text),
            "emphasis": "Chosen by keyword match for a %s role." % fam.replace("_", " "), "missing": missing_tools(bank, text),
            "jd_terms": _jd_matched_terms(bank, text)}

# ---------------------------------------------------------------- checks on anything a model (or a person) proposes
def check_summary(text, bank):
    text = _norm(text).strip()
    c, problems = corpus(bank), []
    words = text.split()
    if not 15 <= len(words) <= 60:
        problems.append("length %d words (15 to 60 allowed)" % len(words))
    for n in re.findall(r"\d[\d,.]*\+?%?", text):
        if n.rstrip(".,") .lower() not in c:
            problems.append("number not in the bank: " + n)
    low = text.lower()
    for b in BANNED:
        if b in low:
            problems.append("stock phrase: " + b)
    if re.search(r"\b(I|my|me)\b", text):
        problems.append("first person")
    for tool in TOOLS:
        if re.search(r"(?<![A-Za-z])%s(?![A-Za-z])" % re.escape(tool), text) and not _has(c, tool):
            problems.append("tool not in the bank: " + tool)
    for sent in re.split(r"(?<=[.!?])\s+", text):
        toks = re.findall(r"[A-Za-z][A-Za-z0-9+#/&'-]*", sent)
        for k, tok in enumerate(toks):
            proper = (k > 0 and tok[0].isupper()) or (tok.isupper() and len(tok) > 1)
            if proper and not _has(c, tok.strip("'")) and not _has(c, re.sub(r"'s$", "", tok)):
                problems.append("name or term not in the bank: " + tok)
    return problems

def check_headline(text):
    text = _norm(text).strip()
    if not 8 <= len(text) <= 80 or re.search(r"\d", text) or any(b in text.lower() for b in BANNED) or "\n" in text:
        return False
    return bool(re.fullmatch(r"[A-Za-z&|,'/() .-]+", text))

def validate(bank, proposal, base):
    """Lay a proposed plan over the rule-based one, keeping only the parts that pass. Returns (plan, list of what was refused)."""
    ix, plan, refused = _index(bank), json.loads(json.dumps(base)), []
    p = proposal if isinstance(proposal, dict) else {}
    # experience
    exp, seen_entries = [], set()
    for e in p.get("experience") or []:
        eid = e.get("id") if isinstance(e, dict) else None
        if eid not in ix["entry"] or eid in seen_entries:
            refused.append("experience entry not in the bank: %s" % eid)
            continue
        groups, ids = set(), []
        for b in e.get("bullets") or []:
            it = ix["bullet"].get(b)
            if not it or it["entry"] != eid:
                refused.append("line not in the bank: %s" % b)
            elif it.get("group", b) in groups:
                refused.append("two versions of the same line: %s" % b)
            else:
                groups.add(it.get("group", b)); ids.append(b)
        ids = [b for b in ids if not ix["bullet"][b].get("needs") or ix["bullet"][b]["needs"] in ids]
        first = ix["entry"][eid]["bullets"][0].get("group")
        if first not in {ix["bullet"][b].get("group") for b in ids}:      # the headline result of an entry always stays
            keep = next(b for b in next(x for x in base["experience"] if x["id"] == eid)["bullets"] if ix["bullet"][b].get("group") == first)
            ids.insert(0, keep)
        if len(ids) >= 2:
            exp.append({"id": eid, "bullets": ids}); seen_entries.add(eid)
        else:
            refused.append("too few lines for %s; the rule-based choice is used" % eid)
    for e in base["experience"]:
        if e["id"] not in seen_entries:
            exp.append(e)
    plan["experience"] = exp
    # projects (cap at 4 to preserve strict 1-page fit)
    pr, pg = [], set()
    for b in p.get("projects") or []:
        it = ix["proj"].get(b)
        if not it:
            refused.append("project line not in the bank: %s" % b)
        elif it["project"] not in pg and len(pr) < 4:
            pg.add(it["project"]); pr.append(b)
    for b in base["projects"]:
        if len(pr) >= 4:
            break
        if ix["proj"][b]["project"] not in pg:
            pg.add(ix["proj"][b]["project"]); pr.append(b)
    plan["projects"] = pr
    # honours
    hs, hg = [], set()
    for h in p.get("honors") or []:
        it = ix["honor"].get(h)
        if not it:
            refused.append("honour not in the bank: %s" % h)
        elif it.get("group", h) not in hg:
            hg.add(it.get("group", h)); hs.append(h)
    if p.get("honors"):
        for h in base["honors"]:
            it = ix["honor"][h]
            if it.get("always") and it.get("group", h) not in hg:
                hg.add(it.get("group", h)); hs.append(h)
        plan["honors"] = [h for h in hs if not ix["honor"][h].get("last")] + [h for h in hs if ix["honor"][h].get("last")]
    # certificates
    if p.get("certs"):
        cs = [c for c in p["certs"] if c in ix["cert"]]
        refused += ["certificate not in the bank: %s" % c for c in p["certs"] if c not in ix["cert"]]
        cs += [c["id"] for c in bank["certs"] if c.get("always") and c["id"] not in cs]
        plan["certs"] = [c["id"] for c in bank["certs"] if c["id"] in cs]
    # skills
    pool = {x.lower(): x for items in bank["skills"].values() for x in items}
    lines, used = [], set()
    for ln in p.get("skills") or []:
        lab = ln.get("label") if isinstance(ln, dict) else None
        if lab not in bank["skills"]:
            refused.append("skills heading not in the bank: %s" % lab)
            continue
        items = []
        for x in ln.get("items") or []:
            k = str(x).lower().strip()
            if k not in pool:
                refused.append("skill not in the bank: %s" % x)
            elif k not in used:
                used.add(k); items.append(pool[k])
        if items:
            lines.append({"label": lab, "items": items[:7]})
    if 2 <= len(lines) <= 3:
        plan["skills"] = lines
    elif p.get("skills"):
        refused.append("skills section unusable; the rule-based one is used")
    # headline, profile, notes
    if p.get("headline"):
        if check_headline(p["headline"]):
            plan["headline"] = _norm(p["headline"]).strip()
        else:
            refused.append("headline refused: %s" % p["headline"])
    if p.get("summary"):
        probs = check_summary(p["summary"], bank)
        if probs:
            refused.append("profile refused (%s); the standard one is used" % "; ".join(probs[:4]))
        else:
            plan["summary"] = _norm(p["summary"]).strip()
    if p.get("family") in bank["skill_sets"]:
        plan["family"] = p["family"]
    if isinstance(p.get("emphasis"), str) and p["emphasis"].strip():
        plan["emphasis"] = _norm(p["emphasis"]).strip()[:400]
    given = [_norm(m).strip()[:140] for m in (p.get("missing") or []) if isinstance(m, str) and m.strip()]
    said = " ".join(given).lower()
    left = [t for t in base.get("missing", []) if t.lower() not in said]
    plan["missing"] = (given + (["Other tools the posting names: " + ", ".join(left)] if given and left else left))[:9]
    return plan, refused

# ---------------------------------------------------------------- the model
PROMPT = """You are choosing lines for a one-page resume aimed at ONE job posting. You may only select from the candidate's existing lines below; you may not write new lines, change wording, or add skills.

POSTING
Company: {company}
Role: {title}
Text: {text}

CANDIDATE'S LINES (id: text)
Experience entries and their bullets ("group" means choose at most one line from that group):
{exp}
Project lines (choose one per project):
{proj}
Honours (one per group):
{honors}
Certificates:
{certs}
Skills pool (use these exact items only), by heading:
{skills}

TASK
1. Order the experience entries and their bullets so the lines most relevant to this posting come first. Use 2 to 3 bullets per entry.
2. Pick the project wording, honours and certificates that best match.
3. Build 3 skills lines from the pool, most relevant items first.
4. Write "headline": the role line under the name, e.g. the posting's role title. No company name, no digits.
5. Write "summary": two sentences, 30 to 50 words, no "I". Use only facts and terms that appear in the candidate's lines above. Mirror the posting's vocabulary only where a line above supports it. No new numbers, tools or claims.
6. "missing": up to 6 things the posting asks for that none of the lines show (tools, experience). Be honest.
7. "emphasis": one sentence saying what you put first and why.

Return JSON only:
{{"family": "product|founders_office|operations|gtm|analytics|general", "headline": "", "summary": "",
  "experience": [{{"id": "", "bullets": ["bullet ids"]}}], "projects": ["project line ids"], "honors": ["ids"], "certs": ["ids"],
  "skills": [{{"label": "one of the headings", "items": ["exact pool items"]}}], "missing": [""], "emphasis": ""}}"""

def model_plan(con, env, bank, job):
    """Returns (proposal or None, model name, error). error 'wait' means every model for this work is used up."""
    from . import llm
    g = lambda b: " [group %s]" % b["group"] if b.get("group") else ""
    exp = "\n".join("%s (%s, %s)\n%s" % (e["id"], e["title"], e["sub"], "\n".join("  %s%s: %s" % (b["id"], g(b), b["text"]) for b in e["bullets"])) for e in bank["experience"])
    proj = "\n".join("%s\n%s" % (p["title"], "\n".join("  %s: %s" % (b["id"], b["text"]) for b in p["bullets"])) for p in bank["projects"])
    hon = "\n".join("  %s%s: %s %s" % (h["id"], g(h), h["label"], h["text"]) for h in bank["honors"])
    certs = "\n".join("  %s: %s" % (c["id"], c["text"]) for c in bank["certs"])
    skills = "\n".join("  %s: %s" % (k, ", ".join(v)) for k, v in bank["skills"].items())
    prompt = PROMPT.format(company=job.get("company", ""), title=job.get("title", ""), text=_norm(job.get("text", ""))[:7000], exp=exp, proj=proj, honors=hon, certs=certs, skills=skills)
    res, model, err, _ = llm.ask(con, env, "resume", prompt)
    if err or not isinstance(res, dict):
        return None, model, err or "the model did not return a plan"
    return res, model, ""

# ---------------------------------------------------------------- rendering
def _tex(s):
    s = _norm(s)
    out = []
    for ch in s:
        out.append({"\\": r"\textbackslash{}", "&": r"\&", "%": r"\%", "$": r"\$", "#": r"\#", "_": r"\_", "{": r"\{", "}": r"\}",
                    "~": r"\textasciitilde{}", "^": r"\textasciicircum{}"}.get(ch, ch))
    return "".join(out)

TEX_HEAD = r"""\documentclass[10pt,letterpaper]{article}
\usepackage[top=0.38in,bottom=0.38in,left=0.42in,right=0.42in]{geometry}
\usepackage[T1]{fontenc}
\usepackage{lmodern}
\usepackage{microtype}
\usepackage{xcolor}
\usepackage{titlesec}
\usepackage{enumitem}
\usepackage[hidelinks]{hyperref}
\ifdefined\pdfgentounicode\input{glyphtounicode}\pdfgentounicode=1\fi
\pagestyle{empty}
\setlength{\parindent}{0pt}
\setlength{\parskip}{0pt}
\definecolor{accent}{HTML}{173B57}
\titleformat{\section}{\large\bfseries\color{accent}}{}{0pt}{}[\titlerule]
\titlespacing*{\section}{0pt}{4.5pt}{2pt}
\setlist[itemize]{leftmargin=12pt,itemsep=0.5pt,topsep=1pt,parsep=0pt,partopsep=0pt}
\newcommand{\entry}[3]{\textbf{#1}\hfill{\small #2}\\[-1pt]\textit{#3}\par}
\newcommand{\project}[2]{\textbf{#1}\hfill{\small #2}\par}
\begin{document}
"""

def _resolved(bank, plan):
    """Turn ids into the actual text, in order."""
    ix = _index(bank)
    exp = [dict(ix["entry"][e["id"]], lines=[ix["bullet"][b]["text"] for b in e["bullets"]]) for e in plan["experience"]]
    pmeta = {p["id"]: p for p in bank["projects"]}
    proj = [{"title": pmeta[ix["proj"][b]["project"]]["title"],
             "date": pmeta[ix["proj"][b]["project"]].get("date", ""),
             "sub": pmeta[ix["proj"][b]["project"]].get("sub", ""),
             "line": ix["proj"][b]["text"]} for b in plan["projects"]]
    hon = [ix["honor"][h] for h in plan["honors"]]
    certs = [ix["cert"][c]["text"] for c in plan["certs"]]
    return exp, proj, hon, certs

def _coursework_line(bank, plan):
    presets = bank.get("education", {}).get("coursework_presets") or {}
    if not presets:
        return ""
    fam = plan.get("family", "general")
    if fam in ("analytics",) or "ai" in (plan.get("headline", "").lower()) and fam not in ("product", "founders_office", "gtm"):
        return presets.get("ai_analytics") or next(iter(presets.values()))
    return presets.get("business_product") or next(iter(presets.values()))

def render_tex(bank, plan, compact=0):
    h = bank["header"]
    exp, proj, hon, certs = _resolved(bank, plan)
    head = TEX_HEAD
    if compact >= 1:
        head = (head
                .replace("top=0.38in,bottom=0.38in,left=0.42in,right=0.42in", "top=0.34in,bottom=0.34in,left=0.40in,right=0.40in")
                .replace("{0pt}{4.5pt}{2pt}", "{0pt}{3.5pt}{1.5pt}")
                .replace("itemsep=0.5pt,topsep=1pt", "itemsep=0.2pt,topsep=0.5pt"))
    L = [head, r"\begin{center}", r"{\LARGE\bfseries %s}\\[2pt]" % _tex(h["name"]), r"{\normalsize %s}\\[4pt]" % _tex(plan["headline"]),
         r"%s \quad|\quad \href{mailto:%s}{%s} \quad|\quad" % (_tex(h["phone"]), h["email"], _tex(h["email"])),
         r"\href{%s}{LinkedIn} \quad|\quad %s" % (h["linkedin"], _tex(h["place"])), r"\end{center}", r"\vspace{-5pt}",
         r"\section*{PROFILE}", _tex(plan["summary"]), r"\section*{EXPERIENCE}"]
    for e in exp:
        L += [r"\entry{%s}{%s}{%s}" % (_tex(e["title"]), _tex(e["date"]), _tex(e["sub"])), r"\begin{itemize}"]
        L += [r"\item " + _tex(x) for x in e["lines"]] + [r"\end{itemize}"]
    L.append(r"\section*{SELECTED PROJECTS}")
    for p in proj:
        if p.get("sub"):
            L += [r"\entry{%s}{%s}{%s}" % (_tex(p["title"]), _tex(p.get("date", "")), _tex(p["sub"])), r"\begin{itemize}", r"\item " + _tex(p["line"]), r"\end{itemize}"]
        else:
            L += [r"\project{%s}{%s}" % (_tex(p["title"]), _tex(p.get("date", ""))), r"\begin{itemize}", r"\item " + _tex(p["line"]), r"\end{itemize}"]
    ed = bank["education"]
    cw = _coursework_line(bank, plan)
    L += [r"\section*{EDUCATION}", r"\entry{%s}{%s}{%s}" % (_tex(ed["title"]), _tex(ed["date"]), _tex(ed["sub"]))]
    if cw:
        L.append(r"{\small %s}\par" % _tex(cw))
    L.append(r"\section*{LEADERSHIP \& HONORS}")
    hl = [r"\textbf{%s}%s%s" % (_tex(x["label"]), " " if x["label"].endswith(":") else " - ", _tex(x["text"])) for x in hon]
    L.append("\\\\\n".join(hl))
    L += [r"\section*{CERTIFICATIONS \& LEARNING}", "\\\\\n".join(_tex(c) for c in certs), r"\section*{SKILLS}",
          "\\\\\n".join(r"\textbf{%s:} %s" % (_tex(s["label"]), _tex(_skill_text(s["items"]))) for s in plan["skills"]), r"\end{document}", ""]
    return "\n".join(L)

HTML_CSS = """@page{size:Letter;margin:0.38in 0.42in}*{box-sizing:border-box}body{font-family:Cambria,Georgia,'Times New Roman',serif;font-size:10pt;line-height:1.2;color:#000;margin:0}
h1{font-size:18pt;text-align:center;margin:0 0 2pt}.hl,.ct{text-align:center;margin:0}.hl{margin-bottom:3pt}.ct a{color:#000;text-decoration:none}
h2{font-size:11.5pt;color:#173B57;border-bottom:.6pt solid #173B57;margin:6pt 0 2pt;padding-bottom:1pt}p{margin:0}
.e{display:flex;justify-content:space-between;font-weight:bold}.e span{font-weight:normal;font-size:9.2pt}.s{font-style:italic}
.cw{font-size:9.3pt;margin-top:1pt}
ul{margin:1.5pt 0 2.5pt;padding-left:13pt}li{margin:0 0 0.5pt}"""

def render_html(bank, plan):
    h = bank["header"]
    exp, proj, hon, certs = _resolved(bank, plan)
    e_ = lambda s: hesc(_norm(s))
    H = ["<!doctype html><html lang='en'><head><meta charset='utf-8'><title>%s - Resume</title><style>%s</style></head><body>" % (e_(h["name"]), HTML_CSS),
         "<h1>%s</h1><p class='hl'>%s</p>" % (e_(h["name"]), e_(plan["headline"])),
         "<p class='ct'>%s &nbsp;|&nbsp; <a href='mailto:%s'>%s</a> &nbsp;|&nbsp; <a href='%s'>LinkedIn</a> &nbsp;|&nbsp; %s</p>" % (e_(h["phone"]), e_(h["email"]), e_(h["email"]), e_(h["linkedin"]), e_(h["place"])),
         "<h2>PROFILE</h2><p>%s</p><h2>EXPERIENCE</h2>" % e_(plan["summary"])]
    for e in exp:
        H.append("<p class='e'>%s<span>%s</span></p><p class='s'>%s</p><ul>%s</ul>" % (e_(e["title"]), e_(e["date"]), e_(e["sub"]), "".join("<li>%s</li>" % e_(x) for x in e["lines"])))
    H.append("<h2>SELECTED PROJECTS</h2>")
    for p in proj:
        dt = "<span>%s</span>" % e_(p["date"]) if p.get("date") else ""
        sub = "<p class='s'>%s</p>" % e_(p["sub"]) if p.get("sub") else ""
        H.append("<p class='e'>%s%s</p>%s<ul><li>%s</li></ul>" % (e_(p["title"]), dt, sub, e_(p["line"])))
    ed = bank["education"]
    cw = _coursework_line(bank, plan)
    H.append("<h2>EDUCATION</h2><p class='e'>%s<span>%s</span></p><p class='s'>%s</p>" % (e_(ed["title"]), e_(ed["date"]), e_(ed["sub"])))
    if cw:
        H.append("<p class='cw'>%s</p>" % e_(cw))
    H.append("<h2>LEADERSHIP &amp; HONORS</h2>" + "".join("<p><b>%s</b>%s%s</p>" % (e_(x["label"]), " " if x["label"].endswith(":") else " - ", e_(x["text"])) for x in hon))
    H.append("<h2>CERTIFICATIONS &amp; LEARNING</h2>" + "".join("<p>%s</p>" % e_(c) for c in certs))
    H.append("<h2>SKILLS</h2>" + "".join("<p><b>%s:</b> %s</p>" % (e_(s["label"]), e_(_skill_text(s["items"]))) for s in plan["skills"]))
    H.append("</body></html>")
    return "\n".join(H)

KEEP_CASE = ("Python", "SQL", "Pandas", "NumPy", "Scikit", "Power BI", "Tableau", "A/B", "Firebase", "Excel", "PowerPoint", "Google", "Git", "Docker", "Jira", "Notion", "HubSpot", "AI ", "LLM", "RAG", "MCP", "PRD", "GEO/", "MVP", "KPI", "MECE", "GTM", "OpenAI", "Anthropic", "Gemini", "Ollama", "GGUF", "n8n")
def _skill_text(items):
    """Join skill items preserving clean casing from the bank."""
    return ", ".join(items)

# ---------------------------------------------------------------- PDF
def _find(names, win_paths=()):
    for n in names:
        p = shutil.which(n)
        if p:
            return p
    for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA")):
        for rel in win_paths:
            if base and os.path.exists(os.path.join(base, rel)):
                return os.path.join(base, rel)
    return None

def pdf_tools():
    return {"latex": _find(["pdflatex"], [r"Programs\MiKTeX\miktex\bin\x64\pdflatex.exe", r"MiKTeX\miktex\bin\x64\pdflatex.exe"]),
            "browser": _find(["msedge", "google-chrome", "chrome", "chromium", "chromium-browser"],
                             [r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe"])}

def verify_pdf_ats(pdf_path, dump_txt=None, contains=()):
    """Run tools/verify_pdf.py --pages 1 --ascii-dates (+ optional --contains). Returns (passed, detail)."""
    vscript = path("tools", "verify_pdf.py")
    if not os.path.exists(vscript) or not pdf_path or not os.path.exists(pdf_path):
        return False, "verify_pdf.py or PDF missing"
    cmd = [sys.executable, vscript, pdf_path, "--pages", "1", "--ascii-dates"]
    if dump_txt:
        cmd += ["--dump-text", dump_txt]
    for term in (contains or []):
        if term:
            cmd += ["--contains", str(term)]
    try:
        r = subprocess.run(cmd, cwd=path(), capture_output=True, text=True, timeout=45)
        out = (r.stdout or r.stderr or "").strip()
        return (r.returncode == 0), out[:300]
    except Exception as ex:
        return False, str(ex)

def _pdf_pages(pdf):
    try:
        data = open(pdf, "rb").read()
    except Exception:
        return None
    n = len(re.findall(rb"/Type\s*/Page(?![s\w])", data))
    return n or None

def make_pdf(tex_path, html_path, pdf_path, tools=None):
    """Returns (engine or None, pages or None, error)."""
    tools = tools or pdf_tools()
    errs = []
    if tools.get("latex"):
        tmp = tempfile.mkdtemp(prefix="resume_")
        try:
            shutil.copy(tex_path, os.path.join(tmp, "r.tex"))
            r = subprocess.run([tools["latex"], "-interaction=nonstopmode", "-halt-on-error", "r.tex"], cwd=tmp, capture_output=True, timeout=120)
            log = ""
            try:
                log = open(os.path.join(tmp, "r.log"), encoding="latin-1").read()
            except Exception:
                pass
            if r.returncode == 0 and os.path.exists(os.path.join(tmp, "r.pdf")):
                shutil.copy(os.path.join(tmp, "r.pdf"), pdf_path)
                m = re.search(r"Output written on .*?\((\d+) page", log, re.S)
                return "pdflatex", (int(m.group(1)) if m else None), ""
            m = re.search(r"^! .*$", log, re.M)
            errs.append("pdflatex: " + (m.group(0) if m else "failed"))
        except Exception as ex:
            errs.append("pdflatex: %s" % ex)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    if tools.get("browser"):
        prof = tempfile.mkdtemp(prefix="resume_browser_")
        try:
            cmd = [tools["browser"], "--headless", "--disable-gpu", "--user-data-dir=" + prof, "--no-pdf-header-footer", "--print-to-pdf-no-header",
                   "--print-to-pdf=" + os.path.abspath(pdf_path), pathlib.Path(html_path).resolve().as_uri()]
            if os.name != "nt":
                cmd.insert(1, "--no-sandbox")
            if os.path.exists(pdf_path):
                os.replace(pdf_path, pdf_path + ".old")
            subprocess.run(cmd, capture_output=True, timeout=90)
            if os.path.exists(pdf_path) and os.path.getsize(pdf_path) > 1000:
                try:
                    os.remove(pdf_path + ".old")
                except Exception:
                    pass
                return os.path.basename(tools["browser"]).split(".")[0], _pdf_pages(pdf_path), ""
            if os.path.exists(pdf_path + ".old"):
                os.replace(pdf_path + ".old", pdf_path)
            errs.append("browser: no PDF was produced")
        except Exception as ex:
            errs.append("browser: %s" % ex)
        finally:
            shutil.rmtree(prof, ignore_errors=True)
    return None, None, "; ".join(errs) or "no PDF tool found (neither pdflatex nor Edge/Chrome)"

TRIM_ORDER = [("certs", "in_progress"), ("honors", "debate"), ("bullet", "ph_arch"), ("honors", "aspire"), ("certs", "summer_analytics"), ("lastbullet", None)]
def _trim(plan):
    """Remove the least important optional line. Returns its name, or None when nothing is left to remove."""
    for kind, key in TRIM_ORDER:
        if kind in ("certs", "honors") and key in plan[kind]:
            plan[kind].remove(key); return key
        if kind == "bullet":
            for e in plan["experience"]:
                if key in e["bullets"]:
                    e["bullets"].remove(key); return key
        if kind == "lastbullet":
            for e in reversed(plan["experience"]):
                if len(e["bullets"]) > 2:
                    return e["bullets"].pop()
    return None

def _safe(s, n=40):
    s = re.sub(r"[^A-Za-z0-9]+", "_", _norm(s).replace("'", "")).strip("_")
    return s[:n].rstrip("_") or "x"

def build(bank, plan, job, tools=None):
    """Write the files for one resume, auto-fit to 1 page, and run mandatory ATS verification. Returns a record dict."""
    folder = path(*OUT, "%s - %s" % (_safe(job.get("company", "Company"), 30).replace("_", " "), _safe(job.get("title", "Role"), 40).replace("_", " ")))
    os.makedirs(folder, exist_ok=True)
    candidate_name = _safe((bank.get("header") or {}).get("name") or "Candidate", 30)
    stem = "%s_%s_%s" % (candidate_name, _safe(job.get("company", "Company"), 24), _safe(job.get("title", "Role"), 32))
    tex_p, html_p, pdf_p = (os.path.join(folder, stem + ext) for ext in (".tex", ".html", ".pdf"))
    ats_txt = os.path.join(folder, "ats_text_layer.txt")
    tools = tools or pdf_tools()
    trimmed, engine, pages, err, compact = [], None, None, "", 0
    for _ in range(8):
        with open(tex_p, "w", encoding="utf-8") as f:
            f.write(render_tex(bank, plan, compact=compact))
        with open(html_p, "w", encoding="utf-8") as f:
            f.write(render_html(bank, plan))
        engine, pages, err = make_pdf(tex_p, html_p, pdf_p, tools)
        if not engine or not pages or pages <= 1:
            break
        if compact == 0:
            compact = 1
            continue
        cut = _trim(plan)
        if not cut:
            break
        trimmed.append(cut)
    ats_pass, ats_note = (False, "no PDF built")
    jd_terms = plan.get("jd_terms") or []
    if engine and os.path.exists(pdf_p):
        # Verify 1-page + ASCII dates + dump text; also verify JD terms that appear in rendered skills/body
        ats_pass, ats_note = verify_pdf_ats(pdf_p, dump_txt=ats_txt, contains=[])
        if ats_pass and jd_terms and os.path.exists(ats_txt):
            raw_low = open(ats_txt, encoding="utf-8", errors="replace").read().lower()
            present_terms = [t for t in jd_terms if t.lower() in raw_low]
            if present_terms:
                ats_pass, ats_note = verify_pdf_ats(pdf_p, dump_txt=ats_txt, contains=present_terms)
    return {"folder": folder, "tex": tex_p, "html": html_p, "pdf": pdf_p if engine else "", "engine": engine or "",
            "pages": pages, "pdf_error": err, "trimmed": trimmed, "compact": compact,
            "ats_pass": ats_pass, "ats_note": ats_note, "jd_terms": jd_terms}

def write_notes(bank, plan, job, rec, mode, refused):
    exp, proj, hon, certs = _resolved(bank, plan)
    L = ["# Resume for %s at %s" % (job.get("title", ""), job.get("company", "")), "",
         "Posting: %s" % (job.get("url") or "not given"), "Built: %s by %s" % (rec["built"], mode), ""]
    if rec["pdf"]:
        L.append("PDF: `%s` (%s page%s, made with %s%s)" % (os.path.basename(rec["pdf"]), rec["pages"] or "?", "" if rec["pages"] == 1 else "s", rec["engine"], ", compact spacing" if rec.get("compact") else ""))
        L.append("ATS Gate (`verify_pdf.py --pages 1 --ascii-dates`): **%s** — %s" % ("PASS" if rec.get("ats_pass") else "FAIL", rec.get("ats_note", "")))
    else:
        L += ["**No PDF was made** (%s). Open the .html file in Edge or Chrome and print it to PDF (margins: default, headers and footers: off)." % rec["pdf_error"]]
    if rec.get("jd_terms"):
        L.append("JD ATS keywords verified in bank: %s" % ", ".join(rec["jd_terms"]))
    L += ["", "## What it leads with", plan.get("emphasis", ""), "", "Role line: %s" % plan["headline"], "", "Profile: %s" % plan["summary"], "", "Order of lines:"]
    for e in exp:
        L.append("- %s" % e["title"])
        L += ["  - %s" % x for x in e["lines"]]
    L += ["- Project: %s" % p["title"] for p in proj]
    L += ["", "## What the posting asks for that this resume does not show"]
    L += ["- %s" % m for m in plan.get("missing", [])] or ["Nothing obvious."]
    L += ["", "If you do have one of these, tell Claude and it goes into `profile\\resume_bank.json`. If not, leave it off; the resume only states what is in that file."]
    if rec["trimmed"]:
        L += ["", "Dropped to keep it to one page: %s." % ", ".join(rec["trimmed"])]
    if refused:
        L += ["", "## Refused during checking", "The tailoring step proposed these and they were thrown out:"] + ["- %s" % r for r in refused]
    L += ["", "Read it once before you send it."]
    with open(os.path.join(rec["folder"], "notes.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")

def load_index():
    try:
        with open(path(*OUT, "index.json"), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}

def save_index(ix):
    os.makedirs(path(*OUT), exist_ok=True)
    with open(path(*OUT, "index.json"), "w", encoding="utf-8") as f:
        json.dump(ix, f, ensure_ascii=False, indent=1)
    rows = sorted(ix.values(), key=lambda r: r.get("built", ""), reverse=True)
    L = ["# Tailored resumes", "", "One folder per role. Each has the PDF to send, the .tex and .html it was made from, and notes.md (what it leads with, and what the posting asks for that you do not show).", "",
         "| Company | Role | Built | Made by | PDF | Not shown on the resume | Posting |", "|---|---|---|---|---|---|---|"]
    for r in rows:
        L.append("| %s | %s | %s | %s | %s | %s | %s |" % (r.get("company", ""), r.get("title", ""), r.get("built", "")[:10], r.get("mode", ""),
                 os.path.basename(r["pdf"]) if r.get("pdf") else "none (print the .html)", ", ".join(r.get("missing", [])) or "-", r.get("url", "")))
    with open(path(*OUT, "README.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")

def make(bank, job, con=None, env=None, proposal=None, by="", tools=None):
    """Build one resume. job: {id, company, title, url, text}. proposal: a ready plan (plan B or by hand); without one, the model is asked.
    Returns (record, error). error 'wait' means the model chain was used up and the rule-based version was built instead."""
    from . import db
    bank = scoped(bank, job)
    base = rules_plan(bank, job.get("title", ""), job.get("text", ""))
    refused, err, mode = [], "", "keyword rules"
    if proposal is not None:
        plan, refused = validate(bank, proposal, base)
        mode = by or "a prepared plan"
    elif con is not None and env is not None:
        prop, model, err = model_plan(con, env, bank, job)
        if prop:
            plan, refused = validate(bank, prop, base)
            mode = model
        else:
            plan = base
    else:
        plan = base
    rec = build(bank, plan, job, tools)
    rec.update(id=str(job.get("id") or job.get("url") or job.get("title")), company=job.get("company", ""), title=job.get("title", ""), url=job.get("url", ""),
               built=db.now(), mode=mode, missing=plan.get("missing", []), refused=len(refused), emphasis=plan.get("emphasis", ""), headline=plan.get("headline", ""))
    write_notes(bank, plan, job, rec, mode, refused)
    ix = load_index()
    ix[rec["id"]] = {k: (os.path.relpath(v, path()) if k in ("folder", "tex", "html", "pdf") and v else v) for k, v in rec.items()}
    save_index(ix)
    return rec, err

def master(bank, tools=None):
    """The full master resume: uses top experience, projects, honors, and certs from profile/resume_bank.json."""
    plan = rules_plan(bank, "", "")
    exp = [{"id": e["id"], "bullets": [b["id"] for b in e.get("bullets", [])[:3]]} for e in bank.get("experience", [])[:3]]
    projs = [p["bullets"][0]["id"] for p in bank.get("projects", []) if p.get("bullets")][:4]
    honors = [h["id"] for h in bank.get("honors", [])[:5]]
    certs = [c["id"] for c in bank.get("certs", []) if c.get("id") != "in_progress"]
    plan.update(family="general", headline=bank["headlines"]["general"], summary=bank["summaries"]["general"],
                certs=certs,
                experience=exp,
                projects=projs,
                honors=honors,
                skills=_skill_lines(bank, bank["skill_sets"]["general"]), emphasis="The general version built from your master resume bank.", missing=[])
    return make(bank, {"id": "master", "company": "Master", "title": "General resume", "url": "", "text": ""}, proposal=plan, by="the master file", tools=tools)
