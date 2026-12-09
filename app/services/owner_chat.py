"""What happens when the owner taps a button, types, or sends a voice note (Telegram or WhatsApp)."""
import logging
import re

from sqlalchemy import select

from app.ai import insights
from app.ai.fake_detect import removal_request
from app.ai.replies import reply_from_owner
from app.ai.voice import VoiceUnavailable, transcribe
from app.db import session_scope
from app.models import Alert, Business, ChatState, Contact, Review, utcnow
from app.services.processing import post_reply, request_approval

log = logging.getLogger(__name__)

HELP = (
    "Commands:\n"
    "• fix – this week's fix list\n"
    "• card – monthly report card\n"
    "• staff – staff praise this week\n"
    "• report – removal request text for the latest suspicious review\n"
    "• pending – reviews waiting for you\n"
    "Or just ask a question, e.g. \"what do people say about our breakfast?\" (text or voice)."
)
STOP_WORDS = {"STOP", "UNSUBSCRIBE", "STOP ALL"}


def _business_for_chat(db, channel: str, chat_id: str) -> Business | None:
    col = Business.owner_telegram_chat_id if channel == "telegram" else Business.owner_whatsapp
    return db.scalar(select(Business).where(col == chat_id))


def _state(db, channel: str, chat_id: str) -> ChatState:
    st = db.scalar(select(ChatState).where(ChatState.channel == channel, ChatState.chat_id == chat_id))
    if not st:
        st = ChatState(channel=channel, chat_id=chat_id)
        db.add(st)
    return st


def link_owner(channel: str, chat_id: str, link_code: str) -> str:
    with session_scope() as db:
        code = link_code.strip()
        biz = next((b for b in db.scalars(select(Business)).all() if b.link_code == code), None)
        if not biz:
            return "That code didn't match. Ask your Review Helper contact for your link code."
        if channel == "telegram":
            biz.owner_telegram_chat_id = chat_id
        else:
            biz.owner_whatsapp = chat_id
        return f"Connected to {biz.name}. You'll get review alerts here.\n\n{HELP}"


def _resolve(db, business: Business, alert: Alert, action: str, channel: str, chat_id: str) -> str:
    review = db.get(Review, alert.review_id) if alert.review_id else None
    if alert.status not in ("sent", "awaiting_edit"):
        return f"Already handled ({alert.status})."
    if alert.kind == "card":
        return _resolve_card(db, business, alert, action, review)
    if not review:
        return "Nothing to do for this alert."
    if action == "approve":
        post_reply(db, business, review, review.draft_reply, source="owner")
        alert.status, alert.resolved_at = "approved", utcnow()
        return "Posted ✅" if review.status == "posted" else f"Saved. Status: {review.status.replace('_', ' ')}."
    if action == "skip":
        review.status = "skipped"
        alert.status, alert.resolved_at = "skipped", utcnow()
        return "Skipped. No reply will be posted."
    if action == "edit":
        alert.status = "awaiting_edit"
        st = _state(db, channel, chat_id)
        st.awaiting, st.alert_id, st.updated_at = "edit_reply", alert.id, utcnow()
        return "Send the new reply, or a quick instruction like \"say sorry, AC is fixed now\". Text or voice note, any language."
    if action == "report":
        return removal_request(business.name, review)
    return "Unknown action."


def _resolve_card(db, business, alert, action, review) -> str:
    if action == "skip":
        alert.status = "skipped"
        return "Okay, not posting this one."
    if action == "approve":
        from app.connectors.meta import InstagramConnector
        from app.services.cards import card_url

        ig = InstagramConnector(business)
        alert.status, alert.resolved_at = "approved", utcnow()
        if not ig.configured():
            return "Instagram isn't connected yet; download the image from this chat and post it yourself."
        try:
            ig.publish_image(card_url(review), f"Thank you {review.author_name.split(' ')[0] if review.author_name else ''}! 💛")
            return "Posted to Instagram ✅"
        except Exception as e:
            return f"Instagram post failed: {e}"
    return "Tap Approve to post or Skip."


def handle_button(channel: str, chat_id: str, action: str, alert_id: int) -> str:
    with session_scope() as db:
        biz = _business_for_chat(db, channel, chat_id)
        alert = db.get(Alert, alert_id)
        if not biz or not alert or alert.business_id != biz.id:
            return "This alert isn't linked to your business."
        return _resolve(db, biz, alert, action, channel, chat_id)


def handle_button_by_message(channel: str, chat_id: str, action: str, message_id: str) -> str:
    with session_scope() as db:
        biz = _business_for_chat(db, channel, chat_id)
        alert = db.scalar(select(Alert).where(Alert.outbound_message_id == message_id)) if message_id else None
        if not biz or not alert or alert.business_id != biz.id:
            return "Please reply directly to the alert message."
        return _resolve(db, biz, alert, action, channel, chat_id)


def _apply_edit(db, biz: Business, st: ChatState, instruction: str) -> str:
    alert = db.get(Alert, st.alert_id)
    st.awaiting, st.alert_id = "", None
    if not alert or not alert.review_id:
        return "I lost track of that review. Please tap Edit again."
    review = db.get(Review, alert.review_id)
    reply, problems = reply_from_owner(biz, review, instruction)
    review.draft_reply = reply
    alert.status, alert.resolved_at = "done", utcnow()
    request_approval(db, biz, review, reply, problems)  # show the new version with buttons
    return "Here's the new version. Tap Approve to post it."


def handle_text(channel: str, chat_id: str, text: str) -> str:
    text = (text or "").strip()
    with session_scope() as db:
        biz = _business_for_chat(db, channel, chat_id)
        if not biz:
            if text.upper() in STOP_WORDS:  # a customer opting out of review requests
                for c in db.scalars(select(Contact).where(Contact.phone == chat_id)).all():
                    c.opted_out = True
                return "You won't receive more messages from us. Thank you."
            return ""
        st = _state(db, channel, chat_id)
        if st.awaiting == "edit_reply" and st.alert_id:
            return _apply_edit(db, biz, st, text)
        cmd = text.lower()
        m = re.match(r"^/?(approve|skip|edit|report)\s+#?(\d+)$", cmd)
        if m:  # typed form of the buttons, e.g. "approve 12"
            alert = db.get(Alert, int(m.group(2)))
            if not alert or alert.business_id != biz.id:
                return "No such alert for your business."
            return _resolve(db, biz, alert, m.group(1), channel, chat_id)
        if cmd in ("help", "/help", "hi", "hello"):
            return HELP
        if cmd in ("fix", "/fix"):
            return insights.format_fix_list(biz, insights.fix_list(db, biz))
        if cmd in ("card", "/card", "report card"):
            return insights.format_report(biz, insights.report_card(db, biz))
        if cmd in ("staff", "/staff"):
            praise = insights.staff_praise(db, biz)
            return "\n".join(f"⭐ {p['name']}: praised {p['count']}x" for p in praise) or "No staff mentioned this week."
        if cmd in ("report", "/report"):
            r = db.scalar(
                select(Review).where(Review.business_id == biz.id, Review.suspicion_score >= 0.5).order_by(Review.posted_at.desc())
            )
            return removal_request(biz.name, r) if r else "No suspicious reviews right now."
        if cmd in ("pending", "/pending"):
            rs = db.scalars(select(Review).where(Review.business_id == biz.id, Review.status == "pending_approval")).all()
            return f"{len(rs)} reviews waiting:\n" + "\n".join(f"• {r.platform} {r.rating or ''}★ {r.author_name}: {r.text[:60]}" for r in rs[:10])
        return insights.answer_question(db, biz, text)


def handle_voice(channel: str, chat_id: str, audio_path: str) -> str:
    try:
        text = transcribe(audio_path)
    except VoiceUnavailable as e:
        return str(e)
    except Exception:
        log.exception("Transcription failed")
        return "Sorry, I couldn't understand that voice note. Please try again or type it."
    if not text:
        return "The voice note was empty."
    answer = handle_text(channel, chat_id, text)
    return f"🎙 I heard: \"{text}\"\n\n{answer}" if answer else ""
