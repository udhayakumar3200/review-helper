from app.config import get_settings
from app.messaging.base import ConsoleNotifier, Notifier


def get_notifier() -> Notifier:
    kind = get_settings().notifier
    if kind == "telegram":
        from app.messaging.telegram import TelegramNotifier

        return TelegramNotifier()
    if kind == "whatsapp":
        from app.messaging.whatsapp import WhatsAppNotifier

        return WhatsAppNotifier()
    return ConsoleNotifier()
