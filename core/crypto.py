"""Field-level encryption for identity profiles (AES-256-GCM).

Token format: ``v1:<base64 nonce>:<base64 ciphertext>``. The version
prefix is reserved for future key rotation; rotation itself is NOT
implemented yet (see docs/architecture.md) — rotating UNVEIL_MASTER_KEY
orphans existing ciphertext until a re-encryption tool exists.

Fail-closed environment handling: UNVEIL_ENV must be ``dev`` or ``prod``
(default ``prod``). Dev fallbacks (deterministic known key) are only
available under explicit ``UNVEIL_ENV=dev`` and are rejected in prod,
along with trivial keys (all-zero / single repeated byte).
Errors are opaque: VaultError never carries key material or plaintext.
"""

import base64
import hashlib
import hmac
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

VERSION = "v1"
VALID_ENVS = {"dev", "prod"}
_DEV_FALLBACK_DIGEST = hashlib.sha256(b"unveil-dev-insecure-key").digest()
# Domain-separation label for the discovery identifier hash (M9 V-2).
_DISCOVERY_HASH_INFO = b"unveil-discovery-hash-v1"


class VaultError(Exception):
    pass


def env_name() -> str:
    raw = os.environ.get("UNVEIL_ENV", "prod").strip().lower()
    if raw not in VALID_ENVS:
        raise VaultError("UNVEIL_ENV must be 'dev' or 'prod'")
    return raw


def _load_key() -> bytes:
    env = env_name()
    raw = os.environ.get("UNVEIL_MASTER_KEY", "")
    if raw:
        try:
            key = base64.b64decode("".join(raw.split()), validate=True)
        except Exception as exc:
            raise VaultError("invalid master key encoding") from exc
        if len(key) != 32:
            raise VaultError("master key must be 32 bytes")
        if env == "prod" and (
            key == _DEV_FALLBACK_DIGEST or len(set(key)) < 16
        ):
            raise VaultError("master key is a known dev value or too weak in prod")
        return key
    if env != "dev":
        raise VaultError("master key is not configured")
    # Dev-only deterministic fallback; never used outside UNVEIL_ENV=dev.
    return _DEV_FALLBACK_DIGEST


def ensure_key_configured() -> None:
    """Validate key configuration at startup (settings import in prod)."""
    _load_key()


def identifier_hash(value: str) -> str:
    """Keyed HMAC-SHA256 over a discovery identifier value (M9 V-2).

    Deterministic per master key — preserves cross-scan dedup — but NOT
    dictionary-recoverable from the database alone: the pre-M9 unsalted
    SHA-256 was rainbow-tableable for emails/phones (M9 finding V-2).
    Key: HKDF-SHA256 derived from ``UNVEIL_MASTER_KEY`` with the
    domain-separated info label ``_DISCOVERY_HASH_INFO``.

    Rotation caveat: rotating ``UNVEIL_MASTER_KEY`` changes these hashes
    (same class as ciphertext rotation — dedup across rotation breaks;
    rotation tooling is not implemented).
    """
    master = _load_key()
    derived = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=None,
        info=_DISCOVERY_HASH_INFO,
    ).derive(master)
    normalized = value.strip().lower().encode("utf-8")
    return hmac.new(derived, normalized, hashlib.sha256).hexdigest()


def encrypt_text(plaintext: str, aad: bytes | None = None) -> str:
    key = _load_key()
    nonce = os.urandom(12)
    ciphertext = AESGCM(key).encrypt(nonce, plaintext.encode("utf-8"), aad)
    return ":".join(
        [
            VERSION,
            base64.b64encode(nonce).decode("ascii"),
            base64.b64encode(ciphertext).decode("ascii"),
        ]
    )


def decrypt_text(token: str, aad: bytes | None = None) -> str:
    parts = token.split(":")
    if len(parts) != 3 or parts[0] != VERSION:
        raise VaultError("unrecognized ciphertext format")
    try:
        nonce = base64.b64decode(parts[1], validate=True)
        ciphertext = base64.b64decode(parts[2], validate=True)
    except Exception as exc:
        raise VaultError("decryption failed") from exc
    if len(nonce) != 12:
        raise VaultError("decryption failed")
    try:
        plaintext = AESGCM(_load_key()).decrypt(nonce, ciphertext, aad)
        return plaintext.decode("utf-8")
    except (InvalidTag, ValueError, UnicodeDecodeError) as exc:
        raise VaultError("decryption failed") from exc
