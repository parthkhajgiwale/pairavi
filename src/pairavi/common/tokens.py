"""Signing and verifying JWTs (sign-in tokens and entitlement claims).

The algorithm list is fixed on verification, so a token cannot choose its own algorithm.
"""

import time
from functools import lru_cache
from pathlib import Path
from typing import Any

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519


class TokenError(Exception):
    """The token is missing, malformed, expired, or not signed by the expected key."""


def generate_keypair() -> tuple[bytes, bytes]:
    """Returns (private_pem, public_pem) for an Ed25519 key."""
    private = ed25519.Ed25519PrivateKey.generate()
    private_pem = private.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    public_pem = private.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    return private_pem, public_pem


@lru_cache
def read_key(path: str) -> bytes:
    if not path:
        raise TokenError("key file is not configured")
    try:
        return Path(path).read_bytes()
    except OSError as exc:
        raise TokenError(f"cannot read key file {path}") from exc


def sign(
    claims: dict[str, Any],
    private_pem: bytes,
    *,
    issuer: str,
    audience: str,
    ttl_seconds: int,
    algorithm: str = "EdDSA",
    now: float | None = None,
) -> str:
    issued = int(now if now is not None else time.time())
    payload = {
        **claims,
        "iss": issuer,
        "aud": audience,
        "iat": issued,
        "exp": issued + ttl_seconds,
    }
    return jwt.encode(payload, private_pem, algorithm=algorithm)


def verify(
    token: str,
    public_pem: bytes,
    *,
    issuer: str,
    audience: str,
    algorithm: str = "EdDSA",
) -> dict[str, Any]:
    try:
        return jwt.decode(
            token,
            public_pem,
            algorithms=[algorithm],
            issuer=issuer,
            audience=audience,
            options={"require": ["exp", "iat", "iss", "aud", "sub"]},
        )
    except jwt.PyJWTError as exc:
        raise TokenError(str(exc)) from exc
