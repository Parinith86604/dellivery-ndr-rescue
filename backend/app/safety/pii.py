import hashlib
import re
from typing import Iterable

_PHONE_RE = re.compile(r"(?:\+?91[\s-]?|0)?[6-9]\d{4}[\s-]?\d{5}\b")
_AWB_RE = re.compile(r"\bDLV[A-Z0-9_-]{3,}\b", re.IGNORECASE)
_PINCODE_RE = re.compile(r"\b[1-9]\d{5}\b")
_TOKEN_RE = re.compile(
    r"(?:Bearer\s+[A-Za-z0-9._~+/-]+=*|\btms_[A-Za-z0-9_-]{3,}\b|\bsk-[A-Za-z0-9_-]{4,}\b|\bAIza[A-Za-z0-9_-]{6,}\b|\benc:v\d+:[A-Za-z0-9_=-]{8,}\b)"
)
_SECRET_KV_RE = re.compile(
    r"(\b(?:tms_api_key|eval_tms_api_key|api_key|x-webhook-secret|webhook_secret|secret_key|ndr_session|password|authorization)\b\s*[:=]\s*['\"]?)([^'\",\s;}\)]+)",
    re.IGNORECASE,
)
_ADDR_SUFFIXES = (
    r"flat|house(?:\s*no)?|h\.?\s*no|plot(?:\s*no)?|room|door(?:\s*no)?|"
    r"apt|apartment|apartments|residency|towers|heights|enclave|estate|villas|"
    r"sector|phase|stage|block|layout|extension|extn|lines|"
    r"salai|marg|lane|ln|street|st|cross|nagar|colony|road|rd|"
    r"vihar|puram|bagh|park|bazaar|chowk|avenue|ave|society"
)
_ADDR_STARTERS = (
    r"flat|house(?:\s*no)?|h\.?\s*no|plot(?:\s*no)?|room(?:\s*no)?|door(?:\s*no)?|"
    r"apt|apartment|apartments|sector|phase|stage|block\s*[A-Za-z0-9]|"
    r"street|lane|colony|nagar|road|salai|landmark|c/o|s/o|w/o|d/o|"
    r"near\s+(?-i:[A-Z0-9])|opp(?:osite)?\s+(?-i:[A-Z0-9])|behind\s+(?-i:[A-Z0-9])"
)
_ADDRESS_HINT_RE = re.compile(
    rf"(?:"
    rf"\b(?:[A-Za-z]{{1,2}}-?)?\d{{1,5}}(?:/[A-Za-z0-9-]+)?[\s,]+(?:[A-Za-z0-9'.()-]+[\s,]+){{0,4}}(?:{_ADDR_SUFFIXES})\b(?:[\s,./-]*[A-Za-z0-9'()\-]+){{0,5}}"
    rf"|\b(?:{_ADDR_STARTERS})\b\s*[:#.-]?\s*[A-Za-z0-9,./\-#\s]{{3,65}}"
    rf")",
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
    masked = _SECRET_KV_RE.sub(r"\1[KEY_REDACTED]", masked)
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
