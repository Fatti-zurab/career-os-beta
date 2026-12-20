import http.client
import json
import os
import subprocess
import sys
import time
import urllib.parse
import websocket

HOST = "127.0.0.1"
PORT = 9222


def cdp_http(method, path):
    conn = http.client.HTTPConnection(HOST, PORT, timeout=5)
    conn.request(method, path)
    resp = conn.getresponse()
    data = resp.read().decode("utf-8", errors="replace")
    conn.close()
    return resp.status, data


def ensure_chrome(url):
    try:
        st, _ = cdp_http("GET", "/json/version")
        if st == 200:
            return True
    except Exception:
        pass
    chrome = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
    if not os.path.exists(chrome):
        chrome = r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"
    profile_dir = os.environ.get("JOBHUNT_CHROME_PROFILE") or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".chrome_profile")
    subprocess.Popen([
        chrome,
        f"--remote-debugging-port={PORT}",
        "--remote-allow-origins=*",
        f"--user-data-dir={profile_dir}",
        url,
    ])
    for _ in range(15):
        time.sleep(1)
        try:
            st, _ = cdp_http("GET", "/json/version")
            if st == 200:
                return True
        except Exception:
            pass
    return False


def open_or_find_tab(target_url):
    _, raw = cdp_http("GET", "/json/list")
    tabs = json.loads(raw)
    for t in tabs:
        if t.get("type") == "page" and target_url in (t.get("url") or ""):
            return t
    st, raw = cdp_http("PUT", "/json/new?" + urllib.parse.quote(target_url, safe=""))
    if st == 200:
        return json.loads(raw)
    st, raw = cdp_http("GET", "/json/new?" + urllib.parse.quote(target_url, safe=""))
    return json.loads(raw)


class CDP:
    def __init__(self, ws_url):
        self.ws = websocket.create_connection(ws_url, timeout=20)
        self.mid = 0

    def send(self, method, params=None):
        self.mid += 1
        req = {"id": self.mid, "method": method, "params": params or {}}
        self.ws.send(json.dumps(req))
        while True:
            raw = self.ws.recv()
            msg = json.loads(raw)
            if msg.get("id") == self.mid:
                if "error" in msg:
                    raise RuntimeError(msg["error"])
                return msg.get("result", {})

    def eval(self, expr):
        res = self.send("Runtime.evaluate", {"expression": expr, "returnByValue": True, "awaitPromise": True})
        if "exceptionDetails" in res:
            raise RuntimeError(res["exceptionDetails"])
        return res.get("result", {}).get("value")

    def close(self):
        self.ws.close()


def main():
    url = sys.argv[1]
    if not ensure_chrome(url):
        print("ERROR: Could not connect to Automated Chrome on port 9222.")
        sys.exit(1)
    tab = open_or_find_tab(url)
    cdp = CDP(tab["webSocketDebuggerUrl"])
    cdp.send("Page.enable")
    cdp.send("Page.bringToFront")
    time.sleep(3)

    info = cdp.eval(r"""
    (() => {
      const form = document.querySelector('form') || document.body;
      const fields = [];
      const seen = new Set();
      const getLabel = (el) => {
        const li = el.closest('li.application-question, .application-field, label');
        if (li) {
          const lbl = li.querySelector('.application-label, .text, label');
          if (lbl) return lbl.innerText.trim().replace(/\s+/g, ' ');
        }
        return el.getAttribute('aria-label') || el.placeholder || el.name || '';
      };
      form.querySelectorAll('input, textarea, select').forEach(el => {
        if (el.type === 'hidden') return;
        if (el.type === 'radio' || el.type === 'checkbox') {
          if (seen.has(el.name + '|group')) return;
          seen.add(el.name + '|group');
          const opts = Array.from(form.querySelectorAll(`input[name="${CSS.escape(el.name)}"]`)).map(x => {
            const p = x.closest('label');
            return { value: x.value, text: p ? p.innerText.trim() : x.value, checked: x.checked };
          });
          fields.push({ tag: el.tagName, type: el.type, name: el.name, required: el.required, label: getLabel(el), options: opts });
          return;
        }
        const obj = {
          tag: el.tagName,
          type: el.type || '',
          name: el.name || '',
          id: el.id || '',
          required: el.required || false,
          label: getLabel(el),
          value: el.value || ''
        };
        if (el.tagName === 'SELECT') {
          obj.options = Array.from(el.options).map(o => ({ value: o.value, text: o.text.trim() }));
        }
        fields.push(obj);
      });
      const captcha = !!document.querySelector('[class*="captcha"], iframe[src*="hcaptcha"], iframe[src*="recaptcha"], .h-captcha, .g-recaptcha');
      const submitBtn = document.querySelector('button[type="submit"], #btn-submit');
      return {
        title: document.title,
        url: location.href,
        captcha,
        submitText: submitBtn ? submitBtn.innerText.trim() : '',
        fields
      };
    })()
    """)
    print(json.dumps(info, indent=2, ensure_ascii=False))
    cdp.close()


if __name__ == "__main__":
    main()
