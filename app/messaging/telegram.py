"""Telegram bot: free, good for testing and for owners who prefer it.
Create a bot with @BotFather, put the token in TELEGRAM_BOT_TOKEN, and the owner sends /start <business_code>."""
import logging
import tempfile
import threading
import time

import httpx

from app.config import get_settings
from app.messaging.base import Notifier, approval_text

log = logging.getLogger(__name__)


def api(method: str) -> str:
    return f"https://api.telegram.org/bot{get_settings().telegram_bot_token}/{method}"


class TelegramNotifier(Notifier):
    channel = "telegram"

    def target(self, business):
        return business.owner_telegram_chat_id

    def _send(self, method: str, payload: dict) -> str:
        r = httpx.post(api(method), json=payload, timeout=30)
        data = r.json()
        if not data.get("ok"):
            raise RuntimeError(f"Telegram {method} failed: {data}")
        return str(data["result"]["message_id"])

    def send_text(self, business, text):
        if not self.target(business):
            log.warning("No Telegram chat for %s; owner must send /start %s", business.code, business.code)
            return ""
        return self._send("sendMessage", {"chat_id": self.target(business), "text": text[:4000]})

    def send_approval(self, business, alert, review, reply, urgent, problems):
        if not self.target(business):
            return ""
        keyboard = {
            "inline_keyboard": [
                [
                    {"text": "✅ Approve", "callback_data": f"approve:{alert.id}"},
                    {"text": "✏️ Edit", "callback_data": f"edit:{alert.id}"},
                    {"text": "⏭ Skip", "callback_data": f"skip:{alert.id}"},
                ]
            ]
        }
        text = approval_text(business, review, reply, urgent, problems)
        return self._send("sendMessage", {"chat_id": self.target(business), "text": text[:4000], "reply_markup": keyboard})

    def send_photo(self, business, path, caption):
        if not self.target(business):
            return ""
        with open(path, "rb") as f:
            r = httpx.post(api("sendPhoto"), data={"chat_id": self.target(business), "caption": caption[:1000]}, files={"photo": f}, timeout=60)
        data = r.json()
        return str(data.get("result", {}).get("message_id", ""))


def download_file(file_id: str) -> str:
    info = httpx.get(api("getFile"), params={"file_id": file_id}, timeout=30).json()
    path = info["result"]["file_path"]
    url = f"https://api.telegram.org/file/bot{get_settings().telegram_bot_token}/{path}"
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix="." + path.rsplit(".", 1)[-1])
    tmp.write(httpx.get(url, timeout=60).content)
    tmp.close()
    return tmp.name


def handle_update(update: dict) -> None:
    """Routes one Telegram update to the shared owner-chat logic."""
    from app.services import owner_chat

    if "callback_query" in update:
        cq = update["callback_query"]
        chat_id = str(cq["message"]["chat"]["id"])
        action, _, alert_id = cq.get("data", "").partition(":")
        reply = owner_chat.handle_button("telegram", chat_id, action, int(alert_id or 0))
        httpx.post(api("answerCallbackQuery"), json={"callback_query_id": cq["id"], "text": reply[:180]}, timeout=15)
        return
    msg = update.get("message") or {}
    if not msg:
        return
    chat_id = str(msg["chat"]["id"])
    text = msg.get("text", "")
    if text.startswith("/start"):
        code = text.split(maxsplit=1)[1].strip() if " " in text else ""
        answer = owner_chat.link_owner("telegram", chat_id, code)
    elif msg.get("voice") or msg.get("audio"):
        file_id = (msg.get("voice") or msg.get("audio"))["file_id"]
        answer = owner_chat.handle_voice("telegram", chat_id, download_file(file_id))
    else:
        answer = owner_chat.handle_text("telegram", chat_id, text)
    if answer:
        httpx.post(api("sendMessage"), json={"chat_id": chat_id, "text": answer[:4000]}, timeout=30)


def _poll_forever() -> None:
    offset = 0
    while True:
        try:
            r = httpx.get(api("getUpdates"), params={"offset": offset, "timeout": 25}, timeout=35)
            for upd in r.json().get("result", []):
                offset = upd["update_id"] + 1
                try:
                    handle_update(upd)
                except Exception:
                    log.exception("Telegram update failed")
        except Exception as e:
            log.warning("Telegram polling error: %s", e)
            time.sleep(5)


def start_polling() -> None:
    threading.Thread(target=_poll_forever, name="telegram-poller", daemon=True).start()
    log.info("Telegram polling started")
