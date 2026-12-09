"""Common pieces for platform connectors."""
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone

import httpx

from app.config import get_settings
from app.models import Business, Review


@dataclass
class FetchedItem:
    platform: str
    external_id: str
    text: str
    author_name: str = ""
    rating: int | None = None
    posted_at: datetime | None = None
    parent_external_id: str = ""
    url: str = ""
    existing_reply: str = ""


class ConnectorError(Exception):
    pass


class Connector:
    platform = "base"
    can_post = True  # False means replies are sent to the owner to paste by hand

    def __init__(self, business: Business):
        self.business = business
        self.creds = business.credentials

    def configured(self) -> bool:
        return False

    def fetch(self) -> list[FetchedItem]:
        return []

    def post_reply(self, review: Review, text: str) -> None:
        raise ConnectorError(f"{self.platform}: posting is not supported")

    def hide(self, review: Review) -> None:
        raise ConnectorError(f"{self.platform}: hiding is not supported")


_token_cache: dict[str, tuple[str, float]] = {}


def google_access_token(refresh_token: str) -> str:
    """Exchanges a stored Google refresh token for a short-lived access token."""
    cached = _token_cache.get(refresh_token)
    if cached and cached[1] > time.time() + 60:
        return cached[0]
    s = get_settings()
    r = httpx.post(
        "https://oauth2.googleapis.com/token",
        data={
            "client_id": s.google_client_id,
            "client_secret": s.google_client_secret,
            "refresh_token": refresh_token,
            "grant_type": "refresh_token",
        },
        timeout=30,
    )
    if r.status_code != 200:
        raise ConnectorError(f"Google token refresh failed: {r.text[:200]}")
    data = r.json()
    _token_cache[refresh_token] = (data["access_token"], time.time() + data.get("expires_in", 3600))
    return data["access_token"]


def parse_time(value: str | None) -> datetime | None:
    """Parses Google/Meta timestamps into naive UTC datetimes."""
    if not value:
        return None
    value = value.replace("Z", "+00:00")
    if re.search(r"[+-]\d{4}$", value):  # Meta style +0000
        value = value[:-2] + ":" + value[-2:]
    value = re.sub(r"\.(\d{6})\d+", r".\1", value)  # at most microseconds
    dt = datetime.fromisoformat(value)
    if dt.tzinfo:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt
