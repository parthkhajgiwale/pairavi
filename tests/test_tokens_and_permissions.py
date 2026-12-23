"""Token, entitlement-claim and permission-matrix tests. No database needed."""

import time
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import jwt
import pytest

from pairavi.common.config import get_settings
from pairavi.common.entitlement import effective_status, issue_claim, verify_claim
from pairavi.common.permissions import can, capabilities_for
from pairavi.common.tokens import TokenError, generate_keypair, sign, verify
from tests.conftest import Keys

KW = {"issuer": "pairavi-dev", "audience": "pairavi"}


def _ent(tenant_id: object, status: str = "active") -> dict[str, object]:
    return {
        "tenant_id": tenant_id,
        "status": status,
        "plan": "standard",
        "max_users": 5,
        "max_dictation_hours": 10,
        "max_storage_gb": 5,
        "languages": ["hi", "en"],
        "features": {},
        "grace_ends_at": None,
    }


def test_sign_and_verify_roundtrip() -> None:
    priv, pub = generate_keypair()
    token = sign({"sub": "u1"}, priv, ttl_seconds=60, **KW)
    assert verify(token, pub, **KW)["sub"] == "u1"


def test_expired_token_rejected() -> None:
    priv, pub = generate_keypair()
    token = sign({"sub": "u1"}, priv, ttl_seconds=60, now=time.time() - 3600, **KW)
    with pytest.raises(TokenError):
        verify(token, pub, **KW)


def test_token_signed_by_another_key_rejected() -> None:
    _, pub = generate_keypair()
    other_priv, _ = generate_keypair()
    with pytest.raises(TokenError):
        verify(sign({"sub": "u1"}, other_priv, ttl_seconds=60, **KW), pub, **KW)


def test_wrong_audience_and_issuer_rejected() -> None:
    priv, pub = generate_keypair()
    token = sign({"sub": "u1"}, priv, ttl_seconds=60, **KW)
    with pytest.raises(TokenError):
        verify(token, pub, issuer="pairavi-dev", audience="someone-else")
    with pytest.raises(TokenError):
        verify(token, pub, issuer="evil", audience="pairavi")


def test_alg_none_and_hmac_tokens_rejected() -> None:
    _, pub = generate_keypair()
    payload = {"sub": "u1", "iss": "pairavi-dev", "aud": "pairavi", "iat": 1, "exp": 9999999999}
    unsigned = jwt.encode(payload, key=None, algorithm="none")
    hmac_signed = jwt.encode(payload, "a-shared-secret-of-sufficient-length-123", algorithm="HS256")
    for bad in (unsigned, hmac_signed):
        with pytest.raises(TokenError):
            verify(bad, pub, **KW)


def test_tampered_token_rejected() -> None:
    priv, pub = generate_keypair()
    head, body, sig = sign({"sub": "u1"}, priv, ttl_seconds=60, **KW).split(".")
    with pytest.raises(TokenError):
        verify(f"{head}.{body[:-2]}xx.{sig}", pub, **KW)


def test_claim_roundtrip_and_tenant_binding(keys: Keys) -> None:
    s = get_settings()
    tid = uuid4()
    token = issue_claim(_ent(tid), datetime.now(UTC), s)
    claim = verify_claim(token, s, tenant_id=tid)
    assert claim.tenant_id == tid and claim.limits["max_users"] == 5
    with pytest.raises(TokenError, match="different tenant"):
        verify_claim(token, s, tenant_id=uuid4())


def test_inactive_claim_rejected(keys: Keys) -> None:
    s = get_settings()
    token = issue_claim(_ent(uuid4(), "suspended"), datetime.now(UTC), s)
    with pytest.raises(TokenError, match="not active"):
        verify_claim(token, s)


def test_access_token_cannot_pass_as_claim(keys: Keys) -> None:
    s = get_settings()
    fake = sign(
        {"sub": str(uuid4()), "typ": "entitlement"}, keys.auth_private, ttl_seconds=60, **KW
    )
    with pytest.raises(TokenError):
        verify_claim(fake, s)


def test_grace_expiry_means_suspended() -> None:
    now = datetime.now(UTC)
    assert effective_status("grace", now + timedelta(days=1), now) == "grace"
    assert effective_status("grace", now - timedelta(seconds=1), now) == "suspended"
    assert effective_status("active", None, now) == "active"


def test_permission_matrix_matches_brd() -> None:
    assert can("chamber_admin", "manage_users") and not can("advocate", "manage_users")
    assert can("typist", "drafting_write") and not can("typist", "drafting_finalise")
    assert can("advocate", "drafting_finalise")
    assert not can("clerk", "fees_view") and can("clerk", "cases_write")
    assert not can("typist", "cases_write") and can("typist", "cases_view")
    assert not can("client", "diary_view") and capabilities_for("client") == []
    assert not can("chamber_admin", "no_such_capability")
