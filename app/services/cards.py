"""Turns a 5-star review into a square image for Instagram. First name only; the owner approves before posting."""
import os
import textwrap

from PIL import Image, ImageDraw, ImageFont
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.messaging import get_notifier
from app.models import Alert, Business, Review

CARD_DIR = os.path.join("data", "cards")
FONT_PATHS = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/Library/Fonts/Arial Unicode.ttf",
    "C:/Windows/Fonts/arial.ttf",
]


def _font(size: int, bold: bool = False):
    paths = FONT_PATHS[1:2] + FONT_PATHS if bold else FONT_PATHS
    for p in paths:
        if os.path.exists(p):
            return ImageFont.truetype(p, size)
    return ImageFont.load_default(size=size)


def card_path(review: Review) -> str:
    return os.path.join(CARD_DIR, f"review-{review.id}.png")


def card_url(review: Review) -> str:
    return f"{get_settings().public_base_url.rstrip('/')}/cards/review-{review.id}.png"


def make_card(business: Business, review: Review) -> str:
    os.makedirs(CARD_DIR, exist_ok=True)
    W = 1080
    img = Image.new("RGB", (W, W), (250, 246, 238))
    d = ImageDraw.Draw(img)
    d.rectangle([40, 40, W - 40, W - 40], outline=(30, 30, 30), width=3)
    d.text((W // 2, 170), "★★★★★", font=_font(80, True), fill=(232, 160, 0), anchor="mm")
    quote = textwrap.shorten(review.text.strip(), 260, placeholder="…")
    lines = textwrap.wrap(f"“{quote}”", width=30)[:8]
    block = len(lines) * 66 + 100  # quote lines + gap + name
    y = 260 + (W - 260 - 180 - block) // 2  # centre between the stars and the business name
    for line in lines:
        d.text((W // 2, y), line, font=_font(48), fill=(30, 30, 30), anchor="mm")
        y += 66
    first = (review.author_name or "A happy customer").split(" ")[0]
    d.text((W // 2, y + 40), f"— {first}", font=_font(44, True), fill=(60, 60, 60), anchor="mm")
    d.text((W // 2, W - 110), business.name, font=_font(40, True), fill=(30, 30, 30), anchor="mm")
    path = card_path(review)
    img.save(path)
    return path


def propose_cards(db: Session, business: Business, limit: int = 2) -> int:
    """Picks recent 5-star reviews not used before and sends them to the owner for approval."""
    used = {a.review_id for a in db.scalars(select(Alert).where(Alert.business_id == business.id, Alert.kind == "card")).all()}
    candidates = db.scalars(
        select(Review)
        .where(Review.business_id == business.id, Review.rating == 5, Review.sentiment == "happy", Review.is_spam.is_(False))
        .order_by(Review.posted_at.desc())
        .limit(30)
    ).all()
    notifier = get_notifier()
    sent = 0
    for r in candidates:
        if r.id in used or not (40 <= len(r.text or "") <= 400) or business.is_clinic:
            continue  # clinics: never publish patient reviews as marketing images
        path = make_card(business, r)
        alert = Alert(business_id=business.id, review_id=r.id, kind="card", channel=notifier.channel)
        db.add(alert)
        db.flush()
        alert.outbound_message_id = notifier.send_photo(
            business, path, f"Post this review on Instagram? Reply 'approve {alert.id}' or 'skip {alert.id}'."
        )
        sent += 1
        if sent >= limit:
            break
    return sent
