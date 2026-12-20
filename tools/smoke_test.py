"""Clean smoke test for a fresh clone (uses *.example.* templates and a temp dir; touches no personal data)."""
import json
import os
import sqlite3
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from jobhunt import db, rules, resume, outreach  # noqa: E402


def main():
    checks = []

    # 1. Database schema initializes cleanly in an isolated temp folder
    tmp = tempfile.mkdtemp(prefix="jobhunt_smoke_")
    tmp_db = os.path.join(tmp, "jobhunt.db")
    con = sqlite3.connect(tmp_db)
    con.row_factory = sqlite3.Row
    con.executescript(db.SCHEMA)
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    checks.append(("db schema tables", {"companies", "jobs", "yc_companies", "targets", "outreach"}.issubset(tables)))
    con.close()

    # 2. Rules engine works
    verdict, reason, loc = rules.judge("Product Operations Intern", "Internship", "Remote - Worldwide")
    checks.append(("rules.judge sample role", verdict in ("pass", "maybe")))

    # 3. Resume bank example renders TeX + HTML without errors
    bank_path = os.path.join(ROOT, "profile", "resume_bank.example.json")
    bank = json.load(open(bank_path, encoding="utf-8"))
    bank = resume.scoped(bank, {"company": "Acme"})
    base = resume.rules_plan(bank, "Product Intern", "Product strategy, Python, SQL, Excel, market sizing, Tableau")
    plan, refused = resume.validate(bank, base, base)
    tex = resume.render_tex(bank, plan)
    html = resume.render_html(bank, plan)
    checks.append(("resume example renders TeX", "\\begin{document}" in tex and "Your Name" in tex))
    checks.append(("resume example renders HTML", "<html" in html.lower() and "Your Name" in html))

    # 4. Stretch_ATS skill only appears when matched in JD
    checks.append(("Stretch_ATS injection works", "Tableau" in tex and "HubSpot" not in tex))

    # 5. Fact bank example loads cleanly
    fb = json.load(open(os.path.join(ROOT, "profile", "fact_bank.example.json"), encoding="utf-8"))
    checks.append(("fact_bank.example.json valid", bool(fb.get("facts") and fb.get("signature"))))

    # 6. Outreach helper handles generic target safely
    ok = outreach.company_id("Acme Labs Pvt Ltd") == outreach.company_id("Acme AI")
    checks.append(("outreach.company_id normalization", ok))

    failed = 0
    for name, passed in checks:
        print(("PASS  " if passed else "FAIL  ") + name)
        if not passed:
            failed += 1
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
