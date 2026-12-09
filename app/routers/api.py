"""Admin API for us (the service team). Send header X-Admin-Token. Interactive docs at /docs."""
from fastapi import APIRouter, Depends, File, Header, HTTPException, UploadFile
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai import insights
from app.ai.fake_detect import removal_request
from app.ai.replies import reply_from_owner
from app.config import get_settings
from app.connectors.manual import parse_csv, rows_to_items
from app.db import get_db
from app.models import Business, Competitor, Review
from app.services import cards, competitors, links, review_requests
from app.services.jobs import JOBS
from app.services.processing import ingest, post_reply, process_new, sync_business


def require_admin(x_admin_token: str = Header(default="")):
    if x_admin_token != get_settings().admin_token:
        raise HTTPException(401, "Bad or missing X-Admin-Token")


router = APIRouter(prefix="/api", dependencies=[Depends(require_admin)], tags=["admin"])


class BusinessIn(BaseModel):
    code: str
    name: str
    kind: str = "restaurant"
    city: str = ""
    tone: str = "warm, polite and short"
    signature: str = ""
    sample_replies: list[str] = []
    banned_phrases: list[str] = []
    staff_names: list[str] = []
    known_items: list[str] = []
    clinic_mode: bool = False
    auto_approve_positive: bool = False
    auto_hide_spam: bool = True
    review_url: str = ""
    google_place_id: str = ""
    owner_name: str = ""
    owner_whatsapp: str = ""
    owner_language: str = "English"


class BusinessPatch(BaseModel):
    model_config = {"extra": "forbid"}
    name: str | None = None
    kind: str | None = None
    city: str | None = None
    tone: str | None = None
    signature: str | None = None
    sample_replies: list[str] | None = None
    banned_phrases: list[str] | None = None
    staff_names: list[str] | None = None
    known_items: list[str] | None = None
    clinic_mode: bool | None = None
    auto_approve_positive: bool | None = None
    auto_hide_spam: bool | None = None
    review_url: str | None = None
    google_place_id: str | None = None
    owner_name: str | None = None
    owner_whatsapp: str | None = None
    owner_language: str | None = None


def get_biz(db: Session, code: str) -> Business:
    biz = db.scalar(select(Business).where(Business.code == code))
    if not biz:
        raise HTTPException(404, "Business not found")
    return biz


def biz_out(b: Business) -> dict:
    s = get_settings()
    return {
        "code": b.code,
        "name": b.name,
        "kind": b.kind,
        "city": b.city,
        "link_code": b.link_code,
        "dashboard": f"{s.public_base_url}/dashboard/{b.code}?token={b.dashboard_token}",
        "review_url": b.write_review_url,
        "auto_approve_positive": b.auto_approve_positive,
        "clinic": b.is_clinic,
        "channels_connected": sorted(k for k, v in b.credentials.items() if v),
    }


@router.post("/businesses")
def create_business(body: BusinessIn, db: Session = Depends(get_db)):
    if db.scalar(select(Business).where(Business.code == body.code)):
        raise HTTPException(409, "Code already used")
    biz = Business(**body.model_dump())
    db.add(biz)
    db.commit()
    return biz_out(biz)


@router.get("/businesses")
def list_businesses(db: Session = Depends(get_db)):
    return [biz_out(b) for b in db.scalars(select(Business)).all()]


@router.patch("/businesses/{code}")
def update_business(code: str, body: BusinessPatch, db: Session = Depends(get_db)):
    biz = get_biz(db, code)
    for k, v in body.model_dump(exclude_none=True).items():
        setattr(biz, k, v)
    db.commit()
    return biz_out(biz)


@router.put("/businesses/{code}/credentials")
def set_credentials(code: str, creds: dict, db: Session = Depends(get_db)):
    """Keys: google_refresh_token, google_account_id, google_location_id, facebook_page_id, facebook_page_token,
    instagram_user_id, instagram_username, youtube_refresh_token, youtube_channel_id. Stored encrypted."""
    biz = get_biz(db, code)
    merged = {**biz.credentials, **creds}
    biz.credentials = {k: v for k, v in merged.items() if v}
    db.commit()
    return biz_out(biz)


@router.post("/businesses/{code}/sync")
def sync(code: str, db: Session = Depends(get_db)):
    return sync_business(db, get_biz(db, code))


class ReviewRow(BaseModel):
    platform: str = "manual"
    author: str = ""
    rating: int | None = None
    text: str = ""
    posted_at: str | None = None
    id: str | None = None


@router.post("/businesses/{code}/reviews/import")
def import_reviews(code: str, rows: list[ReviewRow], db: Session = Depends(get_db)):
    biz = get_biz(db, code)
    new = ingest(db, biz, rows_to_items([r.model_dump() for r in rows]))
    process_new(db, biz, new)
    db.commit()
    return {"imported": len(new), "statuses": [r.status for r in new]}


@router.post("/businesses/{code}/reviews/import-csv")
async def import_reviews_csv(code: str, file: UploadFile = File(...), db: Session = Depends(get_db)):
    biz = get_biz(db, code)
    new = ingest(db, biz, parse_csv((await file.read()).decode("utf-8-sig")))
    process_new(db, biz, new)
    db.commit()
    return {"imported": len(new)}


@router.get("/businesses/{code}/reviews")
def list_reviews(code: str, status: str | None = None, limit: int = 50, db: Session = Depends(get_db)):
    biz = get_biz(db, code)
    q = select(Review).where(Review.business_id == biz.id)
    if status:
        q = q.where(Review.status == status)
    rows = db.scalars(q.order_by(Review.posted_at.desc()).limit(limit)).all()
    return [
        {
            "id": r.id, "platform": r.platform, "author": r.author_name, "rating": r.rating, "text": r.text,
            "language": r.language, "sentiment": r.sentiment, "themes": r.themes, "items": r.items,
            "crisis": r.crisis_reasons, "suspicion": r.suspicion_reasons, "status": r.status,
            "draft_reply": r.draft_reply, "final_reply": r.final_reply, "posted_at": r.posted_at.isoformat(),
        }
        for r in rows
    ]


class EditIn(BaseModel):
    instruction: str


@router.post("/reviews/{review_id}/{action}")
def act_on_review(review_id: int, action: str, body: EditIn | None = None, db: Session = Depends(get_db)):
    r = db.get(Review, review_id)
    if not r:
        raise HTTPException(404)
    biz = db.get(Business, r.business_id)
    if action == "approve":
        post_reply(db, biz, r, r.draft_reply, source="owner")
    elif action == "skip":
        r.status = "skipped"
    elif action == "edit":
        if not body:
            raise HTTPException(400, "instruction required")
        r.draft_reply, problems = reply_from_owner(biz, r, body.instruction)
        db.commit()
        return {"draft_reply": r.draft_reply, "problems": problems}
    elif action == "removal-request":
        return {"text": removal_request(biz.name, r)}
    else:
        raise HTTPException(400, "action must be approve, skip, edit or removal-request")
    db.commit()
    return {"status": r.status, "final_reply": r.final_reply}


@router.get("/businesses/{code}/insights")
def get_insights(code: str, days: int = 30, db: Session = Depends(get_db)):
    biz = get_biz(db, code)
    return {
        "fix_list": insights.fix_list(db, biz, days=min(days, 30)),
        "items": insights.item_insights(db, biz, days=days),
        "staff_praise": insights.staff_praise(db, biz, days=days),
        "report_card": insights.report_card(db, biz, days=days),
    }


class AskIn(BaseModel):
    question: str


@router.post("/businesses/{code}/ask")
def ask(code: str, body: AskIn, db: Session = Depends(get_db)):
    return {"answer": insights.answer_question(db, get_biz(db, code), body.question)}


class LinkIn(BaseModel):
    label: str
    kind: str = "qr"


@router.post("/businesses/{code}/links")
def new_link(code: str, body: LinkIn, db: Session = Depends(get_db)):
    biz = get_biz(db, code)
    link = links.create_link(db, biz, body.label, body.kind)
    db.commit()
    url = links.short_url(link)
    return {"code": link.code, "url": url, "qr": f"{get_settings().public_base_url}/qr/{link.code}.png", "program_nfc_with": url}


@router.get("/businesses/{code}/links")
def list_links(code: str, db: Session = Depends(get_db)):
    return links.link_stats(db, get_biz(db, code))


@router.post("/businesses/{code}/contacts")
async def upload_contacts(code: str, file: UploadFile = File(...), db: Session = Depends(get_db)):
    biz = get_biz(db, code)
    result = review_requests.import_contacts(db, biz, (await file.read()).decode("utf-8-sig"))
    db.commit()
    return result


@router.post("/businesses/{code}/review-requests/send")
def send_review_requests(code: str, limit: int = 100, db: Session = Depends(get_db)):
    """Sends to every consented contact; there is intentionally no filter by satisfaction (no review gating)."""
    biz = get_biz(db, code)
    result = review_requests.send_requests(db, biz, limit)
    db.commit()
    return result


class CompetitorIn(BaseModel):
    name: str
    place_id: str = ""


@router.post("/businesses/{code}/competitors")
def add_competitor(code: str, body: CompetitorIn, db: Session = Depends(get_db)):
    biz = get_biz(db, code)
    db.add(Competitor(business_id=biz.id, name=body.name, place_id=body.place_id))
    db.commit()
    return {"ok": True}


@router.post("/businesses/{code}/competitors/snapshot")
def competitor_snapshot(code: str, db: Session = Depends(get_db)):
    biz = get_biz(db, code)
    rows = competitors.snapshot(db, biz)
    db.commit()
    return rows


@router.post("/businesses/{code}/cards/propose")
def propose_cards(code: str, db: Session = Depends(get_db)):
    biz = get_biz(db, code)
    n = cards.propose_cards(db, biz)
    db.commit()
    return {"sent_to_owner": n}


@router.post("/jobs/{name}/run")
def run_job(name: str):
    if name not in JOBS:
        raise HTTPException(404, f"Jobs: {', '.join(JOBS)}")
    JOBS[name]()
    return {"ran": name}
