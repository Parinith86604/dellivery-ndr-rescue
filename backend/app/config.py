import hashlib
import hmac
from functools import lru_cache
from typing import Literal
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "Dellivery NDR Rescue"
    app_env: str = "development"
    log_level: str = "INFO"
    enable_eval_endpoints: bool = True
    secret_key: str = "dev-only-ephemeral-secret-key-change-me"
    session_ttl_hours: int = 24
    cors_origins: str = ""

    database_url: str = "sqlite:///./data/ndr_rescue.db"

    tms_base_url: str = "https://d2fx6o52qv8n2b.cloudfront.net"
    tms_api_key: str = ""
    tms_webhook_secret: str = ""
    tms_rate_limit_per_min: int = 26
    tms_poll_interval_seconds: int = 120
    tms_request_timeout_seconds: float = 12.0
    tms_max_retries: int = 4
    enable_background_scheduler: bool = True

    reminder_delay_seconds: int = 900
    no_reply_escalation_seconds: int = 1800

    llm_provider: Literal["none", "openai", "gemini"] = "none"
    llm_api_key: str = ""
    llm_model: str = "gpt-4o-mini"
    llm_base_url: str = ""

    public_base_url: str = ""
    demo_ops_email: str = "ops@dellivery.in"
    demo_ops_password: str = "dellivery-ops-2026"

    @property
    def is_llm_active(self) -> bool:
        return self.llm_provider != "none" and bool(self.llm_api_key.strip())

    @property
    def effective_webhook_secret(self) -> str:
        if self.tms_webhook_secret.strip():
            return self.tms_webhook_secret.strip()
        return hmac.new(
            self.secret_key.encode("utf-8"),
            b"dellivery-tms-webhook-v1",
            hashlib.sha256,
        ).hexdigest()[:32]


@lru_cache
def get_settings() -> Settings:
    return Settings()
