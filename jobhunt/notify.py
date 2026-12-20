import html
from .util import http

def send(env, text):
    """Send an HTML message to Telegram, split into chunks. Returns (ok, error)."""
    token, chat = env.get("TELEGRAM_BOT_TOKEN", ""), env.get("TELEGRAM_CHAT_ID", "")
    if not token or not chat:
        return False, "Telegram token or chat id missing in .env"
    chunks, cur = [], ""
    for block in text.split("\n\n"):
        if len(cur) + len(block) + 2 > 3800:
            chunks.append(cur); cur = ""
        cur += block + "\n\n"
    if cur.strip():
        chunks.append(cur)
    for c in chunks:
        st, d, err = http("https://api.telegram.org/bot%s/sendMessage" % token,
                          data={"chat_id": chat, "text": c.strip(), "parse_mode": "HTML", "disable_web_page_preview": True})
        if st != 200:
            return False, "status %s %s" % (st, err[:200])
    return True, ""

def esc(s):
    return html.escape(str(s or ""), quote=False)
