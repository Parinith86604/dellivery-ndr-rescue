import base64
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from sqlalchemy import inspect, text

from ..config import get_settings

ENC_PREFIX = "enc:v1:"
_HKDF_SALT = b"dellivery-ndr-rescue-eval-tms-key-salt-v1"
_HKDF_INFO = b"eval-tms-api-key-aead"
_AAD = b"conversations.eval_tms_api_key.v1"


def _derive_aead_key() -> bytes:
    secret = get_settings().secret_key.encode("utf-8")
    hkdf = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=_HKDF_SALT,
        info=_HKDF_INFO,
    )
    return hkdf.derive(secret)


def is_encrypted_secret(value: str | None) -> bool:
    return bool(value and value.startswith(ENC_PREFIX))


def encrypt_eval_tms_api_key(plaintext: str | None) -> str | None:
    """Encrypt eval TMS API key with AEAD (AES-256-GCM) using a key derived from SECRET_KEY."""
    if plaintext is None or not plaintext.strip():
        return None
    if is_encrypted_secret(plaintext):
        # Verify integrity/authenticity so already-encrypted inputs stay idempotent without double wrapping
        decrypt_eval_tms_api_key(plaintext)
        return plaintext
    key = _derive_aead_key()
    nonce = os.urandom(12)
    ciphertext = AESGCM(key).encrypt(nonce, plaintext.encode("utf-8"), _AAD)
    encoded = base64.urlsafe_b64encode(nonce + ciphertext).decode("ascii")
    return f"{ENC_PREFIX}{encoded}"


def decrypt_eval_tms_api_key(stored_value: str | None) -> str | None:
    """Decrypt eval TMS API key previously protected with AES-256-GCM."""
    if stored_value is None or not stored_value.strip():
        return None
    if not is_encrypted_secret(stored_value):
        raise ValueError("Refusing plaintext or unrecognized encrypted TMS key format")
    b64_part = stored_value[len(ENC_PREFIX) :]
    try:
        raw = base64.urlsafe_b64decode(b64_part.encode("ascii"))
    except Exception as exc:
        raise ValueError("Malformed encrypted TMS key encoding") from exc
    if len(raw) <= 28:  # 12-byte nonce + 16-byte GCM tag + >=1 byte payload
        raise ValueError("Truncated encrypted TMS key payload")
    nonce, ciphertext = raw[:12], raw[12:]
    key = _derive_aead_key()
    try:
        return AESGCM(key).decrypt(nonce, ciphertext, _AAD).decode("utf-8")
    except InvalidTag as exc:
        raise ValueError("Encrypted TMS key failed integrity verification") from exc


def migrate_plaintext_eval_tms_keys(target_engine) -> int:
    """Safely upgrade column type (if PostgreSQL) and encrypt any legacy plaintext eval_tms_api_key rows."""
    inspector = inspect(target_engine)
    if "conversations" not in inspector.get_table_names():
        return 0
    cols = {c["name"]: c for c in inspector.get_columns("conversations")}
    if "eval_tms_api_key" not in cols:
        return 0

    migrated = 0
    with target_engine.begin() as conn:
        if target_engine.dialect.name == "postgresql":
            conn.execute(text("ALTER TABLE conversations ALTER COLUMN eval_tms_api_key TYPE TEXT"))
        rows = conn.execute(
            text(
                "SELECT id, eval_tms_api_key FROM conversations "
                "WHERE eval_tms_api_key IS NOT NULL AND eval_tms_api_key <> ''"
            )
        ).fetchall()
        for conv_id, raw_val in rows:
            if not is_encrypted_secret(raw_val):
                enc_val = encrypt_eval_tms_api_key(raw_val)
                conn.execute(
                    text("UPDATE conversations SET eval_tms_api_key = :enc WHERE id = :id"),
                    {"enc": enc_val, "id": conv_id},
                )
                migrated += 1
    return migrated
