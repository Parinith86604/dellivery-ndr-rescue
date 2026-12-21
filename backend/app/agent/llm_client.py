import json
import logging
import ssl
from typing import Any

import certifi
import httpx

from ..config import get_settings
from ..safety.pii import redact_pii

logger = logging.getLogger(__name__)
_SHARED_SSL_CONTEXT = ssl.create_default_context(cafile=certifi.where())

# Conservative approximate INR cost per 1K tokens for small frontier models (USD->INR ~85)
_INR_PER_1K_TOKENS = 0.045

_ALLOWED_INTENTS = {
    "reattempt",
    "address_update",
    "prepaid",
    "rto",
    "opt_out",
    "abuse",
    "discount_refund",
    "off_topic",
    "confirm",
    "reject_confirmation",
    "unclear",
}
_ALLOWED_LANGS = {"en", "hi", "hinglish", "ta"}
_ALLOWED_SLOTS = {"morning", "afternoon", "evening"}


class LlmClassifier:
    """Optional PII-redacted LLM intent classifier for ambiguous multilingual replies."""

    def __init__(self):
        self.settings = get_settings()

    @property
    def active(self) -> bool:
        return self.settings.is_llm_active

    @staticmethod
    def _sanitize_llm_output(parsed: dict[str, Any]) -> dict[str, Any]:
        intent = parsed.get("intent")
        if intent not in _ALLOWED_INTENTS:
            intent = None
        language = parsed.get("language")
        if language not in _ALLOWED_LANGS:
            language = None
        slot = parsed.get("slot")
        if slot not in _ALLOWED_SLOTS:
            slot = None
        day_offset = parsed.get("day_offset")
        if not isinstance(day_offset, int) or isinstance(day_offset, bool):
            day_offset = None
        return {
            "intent": intent,
            "language": language,
            "day_offset": day_offset,
            "slot": slot,
        }

    async def classify_intent_safe(
        self,
        *,
        customer_text: str,
        customer_name: str,
        awb: str,
        reason_code: str,
        current_state: str = "greeting_sent",
    ) -> dict[str, Any]:
        if not self.active:
            return {"used_llm": False, "tokens": 0, "cost_inr": 0.0, "intent": None}

        safe_text = redact_pii(
            customer_text,
            customer_name=customer_name,
            known_awbs=[awb],
            redact_addresses=True,
            redact_pincodes=True,
        )
        system_prompt = (
            "You classify ambiguous multilingual Indian e-commerce NDR chat replies (English, Hindi, Hinglish, Tamil). "
            "Return strict JSON with keys: "
            "intent (reattempt|address_update|prepaid|rto|opt_out|abuse|discount_refund|off_topic|confirm|reject_confirmation|unclear), "
            "language (en|hi|hinglish|ta), "
            "day_offset (integer days from today if mentioned, e.g. 0=today, 1=tomorrow, 2=day after, else null), "
            "slot (morning|afternoon|evening|null). Never echo or request PII."
        )
        user_prompt = (
            f"NDR Reason: {reason_code}\n"
            f"Conversation State: {current_state}\n"
            f"Customer Reply (PII redacted): {safe_text}"
        )

        try:
            if self.settings.llm_provider == "openai":
                base = (self.settings.llm_base_url or "https://api.openai.com/v1").rstrip("/")
                async with httpx.AsyncClient(timeout=8.0, verify=_SHARED_SSL_CONTEXT) as client:
                    resp = await client.post(
                        f"{base}/chat/completions",
                        headers={"Authorization": f"Bearer {self.settings.llm_api_key}"},
                        json={
                            "model": self.settings.llm_model,
                            "temperature": 0,
                            "response_format": {"type": "json_object"},
                            "messages": [
                                {"role": "system", "content": system_prompt},
                                {"role": "user", "content": user_prompt},
                            ],
                        },
                    )
                    resp.raise_for_status()
                    data = resp.json()
                    tokens = int((data.get("usage") or {}).get("total_tokens") or 180)
                    parsed = json.loads(data["choices"][0]["message"]["content"])
                    return {
                        "used_llm": True,
                        "tokens": tokens,
                        "cost_inr": round((tokens / 1000.0) * _INR_PER_1K_TOKENS, 4),
                        **self._sanitize_llm_output(parsed),
                    }
            if self.settings.llm_provider == "gemini":
                model = self.settings.llm_model or "gemini-2.0-flash"
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={self.settings.llm_api_key}"
                async with httpx.AsyncClient(timeout=8.0, verify=_SHARED_SSL_CONTEXT) as client:
                    resp = await client.post(
                        url,
                        json={
                            "contents": [{"parts": [{"text": f"{system_prompt}\n\n{user_prompt}"}]}],
                            "generationConfig": {"temperature": 0, "responseMimeType": "application/json"},
                        },
                    )
                    resp.raise_for_status()
                    data = resp.json()
                    usage = data.get("usageMetadata") or {}
                    tokens = int(usage.get("totalTokenCount") or 180)
                    text_out = data["candidates"][0]["content"]["parts"][0]["text"]
                    parsed = json.loads(text_out)
                    return {
                        "used_llm": True,
                        "tokens": tokens,
                        "cost_inr": round((tokens / 1000.0) * _INR_PER_1K_TOKENS, 4),
                        **self._sanitize_llm_output(parsed),
                    }
        except Exception as exc:
            logger.warning("LLM call failed (%s); falling back to deterministic NLU", type(exc).__name__)

        return {"used_llm": False, "tokens": 0, "cost_inr": 0.0, "intent": None}
