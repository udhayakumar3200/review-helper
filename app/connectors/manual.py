"""Reviews added by hand or from a CSV: for the demo, and for platforms with no public API
(Zomato, Swiggy, Practo, JustDial). Replies are sent to the owner ready to paste."""
import csv
import io
import uuid
from datetime import datetime

from app.connectors.base import Connector, FetchedItem


class ManualConnector(Connector):
    platform = "manual"
    can_post = False

    def configured(self) -> bool:
        return True


def rows_to_items(rows: list[dict]) -> list[FetchedItem]:
    items = []
    for row in rows:
        text = (row.get("text") or row.get("review") or "").strip()
        if not text and not row.get("rating"):
            continue
        posted = row.get("posted_at") or row.get("date")
        items.append(
            FetchedItem(
                platform=(row.get("platform") or "manual").strip().lower(),
                external_id=str(row.get("id") or row.get("external_id") or uuid.uuid4().hex[:12]),
                author_name=(row.get("author") or row.get("author_name") or row.get("name") or "").strip(),
                rating=int(row["rating"]) if str(row.get("rating") or "").strip().isdigit() else None,
                text=text,
                posted_at=datetime.fromisoformat(posted) if posted else None,
            )
        )
    return items


def parse_csv(content: str) -> list[FetchedItem]:
    """CSV columns: platform, author, rating, text, posted_at (ISO date), id (optional)."""
    return rows_to_items(list(csv.DictReader(io.StringIO(content))))
