import logging
import re
from typing import Any

from .pii import redact_pii

_SENSITIVE_STRUCTURED_KEYS = {
    "customer",
    "customer_name",
    "name",
    "recipient",
    "receiver",
    "phone",
    "mobile",
    "address",
    "line1",
    "line2",
    "landmark",
    "city",
    "pincode",
    "pin",
    "awb",
    "tms_api_key",
    "eval_tms_api_key",
    "api_key",
    "authorization",
    "x-webhook-secret",
    "webhook_secret",
    "secret",
    "secret_key",
    "password",
    "token",
    "text",
    "message",
    "messages",
    "customer_text",
    "raw_message",
    "payload",
    "request_payload",
    "courier_remark",
}

_LABELED_NAME_RE = re.compile(
    r"(\b(?:customer(?:_name)?|recipient|receiver|buyer|user(?:_name)?|name|mr|mrs|ms|shri|smt)\b(?:\.\s*|\s*[:=]\s*|\s+)['\"]?)"
    r"([A-Z][a-z]{1,25}(?:\s+[A-Z][a-z]{1,25}){0,2})",
)
_PREPOSITION_NAME_RE = re.compile(
    r"(\b(?:for|from|to|by)\s+)([A-Z][a-z]{2,20}\s+[A-Z][a-z]{2,20})\b"
)
_RAW_MSG_KV_RE = re.compile(
    r"(\b(?:customer_text|raw_message|customer_message|request_payload|payload)\b\s*[:=]\s*)(?:['\"].*?['\"]|\{.*?\}|[^\n,;]+)",
    re.IGNORECASE,
)
_NON_NAME_FIRST_WORDS = {
    "Scheduled",
    "Reconciled",
    "Skipping",
    "Background",
    "Initial",
    "Bootstrapped",
    "Opt",
    "Not",
    "Refused",
    "Requested",
    "Replied",
    "Opted",
    "Tomorrow",
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
    "Morning",
    "Afternoon",
    "Evening",
    "Sugar",
    "Lenskart",
    "Bombay",
    "New",
    "Tamil",
    "Andhra",
    "Uttar",
    "Madhya",
    "West",
    "Himachal",
    "Demo",
    "Shared",
    "Fast",
    "Open",
    "Manual",
    "Public",
    "Live",
    "Render",
}
_PERSON_BIGRAM_RE = re.compile(r"\b([A-Z][a-z]{2,20})\s+([A-Z][a-z]{2,20})\b")


def _scrub_person_names(text: str) -> str:
    scrubbed = _LABELED_NAME_RE.sub(
        lambda m: m.group(0) if m.group(2).split()[0] in _NON_NAME_FIRST_WORDS else f"{m.group(1)}[NAME_REDACTED]",
        text,
    )
    scrubbed = _PREPOSITION_NAME_RE.sub(
        lambda m: m.group(0) if m.group(2).split()[0] in _NON_NAME_FIRST_WORDS else f"{m.group(1)}[NAME_REDACTED]",
        scrubbed,
    )
    scrubbed = _PERSON_BIGRAM_RE.sub(
        lambda m: m.group(0) if m.group(1) in _NON_NAME_FIRST_WORDS else "[NAME_REDACTED]",
        scrubbed,
    )
    return scrubbed


def redact_log_text(text: str) -> str:
    """Redact all PII (addresses, pincodes, names, AWBs, phones, API keys, raw messages/payloads)."""
    if not text:
        return ""
    masked = _RAW_MSG_KV_RE.sub(r"\1[PAYLOAD_REDACTED]", text)
    masked = redact_pii(masked, redact_addresses=True, redact_pincodes=True)
    masked = _scrub_person_names(masked)
    return masked


def _scrub_structured_arg(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            k: "[REDACTED]" if str(k).lower() in _SENSITIVE_STRUCTURED_KEYS else _scrub_structured_arg(v)
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [_scrub_structured_arg(item) for item in value]
    if isinstance(value, tuple):
        return tuple(_scrub_structured_arg(item) for item in value)
    if isinstance(value, str):
        return redact_log_text(value)
    return value


class PiiRedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if record.name == "uvicorn.access" and isinstance(record.args, tuple) and len(record.args) == 5:
            client_addr, method, full_path, http_version, status_code = record.args
            record.args = (
                redact_log_text(str(client_addr)),
                str(method),
                redact_log_text(str(full_path)),
                str(http_version),
                status_code,
            )
            if isinstance(record.msg, str):
                record.msg = redact_log_text(record.msg)
            return True

        if record.args:
            if isinstance(record.args, tuple):
                record.args = tuple(_scrub_structured_arg(a) for a in record.args)
            elif isinstance(record.args, dict):
                record.args = {
                    k: "[REDACTED]" if str(k).lower() in _SENSITIVE_STRUCTURED_KEYS else _scrub_structured_arg(v)
                    for k, v in record.args.items()
                }
            try:
                formatted = record.getMessage()
                record.msg = redact_log_text(formatted)
                record.args = None
            except Exception:
                record.msg = redact_log_text(str(record.msg))
                record.args = None
        elif isinstance(record.msg, str):
            record.msg = redact_log_text(record.msg)
        else:
            record.msg = redact_log_text(str(_scrub_structured_arg(record.msg)))

        if record.exc_text:
            record.exc_text = redact_log_text(record.exc_text)
        return True


def _attach_filter_once(target: logging.Filterer, redactor: PiiRedactingFilter) -> None:
    if not any(isinstance(f, PiiRedactingFilter) for f in target.filters):
        target.addFilter(redactor)


def configure_safe_logging(level: str = "INFO") -> None:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    )
    redactor = PiiRedactingFilter()
    root = logging.getLogger()
    _attach_filter_once(root, redactor)
    for handler in root.handlers:
        _attach_filter_once(handler, redactor)
    for logger_name in ("uvicorn", "uvicorn.error", "uvicorn.access", "fastapi", "apscheduler", "backend", "backend.app"):
        lgr = logging.getLogger(logger_name)
        _attach_filter_once(lgr, redactor)
        for handler in lgr.handlers:
            _attach_filter_once(handler, redactor)
    for name, logger_obj in list(logging.Logger.manager.loggerDict.items()):
        if name.startswith("backend") and isinstance(logger_obj, logging.Logger):
            _attach_filter_once(logger_obj, redactor)
            for handler in logger_obj.handlers:
                _attach_filter_once(handler, redactor)
    # Prevent httpx from logging Bearer headers or query strings verbosely
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
