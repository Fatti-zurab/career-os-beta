"""Live source test. Standard library only.
Run from the project folder:   python tools\\source_test.py
Writes output/source_test_report.md and output/source_test_report.json
It only reads public job feeds; it sends nothing about you."""
import json, re, sys, time, urllib.request, urllib.error, os, datetime

UA = {"User-Agent": "personal-job-search-test/0.1 (individual job seeker)", "Accept": "application/json"}
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "output")
LIMIT = 150
for i, a in enumerate(sys.argv):
    if a == "--limit" and i + 1 < len(sys.argv):
        LIMIT = int(sys.argv[i + 1])

def get(url, timeout=20):
    """Return (status, parsed_json_or_None, bytes, error)."""
    try:
        req = urllib.request.Request(url, headers=UA)
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            try:
                return r.status, json.loads(raw), len(raw), ""
            except Exception:
                return r.status, None, len(raw), "not json"
    except urllib.error.HTTPError as e:
        return e.code, None, 0, str(e.reason)
    except Exception as e:
        return 0, None, 0, type(e).__name__ + ": " + str(e)[:80]

JUNIOR = re.compile(r"\b(intern|internship|associate|junior|entry|graduate|new grad|fellow|apprentice|trainee|founder'?s? office|chief of staff|analyst|rotational)\b", re.I)
SENIOR = re.compile(r"\b(senior|sr\.?|staff|principal|lead|director|head of|vp|vice president|manager ii|iii)\b", re.I)
TRACK = re.compile(r"\b(product|apm|strategy|operations|bizops|founder|chief of staff|gtm|go-to-market|growth|business development|partnerships|marketing|sales|generalist)\b", re.I)
GEO = re.compile(r"\b(india|bengaluru|bangalore|gurgaon|gurugram|delhi|mumbai|hyderabad|pune|noida|apac|asia|worldwide|anywhere|global|emea/apac)\b", re.I)

def norm_ashby(d):
    for j in (d or {}).get("jobs", []):
        comp = (j.get("compensation") or {}).get("compensationTierSummary") or ""
        yield {"title": j.get("title", ""), "loc": " ".join(str(x) for x in [j.get("location"), j.get("workplaceType"), "remote" if j.get("isRemote") else ""] if x),
               "type": j.get("employmentType", ""), "url": j.get("jobUrl", ""), "pay": comp}

def norm_greenhouse(d):
    for j in (d or {}).get("jobs", []):
        yield {"title": j.get("title", ""), "loc": (j.get("location") or {}).get("name", ""), "type": "", "url": j.get("absolute_url", ""), "pay": ""}

def norm_lever(d):
    for j in d if isinstance(d, list) else []:
        c = j.get("categories") or {}
        yield {"title": j.get("text", ""), "loc": " ".join(str(x) for x in [c.get("location"), j.get("workplaceType"), j.get("country")] if x),
               "type": c.get("commitment", ""), "url": j.get("hostedUrl", ""), "pay": json.dumps(j.get("salaryRange")) if j.get("salaryRange") else ""}

ATS = [
    ("ashby", "https://api.ashbyhq.com/posting-api/job-board/{s}?includeCompensation=true", norm_ashby),
    ("greenhouse", "https://boards-api.greenhouse.io/v1/boards/{s}/jobs", norm_greenhouse),
    ("lever", "https://api.lever.co/v0/postings/{s}?mode=json", norm_lever),
]

report = {"run_at": datetime.datetime.now().isoformat(timespec="seconds"), "endpoints": [], "ats": {}, "matches": [], "notes": []}

def probe(name, url):
    st, d, n, err = get(url)
    size = len(d) if isinstance(d, (list, dict)) else 0
    keys = list(d.keys())[:12] if isinstance(d, dict) else (list(d[0].keys())[:12] if isinstance(d, list) and d and isinstance(d[0], dict) else [])
    report["endpoints"].append({"name": name, "url": url, "status": st, "bytes": n, "items_or_keys": size, "top_keys": keys, "error": err})
    print(f"[{st}] {name}  ({n} bytes) {err}")
    return d

print("1/3 Checking individual endpoints...")
probe("HN job stories", "https://hacker-news.firebaseio.com/v0/jobstories.json")
probe("Himalayas browse", "https://himalayas.app/jobs/api?limit=20")
probe("Himalayas search entry-level worldwide", "https://himalayas.app/jobs/api/search?seniority=Entry-level&worldwide=true")
probe("Himalayas search intern", "https://himalayas.app/jobs/api/search?employment_type=Intern")
probe("Himalayas search country India", "https://himalayas.app/jobs/api/search?country=India&seniority=Entry-level")
probe("Jobicy", "https://jobicy.com/api/jobs?count=20")
probe("Workable sample", "https://www.workable.com/api/accounts/workable?details=false")

print("2/3 Loading YC company directory mirror...")
yc = probe("YC hiring companies (yc-oss mirror)", "https://yc-oss.github.io/api/companies/hiring.json")
cands = []
if isinstance(yc, list):
    report["notes"].append(f"YC hiring companies in mirror: {len(yc)}")
    def score(c):
        blob = " ".join(str(c.get(k, "")) for k in ("regions", "all_locations", "tags", "industries", "one_liner")).lower()
        s = 0
        if "india" in blob: s += 3
        if "remote" in blob: s += 2
        if "ai" in blob or "artificial intelligence" in blob: s += 1
        ts = c.get("team_size") or 0
        if isinstance(ts, int) and 3 <= ts <= 60: s += 1
        return s
    yc.sort(key=score, reverse=True)
    cands = [c for c in yc if score(c) >= 2][:LIMIT]
    report["notes"].append(f"YC companies scored as India/remote-leaning: {len([c for c in yc if score(c) >= 2])}; testing first {len(cands)}")

print(f"3/3 Guessing careers feeds for {len(cands)} companies (takes a few minutes)...")
stats = {a[0]: {"tried": 0, "found": 0, "jobs": 0, "errors": {}} for a in ATS}
found_companies = []
for i, c in enumerate(cands):
    slug = (c.get("slug") or "").strip().lower()
    if not slug:
        continue
    for name, tmpl, norm in ATS:
        stats[name]["tried"] += 1
        st, d, n, err = get(tmpl.format(s=slug), timeout=15)
        time.sleep(0.4)
        if st != 200 or d is None:
            if st not in (404, 0, 200):
                stats[name]["errors"][str(st)] = stats[name]["errors"].get(str(st), 0) + 1
            if st == 0:
                stats[name]["errors"]["network"] = stats[name]["errors"].get("network", 0) + 1
            continue
        jobs = list(norm(d))
        if not jobs:
            continue
        stats[name]["found"] += 1
        stats[name]["jobs"] += len(jobs)
        found_companies.append({"company": c.get("name"), "slug": slug, "ats": name, "jobs": len(jobs), "team_size": c.get("team_size"), "batch": c.get("batch")})
        for j in jobs:
            t = j["title"] + " " + j["type"]
            junior = bool(JUNIOR.search(t)) and not SENIOR.search(j["title"])
            if junior and TRACK.search(j["title"]):
                report["matches"].append({"company": c.get("name"), "ats": name, **j, "geo_hint": bool(GEO.search(j["loc"]))})
        break
    if (i + 1) % 25 == 0:
        print(f"   {i + 1}/{len(cands)} companies checked, {len(found_companies)} feeds found, {len(report['matches'])} junior track roles so far")

report["ats"] = stats
report["found_companies"] = found_companies
os.makedirs(OUT, exist_ok=True)
with open(os.path.join(OUT, "source_test_report.json"), "w", encoding="utf-8") as f:
    json.dump(report, f, indent=2)

L = ["# Source test report", "", "Run at: " + report["run_at"], "", "## Endpoints", "", "| Source | Status | Bytes | Error |", "|---|---|---|---|"]
for e in report["endpoints"]:
    L.append(f"| {e['name']} | {e['status']} | {e['bytes']} | {e['error']} |")
L += ["", "## Careers feeds found by guessing the company slug", "", "| System | Tried | Feeds found | Jobs | Errors |", "|---|---|---|---|---|"]
for k, v in stats.items():
    L.append(f"| {k} | {v['tried']} | {v['found']} | {v['jobs']} | {json.dumps(v['errors'])} |")
L += ["", "## Notes", ""] + ["- " + n for n in report["notes"]]
geo = [m for m in report["matches"] if m["geo_hint"]]
L += ["", f"## Junior roles in your tracks: {len(report['matches'])} (with an India/APAC/worldwide location hint: {len(geo)})", "", "| Company | Title | Location | Type | Pay | Link |", "|---|---|---|---|---|---|"]
for m in sorted(report["matches"], key=lambda m: not m["geo_hint"])[:80]:
    L.append(f"| {m['company']} | {m['title']} | {m['loc']} | {m['type']} | {str(m['pay'])[:40]} | {m['url']} |")
with open(os.path.join(OUT, "source_test_report.md"), "w", encoding="utf-8") as f:
    f.write("\n".join(L) + "\n")
print("\nDone. Report saved to output\\source_test_report.md")
print(f"Feeds found: {len(found_companies)} | junior track roles: {len(report['matches'])} | with location hint: {len(geo)}")
