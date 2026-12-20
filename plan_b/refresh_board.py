#!/usr/bin/env python3
"""Self-updating board refresher for Career OS.

Usage:
  python plan_b/refresh_board.py           # fast rebuild of plan_b/pages/index.html
  python plan_b/refresh_board.py --audit   # live URL expiry audit (GH/Lever/Ashby/Himalayas) + rebuild

Strictly read-only on data/jobhunt.db (only reads via build_page.py).
"""
import argparse
import concurrent.futures
import datetime
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
AUDIT_PATH = os.path.join(HERE, "work", "role_url_audit.json")
EXPIRED_PATH = os.path.join(HERE, "work", "expired_urls.json")
BUILD_SCRIPT = os.path.join(HERE, "build_page.py")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"


def _fetch(url, timeout=15):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/html,application/json,*/*"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read(250000).decode("utf-8", errors="replace")
            return r.status, r.geturl(), body
    except urllib.error.HTTPError as e:
        body = ""
        try:
            body = e.read(100000).decode("utf-8", errors="replace")
        except Exception:
            pass
        return e.code, e.geturl(), body
    except Exception as e:
        return -1, url, str(e)


def _check_himalayas(item, now_ts):
    url = item["url"]
    m = re.search(r"himalayas\.app/companies/([^/]+)/jobs/([^/?#]+)", url)
    slug = m.group(2) if m else ""
    for query in (item["company"], item["role"][:50]):
        q = urllib.parse.quote(query)
        code, _, body = _fetch(f"https://himalayas.app/jobs/api/search?q={q}&limit=20")
        if code != 200:
            if query == item["company"]:
                return item.get("status", "OPEN"), f"Himalayas API HTTP {code} (kept)", ""
            continue
        try:
            jobs = json.loads(body).get("jobs") or []
        except Exception:
            return item.get("status", "OPEN"), "Himalayas API parse error (kept)", ""
        for j in jobs:
            guid = str(j.get("guid") or "")
            if slug and slug in guid:
                exp = j.get("expiryDate")
                if exp and int(exp) < now_ts:
                    return "EXPIRED", f"Himalayas API expired (exp={exp})", j.get("title", "")
                return "OPEN", f"Himalayas API active (exp={exp})", j.get("title", "")
    return "EXPIRED", "Not found in Himalayas live search", ""


def _check_one(item, now_ts):
    url = item.get("url", "")
    if not url:
        return item
    if "himalayas.app/" in url:
        st, reason, title = _check_himalayas(item, now_ts)
        return dict(item, status=st, reason=reason, title=title or item.get("title", ""))
    gm = re.search(r"greenhouse\.io/([^/]+)/jobs/(\d+)", url)
    if gm:
        board, jid = gm.group(1), gm.group(2)
        code, _, body = _fetch(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{jid}")
        if code == 404:
            return dict(item, status="EXPIRED", reason="Greenhouse API 404 (closed)")
        if code == 200:
            try:
                t = json.loads(body).get("title", "")
            except Exception:
                t = ""
            return dict(item, status="OPEN", reason="Greenhouse API 200 (active)", title=t or item.get("title", ""))
    code, final_url, body = _fetch(url)
    tm = re.search(r"<title[^>]*>(.*?)</title>", body, re.I | re.S)
    title = re.sub(r"\s+", " ", tm.group(1)).strip()[:90] if tm else ""
    low = body.lower()
    if code in (404, 410):
        return dict(item, status="EXPIRED", reason=f"HTTP {code}", title=title)
    if code == -1:
        return dict(item, status=item.get("status", "OPEN"), reason=f"Network error (kept): {body[:60]}", title=title)
    if "greenhouse.io" in final_url and "/jobs/" not in final_url:
        return dict(item, status="EXPIRED", reason=f"Greenhouse closed ({final_url[:70]})", title=title)
    if "jobs.lever.co" in url:
        if "posting has been closed" in low or "not found" in title.lower():
            return dict(item, status="EXPIRED", reason="Lever posting closed", title=title)
        return dict(item, status="OPEN", reason=f"HTTP {code} (Lever apply active)", title=title)
    if "ashbyhq.com" in url:
        if any(p in low for p in ("job not found", "no longer accepting", "position has been filled")):
            return dict(item, status="EXPIRED", reason="Ashby closed", title=title)
        return dict(item, status="OPEN", reason=f"HTTP {code}", title=title)
    if any(p in low for p in ("this job is no longer available", "position has been filled", "job not found", "no longer accepting applications")):
        return dict(item, status="EXPIRED", reason="Page states job closed", title=title)
    return dict(item, status="OPEN", reason=f"HTTP {code}", title=title)


def run_url_audit():
    if not os.path.exists(AUDIT_PATH):
        print("Board audit skipped: role_url_audit.json not found.")
        return
    audit = json.load(open(AUDIT_PATH, encoding="utf-8"))
    now_ts = int(time.time())
    with concurrent.futures.ThreadPoolExecutor(max_workers=12) as ex:
        results = list(ex.map(lambda item: _check_one(item, now_ts), audit))
    ts = datetime.datetime.now().isoformat(timespec="seconds")
    json.dump(results, open(AUDIT_PATH, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    expired = [
        {
            "company": r["company"],
            "role": r["role"],
            "tier": r["tier"],
            "url": r["url"],
            "reason": r["reason"],
            "checked_at": ts,
        }
        for r in results
        if r.get("status") == "EXPIRED"
    ]
    json.dump(expired, open(EXPIRED_PATH, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    counts = Counter((r["tier"], r["status"]) for r in results)
    print(
        "Live URL audit complete: Apply OPEN=%d EXPIRED=%d | Maybe OPEN=%d EXPIRED=%d"
        % (
            counts[("apply", "OPEN")],
            counts[("apply", "EXPIRED")],
            counts[("maybe", "OPEN")],
            counts[("maybe", "EXPIRED")],
        )
    )


def rebuild_board():
    r = subprocess.run([sys.executable, BUILD_SCRIPT], cwd=ROOT, capture_output=True, text=True)
    if r.returncode == 0:
        print("Board refreshed -> plan_b\\pages\\index.html (%s)" % r.stdout.strip())
    else:
        print("Board refresh warning: %s" % (r.stderr or r.stdout).strip()[:200])
    return r.returncode


def main():
    ap = argparse.ArgumentParser(description="Refresh the Job Hunt Board")
    ap.add_argument("--audit", action="store_true", help="Run live ATS URL expiry audit before rebuilding the board")
    args = ap.parse_args()
    if args.audit:
        run_url_audit()
    sys.exit(rebuild_board())


if __name__ == "__main__":
    main()
