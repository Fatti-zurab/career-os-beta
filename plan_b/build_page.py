#!/usr/bin/env python3
"""Build a clean, personal Job Hunt Board at plan_b/pages/index.html from your own local files only.

Reads (read-only on SQLite):
  - data/jobhunt.db (optional; created by `python run.py seed`)
  - plan_b/screened.jsonl (optional)
  - plan_b/outreach.jsonl (optional)
  - plan_b/work/role_status.json (optional)
  - plan_b/work/fellowships.json (optional)
  - output/resumes/index.json (optional)
  - config/lookup_providers.json, config/models.json, .env
  - profile/form_defaults.json, profile/fact_bank.json (optional)
"""
import datetime as dt
import json
import os
import sqlite3
from urllib.parse import quote

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load_json(rel, default):
    p = os.path.join(ROOT, rel)
    if not os.path.exists(p):
        return default
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def load_jsonl(rel):
    p = os.path.join(ROOT, rel)
    if not os.path.exists(p):
        return []
    out = []
    with open(p, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    out.append(json.loads(line))
                except Exception:
                    pass
    return out


def load_env():
    env = {}
    p = os.path.join(ROOT, ".env")
    if os.path.exists(p):
        with open(p, encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def open_db_ro():
    p = os.path.join(ROOT, "data", "jobhunt.db")
    if not os.path.exists(p):
        return None
    try:
        uri = "file:%s?mode=ro&immutable=1" % p.replace("\\", "/")
        con = sqlite3.connect(uri, uri=True, timeout=30)
        con.row_factory = sqlite3.Row
        con.execute("SELECT 1 FROM jobs LIMIT 1")
        return con
    except Exception:
        return None


def main():
    env = load_env()
    settings = load_json("config/settings.json", {})
    fact_bank = load_json("profile/fact_bank.json", {})
    sig = fact_bank.get("signature", "")
    user_email = (settings.get("outreach_from_email") or "").strip()
    drafts_url = (
        f"https://mail.google.com/mail/?authuser={quote(user_email)}#drafts"
        if user_email
        else "https://mail.google.com/mail/#drafts"
    )

    con = open_db_ro()
    ri = load_json("output/resumes/index.json", {})
    ready_pdfs = {v.get("url"): os.path.basename(v.get("pdf") or "") for v in ri.values() if v.get("pdf")}
    resumes = sorted(
        [
            dict(
                company=v.get("company", ""),
                role=v.get("title", ""),
                file=os.path.basename(v.get("pdf") or v.get("html") or ""),
                by=v.get("mode", ""),
                built=str(v.get("built", ""))[:10],
                leads=v.get("emphasis", ""),
                missing=v.get("missing", []),
                url=v.get("url", ""),
                pdf=bool(v.get("pdf")),
            )
            for v in ri.values()
        ],
        key=lambda x: (x["company"] == "Master", x["company"], x["role"]),
    )

    # Screened roles (deduped by id, latest wins)
    screened = {}
    for r in load_jsonl("plan_b/screened.jsonl"):
        if r.get("id"):
            screened[r["id"]] = r

    roles = []
    for jid, r in screened.items():
        if r.get("verdict") not in ("apply", "maybe"):
            continue
        url = r.get("url") or ""
        roles.append(
            dict(
                id=jid,
                verdict=r.get("verdict"),
                fit=r.get("fit") or 0,
                company=r.get("company") or "",
                role=r.get("title") or "",
                url=url,
                pay=f"${r['pay_usd_month']}/mo" if r.get("pay_usd_month") else "Not listed",
                why=r.get("reason") or "",
                resume=ready_pdfs.get(url, ""),
                india=r.get("india_eligible", ""),
            )
        )
    roles.sort(key=lambda x: (x["verdict"] != "apply", -(x["fit"] or 0), x["company"]))

    # Outreach records
    outreach_rows = []
    for o in load_jsonl("plan_b/outreach.jsonl"):
        subj = o.get("subject") or ""
        body = (o.get("body") or "") + (("\n\n" + sig) if sig and sig not in (o.get("body") or "") else "")
        gmail = "https://mail.google.com/mail/?view=cm&fs=1&su=%s&body=%s" % (quote(subj), quote(body))
        if user_email:
            gmail += "&authuser=" + quote(user_email)
        outreach_rows.append(
            dict(
                company=o.get("company", ""),
                founder=o.get("founder", ""),
                to=o.get("to", ""),
                draft_to=o.get("to", ""),
                to_note=o.get("notes", ""),
                contact_state="founder" if o.get("to") else "missing",
                what=o.get("what", ""),
                where=o.get("where", ""),
                role=o.get("role", ""),
                project=o.get("project", ""),
                proof=o.get("proof", ""),
                proof_status=o.get("proof_status", ""),
                proof_link=o.get("proof_link", ""),
                proof_todo=o.get("proof_todo", ""),
                funding=o.get("funding", ""),
                funding_url=o.get("funding_url", ""),
                site=o.get("website", ""),
                yc=o.get("yc_url", ""),
                jobs=o.get("jobs_url", ""),
                jobs_note=o.get("jobs_note", ""),
                linkedin=o.get("linkedin", ""),
                linkedin_label="LinkedIn",
                subject=subj,
                body=body,
                gmail=gmail,
            )
        )

    # Funding & Telegram drafts from local DB (if present)
    funding = []
    tg_rows = []
    db_counts = dict(companies=0, jobs=0, targets=0)
    if con is not None:
        try:
            db_counts["companies"] = con.execute("SELECT COUNT(*) FROM companies").fetchone()[0]
            db_counts["jobs"] = con.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
            db_counts["targets"] = con.execute("SELECT COUNT(*) FROM targets").fetchone()[0]
        except Exception:
            pass
        try:
            for t in con.execute(
                """SELECT name, funding_round, funding_usd_m, funding_date, website, founders, funding_url, sector, city
                   FROM targets WHERE funding_date IS NOT NULL ORDER BY funding_date DESC LIMIT 40"""
            ):
                amt = f"${t['funding_usd_m']:g}M" if t["funding_usd_m"] else "Undisclosed"
                funding.append(
                    dict(
                        startup=t["name"] or "",
                        stage=t["funding_round"] or "",
                        amount=amt,
                        sector=t["sector"] or "",
                        city=t["city"] or "",
                        founders="",
                        announced=t["funding_date"] or "",
                        website=t["website"] or "",
                        source=t["funding_url"] or "",
                        fresh=False,
                        note="",
                    )
                )
        except Exception:
            pass
        try:
            for o in con.execute("SELECT * FROM outreach WHERE status='drafted' ORDER BY id DESC LIMIT 30"):
                subj = o["subject"] or ""
                body = o["body"] or ""
                to_addr = (o["notes"] or "").replace("to:", "").strip() if (o["notes"] or "").startswith("to:") else ""
                gmail = "https://mail.google.com/mail/?view=cm&fs=1&su=%s&body=%s" % (quote(subj), quote(body))
                if user_email:
                    gmail += "&authuser=" + quote(user_email)
                tg_rows.append(
                    dict(
                        company=o["company"] or "",
                        site="",
                        subject=subj,
                        to=to_addr,
                        verified="",
                        created=str(o["created"] or "")[:10],
                        body=body,
                        gmail=gmail,
                    )
                )
        except Exception:
            pass

    # Lookup services
    lookup_raw = load_json("config/lookup_providers.json", [])
    lookup = []
    if isinstance(lookup_raw, list):
        for p in lookup_raw:
            ev = p.get("env_var") or ""
            lookup.append(
                dict(
                    name=p.get("name", ""),
                    free=p.get("free_allowance", ""),
                    env=ev,
                    signup=p.get("signup_url", ""),
                    wired=bool(p.get("finder")),
                    key=bool(ev and env.get(ev)),
                    off=False,
                    out=False,
                )
            )

    # Model fallback chains
    models_raw = load_json("config/models.json", {})
    fallback = []
    if isinstance(models_raw, dict):
        for work, cfg in models_raw.items():
            if work.startswith("_"):
                continue
            chain = cfg.get("chain", cfg) if isinstance(cfg, dict) else cfg
            if isinstance(chain, list):
                fallback.append(
                    dict(
                        work=work,
                        chain=[str(x.get("model") if isinstance(x, dict) else x) for x in chain],
                        empty="Resumes automatically on the next run once quota resets.",
                    )
                )

    fellowships = load_json("plan_b/work/fellowships.json", {"items": []})
    role_status = load_json("plan_b/work/role_status.json", {})
    stamp = dt.datetime.now().strftime("%d %b %Y, %H:%M")

    data = dict(
        stamp=stamp,
        drafts_url=drafts_url,
        roles=roles,
        role_status=role_status,
        resumes=resumes,
        outreach=outreach_rows,
        telegram=tg_rows,
        funding=funding,
        lookup=lookup,
        fallback=fallback,
        fellowships=fellowships,
        eligibility_profile=None,
        gaps=[
            dict(
                gap="Personal setup",
                status="needs" if not fact_bank else "built",
                state="Fill profile/fact_bank.json, profile/resume_bank.json, profile/form_defaults.json, config/settings.json, and .env from the *.example.* templates.",
                fix="Copy each *.example.* file, remove .example, and add your own details.",
                effort="10 minutes",
            )
        ],
        guide=dict(
            role_sub="Roles screened against your own profile and saved locally in plan_b/screened.jsonl.",
            plans=[
                dict(
                    name="Plan A (Automated)",
                    what="Scans ATS feeds + Himalayas, screens with free LLM APIs, drafts outreach, builds 1-page resumes.",
                    runs="python run.py all",
                    cost="Free tiers + optional API keys",
                    good="Bulk scanning and daily automation",
                    weak="Limited by free API rate limits",
                ),
                dict(
                    name="Plan B (Human-in-the-loop)",
                    what="Review batches exported by plan_b/pb.py and record verdicts into your local board.",
                    runs="python plan_b/pb.py roles",
                    cost="Included with your own AI editor/CLI",
                    good="High-precision screening and tailored outreach",
                    weak="Manual batch review",
                ),
            ],
            numbers=[
                ["Company feeds in local DB", db_counts["companies"]],
                ["Jobs in local DB", db_counts["jobs"]],
                ["Targets in local DB", db_counts["targets"]],
                ["Screened roles shown", len(roles)],
                ["Tailored resumes built", len([r for r in resumes if r["company"] != "Master"])],
                ["Outreach drafts logged", len(outreach_rows)],
            ],
            unproven=["This board starts empty for each new user — your data never mixes with anyone else's."],
            routine=[
                ["Setup once", "Copy *.example.* files, fill your own profile & .env, run `python run.py seed`."],
                ["Daily", "Run `python run.py scan`, screen roles, tailor resumes, review drafts before sending manually."],
            ],
            decide=["Adjust pay thresholds, location rules, and target roles in config/settings.json anytime."],
        ),
    )

    tpl = open(os.path.join(ROOT, "plan_b", "page_template.html"), encoding="utf-8").read()
    out_dir = os.path.join(ROOT, "plan_b", "pages")
    os.makedirs(out_dir, exist_ok=True)
    out_html = os.path.join(out_dir, "index.html")
    with open(out_html, "w", encoding="utf-8") as f:
        f.write(tpl.replace("/*DATA*/", json.dumps(data, ensure_ascii=False).replace("</", "<\\/")))
    print(f"roles={len(roles)} resumes={len(resumes)} outreach={len(outreach_rows)} funding={len(funding)}")


if __name__ == "__main__":
    main()
