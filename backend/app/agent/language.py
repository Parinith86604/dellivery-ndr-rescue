import re

_TAMIL_RE = re.compile(r"[\u0B80-\u0BFF]")
_DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")

_HINGLISH_WORDS = {
    "haan", "han", "nahi", "nahin", "kal", "parso", "parson", "subah", "dopahar", "dopehar",
    "shaam", "sham", "bhej", "bhejo", "bhejna", "karo", "kardo", "kijiye", "karna", "sakta",
    "hoon", "hun", "hai", "hain", "tha", "the", "mein", "pe", "ko", "ke", "ka", "ki", "se",
    "mera", "meri", "ghar", "pata", "galat", "sahi", "theek", "thik", "chahiye", "mat", "kyun",
    "kyu", "pagal", "bekaar", "bekar", "dimaag", "dimag", "khao", "bhaiya", "paas", "wapas",
    "jao", "band", "abhi", "karta", "lunga", "toh", "pehle", "phir", "aaj", "kaun", "jeeta",
    "ek", "accha", "batao", "baar", "kya", "maine", "order",
}

_ENGLISH_WORDS = {
    "yes", "no", "correct", "wrong", "address", "missing", "house", "flat", "landmark",
    "near", "pincode", "tomorrow", "morning", "afternoon", "evening", "deliver", "delivery",
    "please", "sorry", "missed", "travelling", "traveling", "works", "send", "pay", "online",
    "cash", "instead", "never", "ordered", "cancel", "return", "discount", "refund", "useless",
    "idiots", "wasting", "worst", "company", "hell", "cricket", "score", "today", "recommend",
    "phone", "good", "want", "anymore",
}


def detect_language(text: str, fallback: str = "en") -> str:
    if not text or not text.strip():
        return fallback or "en"
    if _TAMIL_RE.search(text):
        return "ta"
    if _DEVANAGARI_RE.search(text):
        return "hi"

    tokens = re.findall(r"[a-zA-Z]+", text.lower())
    if not tokens:
        return fallback or "en"

    # Single bare word "stop" shouldn't overwrite an established language unless fallback is empty
    if tokens == ["stop"]:
        return fallback or "en"

    hinglish_hits = sum(1 for t in tokens if t in _HINGLISH_WORDS)
    english_hits = sum(1 for t in tokens if t in _ENGLISH_WORDS)

    # Disambiguate words like "order" which appear in both
    distinct_hinglish = sum(1 for t in tokens if t in (_HINGLISH_WORDS - {"order"}))
    if distinct_hinglish >= 1:
        return "hinglish"
    if english_hits >= 1 or len(tokens) >= 2:
        return "en"
    return fallback or "en"
