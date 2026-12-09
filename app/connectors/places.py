"""Google Places API (New) for competitor watch. Needs a billing-enabled key; there is a monthly free allowance.
Places returns only a handful of recent reviews per place, enough for trend spotting."""
import httpx

from app.config import get_settings
from app.connectors.base import ConnectorError


def place_details(place_id: str) -> dict:
    key = get_settings().places_api_key
    if not key:
        raise ConnectorError("PLACES_API_KEY is not set")
    r = httpx.get(
        f"https://places.googleapis.com/v1/places/{place_id}",
        headers={"X-Goog-Api-Key": key, "X-Goog-FieldMask": "displayName,rating,userRatingCount,reviews"},
        timeout=30,
    )
    if r.status_code != 200:
        raise ConnectorError(f"Places {r.status_code}: {r.text[:200]}")
    data = r.json()
    return {
        "name": (data.get("displayName") or {}).get("text", ""),
        "rating": data.get("rating"),
        "review_count": data.get("userRatingCount"),
        "reviews": [
            {"rating": rv.get("rating"), "text": (rv.get("text") or {}).get("text", ""), "time": rv.get("publishTime")}
            for rv in data.get("reviews", [])
        ],
    }
