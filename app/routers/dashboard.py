"""Client dashboard (server-rendered, no build step). Open /dashboard/<code>?token=<dashboard_token>."""
from collections import defaultdict
from datetime import timedelta

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai import insights
from app.ai.fake_detect import removal_request
from app.ai.replies import reply_from_owner
from app.config import get_settings
from app.db import get_db
from app.models import Business, Review, utcnow
from app.services import competitors, links, reminders
from app.services.processing import post_reply

router = APIRouter(tags=["dashboard"])
templates = Jinja2Templates(directory="app/templates")


def _auth(db: Session, code: str, token: str) -> Business:
    biz = db.scalar(select(Business).where(Business.code == code))
    if not biz or token != biz.dashboard_token:
        raise HTTPException(403, "Invalid dashboard link")
    return biz


def weekly_series(reviews: list[Review], weeks: int = 12) -> dict:
    start = utcnow() - timedelta(weeks=weeks)
    buckets = defaultdict(lambda: {"happy": 0, "neutral": 0, "unhappy": 0, "ratings": []})
    for r in reviews:
        if r.posted_at < start:
            continue
        idx = (r.posted_at - start).days // 7
        b = buckets[idx]
        b[r.sentiment or "neutral"] = b.get(r.sentiment or "neutral", 0) + 1
        if r.rating:
            b["ratings"].append(r.rating)
    labels, happy, neutral, unhappy, rating = [], [], [], [], []
    for i in range(weeks):
        wk_start = start + timedelta(weeks=i)
        labels.append(f"{wk_start:%d %b}")
        b = buckets[i]
        happy.append(b["happy"])
        neutral.append(b["neutral"])
        unhappy.append(b["unhappy"])
        rating.append(round(sum(b["ratings"]) / len(b["ratings"]), 2) if b["ratings"] else None)
    return {"labels": labels, "happy": happy, "neutral": neutral, "unhappy": unhappy, "rating": rating}


@router.get("/dashboard/{code}", response_class=HTMLResponse)
def dashboard(code: str, request: Request, token: str = "", db: Session = Depends(get_db)):
    biz = _auth(db, code, token)
    all_reviews = list(db.scalars(select(Review).where(Review.business_id == biz.id).order_by(Review.posted_at.desc())).all())
    rc = insights.report_card(db, biz, days=30)
    praise, complaints = insights.theme_counts([r for r in all_reviews if r.posted_at >= utcnow() - timedelta(days=90)])
    ctx = {
        "request": request,
        "biz": biz,
        "token": token,
        "rc": rc,
        "series": weekly_series(all_reviews),
        "praise": praise.most_common(6),
        "complaints": complaints.most_common(6),
        "fix_list": insights.fix_list(db, biz, days=14),
        "items": insights.item_insights(db, biz, days=90)[:10],
        "staff": insights.staff_praise(db, biz, days=30),
        "pending": [r for r in all_reviews if r.status == "pending_approval"],
        "removal": {r.id: removal_request(biz.name, r) for r in all_reviews if r.status == "pending_approval" and r.suspicion_score >= 0.5},
        "recent": all_reviews[:25],
        "links": links.link_stats(db, biz),
        "competitors": competitors.latest(db, biz),
        "gaps": reminders.profile_gaps(biz),
        "base": get_settings().public_base_url,
    }
    return templates.TemplateResponse(request, "dashboard.html", ctx)


@router.post("/dashboard/{code}/reviews/{review_id}")
def dashboard_action(code: str, review_id: int, token: str = Form(...), action: str = Form(...), instruction: str = Form(""), db: Session = Depends(get_db)):
    biz = _auth(db, code, token)
    r = db.get(Review, review_id)
    if not r or r.business_id != biz.id:
        raise HTTPException(404)
    if action == "approve":
        post_reply(db, biz, r, r.draft_reply, source="owner")
    elif action == "skip":
        r.status = "skipped"
    elif action == "edit" and instruction.strip():
        r.draft_reply, _ = reply_from_owner(biz, r, instruction)
    db.commit()
    return RedirectResponse(f"/dashboard/{code}?token={token}#pending", status_code=303)
