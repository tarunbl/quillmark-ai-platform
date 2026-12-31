"""Gate 1: check the caller's token and return who they are (FR-5).

Where it fits: the pipeline calls authenticate() first, before every other
gate, because maintenance, rate limits, scopes and audit all need the caller's
identity. Nothing here touches the database, so it works even while core
banking is offline (design §5.1).

Key concept: a signed token (JWT). The identity provider signs {who, role, expiry}
with a secret; the server checks the signature and expiry locally, with no call
to the provider. Anyone can READ a JWT, but only the secret holder can CREATE a
valid one, so a teller can't edit their token to say "compliance".

P1 uses locally signed test tokens (HS256, shared secret), which requirements §5
allows. # PROD: Okta signs with a private key (RS256); the server verifies with
Okta's public keys (JWKS), so the server never holds a secret that can mint tokens.
"""

import os
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import jwt

from quillmark_mcp.errors import ReasonCode, Refusal

ISSUER = "quillmark-local-idp"
AUDIENCE = "quillmark-mcp"
# The algorithm is pinned by the SERVER, never taken from the token header.
# A forged token can claim "alg": "none" (no signature at all); a server that
# trusts the header would accept it. This list is the whole defence.
ALGORITHMS = ["HS256"]
# Grace: short-lived tokens. 15 minutes limits the damage of a stolen token.
DEFAULT_LIFETIME = timedelta(minutes=15)
SECRET_ENV = "QUILLMARK_JWT_SECRET"
CLOCK_SKEW = timedelta(seconds=60)  # tolerated difference between the provider's clock and ours
MIN_SECRET_BYTES = 32  # HS256 needs a secret at least as long as its 256-bit hash

# One message for every failure (NFR-1). Missing, expired, forged, wrong audience:
# the caller can't tell which, so an attacker learns nothing from trying.
UNAUTHENTICATED_MESSAGE = "Your sign-in is missing or has expired. Sign in again."


@dataclass(frozen=True)
class Identity:
    """Who is calling. frozen=True: no later gate can change the role."""

    caller_id: str          # the token's subject, e.g. "u-teller-01" or "agent-assist-7"
    role: str               # from the token; permissions.py decides what it may do
    acting_for: str | None  # set when an AI agent calls on a person's behalf


def _secret() -> str:
    secret = os.environ.get(SECRET_ENV, "")
    if len(secret.encode()) < MIN_SECRET_BYTES:
        # A misconfigured server must not start accepting tokens signed with an
        # empty or weak secret. This is a deployment bug, so fail loudly.
        raise RuntimeError(f"{SECRET_ENV} must be set to at least {MIN_SECRET_BYTES} bytes")
    return secret


def authenticate(token: str | None, now: datetime | None = None) -> Identity:
    """Return the caller's Identity, or raise Refusal(UNAUTHENTICATED).

    The role is NOT checked against known roles here: that's permissions.py's job
    (deny by default). This function only answers "is this token genuine and current?"
    """
    if not token:
        raise Refusal(ReasonCode.UNAUTHENTICATED, UNAUTHENTICATED_MESSAGE)
    now = now or datetime.now(timezone.utc)
    try:
        claims = jwt.decode(
            token,
            _secret(),
            algorithms=ALGORITHMS,
            audience=AUDIENCE,
            issuer=ISSUER,
            # "require" makes a token WITHOUT exp invalid. Without it, a
            # token that simply leaves out its expiry would never expire.
            options={
                "require": ["exp", "iat", "sub", "iss", "aud"],
                # Times are checked below against `now`, the same clock every
                # other gate uses. PyJWT's built-in check would read the real
                # clock instead, so gates could disagree about what time it is.
                "verify_exp": False,
                "verify_iat": False,
            },
        )
    except jwt.PyJWTError:
        # PROD: log the specific reason (expired vs bad signature) to the server's
        # own logs for security monitoring, never to the caller.
        raise Refusal(ReasonCode.UNAUTHENTICATED, UNAUTHENTICATED_MESSAGE) from None

    exp, iat = claims["exp"], claims["iat"]
    if not isinstance(exp, (int, float)) or not isinstance(iat, (int, float)):
        raise Refusal(ReasonCode.UNAUTHENTICATED, UNAUTHENTICATED_MESSAGE)
    ts = now.timestamp()
    # Expired at exactly `exp` (JWT rule). A token "issued" more than a minute in
    # the future is also refused: clocks drift a little, never by much.
    if ts >= exp or iat > ts + CLOCK_SKEW.total_seconds():
        raise Refusal(ReasonCode.UNAUTHENTICATED, UNAUTHENTICATED_MESSAGE)

    role = claims.get("role")
    acting_for = claims.get("acting_for")
    if not isinstance(role, str) or not role:
        raise Refusal(ReasonCode.UNAUTHENTICATED, UNAUTHENTICATED_MESSAGE)
    if acting_for is not None and (not isinstance(acting_for, str) or not acting_for):
        raise Refusal(ReasonCode.UNAUTHENTICATED, UNAUTHENTICATED_MESSAGE)
    return Identity(caller_id=claims["sub"], role=role, acting_for=acting_for)


def issue_token(
    caller_id: str,
    role: str,
    acting_for: str | None = None,
    lifetime: timedelta = DEFAULT_LIFETIME,
    now: datetime | None = None,
) -> str:
    """Mint a test token, playing the identity provider (local development and tests only).

    # PROD: the server never mints tokens; Okta does. This exists because
    # requirements §5 puts a real identity provider out of scope for P1.
    """
    now = now or datetime.now(timezone.utc)
    claims = {
        "sub": caller_id,
        "role": role,
        "iss": ISSUER,
        "aud": AUDIENCE,
        "iat": now,
        "exp": now + lifetime,
    }
    if acting_for is not None:
        claims["acting_for"] = acting_for
    return jwt.encode(claims, _secret(), algorithm=ALGORITHMS[0])
