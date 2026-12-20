import json
import sys
import time

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, "tools")
import cdp_inspect_lever as cdp_mod


def label_for(u):
    low = u.lower()
    if "index.html" in low and "plan_b" in low:
        return "[HUB] Job Hunt Board"
    if "github.com" in low:
        return "[PROFILE] GitHub"
    if "linkedin.com" in low:
        return "[PROFILE] LinkedIn"
    if "jobs.lever.co" in low:
        return "[APPLY] Lever"
    if "greenhouse.io" in low:
        return "[APPLY] Greenhouse"
    if "ashbyhq.com" in low:
        return "[APPLY] Ashby"
    if "himalayas.app" in low:
        return "[APPLY] Himalayas"
    return None


def main():
    st, raw = cdp_mod.cdp_http("GET", "/json/list")
    if st != 200:
        print("Chrome CDP not reachable on 127.0.0.1:9222")
        return
    tabs = [t for t in json.loads(raw) if t.get("type") == "page"]
    renamed = 0
    for t in tabs:
        lbl = label_for(t.get("url") or "")
        if not lbl:
            continue
        try:
            cdp = cdp_mod.CDP(t["webSocketDebuggerUrl"])
            cdp.ws.settimeout(5)
            cdp.eval(f"document.title = {json.dumps(lbl)}")
            cdp.close()
            renamed += 1
        except Exception:
            pass
        time.sleep(0.05)
    print(f"Labeled {renamed} tab(s).")


if __name__ == "__main__":
    main()
