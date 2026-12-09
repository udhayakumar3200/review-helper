"""Public routes: tracked review links, QR images and review card images."""
import os
import re

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import Business, ShortLink
from app.services.cards import CARD_DIR
from app.services.links import qr_png, record_tap, short_url

router = APIRouter(tags=["public"])


@router.get("/r/{code}")
def review_redirect(code: str, request: Request, db: Session = Depends(get_db)):
    """Counts the tap and sends the customer straight to the Google review page. Same page for everyone."""
    link = db.scalar(select(ShortLink).where(ShortLink.code == code))
    if not link:
        raise HTTPException(404, "Link not found")
    biz = db.get(Business, link.business_id)
    if not biz.write_review_url:
        raise HTTPException(503, "Review page not set up yet")
    record_tap(db, link, request.client.host if request.client else "", request.headers.get("user-agent", ""))
    db.commit()
    return RedirectResponse(biz.write_review_url, status_code=302)


@router.get("/qr/{code}.png")
def qr_image(code: str, db: Session = Depends(get_db)):
    link = db.scalar(select(ShortLink).where(ShortLink.code == code))
    if not link:
        raise HTTPException(404)
    return Response(qr_png(short_url(link)), media_type="image/png")


@router.get("/cards/{name}")
def card_image(name: str):
    if not re.fullmatch(r"review-\d+\.png", name):
        raise HTTPException(404)
    path = os.path.join(CARD_DIR, name)
    if not os.path.exists(path):
        raise HTTPException(404)
    return FileResponse(path, media_type="image/png")
