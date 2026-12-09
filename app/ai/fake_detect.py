"""Flags reviews that look fake or like a coordinated attack, and drafts a removal request.
These are signals for the owner, not proof. Google decides what it removes."""
import re
from datetime import timedelta
from difflib import SequenceMatcher

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Competitor, Review

NOT_GENUINE = r"never (been|visited|went|go)|didn'?t (visit|go|eat there)|heard (it|that) is|my friend said|someone told"
GENERIC = {"bad", "worst", "very bad", "worst place", "not good", "waste", "poor", "bad service", "worst ever"}


def score_review(db: Session, review: Review) -> tuple[float, list[str]]:
    reasons: list[str] = []
    text = (review.text or "").strip()
    low = text.lower()

    if review.rating and review.rating <= 2:
        if not text:
            reasons.append("low rating with no text")
        elif low.strip(" .!") in GENERIC or len(text.split()) <= 3:
            reasons.append("very short generic complaint")
    if re.search(NOT_GENUINE, low):
        reasons.append("says they did not actually visit (not a genuine experience)")
    if re.search(r"^[a-z]{1,3}\d{3,}$|^[a-z]+\d{4,}$", (review.author_name or "").lower().replace(" ", "")):
        reasons.append("reviewer name looks auto-generated")

    window_start = review.posted_at - timedelta(hours=24)
    recent = db.scalars(
        select(Review).where(
            Review.business_id == review.business_id,
            Review.platform == review.platform,
            Review.id != review.id,
            Review.posted_at >= window_start,
            Review.posted_at <= review.posted_at + timedelta(hours=24),
        )
    ).all()
    low_recent = [r for r in recent if r.rating and r.rating <= 2]
    if review.rating and review.rating <= 2 and len(low_recent) >= 2:
        reasons.append(f"part of a burst: {len(low_recent) + 1} low ratings within 24 hours")
    for other in recent:
        if text and other.text and SequenceMatcher(None, low, other.text.lower()).ratio() > 0.85:
            reasons.append("almost the same text as another recent review")
            break

    competitors = db.scalars(select(Competitor).where(Competitor.business_id == review.business_id)).all()
    for c in competitors:
        if c.name and c.name.lower() in low and review.rating and review.rating <= 2:
            reasons.append(f"low rating that promotes or names a competitor ({c.name})")

    weights = {
        "low rating with no text": 0.2,
        "very short generic complaint": 0.2,
        "reviewer name looks auto-generated": 0.2,
        "almost the same text as another recent review": 0.4,
    }
    score = 0.0
    for r in reasons:
        score += weights.get(r, 0.35)
    return min(round(score, 2), 1.0), reasons


def removal_request(business_name: str, review: Review) -> str:
    """Text the owner can use when flagging a review in Google Business Profile."""
    reasons = review.suspicion_reasons or []
    policy = []
    if any("burst" in r or "same text" in r or "auto-generated" in r for r in reasons):
        policy.append("Fake engagement: the review appears to be part of a coordinated or automated pattern.")
    if any("did not actually visit" in r for r in reasons):
        policy.append("Not a genuine experience: the reviewer states they did not visit the business.")
    if any("competitor" in r for r in reasons):
        policy.append("Conflict of interest: the review appears to come from or promote a competitor.")
    if not policy:
        policy.append("Off-topic or not based on a genuine experience at this business.")
    lines = "\n".join(f"- {p}" for p in policy)
    return (
        f"Review to report for {business_name}\n"
        f"Reviewer: {review.author_name or 'unknown'} | Rating: {review.rating} | Date: {review.posted_at:%d %b %Y}\n"
        f"Text: \"{review.text}\"\n\n"
        f"Why it may break Google's review policy:\n{lines}\n\n"
        "How to report: open Google Business Profile > Reviews > the three dots on this review > Report review, "
        "and pick the closest reason. You can follow up in Google's Reviews Management Tool. "
        "Check the current policy wording before you submit; Google decides on removal."
    )
