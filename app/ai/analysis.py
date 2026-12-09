"""Reads one review or comment and works out language, sentiment, themes, items, staff mentions,
crisis signals and spam. Uses the LLM when available and rules otherwise."""
import re
from dataclasses import asdict, dataclass, field

from app.ai.language import detect_language
from app.ai.llm import try_json
from app.ai.safety import detect_crisis, looks_like_spam
from app.models import Business, Review

POSITIVE = (
    r"good|great|excellent|amazing|awesome|tasty|delicious|love|loved|best|nice|clean|friendly|polite|helpful|"
    r"fresh|perfect|wonderful|smile|kind|lovely|special|warm|welcoming|recommend|fantastic|superb|super|quick|fast|comfortable|caring|professional|"
    r"semma|sema|nalla|vera level|accha|acha|mast|zabardast|badhiya|tumba chennag|chennagide|sakkath|adipoli|kidu|bagundi"
)
NEGATIVE = (
    r"bad|worst|poor|terrible|horrible|awful|rude|dirty|slow|late|cold|stale|bland|overpriced|expensive|"
    r"disappoint|never again|waste|unhygienic|smell|noisy|broken|not working|didn'?t work|no response|waited|"
    r"waiting|delay|took \d+|oily|too salty|too spicy|ignored|chaotic|careless|unprofessional|mokka|bekar|bakwas|kevalam|illa|nahi|ledu|chennagilla|not good|not clean"
)

THEMES = {
    "food": r"food|taste|tasty|dish|meal|biryani|dosa|curry|spicy|salt|oily|portion|bland|delicious|saapadu|khana|oota",
    "service": r"service|staff|waiter|served|attend|rude|polite|friendly|behaviou?r|manager|reception",
    "wait time": r"wait|waited|waiting|slow|late|delay|took (too )?long|queue|hours? to|minutes? to",
    "price": r"price|cost|expensive|overpriced|cheap|value|bill|charge|paisa|worth",
    "cleanliness": r"clean|dirty|hygien|smell|washroom|toilet|bathroom|dust|stain",
    "ambience": r"ambien|music|noisy|crowd|decor|atmosphere|seating|space",
    "parking": r"parking|park the",
    "room": r"\broom|bed|pillow|bedsheet|linen|view",
    "wifi": r"wi-?fi|internet",
    "air conditioning": r"\bac\b|a/c|air ?condition|cooling",
    "breakfast": r"breakfast|buffet",
    "front desk": r"front desk|check-?in|check-?out|reception",
    "doctor": r"doctor|dr\.|dentist|physician|consult",
    "appointment": r"appointment|booking|slot|token",
    "billing": r"billing|invoice|insurance|payment",
}

SENTENCE_SPLIT = re.compile(r"(?<=[.!?\n])\s+|,\s+but\s+|\bbut\b", re.I)


@dataclass
class Analysis:
    language: str = "English"
    sentiment: str = "neutral"
    sentiment_score: float = 0.0
    confidence: float = 0.5
    themes: list = field(default_factory=list)
    items: list = field(default_factory=list)
    staff_mentions: list = field(default_factory=list)
    is_crisis: bool = False
    crisis_reasons: list = field(default_factory=list)
    is_spam: bool = False

    def to_dict(self):
        return asdict(self)


def _polarity(text: str) -> float:
    low = text.lower()
    pos = len(re.findall(rf"\b({POSITIVE})", low))
    neg = len(re.findall(rf"\b({NEGATIVE})", low))
    # "not good", "not clean" are counted as negative above; cancel the positive hit they also produce
    pos -= len(re.findall(r"\bnot (good|clean|nice|fresh|great)", low))
    total = pos + neg
    return 0.0 if total == 0 else (pos - neg) / total


def _label(score: float) -> str:
    if score >= 0.25:
        return "happy"
    if score <= -0.2:
        return "unhappy"
    return "neutral"


def _mentions(text: str, names: list[str]) -> list[dict]:
    found = []
    sentences = [s for s in SENTENCE_SPLIT.split(text or "") if s and s.strip()]
    for name in names or []:
        if not name:
            continue
        pattern = re.compile(rf"\b{re.escape(name.lower())}", re.I)
        hits = [s for s in sentences if pattern.search(s)]
        if hits:
            score = sum(_polarity(s) for s in hits) / len(hits)
            found.append({"name": name, "polarity": "positive" if score > 0 else "negative" if score < 0 else "neutral"})
    return found


def rule_analysis(business: Business, review: Review) -> Analysis:
    text = review.text or ""
    a = Analysis(language=detect_language(text))
    text_score = _polarity(text)
    if review.rating:
        rating_score = (review.rating - 3) / 2
        score = rating_score if not text.strip() else 0.6 * rating_score + 0.4 * text_score
    else:
        score = text_score
    a.sentiment_score = round(score, 2)
    a.sentiment = _label(score)
    a.confidence = 0.8 if review.rating else (0.6 if text_score != 0 else 0.3)

    sentences = [s for s in SENTENCE_SPLIT.split(text) if s and s.strip()]
    for theme, pattern in THEMES.items():
        hits = [s for s in sentences if re.search(pattern, s, re.I)]
        if hits:
            nonzero = [p for p in (_polarity(s) for s in hits) if p != 0]
            pol = sum(nonzero) / len(nonzero) if nonzero else score
            a.themes.append({"theme": theme, "polarity": "positive" if pol > 0 else "negative" if pol < 0 else "neutral"})

    a.items = [{"item": m["name"], "polarity": m["polarity"]} for m in _mentions(text, business.known_items)]
    a.staff_mentions = _mentions(text, business.staff_names)
    a.crisis_reasons = detect_crisis(text)
    a.is_crisis = bool(a.crisis_reasons)
    a.is_spam = looks_like_spam(text)
    return a


SYSTEM = """You analyse customer reviews and social media comments for an Indian {kind} called "{name}".
Reviews may be in English, Tamil, Hindi, Kannada, Telugu, Malayalam, or code-mixed (Tanglish, Hinglish, Kanglish).
Return only JSON with these keys:
language: one of English, Tamil, Tanglish, Hindi, Hinglish, Kannada, Kanglish, Telugu, Tenglish, Malayalam, Manglish, Other
sentiment: happy | neutral | unhappy
sentiment_score: number from -1 to 1
confidence: number from 0 to 1 (low if sarcastic, mixed or unclear)
themes: list of {{"theme": short lowercase topic such as food, service, wait time, price, cleanliness, room, wifi, doctor, "polarity": positive|negative|neutral}}
items: list of {{"item": specific dish, room type, treatment or product named, "polarity": ...}}. Known items: {items}
staff_mentions: list of {{"name": staff name mentioned, "polarity": ...}}. Known staff: {staff}
crisis_reasons: list of serious issues needing the owner now (food poisoning, hygiene, medical harm, legal threat, fraud claim, safety). Empty if none.
is_spam: true if it is spam, self-promotion, a scam, or hate speech."""


def analyze(business: Business, review: Review) -> Analysis:
    rules = rule_analysis(business, review)
    user = f"Rating: {review.rating if review.rating else 'none (social comment)'}\nPlatform: {review.platform}\nText: {review.text}"
    data = try_json(
        SYSTEM.format(kind=business.kind, name=business.name, items=business.known_items or "none", staff=business.staff_names or "none"),
        user,
    )
    if not data:
        return rules
    try:
        a = Analysis(
            language=str(data.get("language") or rules.language),
            sentiment=data.get("sentiment") if data.get("sentiment") in ("happy", "neutral", "unhappy") else rules.sentiment,
            sentiment_score=float(data.get("sentiment_score", rules.sentiment_score)),
            confidence=float(data.get("confidence", 0.7)),
            themes=list(data.get("themes") or []),
            items=list(data.get("items") or []),
            staff_mentions=[{"name": m.get("name"), "polarity": m.get("polarity", "neutral")} for m in data.get("staff_mentions") or []],
            is_spam=bool(data.get("is_spam")) or rules.is_spam,
        )
        # Rules never miss a crisis word the model ignored
        a.crisis_reasons = sorted(set(data.get("crisis_reasons") or []) | set(rules.crisis_reasons))
        a.is_crisis = bool(a.crisis_reasons)
        return a
    except (TypeError, ValueError, AttributeError):
        return rules
