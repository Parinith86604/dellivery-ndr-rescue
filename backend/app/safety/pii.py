import hashlib
import re
from typing import Iterable

_PHONE_RE = re.compile(r"(?:\+?91[\s-]?)?[6-9]\d{9}\b")
_AWB_RE = re.compile(r"\bDLV[A-Z0-9]{4,}\b", re.IGNORECASE)
_PINCODE_RE = re.compile(r"\b[1-9]\d{5}\b")
_TOKEN_RE = re.compile(r"(?:Bearer\s+[A-Za-z0-9._-]+|\btms_[A-Za-z0-9]+\b|\bsk-[A-Za-z0-9_-]+\b|\bAIza[A-Za-z0-9_-]+\b)")
_ADDRESS_HINT_RE = re.compile(
    r"(?:flat|house|plot|room|door|apt|apartment|sector|lane|street|cross|nagar|colony|road|rd)\s*[:#-]?\s*[A-Za-z0-9,./\-\s]{4,60}",
    re.IGNORECASE,
)


def hash_phone(phone: str) -> str:
    digits = re.sub(r"\D", "", phone or "")
    if len(digits) > 10 and digits.startswith("91"):
        digits = digits[-10:]
    return hashlib.sha256(digits.encode("utf-8")).hexdigest()


def mask_phone(phone: str) -> str:
    digits = re.sub(r"\D", "", phone or "")
    if len(digits) >= 10:
        tail = digits[-10:]
        return f"{tail[:2]}******{tail[-2:]}"
    if len(digits) >= 4:
        return f"{digits[:1]}****{digits[-2:]}"
    return "******"


def redact_pii(
    text: str,
    customer_name: str | None = None,
    known_addresses: Iterable[str] | None = None,
    known_awbs: Iterable[str] | None = None,
    redact_addresses: bool = True,
    redact_pincodes: bool = True,
) -> str:
    if not text:
        return ""
    masked = text
    masked = _TOKEN_RE.sub("[KEY_REDACTED]", masked)
    masked = _PHONE_RE.sub("[PHONE_REDACTED]", masked)
    masked = _AWB_RE.sub("[AWB_REDACTED]", masked)

    if known_awbs:
        for awb in known_awbs:
            if awb and len(awb) >= 4:
                masked = masked.replace(awb, "[AWB_REDACTED]")

    if customer_name and len(customer_name.strip()) >= 2:
        pattern = re.compile(re.escape(customer_name.strip()), re.IGNORECASE)
        masked = pattern.sub("[NAME_REDACTED]", masked)

    if known_addresses:
        for addr in known_addresses:
            if addr and len(addr.strip()) >= 4:
                pattern = re.compile(re.escape(addr.strip()), re.IGNORECASE)
                masked = pattern.sub("[ADDRESS_REDACTED]", masked)

    if redact_addresses:
        masked = _ADDRESS_HINT_RE.sub("[ADDRESS_REDACTED]", masked)

    if redact_pincodes:
        masked = _PINCODE_RE.sub("[PINCODE_REDACTED]", masked)

    return masked
