import logging
from .pii import redact_pii


class PiiRedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = redact_pii(record.msg, redact_addresses=False, redact_pincodes=True)
        if record.args:
            if isinstance(record.args, tuple):
                record.args = tuple(
                    redact_pii(str(a), redact_addresses=False, redact_pincodes=True)
                    if isinstance(a, str)
                    else a
                    for a in record.args
                )
            elif isinstance(record.args, dict):
                record.args = {
                    k: redact_pii(str(v), redact_addresses=False, redact_pincodes=True)
                    if isinstance(v, str)
                    else v
                    for k, v in record.args.items()
                }
        return True


def configure_safe_logging(level: str = "INFO") -> None:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    )
    root = logging.getLogger()
    redactor = PiiRedactingFilter()
    for handler in root.handlers:
        handler.addFilter(redactor)
    # Prevent httpx from logging Bearer headers or query strings verbosely
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
