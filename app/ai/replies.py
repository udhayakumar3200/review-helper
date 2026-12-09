"""Drafts replies in the business's voice and the reviewer's language."""
from app.ai.language import THANKS
from app.ai.llm import try_text
from app.ai.safety import make_safe
from app.models import Business, Review

SYSTEM = """You write public replies to customer reviews and comments for "{name}", a {kind} in {city}.
Voice: {tone}.
Rules:
- Reply in the same language and script as the reviewer ({language}). For code-mixed text (Tanglish, Hinglish, Kanglish), reply in the same light mix, written in Latin letters.
- Use the reviewer's first name if given. Mention one or two specific points they raised. No generic filler.
- Happy: thank them warmly and invite them back. Unhappy: apologise sincerely for the experience, do not argue, do not admit legal fault, and invite them to contact the business directly to fix it.
- Never offer refunds, discounts, freebies or anything in return for a review or for changing a review.
- Never stuff keywords, hashtags or the business name repeatedly. At most one emoji, only for happy replies.
- Keep it under 70 words. Social media comment replies: under 30 words.
{clinic_rules}{banned}{examples}
End with this signature if given: {signature}
Return only the reply text."""

CLINIC_RULES = """- This is a healthcare business. Never confirm or imply that the reviewer is or was a patient.
  Never mention any visit, appointment, treatment, procedure, condition, medicine, doctor who saw them, or dates.
  Say only general things like "we take all feedback seriously" and ask them to contact the front desk directly.
"""


def _first_name(author: str) -> str:
    name = (author or "").strip().split(" ")[0]
    return name if name and name.isalpha() and len(name) > 1 else ""


GOOD_PHRASES = {
    "food": "the food", "service": "our service", "wait time": "the quick service", "price": "the value",
    "cleanliness": "how clean we keep things", "ambience": "the ambience", "room": "your room", "wifi": "the Wi-Fi",
    "air conditioning": "the comfort", "breakfast": "the breakfast", "front desk": "our front desk team",
}
BAD_PHRASES = {
    "food": "the food", "service": "the service", "wait time": "the long wait", "price": "the pricing",
    "cleanliness": "the cleanliness", "ambience": "the ambience", "parking": "the parking", "room": "the room",
    "wifi": "the Wi-Fi", "air conditioning": "the AC", "breakfast": "the breakfast", "front desk": "the front desk delay",
    "appointment": "the waiting time", "billing": "the billing",
}


def _join(parts: list[str]) -> str:
    parts = list(dict.fromkeys(p for p in parts if p))[:2]
    return " and ".join(parts)


def fallback_reply(business: Business, review: Review, sentiment: str, language: str, themes: list, items: list) -> str:
    """Template reply used when no LLM is configured or the LLM fails."""
    text = _fallback(business, review, sentiment, language, themes, items)
    return text[:1].upper() + text[1:]


def _fallback(business: Business, review: Review, sentiment: str, language: str, themes: list, items: list) -> str:
    first = _first_name(review.author_name)
    hi = f"Hi {first}, " if first else ""
    thanks = THANKS.get(language, "Thank you")
    sign = f" {business.signature}" if business.signature else ""
    social = review.platform in ("instagram", "facebook", "youtube")
    if business.is_clinic:  # never mention care details or confirm someone was a patient
        if sentiment == "happy":
            return f"{thanks}{', ' + first if first else ''}, for your kind words. We truly appreciate you taking the time to write.{sign}"
        return f"{hi}thank you for sharing your feedback. We take every comment seriously. Please contact our front desk directly so we can help.{sign}"
    if social:
        if sentiment == "unhappy":
            return f"{hi}sorry to hear this. Please DM us so we can sort it out.{sign}"
        return f"{thanks}{', ' + first if first else ''}! Glad you liked it.{sign}"
    good = [f"the {i['item']}" for i in items if i.get("polarity") == "positive"] or [
        GOOD_PHRASES.get(t["theme"], "") for t in themes if t.get("polarity") == "positive"
    ]
    bad = [BAD_PHRASES.get(t["theme"], f"the {t['theme']}") for t in themes if t.get("polarity") == "negative"] or [
        f"the {i['item']}" for i in items if i.get("polarity") == "negative"
    ]
    if sentiment == "happy":
        liked = f" We're so glad you enjoyed {_join(good)}." if good else ""
        return f"{thanks}{', ' + first if first else ''}!{liked} We look forward to welcoming you again.{sign}"
    if sentiment == "unhappy":
        issue = f" about {_join(bad)}" if bad else " about your experience"
        return (
            f"{hi}we're truly sorry{issue}. This is not the standard we aim for. "
            f"Please contact us directly so we can make it right.{sign}"
        )
    return f"{hi}thank you for your feedback. We'll use it to keep improving, and we hope to see you again soon.{sign}"


def _prompt_parts(business: Business, language: str) -> dict:
    examples = ""
    if business.sample_replies:
        examples = "Example replies the owner likes:\n" + "\n".join(f"- {r}" for r in business.sample_replies[:5]) + "\n"
    banned = f"- Never use these phrases: {', '.join(business.banned_phrases)}\n" if business.banned_phrases else ""
    return dict(
        name=business.name,
        kind=business.kind,
        city=business.city or "India",
        tone=business.tone,
        language=language,
        clinic_rules=CLINIC_RULES if business.is_clinic else "",
        banned=banned,
        examples=examples,
        signature=business.signature or "(none)",
    )


def draft_reply(business: Business, review: Review, analysis) -> tuple[str, list[str]]:
    """Returns (reply, problems). Problems mean the owner must look before it goes out."""
    user = (
        f"Platform: {review.platform}\nRating: {review.rating or 'n/a'}\nReviewer: {review.author_name or 'unknown'}\n"
        f"Sentiment: {analysis.sentiment}\nThemes: {analysis.themes}\nText: {review.text}"
    )
    reply = try_text(SYSTEM.format(**_prompt_parts(business, analysis.language)), user)
    if not reply:
        reply = fallback_reply(business, review, analysis.sentiment, analysis.language, analysis.themes, analysis.items)
    reply = reply.strip().strip('"')
    return make_safe(business, reply)


REWRITE_SYSTEM = """You turn a business owner's quick instruction (often a transcribed voice note, maybe in Tamil, Hindi,
Kannada or mixed) into a polished public reply to a customer review for "{name}" ({kind}).
Voice: {tone}. Reply in the reviewer's language ({language}). Keep the owner's intent and any facts they give.
Never offer refunds, discounts or freebies unless the owner explicitly says so.
{clinic_rules}Under 70 words. End with the signature if given: {signature}. Return only the reply text."""


def reply_from_owner(business: Business, review: Review, instruction: str) -> tuple[str, list[str]]:
    language = review.language or "English"
    user = f"Review ({review.rating or 'n/a'} stars) by {review.author_name}: {review.text}\nOwner's instruction: {instruction}"
    parts = _prompt_parts(business, language)
    reply = try_text(REWRITE_SYSTEM.format(**parts), user)
    if not reply:
        # No LLM: a long instruction is treated as the reply itself, a short one is added to the template
        if len(instruction.split()) >= 8:
            reply = instruction.strip()
            if business.signature and business.signature not in reply:
                reply += f" {business.signature}"
        else:
            base = review.draft_reply or fallback_reply(business, review, review.sentiment, language, review.themes, review.items)
            if business.signature:
                base = base.replace(business.signature, "").strip()
            extra = instruction.strip().rstrip(".")
            extra = extra[:1].upper() + extra[1:]
            reply = f"{base} {extra}." + (f" {business.signature}" if business.signature else "")
    return make_safe(business, reply.strip().strip('"'))
