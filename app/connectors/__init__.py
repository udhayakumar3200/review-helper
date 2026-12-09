from app.connectors.base import Connector
from app.connectors.google_business import GoogleBusinessConnector
from app.connectors.manual import ManualConnector
from app.connectors.meta import FacebookConnector, InstagramConnector
from app.connectors.youtube import YouTubeConnector
from app.models import Business

API_CONNECTORS = [GoogleBusinessConnector, FacebookConnector, InstagramConnector, YouTubeConnector]


def configured_connectors(business: Business) -> list[Connector]:
    """Connectors with credentials for this business (polled by the scheduler)."""
    return [c for c in (cls(business) for cls in API_CONNECTORS) if c.configured()]


def connector_for(business: Business, platform: str) -> Connector:
    for cls in API_CONNECTORS:
        if cls.platform == platform:
            conn = cls(business)
            if conn.configured():
                return conn
    return ManualConnector(business)  # no API: owner pastes the reply
