"""Second stage: a Gemini model reads the full description and returns a structured verdict."""
import json, re, time
from .util import http

PROMPT = """You screen one job posting for one candidate. Be strict and literal. Use only what the posting says.

CANDIDATE
{candidate}

LOCATION RULE
{location_rule}

POSTING
Company: {company}
Title: {title}
Listed location: {location}
Listed type: {emp_type}
Listed pay: {pay}
Description:
{description}

Return JSON only, with exactly these keys:
{{
 "india_eligible": "yes" | "no" | "unclear",
 "location_evidence": "short exact quote from the posting, or empty",
 "min_years_required": number or null,
 "experience_evidence": "short exact quote, or empty",
 "pay_usd_per_month": number or null,
 "pay_evidence": "short exact quote, or empty",
 "role_family": "product" | "founders_office" | "strategy" | "operations" | "growth_analytics" | "bizdev_partnerships" | "research_analyst" | "ai_ops_solutions" | "program_management" | "customer_success" | "marketing" | "sales" | "support" | "engineering" | "other",
 "grunt_work": true | false,
 "fit": integer 0-100,
 "why": "one sentence, plain words"
}}

Rules:
- india_eligible is "no" if the posting limits candidates to a country or region that excludes India, requires work authorisation elsewhere, or is onsite outside Delhi NCR. "yes" only if it says worldwide/anywhere/APAC/Asia/India or names Delhi NCR. Otherwise "unclear".
- min_years_required is the stated minimum years of experience; null if none is stated. Students or interns welcome means 0.
- pay_usd_per_month: convert the stated pay to US dollars per month. Yearly pay must be divided by 12 (example: INR 1,200,000 a year is 100,000 a month, about {inr_example} dollars). Hourly x 160. INR / {inr}. null if no pay is stated. Never guess.
- grunt_work is true for repetitive low-skill work: data entry, cold calling, ticket answering, content churn, admin assistance.
- fit: how credibly this candidate could do the job now or learn it quickly, given only the facts above. Roles in the candidate's "does not want" list score below 30.
"""

def _extract(d):
    try:
        parts = d["candidates"][0]["content"]["parts"]
        text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
    except Exception:
        return None
    text = text.strip()
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    try:
        return json.loads(text)
    except Exception:
        m = re.search(r"\{.*\}", text, re.S)
        if m:
            try:
                return json.loads(m.group(0))
            except Exception:
                return None
    return None

def screen_job(con, job, settings, env):
    """Return (result dict or None, error, model). error 'wait' means every screening model is used up: stop and resume later."""
    from . import llm
    prompt = PROMPT.format(candidate=settings["candidate_summary"], location_rule=settings["location_rule"],
                           company=job["company"], title=job["title"], location=job["location"], emp_type=job["emp_type"],
                           pay=job["pay"] or "not listed", description=(job["description"] or "")[:14000] or "(no description available)",
                           inr=settings.get("inr_per_usd", 85), inr_example=int(100000 / settings.get("inr_per_usd", 85)))
    res, model, err, _ = llm.ask(con, env, "screen", prompt)
    if isinstance(res, dict):
        return res, "", model
    return None, (err or "the model did not return a verdict"), model

def pay_hint(pay, inr_per_usd=85):
    """Monthly US dollars worked out from the listed pay text, or None if it cannot be read safely."""
    s = str(pay or "").replace(",", "")
    if not s.strip():
        return None
    nums = []
    for m in re.finditer(r"(\d+(?:\.\d+)?)\s*([kK])?", s):
        v = float(m.group(1)) * (1000 if m.group(2) else 1)
        if v > 0:
            nums.append(v)
    if not nums:
        return None
    amount = sum(nums[:2]) / len(nums[:2])
    low = s.lower()
    is_inr = "inr" in low or "\u20b9" in s or "rs" in low.split() or "lpa" in low
    if "lpa" in low or "lakh" in low:
        amount, period = amount * 100000 if amount < 1000 else amount, "year"
    elif re.search(r"hour|/hr|hourly", low):
        period = "hour"
    elif re.search(r"month", low):
        period = "month"
    elif re.search(r"week", low):
        period = "week"
    elif re.search(r"year|annual|annum|salar", low):
        period = "year"
    else:
        period = "year" if amount >= (200000 if is_inr else 15000) else None
    if period is None:
        return None
    monthly = {"hour": amount * 160, "week": amount * 4.33, "month": amount, "year": amount / 12.0}[period]
    return monthly / inr_per_usd if is_inr else monthly

def decide_tier(r, settings):
    """Turn the model's reading into a tier. A: >= tier A pay. B: second pay tier. U: pay not stated. X: rejected."""
    def num(x):
        try:
            return float(x)
        except Exception:
            return None
    fit = int(num(r.get("fit")) or 0)
    yrs = num(r.get("min_years_required"))
    pay = num(r.get("pay_usd_per_month"))
    if r.get("_pay_hint") is not None:
        pay = r["_pay_hint"]
    if r.get("india_eligible") == "no":
        return "X", fit, "not open to India"
    if yrs is not None and yrs > settings.get("max_years_experience", 1):
        return "X", fit, "needs %g+ years" % yrs
    if r.get("grunt_work"):
        return "X", fit, "grunt work"
    if r.get("role_family") in ("marketing", "sales", "support", "engineering"):
        return "X", fit, "role family: %s" % r.get("role_family")
    if fit < settings.get("min_fit_score", 55):
        return "X", fit, "low fit (%d)" % fit
    unclear = " (India eligibility unclear)" if r.get("india_eligible") != "yes" else ""
    if pay is None:
        return "U", fit, "pay not stated" + unclear
    if pay >= settings.get("pay_tier_a_min_usd_month", 1000):
        return "A", fit, "pay about $%d/month" % pay + unclear
    if pay >= settings.get("pay_tier_b_min_usd_month", 450):
        return "B", fit, "pay about $%d/month" % pay + unclear
    return "X", fit, "pay too low (about $%d/month)" % pay
