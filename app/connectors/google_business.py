"""Google Business Profile reviews. Needs approved API access for your Google Cloud project.

Credentials stored per business: google_refresh_token, google_account_id, google_location_id.
The client can instead add our Google account as a manager of their profile, so one token covers many clients."""
import httpx

from app.connectors.base import Connector, ConnectorError, FetchedItem, google_access_token, parse_time

BASE = "https://mybusiness.googleapis.com/v4"
STARS = {"ONE": 1, "TWO": 2, "THREE": 3, "FOUR": 4, "FIVE": 5}


class GoogleBusinessConnector(Connector):
    platform = "google"

    def configured(self) -> bool:
        return all(self.creds.get(k) for k in ("google_refresh_token", "google_account_id", "google_location_id"))

    def _path(self) -> str:
        return f"{BASE}/accounts/{self.creds['google_account_id']}/locations/{self.creds['google_location_id']}"

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {google_access_token(self.creds['google_refresh_token'])}"}

    def fetch(self, max_pages: int = 3) -> list[FetchedItem]:
        items, token = [], None
        for _ in range(max_pages):
            params = {"pageSize": 50, "orderBy": "updateTime desc"}
            if token:
                params["pageToken"] = token
            r = httpx.get(f"{self._path()}/reviews", headers=self._headers(), params=params, timeout=30)
            if r.status_code != 200:
                raise ConnectorError(f"Google reviews {r.status_code}: {r.text[:200]}")
            data = r.json()
            for rv in data.get("reviews", []):
                items.append(
                    FetchedItem(
                        platform="google",
                        external_id=rv["reviewId"],
                        author_name=rv.get("reviewer", {}).get("displayName", ""),
                        rating=STARS.get(rv.get("starRating", ""), None),
                        text=rv.get("comment", ""),
                        posted_at=parse_time(rv.get("createTime")),
                        existing_reply=(rv.get("reviewReply") or {}).get("comment", ""),
                    )
                )
            token = data.get("nextPageToken")
            if not token:
                break
        return items

    def post_reply(self, review, text: str) -> None:
        r = httpx.put(f"{self._path()}/reviews/{review.external_id}/reply", headers=self._headers(), json={"comment": text}, timeout=30)
        if r.status_code not in (200, 201):
            raise ConnectorError(f"Google reply {r.status_code}: {r.text[:200]}")
