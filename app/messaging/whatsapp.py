"""WhatsApp Cloud API (direct from Meta, no reseller fee).

Business-started messages outside the 24-hour window must be approved templates, which are billed per message.
Set WHATSAPP_ALERT_TEMPLATE to an approved utility template with 4 body variables:
  {{1}} business name, {{2}} rating line, {{3}} review text, {{4}} suggested reply
and quick-reply buttons "Approve", "Edit", "Skip". Without it, interactive buttons are used (only inside the window)."""
import logging
import tempfile
import textwrap

import httpx

from app.config import get_settings
from app.messaging.base import STARS, Notifier, approval_text

log = logging.getLogger(__name__)


def _url(path: str) -> str:
    return f"https://graph.facebook.com/{get_settings().graph_version}/{path}"


def _headers() -> dict:
    return {"Authorization": f"Bearer {get_settings().whatsapp_token}"}


def send(payload: dict) -> str:
    s = get_settings()
    body = {"messaging_product": "whatsapp", **payload}
    r = httpx.post(_url(f"{s.whatsapp_phone_number_id}/messages"), json=body, headers=_headers(), timeout=30)
    data = r.json()
    if r.status_code != 200:
        raise RuntimeError(f"WhatsApp send failed: {data}")
    return data["messages"][0]["id"]


def send_template(to: str, name: str, params: list[str]) -> str:
    s = get_settings()
    return send(
        {
            "to": to,
            "type": "template",
            "template": {
                "name": name,
                "language": {"code": s.whatsapp_template_lang},
                "components": [{"type": "body", "parameters": [{"type": "text", "text": p[:1000]} for p in params]}],
            },
        }
    )


class WhatsAppNotifier(Notifier):
    channel = "whatsapp"

    def target(self, business):
        return business.owner_whatsapp

    def send_text(self, business, text):
        if not self.target(business):
            return ""
        return send({"to": self.target(business), "type": "text", "text": {"body": text[:4000]}})

    def send_approval(self, business, alert, review, reply, urgent, problems):
        to = self.target(business)
        if not to:
            return ""
        tpl = get_settings().whatsapp_alert_template
        if tpl:
            rating = (STARS.get(review.rating, "") if review.rating else f"{review.platform} comment") + (" URGENT" if urgent else "")
            return send_template(to, tpl, [business.name, rating, textwrap.shorten(review.text or "-", 600), reply])
        body = approval_text(business, review, reply, urgent, problems)
        return send(
            {
                "to": to,
                "type": "interactive",
                "interactive": {
                    "type": "button",
                    "body": {"text": textwrap.shorten(body, 1000, placeholder="…")},
                    "action": {
                        "buttons": [
                            {"type": "reply", "reply": {"id": f"approve:{alert.id}", "title": "Approve"}},
                            {"type": "reply", "reply": {"id": f"edit:{alert.id}", "title": "Edit"}},
                            {"type": "reply", "reply": {"id": f"skip:{alert.id}", "title": "Skip"}},
                        ]
                    },
                },
            }
        )

    def send_photo(self, business, path, caption):
        to = self.target(business)
        if not to:
            return ""
        s = get_settings()
        with open(path, "rb") as f:
            r = httpx.post(
                _url(f"{s.whatsapp_phone_number_id}/media"),
                headers=_headers(),
                data={"messaging_product": "whatsapp", "type": "image/png"},
                files={"file": ("card.png", f, "image/png")},
                timeout=60,
            )
        media_id = r.json().get("id")
        return send({"to": to, "type": "image", "image": {"id": media_id, "caption": caption[:1000]}})


def download_media(media_id: str) -> str:
    meta = httpx.get(_url(media_id), headers=_headers(), timeout=30).json()
    content = httpx.get(meta["url"], headers=_headers(), timeout=60).content
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".ogg")
    tmp.write(content)
    tmp.close()
    return tmp.name


def handle_webhook(payload: dict) -> None:
    """Routes incoming WhatsApp messages to the shared owner-chat logic."""
    from app.services import owner_chat

    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            value = change.get("value", {})
            for msg in value.get("messages", []):
                chat_id = msg.get("from", "")
                context_id = (msg.get("context") or {}).get("id", "")
                kind = msg.get("type")
                answer = ""
                if kind == "interactive":
                    reply_id = msg["interactive"].get("button_reply", {}).get("id", "")
                    action, _, alert_id = reply_id.partition(":")
                    answer = owner_chat.handle_button("whatsapp", chat_id, action, int(alert_id or 0))
                elif kind == "button":  # template quick reply: find the alert by the message it answers
                    action = (msg["button"].get("payload") or msg["button"].get("text", "")).strip().lower()
                    answer = owner_chat.handle_button_by_message("whatsapp", chat_id, action, context_id)
                elif kind == "audio":
                    answer = owner_chat.handle_voice("whatsapp", chat_id, download_media(msg["audio"]["id"]))
                elif kind == "text":
                    body = msg["text"]["body"]
                    if body.lower().startswith("start "):
                        answer = owner_chat.link_owner("whatsapp", chat_id, body.split(maxsplit=1)[1])
                    else:
                        answer = owner_chat.handle_text("whatsapp", chat_id, body)
                if answer:
                    try:
                        send({"to": chat_id, "type": "text", "text": {"body": answer[:4000]}})
                    except Exception:
                        log.exception("WhatsApp answer failed")
