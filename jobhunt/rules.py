"""Cheap first-stage rules on title, type and location. Returns (verdict, reason, loc_class).
verdict: pass | maybe | reject.  The model reads full descriptions of pass/maybe roles afterwards."""
import re

I = re.I
JUNIOR = re.compile(r"\b(intern(ship)?s?|trainee|apprentice(ship)?|fellow(ship)?|associate|junior|jr\.?|entry[- ]level|graduate|new[- ]grad(uate)?|early[- ]career|analyst|assistant|coordinator|founder'?s?'? ?(office|associate)|chief of staff|rotational|residen(t|cy)|campus|student|part[- ]time|contract(or)?|freelance)\b", I)
SENIOR = re.compile(r"\b(senior|sr\.?|(?<!chief of )staff|principal|lead|director|head|vp|svp|evp|vice president|president|chief(?! of staff)|c[eotmfp]o|expert|architect|experienced|mid[- ]level|ii|iii|iv|l[3-9])\b", I)
MANAGER = re.compile(r"\bmanager\b", I)
EXCLUDE = re.compile(r"\b(engineer(ing|s)?|developer|programmer|sde|swe|devops|sre|full[- ]?stack|front[- ]?end|back[- ]?end|qa|tester|scientist|machine learning|ml|designer|design|ux|ui|illustrator|animator|video|recruit(er|ing|ment)|talent|people (ops|operations|partner)|human resources|hr|payroll|account(ant|ing|s payable|s receivable)|bookkeep\w*|tax|audit\w*|controller|legal|counsel|paralegal|attorney|lawyer|compliance|nurse|clinical|clinician|physician|therapist|pharmac\w*|medical|teacher|tutor|instructor|customer (support|service|care|experience)|support (specialist|representative|agent|associate|engineer)|help ?desk|call cent(er|re)|sdr|bdr|sales development|business development representative|account executive|inside sales|telesales|telemarketing|telecaller|cold call\w*|appointment setter|lead generation|social media|smm|content|copywriter|writer|editor|brand|public relations|pr|influencer|community manager|data entry|annotat\w*|labell?(er|ing)|virtual assistant|executive assistant|personal assistant|administrative|admin|receptionist|office manager|warehouse|driver|technician|mechanic\w*|electric\w*|hardware|firmware|embedded|security|it support|sysadmin|network|translator|moderator|chef|cook|cleaner|contributor|evaluator|rater|transcri\w*|interpret\w*|linguist\w*|translat\w*|recording|ambassador|coach|historian|veterinar\w*|psycho\w*|m[e\u00e9]decin|kyc|collections?|claims|fleet|annotation|labeling|labelling)\b", I)
MKT_SALES = re.compile(r"\b(marketing|sales|seo|sem|ppc|advertis\w*|performance marketing)\b", I)
MKT_OK = re.compile(r"\b(growth|product|analyst|analytics|ops|operations|strategy|strategic|partnerships?|enablement|revenue|gtm|go[- ]to[- ]market)\b", I)
INCLUDE = re.compile(r"\b(product|strategy|strategic|operations|ops|bizops|business|growth|partnerships?|founder'?s?|chief of staff|generalist|research|analyst|analytics|gtm|go[- ]to[- ]market|program(me)?|project|ai|automation|solutions|special projects|venture|investment|consult\w*|implementation|customer success|market|pricing|expansion|launch)\b", I)

NCR = re.compile(r"\b(gurgaon|gurugram|delhi|noida|ncr|faridabad|ghaziabad)\b", I)
INDIA = re.compile(r"\b(india|bengaluru|bangalore|mumbai|hyderabad|pune|chennai|kolkata|ahmedabad|jaipur|kochi|indore|chandigarh)\b", I)
GLOBAL = re.compile(r"\b(worldwide|anywhere in the world|anywhere(?! in )|global(ly)?(?! team)|apac|asia|international|all countries|distributed)\b", I)
ONSITE = re.compile(r"\bon[- ]?site\b", I)
REMOTE = re.compile(r"\b(remote|work from home|wfh|telecommute|virtual)\b", I)
NOISE = re.compile(r"\b(remote|hybrid|on[- ]?site|onsite|office|hq|work from home|wfh|virtual|full[- ]?time|part[- ]?time|flexible|friendly|first|only|or|and|in|the)\b|[\[\]\(\)\|,;:/\-–—.&]", I)

def classify_location(loc):
    s = loc or ""
    remote = bool(REMOTE.search(s))
    if NCR.search(s):
        return "ncr"
    if INDIA.search(s):
        return "india_remote" if remote else "india_onsite_other"
    if GLOBAL.search(s) and (remote or not ONSITE.search(s)):
        return "global_remote"
    rest = NOISE.sub(" ", s).strip()
    if remote:
        return "remote_unspecified" if not rest else "remote_restricted"
    if not rest:
        return "unknown"
    return "onsite_elsewhere"

def judge(title, emp_type, location):
    t = title or ""
    et = emp_type or ""
    loc = classify_location(location)
    if EXCLUDE.search(t):
        return "reject", "role type excluded", loc
    if MKT_SALES.search(t) and not MKT_OK.search(t):
        return "reject", "pure marketing or sales", loc
    if SENIOR.search(t):
        return "reject", "senior title", loc
    junior = bool(JUNIOR.search(t)) or bool(re.search(r"intern|entry|contract|part", et, I))
    if MANAGER.search(t) and not re.search(r"\b(intern(ship)?|associate|assistant|junior|jr\.?|trainee|apprentice|graduate|entry[- ]level|rotational)\b", t, I):
        return "reject", "manager title without a junior marker", loc
    if loc == "remote_restricted":
        return "reject", "remote but tied to another region", loc
    if loc == "onsite_elsewhere":
        return "reject", "onsite outside India", loc
    if loc == "india_onsite_other":
        return "reject", "onsite in India outside Delhi NCR", loc
    good_loc = loc in ("ncr", "india_remote", "global_remote")
    if junior:
        return ("pass" if good_loc else "maybe"), ("junior title, location " + loc), loc
    if INCLUDE.search(t) and good_loc:
        return "maybe", "relevant title without a junior marker, location " + loc, loc
    return "reject", "no junior signal", loc
