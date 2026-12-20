#!/usr/bin/env python3
"""Save a local session snapshot (handoff/handoff_state.json) and sync Chrome board localStorage -> disk."""
import datetime
import json
import os
import subprocess
import sys

sys.stdout.reconfigure(encoding="utf-8")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))

HANDOFF_DIR = os.path.join(ROOT, "handoff")
os.makedirs(HANDOFF_DIR, exist_ok=True)


def load_json(rel, default=None):
    p = os.path.join(ROOT, rel)
    if not os.path.exists(p):
        return default
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def snapshot_chrome():
    tabs_out = []
    board_ls = {}
    try:
        import cdp_inspect_lever as cdp_mod
        st, raw = cdp_mod.cdp_http("GET", "/json/list")
        if st == 200:
            pages = [t for t in json.loads(raw) if t.get("type") == "page"]
            for i, t in enumerate(pages, 1):
                tabs_out.append({"index": i, "title": t.get("title", ""), "url": t.get("url", "")})
            board_tabs = [t for t in pages if "plan_b/pages/index.html" in (t.get("url") or "").lower()]
            if board_tabs:
                cdp = cdp_mod.CDP(board_tabs[0]["webSocketDebuggerUrl"])
                cdp.ws.settimeout(8)
                raw_ls = cdp.eval('localStorage.getItem("jobhunt_role_status_v1") || "{}"')
                cdp.close()
                board_ls = json.loads(raw_ls or "{}")
    except Exception as e:
        return tabs_out, board_ls, str(e)
    return tabs_out, board_ls, ""


def main():
    now_iso = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    tabs, board_ls, chrome_err = snapshot_chrome()

    rs_path = os.path.join(ROOT, "plan_b", "work", "role_status.json")
    os.makedirs(os.path.dirname(rs_path), exist_ok=True)
    disk_rs = load_json("plan_b/work/role_status.json", {}) or {}
    merged_rs = dict(disk_rs)
    merged_rs.update(board_ls or {})
    with open(rs_path, "w", encoding="utf-8") as f:
        json.dump(merged_rs, f, indent=2, ensure_ascii=False)

    form_defaults = load_json("profile/form_defaults.json", {}) or {}
    resume_index = load_json("output/resumes/index.json", {}) or {}
    state = {
        "snapshot_time": now_iso,
        "project_root": ROOT,
        "chrome_cdp": {"port": 9222, "reachable": chrome_err == "", "error": chrome_err, "open_tab_count": len(tabs)},
        "candidate_name": form_defaults.get("full_name", ""),
        "role_status_count": len(merged_rs),
        "resumes_count": len(resume_index),
    }
    with open(os.path.join(HANDOFF_DIR, "handoff_state.json"), "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2, ensure_ascii=False)

    subprocess.run([sys.executable, os.path.join(ROOT, "plan_b", "refresh_board.py")], cwd=ROOT)
    print(f"Snapshot saved -> handoff/handoff_state.json ({len(merged_rs)} statuses, {len(tabs)} tabs)")


if __name__ == "__main__":
    main()
