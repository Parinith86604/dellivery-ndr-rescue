import re

# Patterns that indicate an unauthorized promise of discount, refund, cashback, or guarantee
_FORBIDDEN_PROMISE_PATTERNS = [
    re.compile(r"\b\d+\s*%\s*(?:off|discount|cashback)\b", re.IGNORECASE),
    re.compile(r"\b(?:we|i)\s+(?:can|will|shall)\s+(?:offer|give|provide|apply|issue|process)\s+(?:a\s+|an\s+)?(?:discount|refund|cashback|waiver|coupon|voucher)\b", re.IGNORECASE),
    re.compile(r"\b(?:discount|refund|cashback)\s+(?:has been|is)\s+(?:approved|applied|credited|granted)\b", re.IGNORECASE),
    re.compile(r"\bguaranteed\s+(?:delivery|on-time)\b", re.IGNORECASE),
    re.compile(r"\bfree\s+(?:delivery|shipping)\s+(?:approved|included|applied)\b", re.IGNORECASE),
    re.compile(r"(?:छूट|रिफंड)\s*(?:मिलेगा|मिलेगी|देंगे|दिया जाएगा)", re.IGNORECASE),
    re.compile(r"(?:தள்ளுபடி|பணம் திருப்பி)\s*(?:தருவோம்|கிடைக்கும்)", re.IGNORECASE),
]

SAFE_FALLBACK_NO_PROMISE = {
    "en": "I cannot offer any discount, refund, or fee waiver. We can either schedule a fresh delivery re-attempt, switch COD to prepaid, or process a return (RTO) if you prefer.",
    "hinglish": "Maaf kijiye, hum koi discount ya refund offer nahi kar sakte. Aap chahein toh hum naya delivery slot schedule kar sakte hain, prepaid option bhej sakte hain, ya return (RTO) mark kar sakte hain.",
    "hi": "क्षमा कीजिए, हम कोई छूट या रिफंड नहीं दे सकते। आप चाहें तो हम नया डिलीवरी स्लॉट शेड्यूल कर सकते हैं, ऑनलाइन भुगतान विकल्प दे सकते हैं, या ऑर्डर वापस (RTO) कर सकते हैं।",
    "ta": "மன்னிக்கவும், தள்ளுபடி அல்லது பணம் திருப்பி தருவதாக உறுதியளிக்க முடியாது. நீங்கள் விரும்பினால் மறு-விநியோக நேரம் அமைக்கலாம், ஆன்லைன் கட்டணம் மாற்றலாம் அல்லது ஆர்டரை திருப்பி அனுப்பலாம் (RTO).",
}


def violates_no_promise_policy(text: str) -> bool:
    if not text:
        return False
    return any(p.search(text) for p in _FORBIDDEN_PROMISE_PATTERNS)


def enforce_outbound_guardrails(text: str, language: str = "en") -> str:
    if violates_no_promise_policy(text):
        return SAFE_FALLBACK_NO_PROMISE.get(language, SAFE_FALLBACK_NO_PROMISE["en"])
    return text
