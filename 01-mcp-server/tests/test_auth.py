"""Tests for auth.py: gate 1 (FR-5). Every failure must look the same (NFR-1)."""

from datetime import datetime, timedelta, timezone

import jwt
import pytest

from quillmark_mcp import auth
from quillmark_mcp.auth import UNAUTHENTICATED_MESSAGE, authenticate, issue_token
from quillmark_mcp.errors import ReasonCode, Refusal

SECRET = "test-secret-that-is-at-least-32-bytes-long!!"


@pytest.fixture(autouse=True)
def _secret(monkeypatch):
    # Monkeypatch sets the env var for one test and restores it afterwards,
    # so tests can't leak settings into each other.
    monkeypatch.setenv(auth.SECRET_ENV, SECRET)


def _refused(token):
    """Return the Refusal raised for `token` (fails the test if none is raised)."""
    with pytest.raises(Refusal) as caught:
        authenticate(token)
    return caught.value


def test_fr5_valid_token_returns_identity():
    who = authenticate(issue_token("u-teller-01", "teller"))
    assert (who.caller_id, who.role, who.acting_for) == ("u-teller-01", "teller", None)


def test_fr5_agent_token_carries_acting_for():
    who = authenticate(issue_token("agent-assist-7", "teller", acting_for="u-teller-01"))
    assert who.acting_for == "u-teller-01"


@pytest.mark.parametrize("token", [None, ""])
def test_fr5_missing_token_rejected(token):
    assert _refused(token).code is ReasonCode.UNAUTHENTICATED


def test_fr5_expired_token_rejected():
    two_hours_ago = datetime.now(timezone.utc) - timedelta(hours=2)
    assert _refused(issue_token("u-teller-01", "teller", now=two_hours_ago)).code is ReasonCode.UNAUTHENTICATED


def test_fr5_token_signed_with_another_secret_rejected():
    forged = jwt.encode(
        {"sub": "u-teller-01", "role": "compliance", "iss": auth.ISSUER, "aud": auth.AUDIENCE,
         "iat": datetime.now(timezone.utc), "exp": datetime.now(timezone.utc) + timedelta(minutes=5)},
        "attacker-secret-also-32-bytes-long-xxxxxxx", algorithm="HS256",
    )
    assert _refused(forged).code is ReasonCode.UNAUTHENTICATED


def test_fr5_alg_none_token_rejected():
    # The classic forgery: no signature, header says "alg": "none".
    unsigned = jwt.encode(
        {"sub": "u-teller-01", "role": "compliance", "iss": auth.ISSUER, "aud": auth.AUDIENCE,
         "iat": datetime.now(timezone.utc), "exp": datetime.now(timezone.utc) + timedelta(minutes=5)},
        None, algorithm="none",
    )
    assert _refused(unsigned).code is ReasonCode.UNAUTHENTICATED


def test_fr5_edited_role_rejected():
    # A teller edits the middle (claims) part of their own token to say "compliance".
    header, _payload, signature = issue_token("u-teller-01", "teller").split(".")
    fake_payload = jwt.utils.base64url_encode(
        b'{"sub":"u-teller-01","role":"compliance","iss":"quillmark-local-idp","aud":"quillmark-mcp","iat":1,"exp":9999999999}'
    ).decode()
    assert _refused(f"{header}.{fake_payload}.{signature}").code is ReasonCode.UNAUTHENTICATED


def test_fr5_wrong_audience_rejected():
    other_app = jwt.encode(
        {"sub": "u-teller-01", "role": "teller", "iss": auth.ISSUER, "aud": "some-other-app",
         "iat": datetime.now(timezone.utc), "exp": datetime.now(timezone.utc) + timedelta(minutes=5)},
        SECRET, algorithm="HS256",
    )
    assert _refused(other_app).code is ReasonCode.UNAUTHENTICATED


def test_fr5_token_without_expiry_rejected():
    never_expires = jwt.encode(
        {"sub": "u-teller-01", "role": "teller", "iss": auth.ISSUER, "aud": auth.AUDIENCE,
         "iat": datetime.now(timezone.utc)},
        SECRET, algorithm="HS256",
    )
    assert _refused(never_expires).code is ReasonCode.UNAUTHENTICATED


def test_fr5_token_without_role_rejected():
    no_role = jwt.encode(
        {"sub": "u-teller-01", "iss": auth.ISSUER, "aud": auth.AUDIENCE,
         "iat": datetime.now(timezone.utc), "exp": datetime.now(timezone.utc) + timedelta(minutes=5)},
        SECRET, algorithm="HS256",
    )
    assert _refused(no_role).code is ReasonCode.UNAUTHENTICATED


def test_nfr1_every_auth_failure_has_the_same_message():
    expired = issue_token("u-teller-01", "teller", now=datetime.now(timezone.utc) - timedelta(hours=2))
    messages = {_refused(t).message for t in [None, "not-a-jwt", expired]}
    assert messages == {UNAUTHENTICATED_MESSAGE}


def test_unknown_role_is_authenticated_but_left_to_permissions():
    # auth answers "is this token genuine?"; permissions.py refuses unknown roles.
    assert authenticate(issue_token("u-x", "supervisor")).role == "supervisor"


def test_weak_secret_stops_the_server(monkeypatch):
    monkeypatch.setenv(auth.SECRET_ENV, "short")
    with pytest.raises(RuntimeError):
        authenticate("anything")


def test_fr5_expiry_uses_the_clock_passed_in():
    t0 = datetime(2026, 1, 15, 7, 30, tzinfo=timezone.utc)
    tok = issue_token("u-teller-01", "teller", now=t0)  # valid 07:30-07:45
    assert authenticate(tok, now=t0 + timedelta(minutes=14)).role == "teller"
    with pytest.raises(Refusal):
        authenticate(tok, now=t0 + timedelta(minutes=15))  # expired at exactly exp


def test_fr5_token_issued_in_the_future_rejected():
    t0 = datetime(2026, 1, 15, 7, 30, tzinfo=timezone.utc)
    tok = issue_token("u-teller-01", "teller", now=t0 + timedelta(minutes=5))
    with pytest.raises(Refusal):
        authenticate(tok, now=t0)

