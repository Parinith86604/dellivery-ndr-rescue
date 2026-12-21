from sqlalchemy.orm import Session
from .models import BrandConfig

DEFAULT_BRANDS = [
    {"brand": "Wakefit", "tone": "warm", "supported_languages": ["en", "hi", "hinglish", "ta"], "allowed_actions": ["reattempt", "address_update", "prepaid", "rto"]},
    {"brand": "Plum", "tone": "warm", "supported_languages": ["en", "hi", "hinglish", "ta"], "allowed_actions": ["reattempt", "address_update", "prepaid", "rto"]},
    {"brand": "boAt", "tone": "concise", "supported_languages": ["en", "hi", "hinglish", "ta"], "allowed_actions": ["reattempt", "address_update", "prepaid", "rto"]},
    {"brand": "Sugar Cosmetics", "tone": "warm", "supported_languages": ["en", "hi", "hinglish", "ta"], "allowed_actions": ["reattempt", "address_update", "prepaid", "rto"]},
    {"brand": "Bewakoof", "tone": "concise", "supported_languages": ["en", "hi", "hinglish", "ta"], "allowed_actions": ["reattempt", "address_update", "prepaid", "rto"]},
    {"brand": "Snitch", "tone": "concise", "supported_languages": ["en", "hi", "hinglish", "ta"], "allowed_actions": ["reattempt", "address_update", "prepaid", "rto"]},
    {"brand": "Lenskart Lite", "tone": "professional", "supported_languages": ["en", "hi", "hinglish", "ta"], "allowed_actions": ["reattempt", "address_update", "prepaid", "rto"]},
    {"brand": "Mamaearth", "tone": "warm", "supported_languages": ["en", "hi", "hinglish", "ta"], "allowed_actions": ["reattempt", "address_update", "prepaid", "rto"]},
    {"brand": "The Souled Store", "tone": "warm", "supported_languages": ["en", "hi", "hinglish", "ta"], "allowed_actions": ["reattempt", "address_update", "prepaid", "rto"]},
    {"brand": "Bombay Shaving Co", "tone": "professional", "supported_languages": ["en", "hi", "hinglish", "ta"], "allowed_actions": ["reattempt", "address_update", "prepaid", "rto"]},
]


def ensure_default_brands(db: Session) -> None:
    existing = {row.brand for row in db.query(BrandConfig.brand).all()}
    for cfg in DEFAULT_BRANDS:
        if cfg["brand"] not in existing:
            db.add(BrandConfig(**cfg))
    db.commit()


def get_or_create_brand_config(db: Session, brand: str) -> BrandConfig:
    cfg = db.get(BrandConfig, brand)
    if cfg is None:
        cfg = BrandConfig(brand=brand)
        db.add(cfg)
        db.commit()
        db.refresh(cfg)
    return cfg
