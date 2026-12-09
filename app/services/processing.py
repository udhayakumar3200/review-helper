"""The core loop: save new reviews, analyse them, draft replies, and route each one
to the owner (unhappy, unsure, urgent) or auto-approve it (happy, if the client allows)."""
import logging
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.analysis import analyze
from app.ai.fake_detect import score_review
from app.ai.replies import draft_reply
from app.connectors import configured_connectors, connector_for
from app.connectors.base import ConnectorError, FetchedItem
from app.messaging import get_notifier
from app.models import Alert, Business, RecoveryTask, Review, utcnow

log = logging.getLogger(__name__)
REVIEW_PLATFORMS = {"google", "manual", "zomato", "swiggy", "practo", "justdial", "tripadvisor", "makemytrip"}
SOCIAL_PLATFORMS = {"instagram", "facebook", "youtube"}


def ingest(db: Session, business: Business, items: list[FetchedItem]) -> list[Review]:
    """Saves new items. Updates edited ones and tracks rating changes for recovery tasks."""
    new = []
    for it in items:
        existing = db.scalar(
            select(Review).where(Review.business_id == business.id, Review.platform == it.platform, Review.external_id == it.external_id)
        )
        if existing:
            if it.rating and existing.rating and it.rating != existing.rating:
                existing.previous_rating, existing.rating = existing.rating, it.rating
                task = db.scalar(select(RecoveryTask).where(RecoveryTask.review_id == existing.id))
                if task:
                    task.rating_after = it.rating
                    if it.rating > (task.rating_before or 0):
                        task.status = "resolved"
                        get_notifier().send_text(
                            business,
                            f"Good news: {existing.author_name or 'a customer'} changed their {existing.platform} rating "
                            f"from {existing.previous_rating}★ to {it.rating}★.",
                        )
            if it.text and it.text != existing.text:
                existing.text = it.text
            if it.existing_reply and not existing.existing_reply:
                existing.existing_reply = it.existing_reply
            continue
        review = Review(
            business_id=business.id,
            platform=it.platform,
            external_id=it.external_id,
            parent_external_id=it.parent_external_id,
            author_name=it.author_name,
            rating=it.rating,
            text=it.text or "",
            url=it.url,
            posted_at=it.posted_at or utcnow(),
            existing_reply=it.existing_reply,
        )
        db.add(review)
        new.append(review)
    db.flush()
    return new


def process_review(db: Session, business: Business, review: Review) -> Review:
    a = analyze(business, review)
    review.language = a.language
    review.sentiment = a.sentiment
    review.sentiment_score = a.sentiment_score
    review.confidence = a.confidence
    review.themes = a.themes
    review.items = a.items
    review.staff_mentions = a.staff_mentions
    review.is_crisis = a.is_crisis
    review.crisis_reasons = a.crisis_reasons
    review.is_spam = a.is_spam
    review.analyzed_at = utcnow()
    db.flush()
    review.suspicion_score, review.suspicion_reasons = score_review(db, review)

    if review.existing_reply:
        review.status = "posted"  # already answered on the platform
        return review

    if review.is_spam and review.platform in SOCIAL_PLATFORMS:
        if business.auto_hide_spam:
            conn = connector_for(business, review.platform)
            try:
                conn.hide(review)
                review.status = "hidden"
            except ConnectorError as e:
                review.status = "skipped"
                review.error = str(e)
        else:
            review.status = "skipped"
        return review

    reply, problems = draft_reply(business, review, a)
    review.draft_reply = reply

    needs_owner = (
        review.is_crisis
        or review.sentiment != "happy"
        or review.confidence < 0.6
        or bool(problems)
        or review.suspicion_score >= 0.5
        or not business.auto_approve_positive
    )
    if needs_owner:
        request_approval(db, business, review, reply, problems)
        if review.sentiment == "unhappy" and review.platform in REVIEW_PLATFORMS:
            db.add(
                RecoveryTask(
                    business_id=business.id,
                    review_id=review.id,
                    due_at=utcnow() + timedelta(hours=24),
                    rating_before=review.rating,
                )
            )
    else:
        post_reply(db, business, review, reply, source="auto")
    return review


def request_approval(db: Session, business: Business, review: Review, reply: str, problems: list[str] | None = None) -> Alert:
    notifier = get_notifier()
    alert = Alert(
        business_id=business.id,
        review_id=review.id,
        kind="crisis" if review.is_crisis else "approval",
        urgent=review.is_crisis,
        channel=notifier.channel,
    )
    db.add(alert)
    db.flush()
    review.status = "pending_approval"
    try:
        alert.outbound_message_id = notifier.send_approval(business, alert, review, reply, alert.urgent, problems or [])
    except Exception as e:
        log.exception("Could not send approval for review %s", review.id)
        alert.status = "failed"
        review.error = f"owner alert failed: {e}"
    return alert


def post_reply(db: Session, business: Business, review: Review, text: str, source: str) -> None:
    conn = connector_for(business, review.platform)
    review.final_reply = text
    review.reply_source = source
    if not conn.can_post:
        review.status = "ready_to_paste"
        get_notifier().send_text(
            business,
            f"Reply ready to paste on {review.platform.title()} for {review.author_name or 'the customer'}:\n\n{text}",
        )
        return
    try:
        conn.post_reply(review, text)
        review.status = "posted"
        review.replied_at = utcnow()
        review.error = ""
    except ConnectorError as e:
        review.status = "failed"
        review.error = str(e)
        get_notifier().send_text(business, f"Could not post a reply on {review.platform}: {e}\nReply text:\n{text}")


def process_new(db: Session, business: Business, reviews: list[Review]) -> None:
    for r in sorted(reviews, key=lambda x: x.posted_at):
        try:
            process_review(db, business, r)
        except Exception as e:
            log.exception("Processing failed for review %s", r.id)
            r.status, r.error = "failed", str(e)
    db.flush()


def sync_business(db: Session, business: Business) -> dict:
    """Pulls every configured channel for one business and processes what is new."""
    summary = {}
    for conn in configured_connectors(business):
        try:
            new = ingest(db, business, conn.fetch())
            process_new(db, business, new)
            summary[conn.platform] = len(new)
        except ConnectorError as e:
            log.warning("%s sync failed for %s: %s", conn.platform, business.code, e)
            summary[conn.platform] = f"error: {e}"
    db.commit()
    return summary
