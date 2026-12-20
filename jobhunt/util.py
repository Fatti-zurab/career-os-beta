"""Shared helpers. Standard library only."""
import gzip, html, json, os, re, sys, urllib.request, urllib.error

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UA = "personal-job-search/0.2 (individual job seeker)"

try:  # Windows consoles can choke on unusual characters in company names
    sys.stdout.reconfigure(errors="replace")
except Exception:
    pass

def path(*parts):
    return os.path.join(ROOT, *parts)

def load_env():
    env = {}
    p = path(".env")
    if os.path.exists(p):
        with open(p, encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip().strip('"').strip("'")
    return env

def load_settings():
    with open(path("config", "settings.json"), encoding="utf-8") as f:
        return json.load(f)

def http(url, timeout=25, data=None, headers=None, raw=False):
    """Return (status, body, error). body is parsed JSON unless raw=True (then text)."""
    h = {"User-Agent": UA, "Accept": "application/json, text/csv, */*", "Accept-Encoding": "gzip"}
    if headers:
        h.update(headers)
    if data is not None and not isinstance(data, bytes):
        data = json.dumps(data).encode("utf-8")
        h["Content-Type"] = "application/json"
    try:
        req = urllib.request.Request(url, data=data, headers=h)
        with urllib.request.urlopen(req, timeout=timeout) as r:
            b = r.read()
            if r.headers.get("Content-Encoding", "").lower() == "gzip" or b[:2] == b"\x1f\x8b":
                b = gzip.decompress(b)
            text = b.decode("utf-8", errors="replace")
            if raw:
                return r.status, text, ""
            try:
                return r.status, json.loads(text), ""
            except Exception:
                return r.status, None, "not json"
    except urllib.error.HTTPError as e:
        body = ""
        try:
            rawb = e.read()
            if rawb[:2] == b"\x1f\x8b":
                rawb = gzip.decompress(rawb)
            body = " ".join(rawb.decode("utf-8", errors="replace").split())[:600]
        except Exception:
            pass
        return e.code, None, (str(e.reason) + " " + body).strip()
    except Exception as e:
        return 0, None, type(e).__name__ + ": " + str(e)[:120]

_TAG = re.compile(r"<[^>]+>")
_WS = re.compile(r"[ \t\r\f\v]+")
def to_text(s):
    """HTML (possibly double-escaped) to plain text."""
    if not s:
        return ""
    s = html.unescape(html.unescape(str(s)))
    s = re.sub(r"(?i)<\s*(br|/p|/li|/h[1-6]|/div)\s*/?>", "\n", s)
    s = _TAG.sub(" ", s)
    s = _WS.sub(" ", s)
    s = re.sub(r"\n\s*\n+", "\n", s)
    return s.strip()
