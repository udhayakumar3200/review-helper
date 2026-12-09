"""Webhooks: Telegram bot, WhatsApp Cloud API, and Meta comment events (Facebook/Instagram)."""
import json
import logging

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse
from sqlalchemy import select

from app.config import get_settings
from app.connectors.meta import verify_signature
from app.db import session_scope
from app.models import Business
from app.services.processing import sync_business

log = logging.getLogger(__name__)
router = APIRouter(prefix="/webhooks", tags=["webhooks"])


@router.post("/telegram/{secret}")
async def telegram(secret: str, request: Request, background: BackgroundTasks):
    if secret != get_settings().telegram_webhook_secret:
        raise HTTPException(403)
    from app.messaging.telegram import handle_update

    background.add_task(handle_update, await request.json())
    return {"ok": True}


def _verify(mode: str, token: str, challenge: str, expected: str):
    if mode == "subscribe" and token == expected:
        return PlainTextResponse(challenge)
    raise HTTPException(403)


@router.get("/whatsapp")
def whatsapp_verify(mode: str = Query("", alias="hub.mode"), token: str = Query("", alias="hub.verify_token"), challenge: str = Query("", alias="hub.challenge")):
    return _verify(mode, token, challenge, get_settings().whatsapp_verify_token)


@router.post("/whatsapp")
async def whatsapp(request: Request, background: BackgroundTasks):
    body = await request.body()
    if not verify_signature(body, request.headers.get("x-hub-signature-256")):
        raise HTTPException(403)
    from app.messaging.whatsapp import handle_webhook

    background.add_task(handle_webhook, json.loads(body))
    return {"ok": True}


@router.get("/meta")
def meta_verify(mode: str = Query("", alias="hub.mode"), token: str = Query("", alias="hub.verify_token"), challenge: str = Query("", alias="hub.challenge")):
    return _verify(mode, token, challenge, get_settings().meta_verify_token)


def _sync_for_ids(ids: set[str]) -> None:
    with session_scope() as db:
        for biz in db.scalars(select(Business)).all():
            c = biz.credentials
            if ids & {c.get("facebook_page_id"), c.get("instagram_user_id")}:
                sync_business(db, biz)


@router.post("/meta")
async def meta(request: Request, background: BackgroundTasks):
    """A new comment arrived: sync that business now instead of waiting for the next poll."""
    body = await request.body()
    if not verify_signature(body, request.headers.get("x-hub-signature-256")):
        raise HTTPException(403)
    payload = json.loads(body)
    ids = {str(e.get("id")) for e in payload.get("entry", []) if e.get("id")}
    if ids:
        background.add_task(_sync_for_ids, ids)
    return {"ok": True}
