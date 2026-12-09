"""Tracked short links and QR codes for review requests.

Every link sends every customer to the same Google review page. There is deliberately no
"rate us first" step: filtering unhappy customers away from Google (review gating) is against Google's policy."""
import hashlib
import io
import secrets

import qrcode
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Business, LinkTap, ShortLink


def create_link(db: Session, business: Business, label: str, kind: str = "qr") -> ShortLink:
    code = f"{business.code}-{secrets.token_hex(2)}"
    while db.scalar(select(ShortLink).where(ShortLink.code == code)):
        code = f"{business.code}-{secrets.token_hex(3)}"
    link = ShortLink(business_id=business.id, code=code, label=label, kind=kind)
    db.add(link)
    db.flush()
    return link


def short_url(link: ShortLink) -> str:
    return f"{get_settings().public_base_url.rstrip('/')}/r/{link.code}"


def record_tap(db: Session, link: ShortLink, ip: str, user_agent: str) -> None:
    visitor = hashlib.sha256(f"{ip}|{user_agent}".encode()).hexdigest()[:32]  # no raw IPs stored
    db.add(LinkTap(link_id=link.id, visitor_hash=visitor))


def qr_png(url: str, box_size: int = 12) -> bytes:
    img = qrcode.make(url, box_size=box_size, border=2)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def link_stats(db: Session, business: Business) -> list[dict]:
    rows = db.execute(
        select(ShortLink, func.count(LinkTap.id))
        .outerjoin(LinkTap, LinkTap.link_id == ShortLink.id)
        .where(ShortLink.business_id == business.id)
        .group_by(ShortLink.id)
        .order_by(ShortLink.created_at)
    ).all()
    return [{"code": l.code, "label": l.label, "kind": l.kind, "url": short_url(l), "taps": n} for l, n in rows]
