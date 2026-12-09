"""Asks customers for a review by WhatsApp (or prints in demo mode).

Rules built in:
- Only contacts with recorded consent who have not opted out.
- The same message and the same review link for everyone. There is no way to filter by how happy someone is.
- No incentives in the message.
- At most one request per contact every 30 days."""
import csv
import io
import logging
from datetime import datetime, timedelta

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Business, Contact, ReviewRequest, ShortLink, utcnow
from app.services.links import create_link, short_url

log = logging.getLogger(__name__)
YES = {"yes", "y", "true", "1", "agreed"}


def import_contacts(db: Session, business: Business, csv_text: str) -> dict:
    """CSV columns: name, phone (with country code, e.g. 919876543210), email, consent (yes/no), consent_source, visit_at."""
    added = updated = skipped = 0
    for row in csv.DictReader(io.StringIO(csv_text)):
        phone = "".join(ch for ch in (row.get("phone") or "") if ch.isdigit())
        if not phone:
            skipped += 1
            continue
        consent = (row.get("consent") or "").strip().lower() in YES
        c = db.scalar(select(Contact).where(Contact.business_id == business.id, Contact.phone == phone))
        if not c:
            c = Contact(business_id=business.id, phone=phone)
            db.add(c)
            added += 1
        else:
            updated += 1
        c.name = (row.get("name") or c.name or "").strip()
        c.email = (row.get("email") or c.email or "").strip()
        if consent and not c.consent:
            c.consent, c.consent_at = True, utcnow()
            c.consent_source = (row.get("consent_source") or "csv import").strip()
        if row.get("visit_at"):
            c.visit_at = datetime.fromisoformat(row["visit_at"])
    db.flush()
    return {"added": added, "updated": updated, "skipped": skipped}


def message_text(business: Business, contact: Contact, url: str) -> str:
    hi = f"Hi {contact.name.split(' ')[0]}, " if contact.name else "Hi, "
    note = " Please don't include any personal health details." if business.is_clinic else ""
    return (
        f"{hi}thank you for choosing {business.name}. If you have a minute, please share your honest experience "
        f"on Google: {url}{note}\nReply STOP to opt out."
    )


def eligible_contacts(db: Session, business: Business) -> list[Contact]:
    cutoff = utcnow() - timedelta(days=30)
    return list(
        db.scalars(
            select(Contact).where(
                Contact.business_id == business.id,
                Contact.consent.is_(True),
                Contact.opted_out.is_(False),
                or_(Contact.last_requested_at.is_(None), Contact.last_requested_at < cutoff),
            )
        ).all()
    )


def send_requests(db: Session, business: Business, limit: int = 100) -> dict:
    if not business.write_review_url:
        return {"error": "Set the business review_url or google_place_id first."}
    link = db.scalar(select(ShortLink).where(ShortLink.business_id == business.id, ShortLink.kind == "whatsapp"))
    if not link:
        link = create_link(db, business, "WhatsApp requests", kind="whatsapp")
    url = short_url(link)
    s = get_settings()
    sent = failed = 0
    for contact in eligible_contacts(db, business)[:limit]:
        req = ReviewRequest(business_id=business.id, contact_id=contact.id, link_id=link.id, channel="whatsapp")
        db.add(req)
        try:
            if s.whatsapp_token and s.whatsapp_review_request_template:
                from app.messaging.whatsapp import send_template

                first = contact.name.split(" ")[0] if contact.name else "there"
                send_template(contact.phone, s.whatsapp_review_request_template, [first, business.name, url])
            else:
                log.info("[demo review request to %s] %s", contact.phone, message_text(business, contact, url))
            req.status, req.sent_at = "sent", utcnow()
            contact.last_requested_at = utcnow()
            sent += 1
        except Exception as e:
            req.status, req.error = "failed", str(e)
            failed += 1
    db.flush()
    return {"sent": sent, "failed": failed, "link": url}
