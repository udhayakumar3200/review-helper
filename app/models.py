"""Database tables."""
import secrets
from datetime import datetime, timezone

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.crypto import decrypt_json, encrypt_json
from app.db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def new_token() -> str:
    return secrets.token_urlsafe(16)


class Business(Base):
    __tablename__ = "businesses"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(32), default="restaurant")  # restaurant | hotel | clinic | other
    city: Mapped[str] = mapped_column(String(100), default="")

    # Voice and rules for replies
    tone: Mapped[str] = mapped_column(Text, default="warm, polite and short")
    signature: Mapped[str] = mapped_column(String(200), default="")
    sample_replies: Mapped[list] = mapped_column(JSON, default=list)
    banned_phrases: Mapped[list] = mapped_column(JSON, default=list)
    staff_names: Mapped[list] = mapped_column(JSON, default=list)
    known_items: Mapped[list] = mapped_column(JSON, default=list)  # dishes, room types, services
    clinic_mode: Mapped[bool] = mapped_column(Boolean, default=False)
    auto_approve_positive: Mapped[bool] = mapped_column(Boolean, default=False)
    auto_hide_spam: Mapped[bool] = mapped_column(Boolean, default=True)

    # Review requests
    review_url: Mapped[str] = mapped_column(String(500), default="")  # Google "write a review" link
    google_place_id: Mapped[str] = mapped_column(String(200), default="")

    # Owner contact
    owner_name: Mapped[str] = mapped_column(String(100), default="")
    owner_telegram_chat_id: Mapped[str] = mapped_column(String(64), default="")
    owner_whatsapp: Mapped[str] = mapped_column(String(32), default="")  # E.164 without +, e.g. 919876543210
    owner_language: Mapped[str] = mapped_column(String(32), default="English")

    dashboard_token: Mapped[str] = mapped_column(String(64), default=new_token)
    credentials_enc: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    reviews: Mapped[list["Review"]] = relationship(back_populates="business", cascade="all, delete-orphan")

    @property
    def credentials(self) -> dict:
        return decrypt_json(self.credentials_enc)

    @credentials.setter
    def credentials(self, value: dict) -> None:
        self.credentials_enc = encrypt_json(value)

    @property
    def is_clinic(self) -> bool:
        return self.clinic_mode or self.kind == "clinic"

    @property
    def link_code(self) -> str:
        """What the owner sends to the bot to connect their chat: /start <link_code>."""
        return f"{self.code}-{self.dashboard_token[:6]}"

    @property
    def write_review_url(self) -> str:
        if self.review_url:
            return self.review_url
        if self.google_place_id:
            return f"https://search.google.com/local/writereview?placeid={self.google_place_id}"
        return ""


class Review(Base):
    """A Google review or a social comment."""

    __tablename__ = "reviews"
    __table_args__ = (UniqueConstraint("business_id", "platform", "external_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id"), index=True)
    platform: Mapped[str] = mapped_column(String(32))  # google | instagram | facebook | youtube | manual | zomato | practo
    external_id: Mapped[str] = mapped_column(String(300))
    parent_external_id: Mapped[str] = mapped_column(String(300), default="")  # post or video id
    author_name: Mapped[str] = mapped_column(String(200), default="")
    rating: Mapped[int | None] = mapped_column(Integer, nullable=True)
    previous_rating: Mapped[int | None] = mapped_column(Integer, nullable=True)
    text: Mapped[str] = mapped_column(Text, default="")
    url: Mapped[str] = mapped_column(String(500), default="")
    posted_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    fetched_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    existing_reply: Mapped[str] = mapped_column(Text, default="")

    # Analysis
    language: Mapped[str] = mapped_column(String(32), default="")
    sentiment: Mapped[str] = mapped_column(String(16), default="")  # happy | neutral | unhappy
    sentiment_score: Mapped[float] = mapped_column(Float, default=0.0)  # -1..1
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    themes: Mapped[list] = mapped_column(JSON, default=list)  # [{"theme": "service", "polarity": "negative"}]
    items: Mapped[list] = mapped_column(JSON, default=list)  # [{"item": "biryani", "polarity": "positive"}]
    staff_mentions: Mapped[list] = mapped_column(JSON, default=list)
    is_crisis: Mapped[bool] = mapped_column(Boolean, default=False)
    crisis_reasons: Mapped[list] = mapped_column(JSON, default=list)
    is_spam: Mapped[bool] = mapped_column(Boolean, default=False)
    suspicion_score: Mapped[float] = mapped_column(Float, default=0.0)
    suspicion_reasons: Mapped[list] = mapped_column(JSON, default=list)
    analyzed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    # Reply
    status: Mapped[str] = mapped_column(String(24), default="new", index=True)
    # new | pending_approval | approved | posted | ready_to_paste | skipped | hidden | failed
    draft_reply: Mapped[str] = mapped_column(Text, default="")
    final_reply: Mapped[str] = mapped_column(Text, default="")
    reply_source: Mapped[str] = mapped_column(String(24), default="")  # auto | owner | owner_edit | owner_voice
    replied_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    error: Mapped[str] = mapped_column(Text, default="")

    business: Mapped[Business] = relationship(back_populates="reviews")


class Alert(Base):
    """A message sent to the owner that may need an answer."""

    __tablename__ = "alerts"

    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id"), index=True)
    review_id: Mapped[int | None] = mapped_column(ForeignKey("reviews.id"), nullable=True)
    kind: Mapped[str] = mapped_column(String(24), default="approval")  # approval | crisis | digest | report | info
    urgent: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(24), default="sent")  # sent | approved | skipped | awaiting_edit | done
    channel: Mapped[str] = mapped_column(String(24), default="console")
    outbound_message_id: Mapped[str] = mapped_column(String(200), default="", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class RecoveryTask(Base):
    """Call-back reminder for an unhappy customer."""

    __tablename__ = "recovery_tasks"

    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id"), index=True)
    review_id: Mapped[int] = mapped_column(ForeignKey("reviews.id"))
    status: Mapped[str] = mapped_column(String(16), default="open")  # open | called | resolved | closed
    due_at: Mapped[datetime] = mapped_column(DateTime)
    reminded_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    rating_before: Mapped[int | None] = mapped_column(Integer, nullable=True)
    rating_after: Mapped[int | None] = mapped_column(Integer, nullable=True)
    notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class ShortLink(Base):
    """Tracked link used on QR codes, NFC stands and messages. Always redirects to the same review page."""

    __tablename__ = "short_links"

    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id"), index=True)
    code: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    label: Mapped[str] = mapped_column(String(100), default="")  # e.g. "Table 4", "Reception", "NFC stand 1"
    kind: Mapped[str] = mapped_column(String(16), default="qr")  # qr | nfc | whatsapp | sms | email
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class LinkTap(Base):
    __tablename__ = "link_taps"

    id: Mapped[int] = mapped_column(primary_key=True)
    link_id: Mapped[int] = mapped_column(ForeignKey("short_links.id"), index=True)
    at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    visitor_hash: Mapped[str] = mapped_column(String(64), default="")


class Contact(Base):
    """A customer who agreed to receive a review request."""

    __tablename__ = "contacts"
    __table_args__ = (UniqueConstraint("business_id", "phone"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id"), index=True)
    name: Mapped[str] = mapped_column(String(200), default="")
    phone: Mapped[str] = mapped_column(String(32), default="")
    email: Mapped[str] = mapped_column(String(200), default="")
    consent: Mapped[bool] = mapped_column(Boolean, default=False)
    consent_source: Mapped[str] = mapped_column(String(200), default="")
    consent_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    opted_out: Mapped[bool] = mapped_column(Boolean, default=False)
    last_requested_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    visit_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class ReviewRequest(Base):
    __tablename__ = "review_requests"

    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id"), index=True)
    contact_id: Mapped[int] = mapped_column(ForeignKey("contacts.id"))
    link_id: Mapped[int] = mapped_column(ForeignKey("short_links.id"))
    channel: Mapped[str] = mapped_column(String(16), default="whatsapp")
    status: Mapped[str] = mapped_column(String(16), default="queued")  # queued | sent | failed
    error: Mapped[str] = mapped_column(Text, default="")
    sent_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class Competitor(Base):
    __tablename__ = "competitors"

    id: Mapped[int] = mapped_column(primary_key=True)
    business_id: Mapped[int] = mapped_column(ForeignKey("businesses.id"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    place_id: Mapped[str] = mapped_column(String(200), default="")


class CompetitorSnapshot(Base):
    __tablename__ = "competitor_snapshots"

    id: Mapped[int] = mapped_column(primary_key=True)
    competitor_id: Mapped[int] = mapped_column(ForeignKey("competitors.id"), index=True)
    at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    rating: Mapped[float | None] = mapped_column(Float, nullable=True)
    review_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    top_praise: Mapped[list] = mapped_column(JSON, default=list)
    top_complaints: Mapped[list] = mapped_column(JSON, default=list)


class ChatState(Base):
    """Remembers what the owner's chat is waiting for (e.g. the edited reply text)."""

    __tablename__ = "chat_states"

    id: Mapped[int] = mapped_column(primary_key=True)
    channel: Mapped[str] = mapped_column(String(16))
    chat_id: Mapped[str] = mapped_column(String(64), index=True)
    awaiting: Mapped[str] = mapped_column(String(32), default="")  # edit_reply
    alert_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
