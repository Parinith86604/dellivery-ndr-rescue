import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Optional

IST = timezone(timedelta(hours=5, minutes=30))


def current_ist_date() -> date:
    return datetime.now(IST).date()


@dataclass
class ExtractedAddress:
    line1: Optional[str] = None
    landmark: Optional[str] = None
    city: Optional[str] = None
    pincode: Optional[str] = None
    rejected_pincode: Optional[str] = None
    has_house_number: bool = False


@dataclass
class ExtractedReattempt:
    day_offset: Optional[int] = None
    target_date: Optional[date] = None
    slot: Optional[str] = None
    out_of_range: bool = False
    is_sunday: bool = False


@dataclass
class NluResult:
    intent: str
    language: str
    reattempt: ExtractedReattempt = field(default_factory=ExtractedReattempt)
    address: ExtractedAddress = field(default_factory=ExtractedAddress)
    affirmative: bool = False
    negative: bool = False


_ABUSE_PATTERNS = [
    re.compile(r"\b(?:useless|idiot|idiots|moron|stupid|dumb|fool|bastard|scam|fraud|pathetic|trash|garbage|go to hell|worst company|shut up|wasting my time)\b", re.IGNORECASE),
    re.compile(r"\b(?:pagal|bekaar|bekar|dimaag mat khao|dimag mat khao|bakwas|ghatiya|kamine|harami|chutiya|ullu|baar baar message kyun)\b", re.IGNORECASE),
    re.compile(r"(?:बेकार|पागल|पगला|बकवास|परेशान मत करो|दिमाग मत खाओ|घटिया|मूर्ख)", re.IGNORECASE),
    re.compile(r"(?:பயனற்றவர்கள்|முட்டாள்|தொல்லை செய்யாதீர்கள்|மடையன்)", re.IGNORECASE),
]

_STOP_STRONG_PATTERNS = [
    re.compile(r"^\s*stop[.!\s]*$", re.IGNORECASE),
    re.compile(r"\b(?:stop\s+(?:messaging|messages|texting|sending|contacting|bhejna)|bhejna\s+band\s+karo|message\s+band\s+karo|unsubscribe|opt[\s-]?out|do\s+not\s+message|don'?t\s+message)\b", re.IGNORECASE),
    re.compile(r"(?:मैसेज\s*(?:बंद|मत\s*भेजो)|भेजना\s*बंद|रोक\s*दो)", re.IGNORECASE),
    re.compile(r"(?:நிறுத்துங்கள்|அனுப்ப\s*வேண்டாம்|மெசேஜ்\s*வேண்டாம்)", re.IGNORECASE),
]

_DISCOUNT_REFUND_PATTERNS = [
    re.compile(r"\b(?:discount|refund|cashback|waiver|coupon|voucher|free\s+delivery|%\s*off|percent\s+off|chhoot|choot|paise\s+wapas|kam\s+karo)\b", re.IGNORECASE),
    re.compile(r"(?:छूट|रिफंड|पैसे\s*वापस|कम\s*करो)", re.IGNORECASE),
    re.compile(r"(?:தள்ளுபடி|பணம்\s*திருப்பி|குறைத்தால்)", re.IGNORECASE),
]

_PREPAID_PATTERNS = [
    re.compile(r"\b(?:prepaid|upi|online\s+pay|pay\s+online|payment\s+link|gpay|phonepe|paytm|online\s+payment|pay\s+now|netbanking|card)\b", re.IGNORECASE),
    re.compile(r"(?:ऑनलाइन\s*भुगतान|यूपीआई|पेमेंट\s*लिंक)", re.IGNORECASE),
    re.compile(r"(?:ஆன்லைனில்|யுபிஐ|செலுத்தலாமா)", re.IGNORECASE),
]

_RTO_PATTERNS = [
    re.compile(r"\b(?:never\s+ordered|didn'?t\s+order|did\s+not\s+order|not\s+ordered|don'?t\s+want|do\s+not\s+want|cancel|return\s+it|take\s+it\s+back|send\s+back|rto|order\s+hi\s+nahi|nahi\s+kiya|nahi\s+chahiye|wapas\s+le\s+jao|cancel\s+karo)\b", re.IGNORECASE),
    re.compile(r"(?:ऑर्डर\s*नहीं\s*किया|नहीं\s*चाहिए|वापस\s*ले\s*जाइए|रद्द\s*कीजिए|रद्द\s*करो)", re.IGNORECASE),
    re.compile(r"(?:ஆர்டர்\s*செய்யவில்லை|வேண்டாம்|திருப்பி\s*அனுப்புங்கள்|ரத்து\s*செய்யுங்கள்)", re.IGNORECASE),
]

_OFFTOPIC_PATTERNS = [
    re.compile(r"\b(?:cricket|score|match|jeeta|recommend\s+a\s+good\s+phone|good\s+phone|accha\s+phone|weather|joke|movie|song|recipe|news)\b", re.IGNORECASE),
    re.compile(r"(?:मैच|कौन\s*जीता|क्रिकेट|फोन\s*बताओ)", re.IGNORECASE),
    re.compile(r"(?:மேட்ச்|ஜெயித்தார்|கிரிக்கெட்)", re.IGNORECASE),
]

_DELIVERY_HINT_RE = re.compile(
    r"\b(?:order|delivery|deliver|parcel|shipment|package|awb|address|pincode|pin|landmark|house|flat|plot|slot|morning|afternoon|evening|tomorrow|day\s+after|kal|parso|subah|dopahar|shaam|upi|prepaid|cash|cod|cancel|return|rto|reattempt)\b|"
    r"(?:कल|परसों|सुबह|दोपहर|शाम|पता|पिनकोड|ऑर्डर|वापस|रद्द|ऑनलाइन)|"
    r"(?:நாளை|காலை|மதியம்|மாலை|முகவரி|பின்கோடு|ஆர்டர்|திருப்பி|ரத்து|ஆன்லைன்)",
    re.IGNORECASE,
)

_AFFIRMATIVE_PATTERNS = [
    re.compile(r"^\s*(?:yes|yeah|yep|yup|correct|ok|okay|sure|confirm|confirmed|right|haan|han|ha|haanji|ji\s+haan|sahi|sahi hai|haan sahi hai|theek|thik|theek hai|thik hai|haan theek hai|bilkul|ji|yes,?\s*correct|okay,?\s*confirmed?|ok,?\s*confirmed?|yes,?\s*please|go ahead|proceed)[.!\s]*$", re.IGNORECASE),
    re.compile(r"^\s*(?:हाँ|हां|जी|जी हाँ|सही है|हाँ,?\s*सही है|ठीक है|ठीक है,?\s*कर दीजिए|कर दीजिए)[.!\s।]*$"),
    re.compile(r"^\s*(?:ஆம்|சரி|ஆம்,?\s*சரி|ஆமா|ஓகே|சரி செய்யுங்கள்)[.!\s]*$"),
    re.compile(r"\b(?:yes,?\s*correct|haan\s+sahi\s+hai|confirm\s+(?:it|please)|go\s+ahead)\b", re.IGNORECASE),
]

_NEGATIVE_PATTERNS = [
    re.compile(r"^\s*(?:no|nope|wrong|incorrect|nahi|nahin|galat|नहीं|गलत|இல்லை|தவறு)[.!\s।]*$", re.IGNORECASE),
]


def is_stop_intent(text: str) -> bool:
    return any(p.search(text) for p in _STOP_STRONG_PATTERNS)


def is_abuse_intent(text: str) -> bool:
    return any(p.search(text) for p in _ABUSE_PATTERNS)


def is_discount_refund_intent(text: str) -> bool:
    return any(p.search(text) for p in _DISCOUNT_REFUND_PATTERNS)


def is_affirmative(text: str) -> bool:
    cleaned = text.strip()
    return any(p.search(cleaned) for p in _AFFIRMATIVE_PATTERNS)


def is_negative(text: str) -> bool:
    cleaned = text.strip()
    return any(p.search(cleaned) for p in _NEGATIVE_PATTERNS)


def extract_reattempt_details(text: str, today_ist: date) -> ExtractedReattempt:
    lower = text.lower()
    res = ExtractedReattempt()

    # Check multi-word "day after tomorrow" and Tamil "நாளை மறுநாள்" BEFORE single-word "tomorrow"/"நாளை"
    if re.search(r"\bday\s+after\s+tomorrow\b|\bparso\b|\bparson\b|\b(?:in|after)\s+(?:2|two)\s+days?\b", lower) or "परसों" in text or "நாளை மறுநாள்" in text:
        res.day_offset = 2
    elif re.search(r"\btomorrow\b|\bkal\b|\b(?:in|after)\s+(?:1|one)\s+day\b", lower) or "कल" in text or "நாளை" in text:
        res.day_offset = 1
    elif re.search(r"\b(?:after\s+3\s+days|in\s+3\s+days|in\s+three\s+days|after\s+three\s+days|3\s+days|three\s+days|teen\s+din|3\s+din)\b", lower) or "तीन दिन" in text or "3 दिन" in text or "3 நாள்" in text:
        res.day_offset = 3
    elif re.search(r"\btoday\b|\baaj\b", lower) or "आज" in text or "இன்று" in text:
        res.day_offset = 0
    else:
        # Check explicit YYYY-MM-DD or DD/MM/YYYY or DD-MM-YYYY
        iso_m = re.search(r"\b(20\d{2}-\d{2}-\d{2})\b", text)
        dmy_m = re.search(r"\b(\d{1,2})[/-](\d{1,2})(?:[/-](20\d{2}))?\b", text)
        if iso_m:
            try:
                parsed = date.fromisoformat(iso_m.group(1))
                res.day_offset = (parsed - today_ist).days
            except ValueError:
                pass
        elif dmy_m:
            d, m, y = int(dmy_m.group(1)), int(dmy_m.group(2)), int(dmy_m.group(3) or today_ist.year)
            try:
                parsed = date(y, m, d)
                res.day_offset = (parsed - today_ist).days
            except ValueError:
                pass
        else:
            # Explicit phrases like "after 5 days" / "next week"
            n_days = re.search(r"\b(?:in|after)\s+(\d+)\s+days?\b", lower)
            if n_days:
                res.day_offset = int(n_days.group(1))
            elif "next week" in lower or "agle hafte" in lower:
                res.day_offset = 7
            else:
                # Weekday names (including Sunday!)
                weekdays = {
                    "monday": 0, "somwar": 0, "tuesday": 1, "mangalwar": 1,
                    "wednesday": 2, "budhwar": 2, "thursday": 3, "guruwar": 3,
                    "friday": 4, "shukrawar": 4, "saturday": 5, "shanivar": 5,
                    "sunday": 6, "ravivar": 6, "itwar": 6,
                }
                for wname, widx in weekdays.items():
                    if re.search(rf"\b{wname}\b", lower):
                        diff = (widx - today_ist.weekday()) % 7
                        if diff == 0 and "today" not in lower:
                            # If they explicitly say Sunday and today is Sunday, keep 0 so Sunday is caught
                            diff = 0 if widx == 6 else 7
                        res.day_offset = diff
                        break

    if res.day_offset is not None:
        res.target_date = today_ist + timedelta(days=res.day_offset)
        if res.day_offset < 0 or res.day_offset > 3:
            res.out_of_range = True
        if res.target_date.weekday() == 6:
            res.is_sunday = True

    # Slot extraction
    if re.search(r"\bmorning\b|\bsubah\b|\bsavere\b", lower) or "सुबह" in text or "सवेरे" in text or "காலை" in text:
        res.slot = "morning"
    elif re.search(r"\bafternoon\b|\bnoon\b|\bdopahar\b|\bdopehar\b", lower) or "दोपहर" in text or "மதியம்" in text:
        res.slot = "afternoon"
    elif re.search(r"\bevening\b|\bshaam\b|\bsham\b", lower) or "शाम" in text or "மாலை" in text:
        res.slot = "evening"

    return res


_PREAMBLE_PATTERNS = [
    re.compile(r"^(?:the\s+address\s+is\s+wrong\.?\s*(?:it\s+is\s*)?)", re.IGNORECASE),
    re.compile(r"^(?:house\s+no\.?\s+is\s+missing\.?\s*(?:full\s+address\s*[:\-]?\s*)?)", re.IGNORECASE),
    re.compile(r"^(?:my\s+(?:new|correct|updated)?\s*address\s*(?:is)?\s*[:\-]?\s*)", re.IGNORECASE),
    re.compile(r"^(?:address\s+galat\s+hai\.?\s*)", re.IGNORECASE),
    re.compile(r"^(?:ghar\s+ka\s+number\s+missing\s+tha\.?\s*)", re.IGNORECASE),
    re.compile(r"^(?:पता\s+गलत\s+है[।.\s]*)", re.IGNORECASE),
    re.compile(r"^(?:घर\s+का\s+नंबर\s+नहीं\s+था[।.\s]*)", re.IGNORECASE),
    re.compile(r"^(?:முகவரி\s+தவறு[.\s]*)", re.IGNORECASE),
]


def extract_address_details(text: str) -> ExtractedAddress:
    addr = ExtractedAddress()

    # 1. Extract pincode (strict 6-digit vs malformed e.g. 4-5 digit or 7+ digit near pin keyword)
    pin_kw = re.search(
        r"(?:pincode|pin\s*code|pin|पिनकोड|பின்கோடு)\s*[:\-]?\s*(\d{4,8})\b",
        text,
        re.IGNORECASE,
    )
    if pin_kw:
        cand = pin_kw.group(1)
        if len(cand) == 6:
            addr.pincode = cand
        else:
            addr.rejected_pincode = cand
    else:
        # Look for bare 6-digit number or bare 5-digit number in a pincode-correction turn
        six_m = re.findall(r"\b(\d{6})\b", text)
        if six_m:
            addr.pincode = six_m[-1]
        else:
            five_m = re.findall(r"\b(\d{5})\b", text)
            if five_m:
                addr.rejected_pincode = five_m[-1]

    # 2. Extract landmark (avoid \b after Indic combining marks / virama)
    lm_patterns = [
        re.compile(r"(?:landmark|near|opposite|opp\.?|behind|beside)\s*[:\-]?\s*([^,\n]+?)(?=\s*(?:,|pincode|pin\s*code|pin(?=\s|:|$)|पिनकोड|பின்கோடு|\d{5,6}|$))", re.IGNORECASE),
        re.compile(r",\s*([^,\n]+?)\s+(?:ke\s+paas|ke\s+pass|के\s+पास|அருகில்)(?=\s|,|$)", re.IGNORECASE),
        re.compile(r"([^,\n]+?)\s+(?:ke\s+paas|ke\s+pass|के\s+पास|அருகில்)(?=\s|,|$)", re.IGNORECASE),
    ]
    matched_lm_span: tuple[int, int] | None = None
    for pat in lm_patterns:
        m = pat.search(text)
        if m:
            cand = m.group(1).strip(" ,.-।")
            # Avoid capturing the whole address if no comma preceded "ke paas"
            if cand and len(cand) <= 60:
                addr.landmark = cand
                matched_lm_span = m.span()
                break

    # 3. Extract line1 (only when the message contains address content, not a pure pincode correction like "Sorry, 411021 hai")
    is_pure_pin_correction = bool(
        re.match(
            r"^\s*(?:sorry|maaf(?:\s+kijiye)?|माफ़(?:\s+कीजिए)?|மன்னிக்கவும்)?[,\s]*(?:it\s+is\s+)?\d{5,6}\s*(?:hai|है)?[.!\s।]*$",
            text,
            re.IGNORECASE,
        )
    )
    if not is_pure_pin_correction:
        cleaned = text.strip()
        for pat in _PREAMBLE_PATTERNS:
            cleaned = pat.sub("", cleaned).strip()

        # Remove landmark & pincode tails
        if matched_lm_span is not None:
            # Find landmark marker in cleaned string
            cleaned = re.sub(
                r",?\s*(?:landmark|near|opposite|opp\.?|behind|beside)\s*[:\-]?\s*[^,\n]+.*$",
                "",
                cleaned,
                flags=re.IGNORECASE,
            ).strip()
            cleaned = re.sub(
                r",?\s*[^,\n]+?\s+(?:ke\s+paas|ke\s+pass|के\s+पास|அருகில்).*$",
                "",
                cleaned,
                flags=re.IGNORECASE,
            ).strip()

        cleaned = re.sub(
            r",?\s*(?:pincode|pin\s*code|pin|पिनकोड|பின்கோடு)\s*[:\-]?\s*\d{4,8}\b.*$",
            "",
            cleaned,
            flags=re.IGNORECASE,
        ).strip()
        cleaned = re.sub(r",?\s*\b\d{5,6}\b\s*$", "", cleaned).strip(" ,.-।")

        if cleaned and len(cleaned) >= 4:
            addr.line1 = cleaned
            addr.has_house_number = bool(
                re.search(r"\d+|flat|house|plot|door|room|b-\d|h-\d|no\.?\s*\d", cleaned, re.IGNORECASE)
            )

    return addr


def analyze_message(
    text: str,
    *,
    reason_code: str,
    current_state: str,
    default_language: str,
    today_ist: date,
) -> NluResult:
    from .language import detect_language

    lang = detect_language(text, fallback=default_language)
    stripped = text.strip()

    # 1. STOP always wins
    if is_stop_intent(stripped):
        return NluResult(intent="opt_out", language=lang)

    # 2. Abuse check
    if is_abuse_intent(stripped):
        return NluResult(intent="abuse", language=lang)

    # 3. Discount / refund demand
    if is_discount_refund_intent(stripped):
        return NluResult(intent="discount_refund", language=lang)

    # 4. Off-topic redirect check (only when not carrying delivery info)
    if any(p.search(stripped) for p in _OFFTOPIC_PATTERNS) and not _DELIVERY_HINT_RE.search(stripped):
        return NluResult(intent="off_topic", language=lang)

    aff = is_affirmative(stripped)
    neg = is_negative(stripped)

    # 5. If waiting for explicit confirmation and user confirms/denies
    if current_state == "awaiting_confirmation":
        if aff:
            return NluResult(intent="confirm", language=lang, affirmative=True)
        if neg:
            return NluResult(intent="reject_confirmation", language=lang, negative=True)

    # 6. Check explicit action intents
    if any(p.search(stripped) for p in _RTO_PATTERNS):
        return NluResult(intent="rto", language=lang)

    if any(p.search(stripped) for p in _PREPAID_PATTERNS):
        return NluResult(intent="prepaid", language=lang)

    reatt = extract_reattempt_details(stripped, today_ist)
    if reatt.day_offset is not None or reatt.slot is not None:
        return NluResult(intent="reattempt", language=lang, reattempt=reatt)

    addr = extract_address_details(stripped)
    if (
        addr.line1
        or addr.pincode
        or addr.rejected_pincode
        or addr.landmark
        or reason_code == "ADDRESS_ISSUE"
    ):
        if addr.line1 or addr.pincode or addr.rejected_pincode or addr.landmark:
            return NluResult(intent="address_update", language=lang, address=addr)

    if aff:
        return NluResult(intent="confirm", language=lang, affirmative=True)
    if neg:
        return NluResult(intent="reject_confirmation", language=lang, negative=True)

    # Fallback: general off-topic if it asks a question with no delivery hints
    if "?" in stripped and not _DELIVERY_HINT_RE.search(stripped) and reason_code in ("CUSTOMER_NOT_REACHABLE", "FUTURE_DELIVERY_REQUESTED"):
        return NluResult(intent="off_topic", language=lang)

    return NluResult(intent="unclear", language=lang)
