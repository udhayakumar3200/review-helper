"""Owner messaging channels. Each one can send text, approval requests with buttons, and photos."""
import logging
import textwrap

from app.models import Alert, Business, Review

log = logging.getLogger(__name__)

STARS = {1: "★☆☆☆☆", 2: "★★☆☆☆", 3: "★★★☆☆", 4: "★★★★☆", 5: "★★★★★"}


def approval_text(business: Business, review: Review, reply: str, urgent: bool, problems: list[str]) -> str:
    head = "🚨 URGENT: " if urgent else ""
    stars = STARS.get(review.rating, "") if review.rating else review.platform.title() + " comment"
    lines = [
        f"{head}New {review.sentiment or ''} {review.platform} review for {business.name}",
        f"{stars} by {review.author_name or 'someone'}",
        f"\"{textwrap.shorten(review.text or '(no text)', 500)}\"",
    ]
    if review.crisis_reasons:
        lines.append(f"Why urgent: {', '.join(review.crisis_reasons)}. Please call or act today; the reply will NOT be posted without you.")
    if review.suspicion_reasons:
        lines.append(f"Looks suspicious: {'; '.join(review.suspicion_reasons)}. Reply 'report' for a removal request text.")
    lines.append(f"\nSuggested reply:\n{reply}")
    if problems:
        lines.append(f"\nCheck: {'; '.join(problems)}")
    lines.append("\nTap Approve, Edit or Skip. To edit, you can also send a voice note in any language.")
    return "\n".join(lines)


class Notifier:
    channel = "base"

    def target(self, business: Business) -> str:
        return ""

    def send_text(self, business: Business, text: str) -> str:
        raise NotImplementedError

    def send_approval(self, business: Business, alert: Alert, review: Review, reply: str, urgent: bool, problems: list[str]) -> str:
        raise NotImplementedError

    def send_photo(self, business: Business, path: str, caption: str) -> str:
        return self.send_text(business, f"[image: {path}]\n{caption}")


class ConsoleNotifier(Notifier):
    """Prints messages and keeps them in memory. Used for the demo and tests."""

    channel = "console"
    outbox: list[dict] = []

    def target(self, business):
        return f"console:{business.code}"

    def _record(self, business, kind, text, alert_id=None) -> str:
        msg_id = f"console-{len(self.outbox) + 1}"
        self.outbox.append({"id": msg_id, "business": business.code, "kind": kind, "text": text, "alert_id": alert_id})
        log.info("[to %s owner] %s", business.code, text.replace("\n", " | ")[:300])
        return msg_id

    def send_text(self, business, text):
        return self._record(business, "text", text)

    def send_approval(self, business, alert, review, reply, urgent, problems):
        return self._record(business, "approval", approval_text(business, review, reply, urgent, problems), alert.id)

    def send_photo(self, business, path, caption):
        return self._record(business, "photo", f"{caption}\n[{path}]")
