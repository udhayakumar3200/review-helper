"""Turns reviews into owner-friendly insights: weekly fix list, item insights, staff praise,
monthly report card and answers to questions like "what do people say about breakfast?"."""
import re
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ai.llm import try_text
from app.config import get_settings
from app.models import Business, LinkTap, Review, ReviewRequest, ShortLink, utcnow

ACTIONS = {
    "food": "Check taste and consistency with the kitchen team",
    "service": "Talk to the floor team about attentiveness and manners",
    "wait time": "Add staff or speed up the line during this slot",
    "price": "Review portion size and pricing, or explain value better",
    "cleanliness": "Do an extra cleaning round, especially washrooms",
    "ambience": "Check music volume, seating and lighting",
    "parking": "Guide customers to nearby parking or offer valet",
    "room": "Inspect the rooms mentioned and fix the issues",
    "wifi": "Restart or upgrade the Wi-Fi in the affected areas",
    "air conditioning": "Service the AC units",
    "breakfast": "Review breakfast spread, freshness and refills",
    "front desk": "Brief front-desk staff on speed and courtesy",
    "doctor": "Review consultation time and communication",
    "appointment": "Check booking slots and waiting-room flow",
    "billing": "Check billing accuracy and explain charges clearly",
}


def _local(dt: datetime) -> datetime:
    tz = ZoneInfo(get_settings().timezone)
    return dt.replace(tzinfo=ZoneInfo("UTC")).astimezone(tz)


def time_slot(dt: datetime) -> str:
    h = _local(dt).hour
    if 6 <= h < 11:
        return "morning"
    if 11 <= h < 16:
        return "lunch"
    if 16 <= h < 19:
        return "evening"
    if 19 <= h < 23:
        return "dinner"
    return "late night"


def _reviews(db: Session, business: Business, since: datetime, until: datetime | None = None) -> list[Review]:
    q = select(Review).where(Review.business_id == business.id, Review.posted_at >= since)
    if until:
        q = q.where(Review.posted_at < until)
    return list(db.scalars(q.order_by(Review.posted_at.desc())).all())


def fix_list(db: Session, business: Business, days: int = 7, top: int = 3) -> list[dict]:
    """Top complaints with when they happen and what to do."""
    reviews = _reviews(db, business, utcnow() - timedelta(days=days))
    groups: dict[str, list[Review]] = defaultdict(list)
    for r in reviews:
        for t in r.themes or []:
            if t.get("polarity") == "negative":
                groups[t["theme"]].append(r)
        for i in r.items or []:
            if i.get("polarity") == "negative":
                groups[i["item"]].append(r)
    out = []
    for theme, rs in sorted(groups.items(), key=lambda kv: -len(kv[1]))[:top]:
        slots = Counter(f"{_local(r.posted_at):%A} {time_slot(r.posted_at)}" for r in rs)
        when, n_when = slots.most_common(1)[0]
        out.append(
            {
                "issue": theme,
                "count": len(rs),
                "when": when if n_when > 1 else "spread across the week",
                "action": ACTIONS.get(theme, f"Look into the {theme}"),
                "examples": [r.text[:140] for r in rs[:2]],
            }
        )
    return out


def item_insights(db: Session, business: Business, days: int = 30) -> list[dict]:
    reviews = _reviews(db, business, utcnow() - timedelta(days=days))
    pos, neg = Counter(), Counter()
    for r in reviews:
        for i in r.items or []:
            (pos if i.get("polarity") == "positive" else neg if i.get("polarity") == "negative" else Counter())[i["item"]] += 1
    names = set(pos) | set(neg)
    return sorted(
        [{"item": n, "praised": pos[n], "complaints": neg[n]} for n in names], key=lambda x: -(x["praised"] + x["complaints"])
    )


def staff_praise(db: Session, business: Business, days: int = 7) -> list[dict]:
    reviews = _reviews(db, business, utcnow() - timedelta(days=days))
    praise = defaultdict(list)
    for r in reviews:
        for m in r.staff_mentions or []:
            if m.get("polarity") == "positive":
                praise[m["name"]].append(r.text[:120])
    return [{"name": n, "count": len(q), "quotes": q[:2]} for n, q in sorted(praise.items(), key=lambda kv: -len(kv[1]))]


def theme_counts(reviews: list[Review]) -> tuple[Counter, Counter]:
    praise, complaints = Counter(), Counter()
    for r in reviews:
        for t in r.themes or []:
            if t.get("polarity") == "positive":
                praise[t["theme"]] += 1
            elif t.get("polarity") == "negative":
                complaints[t["theme"]] += 1
    return praise, complaints


def _avg_rating(reviews: list[Review]) -> float | None:
    rated = [r.rating for r in reviews if r.rating]
    return round(sum(rated) / len(rated), 2) if rated else None


def report_card(db: Session, business: Business, days: int = 30) -> dict:
    now = utcnow()
    cur = _reviews(db, business, now - timedelta(days=days))
    prev = _reviews(db, business, now - timedelta(days=2 * days), now - timedelta(days=days))
    replied = [r for r in cur if r.status == "posted" or r.existing_reply]
    reply_hours = [
        (r.replied_at - r.posted_at).total_seconds() / 3600 for r in cur if r.replied_at and r.replied_at >= r.posted_at
    ]
    praise, complaints = theme_counts(cur)
    sent = db.scalar(
        select(func.count(ReviewRequest.id)).where(
            ReviewRequest.business_id == business.id, ReviewRequest.status == "sent", ReviewRequest.sent_at >= now - timedelta(days=days)
        )
    )
    taps = db.scalar(
        select(func.count(LinkTap.id))
        .join(ShortLink, ShortLink.id == LinkTap.link_id)
        .where(ShortLink.business_id == business.id, LinkTap.at >= now - timedelta(days=days))
    )
    sentiments = Counter(r.sentiment for r in cur)
    return {
        "period_days": days,
        "reviews": len(cur),
        "reviews_previous": len(prev),
        "avg_rating": _avg_rating(cur),
        "avg_rating_previous": _avg_rating(prev),
        "happy": sentiments.get("happy", 0),
        "neutral": sentiments.get("neutral", 0),
        "unhappy": sentiments.get("unhappy", 0),
        "reply_rate": round(100 * len(replied) / len(cur)) if cur else 0,
        "avg_reply_hours": round(sum(reply_hours) / len(reply_hours), 1) if reply_hours else None,
        "top_praise": praise.most_common(3),
        "top_complaints": complaints.most_common(3),
        "requests_sent": sent or 0,
        "link_taps": taps or 0,
        "crisis_count": sum(1 for r in cur if r.is_crisis),
    }


def format_fix_list(business: Business, items: list[dict]) -> str:
    if not items:
        return f"{business.name}: no repeated complaints this week. Keep it up!"
    lines = [f"This week's fix list for {business.name}:"]
    for n, it in enumerate(items, 1):
        lines.append(f"{n}. {it['issue'].title()}: {it['count']} complaints ({it['when']}). {it['action']}.")
    return "\n".join(lines)


def format_report(business: Business, rc: dict) -> str:
    def arrow(a, b):
        if a is None or b is None:
            return ""
        return " ▲" if a > b else " ▼" if a < b else ""

    praise = ", ".join(f"{t} ({n})" for t, n in rc["top_praise"]) or "none yet"
    complaints = ", ".join(f"{t} ({n})" for t, n in rc["top_complaints"]) or "none"
    return (
        f"Report card for {business.name} (last {rc['period_days']} days)\n"
        f"Rating: {rc['avg_rating'] or '-'} (before: {rc['avg_rating_previous'] or '-'}){arrow(rc['avg_rating'], rc['avg_rating_previous'])}\n"
        f"New reviews: {rc['reviews']} (before: {rc['reviews_previous']})\n"
        f"Happy / neutral / unhappy: {rc['happy']} / {rc['neutral']} / {rc['unhappy']}\n"
        f"Replied: {rc['reply_rate']}%" + (f", avg {rc['avg_reply_hours']} h" if rc["avg_reply_hours"] is not None else "") + "\n"
        f"Customers praise: {praise}\nCustomers complain about: {complaints}\n"
        f"Review requests sent: {rc['requests_sent']} | QR/NFC/link taps: {rc['link_taps']}"
    )


ASK_SYSTEM = """You answer a business owner's question about their customer reviews. Use only the reviews given.
Be short (under 80 words), plain and practical. Give counts where you can. Answer in {language}."""


def answer_question(db: Session, business: Business, question: str, days: int = 90) -> str:
    reviews = _reviews(db, business, utcnow() - timedelta(days=days))
    words = [w for w in re.findall(r"[a-zA-Z]{4,}", question.lower()) if w not in {"what", "about", "people", "customers", "say", "saying", "they", "this", "month", "week", "does", "with", "that", "there", "have"}]
    matched = [r for r in reviews if any(w in (r.text or "").lower() for w in words)] if words else reviews
    pool = (matched or reviews)[:40]
    context = "\n".join(f"- [{r.rating or '-'}★ {r.sentiment} {r.posted_at:%d %b}] {r.text[:300]}" for r in pool)
    answer = try_text(ASK_SYSTEM.format(language=business.owner_language), f"Question: {question}\n\nReviews:\n{context}", temperature=0.2)
    if answer:
        return answer
    if not matched:
        return f"No reviews in the last {days} days mention that. I looked at {len(reviews)} reviews."
    c = Counter(r.sentiment for r in matched)
    sample = "\n".join(f"• \"{r.text[:100]}\"" for r in matched[:3])
    return (
        f"{len(matched)} reviews in the last {days} days mention this: "
        f"{c.get('happy', 0)} happy, {c.get('neutral', 0)} neutral, {c.get('unhappy', 0)} unhappy.\nRecent ones:\n{sample}"
    )
