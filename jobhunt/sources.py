"""Fetchers. Each returns (status, [job dicts], error). Job dict keys:
native_id, title, location, emp_type, pay, url, description, published, extra"""
import json
from .util import http, to_text

COUNTRY = {"IN": "India", "US": "United States", "GB": "United Kingdom", "UK": "United Kingdom", "CA": "Canada",
           "DE": "Germany", "FR": "France", "SG": "Singapore", "AU": "Australia", "NL": "Netherlands", "IE": "Ireland"}

def _s(x):
    return "" if x is None else str(x)

def ashby(slug):
    st, d, err = http("https://api.ashbyhq.com/posting-api/job-board/%s?includeCompensation=true" % slug)
    if st != 200 or not isinstance(d, dict):
        return st, [], err
    out = []
    for j in d.get("jobs") or []:
        if j.get("isListed") is False:
            continue
        locs = [_s(j.get("location"))]
        for s in j.get("secondaryLocations") or []:
            if isinstance(s, dict):
                locs.append(_s(s.get("location")))
        addr = ((j.get("address") or {}).get("postalAddress") or {})
        locs.append(_s(addr.get("addressCountry")))
        wt = _s(j.get("workplaceType"))
        if j.get("isRemote") and "remote" not in wt.lower():
            wt += " Remote"
        comp = j.get("compensation") or {}
        pay = _s(comp.get("compensationTierSummary") or comp.get("scrapeableCompensationSalarySummary"))
        out.append({"native_id": _s(j.get("id")), "title": _s(j.get("title")).strip(),
                    "location": " | ".join(x for x in locs if x) + (" [" + wt.strip() + "]" if wt.strip() else ""),
                    "emp_type": _s(j.get("employmentType")), "pay": pay, "url": _s(j.get("jobUrl")),
                    "description": _s(j.get("descriptionPlain")) or to_text(j.get("descriptionHtml")),
                    "published": _s(j.get("publishedAt"))})
    return st, out, ""

def greenhouse(slug):
    # List without descriptions (small); descriptions are fetched later only for roles that pass the rules.
    st, d, err = http("https://boards-api.greenhouse.io/v1/boards/%s/jobs" % slug)
    if st != 200 or not isinstance(d, dict):
        return st, [], err
    out = []
    for j in d.get("jobs") or []:
        out.append({"native_id": _s(j.get("id")), "title": _s(j.get("title")).strip(),
                    "location": _s((j.get("location") or {}).get("name")), "emp_type": "", "pay": "",
                    "url": _s(j.get("absolute_url")), "description": "",
                    "published": _s(j.get("first_published") or j.get("updated_at"))})
    return st, out, ""

def greenhouse_detail(slug, native_id):
    st, d, err = http("https://boards-api.greenhouse.io/v1/boards/%s/jobs/%s?pay_transparency=true" % (slug, native_id))
    if st != 200 or not isinstance(d, dict):
        return "", ""
    pay = ""
    for p in d.get("pay_input_ranges") or []:
        try:
            pay = "%s %s - %s (%s)" % (p.get("currency_type", ""), int(p.get("min_cents", 0)) // 100, int(p.get("max_cents", 0)) // 100, p.get("title", ""))
            break
        except Exception:
            pass
    return to_text(d.get("content")), pay

def lever(slug):
    st, d, err = http("https://api.lever.co/v0/postings/%s?mode=json" % slug)
    if st != 200 or not isinstance(d, list):
        return st, [], err
    out = []
    for j in d:
        c = j.get("categories") or {}
        country = COUNTRY.get(_s(j.get("country")).upper(), _s(j.get("country")))
        locs = [_s(c.get("location"))] + [_s(x) for x in (c.get("allLocations") or [])] + [country]
        seen, uniq = set(), []
        for x in locs:
            if x and x not in seen:
                seen.add(x); uniq.append(x)
        wt = _s(j.get("workplaceType"))
        sr = j.get("salaryRange") or {}
        pay = ""
        if sr:
            pay = "%s %s - %s per %s" % (sr.get("currency", ""), sr.get("min", ""), sr.get("max", ""), sr.get("interval", ""))
        desc = _s(j.get("descriptionPlain")) or to_text(j.get("description"))
        for l in j.get("lists") or []:
            desc += "\n" + _s(l.get("text")) + "\n" + to_text(l.get("content"))
        desc += "\n" + (_s(j.get("additionalPlain")) or to_text(j.get("additional")))
        pub = _s(j.get("createdAt"))
        out.append({"native_id": _s(j.get("id")), "title": _s(j.get("text")).strip(),
                    "location": " | ".join(uniq) + (" [" + wt + "]" if wt else ""),
                    "emp_type": _s(c.get("commitment")), "pay": pay, "url": _s(j.get("hostedUrl")),
                    "description": desc.strip(), "published": pub})
    return st, out, ""

FETCH = {"ashby": ashby, "greenhouse": greenhouse, "lever": lever}

HIMALAYAS_KEY = ""   # optional free developer key (HIMALAYAS_API_KEY in .env) for higher limits; run.py sets it

def himalayas(query, max_pages=40, sleep=2.0):
    """Yield (job dict, error) across pages of one search query. The search endpoint pages with page=1,2,...
    When Himalayas says 'too many requests' (429) it waits and asks again, up to 4 times, instead of giving up on the query."""
    import time
    page, total, seen = 1, None, 0
    hdr = {"Authorization": "Bearer " + HIMALAYAS_KEY} if HIMALAYAS_KEY else None
    while page <= max_pages:
        for wait in (0, 30, 60, 90, 120):
            if wait:
                print("    Himalayas asked to slow down; waiting %ds and trying page %d again" % (wait, page))
                time.sleep(wait)
            st, d, err = http("https://himalayas.app/jobs/api/search?%s&page=%d" % (query, page), headers=hdr)
            if st != 429:
                break
        if st != 200 or not isinstance(d, dict):
            yield None, "status %s %s" % (st, err)
            return
        jobs = d.get("jobs") or []
        total = d.get("totalCount", 0) if total is None else total
        for j in jobs:
            lr = j.get("locationRestrictions") or []
            names = []
            for x in lr:
                names.append(_s(x.get("name") if isinstance(x, dict) else x))
            loc = ("Worldwide" if not names else " | ".join(names)) + " [Remote]"
            sen = j.get("seniority") or []
            sen = sen if isinstance(sen, list) else [sen]
            pay = ""
            if j.get("minSalary") or j.get("maxSalary"):
                pay = "%s %s - %s per %s" % (_s(j.get("currency")), _s(j.get("minSalary")), _s(j.get("maxSalary")), _s(j.get("salaryPeriod")) or "?")
            yield {"company": _s(j.get("companyName")), "slug": _s(j.get("companySlug")),
                   "native_id": _s(j.get("guid") or j.get("applicationLink")), "title": _s(j.get("title")).strip(),
                   "location": loc, "emp_type": _s(j.get("employmentType")) + (" | " + ", ".join(_s(x) for x in sen) if sen else ""),
                   "pay": pay, "url": _s(j.get("applicationLink") or j.get("guid")),
                   "description": to_text(j.get("description")) or _s(j.get("excerpt")),
                   "published": _s(j.get("pubDate"))}, ""
        seen += len(jobs)
        page += 1
        if not jobs or seen >= (total or 0):
            return
        time.sleep(sleep)
