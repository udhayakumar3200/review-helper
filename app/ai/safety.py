"""Crisis detection and reply safety rules (clinic privacy, no incentives, banned phrases)."""
import re

from app.models import Business

# Words that need the owner's attention right away. English plus common Indian-language spellings.
CRISIS_PATTERNS = {
    "food safety": r"food ?poison|vomit|ulti\b|diarrh|loose motion|stomach (ache|pain|upset)|hospitali[sz]|fell sick|got sick",
    "hygiene": r"cockroach|\brats?\b|insects?|worms?|hair in|fungus|expired|stale|rotten|maggot|bed ?bugs?|kar[a-z]*pan ?poochi",
    "medical harm": r"wrong (treatment|medicine|tooth|injection|diagnos)|negligen|misdiagnos|infection after|botched|side ?effect",
    "legal threat": r"consumer (court|forum)|legal action|lawyer|police|complaint (filed|registered)|\bfir\b|sue\b",
    "fraud claim": r"cheat|fraud|scam|dhoka|overcharg|fake bill|extra charge",
    "safety": r"harass|assault|molest|theft|stolen|unsafe|misbehav|abus(e|ive)|fire\b|injur",
}

SPAM_PATTERNS = r"https?://|www\.|follow me|check my (profile|page)|dm me|earn (money|\$)|crypto|bitcoin|forex|whatsapp me|\+?\d{10,}"

# Phrases a clinic reply must never contain: they confirm the person was a patient or mention care details.
CLINIC_RISKY = [
    r"\byour (visit|treatment|appointment|surgery|procedure|diagnosis|medication|medicine|prescription|"
    r"test results?|report|scan|consultation|therapy|case|condition|health)\b",
    r"\bwhen you (visited|came in|saw)\b",
    r"\bas our patient\b",
    r"\bdr\.?\s+[A-Z][a-z]+ (treated|saw|examined) you\b",
]

# Offering anything in return for a review (or for changing one) breaks Google's review policy.
INCENTIVE_RISKY = r"\b(refund|discount|voucher|coupon|free (meal|dessert|stay|night|visit|consultation)|compensat|cashback|% off)\b"

CLINIC_SAFE_REPLY = (
    "Thank you for taking the time to share your feedback. We take every comment seriously "
    "and want to understand more. Please contact our front desk directly so we can help."
)


def detect_crisis(text: str) -> list[str]:
    low = (text or "").lower()
    return [label for label, pattern in CRISIS_PATTERNS.items() if re.search(pattern, low)]


def looks_like_spam(text: str) -> bool:
    return bool(re.search(SPAM_PATTERNS, (text or "").lower()))


def check_reply(business: Business, reply: str) -> list[str]:
    """Returns a list of problems found in a draft reply."""
    problems = []
    low = reply.lower()
    if business.is_clinic:
        for pattern in CLINIC_RISKY:
            if re.search(pattern, reply, re.I):
                problems.append("clinic: reply may confirm the person is a patient or mention care details")
                break
    if re.search(INCENTIVE_RISKY, low):
        problems.append("offers something in return (refund/discount), which can break review policy; owner must decide")
    for phrase in business.banned_phrases or []:
        if phrase and phrase.lower() in low:
            problems.append(f"uses banned phrase: {phrase}")
    if re.search(r"\b\d{10}\b", reply) and not business.signature:
        problems.append("contains a phone number")
    if len(reply.split()) > 120:
        problems.append("too long (over 120 words)")
    return problems


def make_safe(business: Business, reply: str) -> tuple[str, list[str]]:
    """Fixes what can be fixed automatically. Returns the reply and remaining problems."""
    problems = check_reply(business, reply)
    if business.is_clinic and any(p.startswith("clinic") for p in problems):
        reply = CLINIC_SAFE_REPLY + (f" {business.signature}" if business.signature else "")
        problems = [p for p in check_reply(business, reply)]
    return reply, problems
