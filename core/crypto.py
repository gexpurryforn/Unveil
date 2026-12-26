"""Field-level encryption for identity profiles (AES-256-GCM).

Token format: ``v1:<base64 nonce>:<base64 ciphertext>``. The version
prefix lets the master key rotate later without guessing formats.
Errors are opaque: a VaultError never carries key material or plaintext.
"""

import base64
import hashlib
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

VERSION = "v1"


class VaultError(Exception):
    pass


def _load_key() -> bytes:
    raw = os.environ.get("UNVEIL_MASTER_KEY", "")
    if raw:
        try:
            key = base64.b64decode(raw, validate=True)
        except Exception as exc:
            raise VaultError("invalid master key encoding") from exc
        if len(key) != 32:
            raise VaultError("master key must be 32 bytes")
        return key
    if os.environ.get("UNVEIL_ENV", "dev") != "dev":
        raise VaultError("master key is not configured")
    # Dev-only deterministic fallback; never used outside UNVEIL_ENV=dev.
    return hashlib.sha256(b"unveil-dev-insecure-key").digest()


def encrypt_text(plaintext: str) -> str:
    key = _load_key()
    nonce = os.urandom(12)
    ciphertext = AESGCM(key).encrypt(nonce, plaintext.encode("utf-8"), None)
    return ":".join(
        [
            VERSION,
            base64.b64encode(nonce).decode("ascii"),
            base64.b64encode(ciphertext).decode("ascii"),
        ]
    )


def decrypt_text(token: str) -> str:
    parts = token.split(":")
    if len(parts) != 3 or parts[0] != VERSION:
        raise VaultError("unrecognized ciphertext format")
    try:
        nonce = base64.b64decode(parts[1], validate=True)
        ciphertext = base64.b64decode(parts[2], validate=True)
    except Exception as exc:
        raise VaultError("decryption failed") from exc
    try:
        plaintext = AESGCM(_load_key()).decrypt(nonce, ciphertext, None)
    except InvalidTag as exc:
        raise VaultError("decryption failed") from exc
    return plaintext.decode("utf-8")
