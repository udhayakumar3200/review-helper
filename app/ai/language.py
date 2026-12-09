"""Detects the language and script of a review, including code-mixed Tanglish, Hinglish and Kanglish."""
import re

SCRIPTS = {
    "Tamil": (0x0B80, 0x0BFF),
    "Kannada": (0x0C80, 0x0CFF),
    "Telugu": (0x0C00, 0x0C7F),
    "Malayalam": (0x0D00, 0x0D7F),
    "Hindi": (0x0900, 0x097F),
    "Bengali": (0x0980, 0x09FF),
}

ROMANIZED = {
    "Tanglish": r"\b(semma|romba|nalla|nallave|irukku|iruku|illa|vera level|mokka|saapadu|sapadu|super ah|enna|konjam|ponga|vanga|nandri|kandippa|sema)\b",
    "Hinglish": r"\b(bahut|bohot|accha|acha|bekar|bakwas|khana|nahi|nahin|bhai|mast|bilkul|kya|ekdum|zabardast|paisa vasool|thoda|dhanyavaad|shukriya)\b",
    "Kanglish": r"\b(tumba|chennagide|chennagittu|oota|swalpa|sakkath|chennag|guru|banni|beda|hogi|maadi|dhanyavadagalu)\b",
    "Manglish": r"\b(adipoli|kidu|nannayi|valare|chetta|sheri|kollam|nalla rasam)\b",
    "Tenglish": r"\b(chala|bagundi|baagundi|ledu|emi|super ga|ruchi|dhanyavaadalu)\b",
}


def detect_language(text: str) -> str:
    text = text or ""
    counts = {name: 0 for name in SCRIPTS}
    letters = 0
    for ch in text:
        cp = ord(ch)
        if ch.isalpha():
            letters += 1
        for name, (lo, hi) in SCRIPTS.items():
            if lo <= cp <= hi:
                counts[name] += 1
    best = max(counts, key=counts.get)
    if letters and counts[best] / letters > 0.3:
        return best
    low = text.lower()
    hits = {name: len(re.findall(p, low)) for name, p in ROMANIZED.items()}
    best_mix = max(hits, key=hits.get)
    if hits[best_mix] >= 1:
        return best_mix
    return "English"


# How to say thank you when no LLM is available (rule-based fallback replies)
THANKS = {
    "English": "Thank you",
    "Tamil": "மிக்க நன்றி",
    "Tanglish": "Romba nandri",
    "Hindi": "बहुत धन्यवाद",
    "Hinglish": "Bahut dhanyavaad",
    "Kannada": "ತುಂಬಾ ಧನ್ಯವಾದಗಳು",
    "Kanglish": "Tumba dhanyavadagalu",
    "Telugu": "చాలా ధన్యవాదాలు",
    "Tenglish": "Chala dhanyavaadalu",
    "Malayalam": "വളരെ നന്ദി",
    "Manglish": "Valare nanni",
}
