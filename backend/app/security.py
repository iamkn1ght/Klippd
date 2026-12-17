"""Password hashing, signed tokens and secret-at-rest encryption.

Only the Python standard library is used. The token cipher is a documented
fallback: derive a key with HMAC-SHA256, encrypt with an HMAC keystream
(counter mode) and authenticate with HMAC-SHA256 (encrypt-then-MAC). It can
be replaced by a KMS or AES-GCM adapter behind ``TokenCipher`` without
changing callers.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from typing import Any

from .errors import unauthorized

SCRYPT_N = 16384
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_LEN = 32


def _b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64decode(text: str) -> bytes:
    padding = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(text + padding)


# ---------------------------------------------------------------- passwords
def hash_password(password: str) -> str:
    if len(password) < 8:
        raise ValueError("Password must be at least 8 characters.")
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=SCRYPT_N,
        r=SCRYPT_R,
        p=SCRYPT_P,
        dklen=SCRYPT_LEN,
        maxmem=64 * 1024 * 1024,
    )
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${_b64encode(salt)}${_b64encode(digest)}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt_b64, digest_b64 = stored.split("$")
        if scheme != "scrypt":
            return False
        digest = hashlib.scrypt(
            password.encode("utf-8"),
            salt=_b64decode(salt_b64),
            n=int(n),
            r=int(r),
            p=int(p),
            dklen=len(_b64decode(digest_b64)),
            maxmem=64 * 1024 * 1024,
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(digest, _b64decode(digest_b64))


# ------------------------------------------------------------- signed tokens
def _sign(secret: str, message: bytes) -> bytes:
    return hmac.new(secret.encode("utf-8"), message, hashlib.sha256).digest()


def create_token(
    subject: str,
    secret: str,
    *,
    ttl_seconds: int,
    purpose: str = "access",
    extra: dict[str, Any] | None = None,
) -> str:
    now = int(time.time())
    payload = {
        "sub": subject,
        "purpose": purpose,
        "iat": now,
        "exp": now + ttl_seconds,
        "jti": secrets.token_hex(8),
    }
    if extra:
        payload.update(extra)
    header = {"alg": "HS256", "typ": "JWT"}
    signing_input = (
        _b64encode(json.dumps(header, separators=(",", ":")).encode())
        + "."
        + _b64encode(json.dumps(payload, separators=(",", ":")).encode())
    )
    signature = _b64encode(_sign(secret, signing_input.encode("ascii")))
    return f"{signing_input}.{signature}"


def decode_token(token: str, secret: str, *, purpose: str = "access") -> dict[str, Any]:
    try:
        header_b64, payload_b64, signature_b64 = token.split(".")
    except ValueError:
        raise unauthorized("The token is not valid.") from None
    signing_input = f"{header_b64}.{payload_b64}"
    expected = _b64encode(_sign(secret, signing_input.encode("ascii")))
    if not hmac.compare_digest(expected, signature_b64):
        raise unauthorized("The token is not valid.")
    try:
        payload = json.loads(_b64decode(payload_b64))
    except (ValueError, json.JSONDecodeError):
        raise unauthorized("The token is not valid.") from None
    if payload.get("purpose") != purpose:
        raise unauthorized("The token is not valid for this action.")
    if int(payload.get("exp", 0)) < int(time.time()):
        raise unauthorized("The token has expired.")
    return payload


# ------------------------------------------------------------ token cipher
class TokenCipher:
    """Small authenticated cipher for provider tokens at rest."""

    VERSION = 1

    def __init__(self, secret: str) -> None:
        if not secret:
            raise ValueError("A secret is required for token encryption.")
        base = secret.encode("utf-8")
        self._enc_key = hmac.new(base, b"klippd/token/enc/v1", hashlib.sha256).digest()
        self._mac_key = hmac.new(base, b"klippd/token/mac/v1", hashlib.sha256).digest()

    def _keystream(self, nonce: bytes, length: int) -> bytes:
        chunks = bytearray()
        counter = 0
        while len(chunks) < length:
            chunks += hmac.new(
                self._enc_key, nonce + counter.to_bytes(8, "big"), hashlib.sha256
            ).digest()
            counter += 1
        return bytes(chunks[:length])

    def encrypt(self, plaintext: str) -> str:
        data = plaintext.encode("utf-8")
        nonce = secrets.token_bytes(16)
        stream = self._keystream(nonce, len(data))
        ciphertext = bytes(a ^ b for a, b in zip(data, stream))
        tag = hmac.new(self._mac_key, bytes([self.VERSION]) + nonce + ciphertext, hashlib.sha256).digest()
        return _b64encode(bytes([self.VERSION]) + nonce + ciphertext + tag)

    def decrypt(self, token: str) -> str:
        raw = _b64decode(token)
        if len(raw) < 1 + 16 + 32:
            raise ValueError("Encrypted value is too short.")
        version = raw[0]
        if version != self.VERSION:
            raise ValueError("Unsupported encrypted value version.")
        nonce = raw[1:17]
        ciphertext = raw[17:-32]
        tag = raw[-32:]
        expected = hmac.new(
            self._mac_key, bytes([version]) + nonce + ciphertext, hashlib.sha256
        ).digest()
        if not hmac.compare_digest(expected, tag):
            raise ValueError("Encrypted value failed authentication.")
        stream = self._keystream(nonce, len(ciphertext))
        return bytes(a ^ b for a, b in zip(ciphertext, stream)).decode("utf-8")


def checksum_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def new_id() -> str:
    import uuid

    return str(uuid.uuid4())
