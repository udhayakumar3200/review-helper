"""Facebook Page and Instagram comments via the Meta Graph API.

Credentials stored per business: facebook_page_id, facebook_page_token, instagram_user_id (optional).
Needs a Meta app with the comment permissions approved in app review."""
import hashlib
import hmac

import httpx

from app.config import get_settings
from app.connectors.base import Connector, ConnectorError, FetchedItem, parse_time


def graph(path: str) -> str:
    return f"https://graph.facebook.com/{get_settings().graph_version}/{path.lstrip('/')}"


def verify_signature(body: bytes, header: str | None) -> bool:
    secret = get_settings().meta_app_secret
    if not secret:
        return True  # not configured (local testing)
    if not header or not header.startswith("sha256="):
        return False
    expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header.split("=", 1)[1])


class _MetaBase(Connector):
    def _token(self) -> str:
        return self.creds.get("facebook_page_token", "")

    def _get(self, path: str, params: dict) -> dict:
        r = httpx.get(graph(path), params={**params, "access_token": self._token()}, timeout=30)
        if r.status_code != 200:
            raise ConnectorError(f"Meta {r.status_code}: {r.text[:200]}")
        return r.json()

    def _post(self, path: str, data: dict) -> dict:
        r = httpx.post(graph(path), data={**data, "access_token": self._token()}, timeout=30)
        if r.status_code != 200:
            raise ConnectorError(f"Meta {r.status_code}: {r.text[:200]}")
        return r.json()


class FacebookConnector(_MetaBase):
    platform = "facebook"

    def configured(self) -> bool:
        return bool(self.creds.get("facebook_page_id") and self._token())

    def fetch(self) -> list[FetchedItem]:
        page_id = self.creds["facebook_page_id"]
        fields = "id,permalink_url,comments.limit(50).order(reverse_chronological){id,message,from,created_time,comments.limit(10){from,message}}"
        data = self._get(f"{page_id}/posts", {"fields": fields, "limit": 10})
        items = []
        for post in data.get("data", []):
            for c in (post.get("comments") or {}).get("data", []):
                if (c.get("from") or {}).get("id") == page_id:
                    continue
                own = next((x.get("message", "") for x in (c.get("comments") or {}).get("data", []) if (x.get("from") or {}).get("id") == page_id), "")
                items.append(
                    FetchedItem(
                        platform="facebook",
                        external_id=c["id"],
                        parent_external_id=post["id"],
                        author_name=(c.get("from") or {}).get("name", ""),
                        text=c.get("message", ""),
                        posted_at=parse_time(c.get("created_time")),
                        url=post.get("permalink_url", ""),
                        existing_reply=own,
                    )
                )
        return items

    def post_reply(self, review, text: str) -> None:
        self._post(f"{review.external_id}/comments", {"message": text})

    def hide(self, review) -> None:
        self._post(review.external_id, {"is_hidden": "true"})


class InstagramConnector(_MetaBase):
    platform = "instagram"

    def configured(self) -> bool:
        return bool(self.creds.get("instagram_user_id") and self._token())

    def fetch(self) -> list[FetchedItem]:
        ig = self.creds["instagram_user_id"]
        own_username = self.creds.get("instagram_username", "")
        fields = "id,permalink,comments.limit(50){id,text,username,timestamp,replies{username,text}}"
        data = self._get(f"{ig}/media", {"fields": fields, "limit": 10})
        items = []
        for media in data.get("data", []):
            for c in (media.get("comments") or {}).get("data", []):
                if own_username and c.get("username") == own_username:
                    continue
                own = next((x.get("text", "") for x in (c.get("replies") or {}).get("data", []) if own_username and x.get("username") == own_username), "")
                items.append(
                    FetchedItem(
                        platform="instagram",
                        external_id=c["id"],
                        parent_external_id=media["id"],
                        author_name=c.get("username", ""),
                        text=c.get("text", ""),
                        posted_at=parse_time(c.get("timestamp")),
                        url=media.get("permalink", ""),
                        existing_reply=own,
                    )
                )
        return items

    def post_reply(self, review, text: str) -> None:
        self._post(f"{review.external_id}/replies", {"message": text})

    def hide(self, review) -> None:
        self._post(review.external_id, {"hide": "true"})

    def publish_image(self, image_url: str, caption: str) -> str:
        """Posts an image to the Instagram feed (used for review cards after owner approval)."""
        ig = self.creds["instagram_user_id"]
        container = self._post(f"{ig}/media", {"image_url": image_url, "caption": caption})
        return self._post(f"{ig}/media_publish", {"creation_id": container["id"]}).get("id", "")
