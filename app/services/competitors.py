"""Competitor watch: weekly snapshot of nearby rivals' rating, review count and common themes."""
from collections import Counter

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.analysis import rule_analysis
from app.connectors.base import ConnectorError
from app.connectors.places import place_details
from app.models import Business, Competitor, CompetitorSnapshot, Review


def snapshot(db: Session, business: Business) -> list[dict]:
    out = []
    for comp in db.scalars(select(Competitor).where(Competitor.business_id == business.id)).all():
        if not comp.place_id:
            continue
        try:
            d = place_details(comp.place_id)
        except ConnectorError as e:
            out.append({"name": comp.name, "error": str(e)})
            continue
        praise, complaints = Counter(), Counter()
        for rv in d["reviews"]:
            a = rule_analysis(business, Review(text=rv["text"], rating=rv["rating"], platform="google"))
            for t in a.themes:
                (praise if t["polarity"] == "positive" else complaints if t["polarity"] == "negative" else Counter())[t["theme"]] += 1
        snap = CompetitorSnapshot(
            competitor_id=comp.id,
            rating=d["rating"],
            review_count=d["review_count"],
            top_praise=praise.most_common(3),
            top_complaints=complaints.most_common(3),
        )
        db.add(snap)
        out.append({"name": comp.name, "rating": d["rating"], "review_count": d["review_count"], "praise": snap.top_praise, "complaints": snap.top_complaints})
    db.flush()
    return out


def latest(db: Session, business: Business) -> list[dict]:
    rows = []
    for comp in db.scalars(select(Competitor).where(Competitor.business_id == business.id)).all():
        snaps = db.scalars(
            select(CompetitorSnapshot).where(CompetitorSnapshot.competitor_id == comp.id).order_by(CompetitorSnapshot.at.desc()).limit(2)
        ).all()
        if not snaps:
            rows.append({"name": comp.name, "rating": None, "review_count": None, "new_reviews": None, "complaints": [], "praise": []})
            continue
        cur = snaps[0]
        prev = snaps[1] if len(snaps) > 1 else None
        rows.append(
            {
                "name": comp.name,
                "rating": cur.rating,
                "review_count": cur.review_count,
                "new_reviews": (cur.review_count - prev.review_count) if prev and cur.review_count and prev.review_count else None,
                "complaints": cur.top_complaints,
                "praise": cur.top_praise,
            }
        )
    return rows


def format_watch(business: Business, rows: list[dict], my_rating: float | None) -> str:
    if not rows:
        return "No competitors added yet."
    lines = [f"Competitor watch for {business.name} (you: {my_rating or '-'}★)"]
    for r in rows:
        if r.get("error"):
            lines.append(f"• {r['name']}: {r['error']}")
            continue
        comp = ", ".join(t for t, _ in r.get("complaints", [])) or "nothing repeated"
        lines.append(f"• {r['name']}: {r['rating']}★ from {r['review_count']} reviews. Their customers complain about: {comp}.")
    return "\n".join(lines)
