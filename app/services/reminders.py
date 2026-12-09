"""Festival and profile reminders. Lunar festivals (Diwali, Holi, Pongal, Onam, Eid, Ugadi...) change date every year,
so add each year's dates to data/festivals.csv (columns: date, name). Fixed-date holidays are built in."""
import csv
import os
from datetime import date, timedelta

from app.models import Business

FIXED = [(1, 1, "New Year"), (1, 26, "Republic Day"), (8, 15, "Independence Day"), (10, 2, "Gandhi Jayanti"), (12, 25, "Christmas")]
FESTIVALS_CSV = os.path.join("data", "festivals.csv")


def upcoming(today: date, days_ahead: int = 7) -> list[tuple[date, str]]:
    events = [(date(today.year + dy, m, d), name) for dy in (0, 1) for m, d, name in FIXED]
    if os.path.exists(FESTIVALS_CSV):
        with open(FESTIVALS_CSV, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                try:
                    events.append((date.fromisoformat(row["date"].strip()), row["name"].strip()))
                except (KeyError, ValueError):
                    continue
    return sorted((d, n) for d, n in events if today <= d <= today + timedelta(days=days_ahead))


def festival_message(business: Business, today: date) -> str | None:
    soon = [(d, n) for d, n in upcoming(today) if (d - today).days == 7]
    if not soon:
        return None
    names = ", ".join(f"{n} ({d:%a %d %b})" for d, n in soon)
    return (
        f"{names} is one week away. Update your holiday hours on Google so customers don't arrive to a closed door, "
        "and consider a festive post or offer on your profile."
    )


def profile_gaps(business: Business) -> list[str]:
    gaps = []
    if not business.write_review_url:
        gaps.append("Add your Google review link so QR codes and review requests work.")
    if not (business.owner_telegram_chat_id or business.owner_whatsapp):
        gaps.append(f"Connect your chat: send /start {business.link_code} to the bot.")
    if not business.sample_replies:
        gaps.append("Share 2–3 replies you like so drafts sound more like you.")
    return gaps
