"""YouTube comments via the YouTube Data API v3 (free, with a daily quota).

Credentials stored per business: youtube_refresh_token, youtube_channel_id."""
import httpx

from app.connectors.base import Connector, ConnectorError, FetchedItem, google_access_token, parse_time

BASE = "https://www.googleapis.com/youtube/v3"


class YouTubeConnector(Connector):
    platform = "youtube"

    def configured(self) -> bool:
        return bool(self.creds.get("youtube_refresh_token") and self.creds.get("youtube_channel_id"))

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {google_access_token(self.creds['youtube_refresh_token'])}"}

    def fetch(self) -> list[FetchedItem]:
        params = {
            "part": "snippet,replies",
            "allThreadsRelatedToChannelId": self.creds["youtube_channel_id"],
            "maxResults": 50,
            "order": "time",
            "textFormat": "plainText",
        }
        r = httpx.get(f"{BASE}/commentThreads", headers=self._headers(), params=params, timeout=30)
        if r.status_code != 200:
            raise ConnectorError(f"YouTube {r.status_code}: {r.text[:200]}")
        items = []
        channel = self.creds["youtube_channel_id"]
        for thread in r.json().get("items", []):
            top = thread["snippet"]["topLevelComment"]
            sn = top["snippet"]
            if sn.get("authorChannelId", {}).get("value") == channel:
                continue  # our own comment
            own_reply = next(
                (
                    rep["snippet"]["textDisplay"]
                    for rep in (thread.get("replies") or {}).get("comments", [])
                    if rep["snippet"].get("authorChannelId", {}).get("value") == channel
                ),
                "",
            )
            items.append(
                FetchedItem(
                    platform="youtube",
                    external_id=top["id"],
                    parent_external_id=thread["snippet"].get("videoId", ""),
                    author_name=sn.get("authorDisplayName", ""),
                    text=sn.get("textOriginal") or sn.get("textDisplay", ""),
                    posted_at=parse_time(sn.get("publishedAt")),
                    url=f"https://www.youtube.com/watch?v={thread['snippet'].get('videoId', '')}&lc={top['id']}",
                    existing_reply=own_reply,
                )
            )
        return items

    def post_reply(self, review, text: str) -> None:
        body = {"snippet": {"parentId": review.external_id, "textOriginal": text}}
        r = httpx.post(f"{BASE}/comments", params={"part": "snippet"}, headers=self._headers(), json=body, timeout=30)
        if r.status_code not in (200, 201):
            raise ConnectorError(f"YouTube reply {r.status_code}: {r.text[:200]}")

    def hide(self, review) -> None:
        r = httpx.post(
            f"{BASE}/comments/setModerationStatus",
            params={"id": review.external_id, "moderationStatus": "heldForReview"},
            headers=self._headers(),
            timeout=30,
        )
        if r.status_code not in (200, 204):
            raise ConnectorError(f"YouTube hide {r.status_code}: {r.text[:200]}")
