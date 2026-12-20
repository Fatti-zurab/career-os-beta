"""Telegram helpers: send cards with buttons, and a small listener for button taps (no public address needed)."""
import json, time
from .util import http
from . import db

def call(env, method, payload=None, timeout=30):
    token = env.get("TELEGRAM_BOT_TOKEN", "")
    if not token:
        return False, None, "TELEGRAM_BOT_TOKEN missing in .env"
    st, d, err = http("https://api.telegram.org/bot%s/%s" % (token, method), data=payload or {}, timeout=timeout)
    if st == 200 and isinstance(d, dict) and d.get("ok"):
        return True, d.get("result"), ""
    return False, None, "status %s %s" % (st, err[:200])

def send_card(env, text, keyboard=None):
    """Send one HTML message with optional inline keyboard. Returns (message_id or None, error)."""
    p = {"chat_id": env.get("TELEGRAM_CHAT_ID", ""), "text": text[:4000], "parse_mode": "HTML", "disable_web_page_preview": True}
    if keyboard:
        p["reply_markup"] = {"inline_keyboard": keyboard}
    ok, res, err = call(env, "sendMessage", p)
    return (res.get("message_id") if ok and res else None), err

def send_document(env, file_path, caption=""):
    """Send one file (a resume PDF) to the chat. Returns (ok, error)."""
    import os, uuid
    token, chat = env.get("TELEGRAM_BOT_TOKEN", ""), env.get("TELEGRAM_CHAT_ID", "")
    if not token or not chat:
        return False, "Telegram token or chat id missing in .env"
    try:
        blob = open(file_path, "rb").read()
    except Exception as ex:
        return False, "cannot read %s: %s" % (file_path, ex)
    b = uuid.uuid4().hex
    parts = []
    for k, v in (("chat_id", chat), ("caption", caption[:1000]), ("parse_mode", "HTML")):
        parts.append(("--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n" % (b, k, v)).encode("utf-8"))
    parts.append(("--%s\r\nContent-Disposition: form-data; name=\"document\"; filename=\"%s\"\r\nContent-Type: application/pdf\r\n\r\n" % (b, os.path.basename(file_path))).encode("utf-8"))
    parts += [blob, ("\r\n--%s--\r\n" % b).encode("utf-8")]
    st, d, err = http("https://api.telegram.org/bot%s/sendDocument" % token, data=b"".join(parts), headers={"Content-Type": "multipart/form-data; boundary=" + b}, timeout=60)
    if st == 200 and isinstance(d, dict) and d.get("ok"):
        return True, ""
    return False, "status %s %s" % (st, str(err)[:200])

STATUS_LABEL = {"sent": "Sent", "skipped": "Skipped", "bad": "Marked as a bad draft", "replied": "Got a reply", "drafted": "Back to drafts"}

def outreach_keyboard(row_id, links, status="drafted"):
    kb = [[{"text": t, "url": u} for t, u in links if u][:3]]
    if status == "drafted":
        kb.append([{"text": "Sent", "callback_data": "o:%d:sent" % row_id},
                   {"text": "Skip", "callback_data": "o:%d:skipped" % row_id},
                   {"text": "Bad draft", "callback_data": "o:%d:bad" % row_id}])
    elif status == "sent":
        kb.append([{"text": "Sent - tap if they replied", "callback_data": "o:%d:replied" % row_id},
                   {"text": "Undo", "callback_data": "o:%d:drafted" % row_id}])
    else:
        kb.append([{"text": STATUS_LABEL.get(status, status) + " - undo", "callback_data": "o:%d:drafted" % row_id}])
    return [r for r in kb if r]

def handle_update(con, env, u, links_for):
    cq = u.get("callback_query")
    if not cq:
        return None
    chat = str(((cq.get("message") or {}).get("chat") or {}).get("id", ""))
    if chat != str(env.get("TELEGRAM_CHAT_ID", "")):
        return None  # ignore anyone else
    data = cq.get("data") or ""
    parts = data.split(":")
    msg = "Unknown button"
    if len(parts) == 3 and parts[0] == "o" and parts[1].isdigit() and parts[2] in STATUS_LABEL:
        rid, status = int(parts[1]), parts[2]
        con.execute("UPDATE outreach SET status=?, decided_at=? WHERE id=?", (status, db.now(), rid))
        con.commit()
        msg = STATUS_LABEL[status]
        row = con.execute("SELECT * FROM outreach WHERE id=?", (rid,)).fetchone()
        if row:
            call(env, "editMessageReplyMarkup", {"chat_id": chat, "message_id": cq["message"]["message_id"],
                                                 "reply_markup": {"inline_keyboard": outreach_keyboard(rid, links_for(row), status)}})
    call(env, "answerCallbackQuery", {"callback_query_id": cq.get("id"), "text": msg})
    return msg

def poll_once(con, env, links_for, wait=0):
    """Fetch and process pending button taps. Returns number handled, or -1 on error."""
    row = con.execute("SELECT v FROM kv WHERE k='tg_offset'").fetchone()
    offset = int(row["v"]) if row else 0
    ok, res, err = call(env, "getUpdates", {"offset": offset, "timeout": wait, "allowed_updates": ["callback_query"]}, timeout=wait + 20)
    if not ok:
        if "409" in err:  # an old webhook is still registered from the previous system
            call(env, "deleteWebhook", {})
        return -1
    n = 0
    for u in res or []:
        offset = max(offset, int(u.get("update_id", 0)) + 1)
        if handle_update(con, env, u, links_for):
            n += 1
    con.execute("INSERT OR REPLACE INTO kv VALUES('tg_offset', ?)", (str(offset),))
    con.commit()
    return n

def listen(con, env, links_for):
    call(env, "deleteWebhook", {})
    print("Listening for Telegram button taps. Leave this window open. Press Ctrl+C to stop.")
    fails = 0
    while True:
        try:
            n = poll_once(con, env, links_for, wait=50)
            if n > 0:
                print("  handled %d tap(s)" % n)
            fails = fails + 1 if n < 0 else 0
            if n < 0:
                time.sleep(min(60, 5 * fails))
        except KeyboardInterrupt:
            print("Stopped.")
            return
        except Exception as e:  # e.g. "database is locked" while the daily scan is writing; wait and carry on
            if "locked" in str(e).lower():
                try:
                    con.rollback()
                except Exception:
                    pass
                time.sleep(30)
                continue
            raise
