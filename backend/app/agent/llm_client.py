import json
import logging
from typing import Any

import httpx

from ..config import get_settings
from ..safety.pii import redact_pii

logger = logging.getLogger(__name__)

# Conservative approximate INR cost per 1K tokens for small frontier models (USD->INR ~85)
_INR_PER_1K_TOKENS = 0.045


class LlmClassifier:
    """Optional PII-redacted LLM intent classifier with deterministic fallback."""

    def __init__(self):
        self.settings = get_settings()

    @property
    def active(self) -> bool:
        return self.settings.is_llm_active

    async def classify_intent_safe(
        self,
        *,
        customer_text: str,
        customer_name: str,
        awb: str,
        reason_code: str,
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
            "You classify delivery NDR chat intents for logistics. Return strict JSON with keys "
            "intent (one of: reattempt, address_update, prepaid, rto, opt_out, abuse, discount_refund, off_topic, confirm, unclear) "
            "and language (en, hi, hinglish, ta). Never output PII."
        )
        user_prompt = f"Reason: {reason_code}\nMessage (PII redacted): {safe_text}"

        try:
            if self.settings.llm_provider == "openai":
                base = (self.settings.llm_base_url or "https://api.openai.com/v1").rstrip("/")
                async with httpx.AsyncClient(timeout=8.0) as client:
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
                        "intent": parsed.get("intent"),
                        "language": parsed.get("language"),
                    }
            if self.settings.llm_provider == "gemini":
                model = self.settings.llm_model or "gemini-2.0-flash"
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={self.settings.llm_api_key}"
                async with httpx.AsyncClient(timeout=8.0) as client:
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
                        "intent": parsed.get("intent"),
                        "language": parsed.get("language"),
                    }
        except Exception as exc:
            logger.warning("LLM call failed (%s); falling back to deterministic NLU", type(exc).__name__)

        return {"used_llm": False, "tokens": 0, "cost_inr": 0.0, "intent": None}
