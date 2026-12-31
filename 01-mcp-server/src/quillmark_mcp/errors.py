"""The one refusal format every gate uses (design §5.2), and the list of reason codes.

Where it fits: gates (auth, maintenance, rate limit, scope, validation) and db.py
RAISE a Refusal; pipeline.py catches it in exactly one place, turns it into
the JSON shape below with to_dict(), and writes the reason code to the audit log.

Key concept: refusals are exceptions, not return values. The first gate that
fails raises, and every later gate is skipped automatically: no gate has to
check whether an earlier one failed. One catch site also means one place that
decides what a caller sees, so no gate can leak extra detail (NFR-1).

    {"error": "RATE_LIMITED", "message": "...", "retryable": false,
     "retry_after": "2026-11-06T21:15:03Z"}
"""

from datetime import datetime, timezone
from enum import Enum


class ReasonCode(str, Enum):
    """Fixed reason codes (design §5.1). The audit log counts refusals by these."""

    # Inheriting from str means ReasonCode.RATE_LIMITED == "RATE_LIMITED",
    # so it can go straight into JSON and into the audit_log.reason_code column.
    UNAUTHENTICATED = "UNAUTHENTICATED"        # gate 1, FR-5
    MAINTENANCE_WINDOW = "MAINTENANCE_WINDOW"  # gate 2, NFR-10
    RATE_LIMITED = "RATE_LIMITED"              # gate 3, NFR-9
    NOT_PERMITTED = "NOT_PERMITTED"            # gate 4, FR-6
    INVALID_INPUT = "INVALID_INPUT"            # gate 5, NFR-2
    UNAVAILABLE = "UNAVAILABLE"                # gate 7, NFR-5 (database errors)


# Only transient database errors are worth retrying (NFR-5). Rate limit and
# maintenance must say False, or an agent retries in a loop and makes things
# worse (NFR-9, NFR-10). Everything else won't change on a retry.
RETRYABLE: frozenset[ReasonCode] = frozenset({ReasonCode.UNAVAILABLE})


class Refusal(Exception):
    """Raised by any gate to stop a call. The pipeline turns it into JSON."""

    def __init__(self, code: ReasonCode, message: str, retry_after: datetime | None = None):
        super().__init__(message)
        if not isinstance(code, ReasonCode):
            # A typo'd code is a programming bug: fail loudly in tests, not quietly
            # in production with a code the audit log can't count.
            raise TypeError(f"code must be a ReasonCode, got {code!r}")
        if retry_after is not None and retry_after.tzinfo is None:
            # A naive time can't be converted to UTC honestly; refuse to guess.
            raise ValueError("retry_after must be timezone-aware")
        self.code = code
        self.message = message
        self.retry_after = retry_after
        # Derived from the code, never passed in by a gate. One table decides what
        # is retryable, so no gate can accidentally tell an agent to retry a rate
        # limit (which would start a retry storm against core banking).
        self.retryable = code in RETRYABLE

    def to_dict(self) -> dict:
        """The JSON shape callers receive (design §5.2)."""
        return {
            "error": self.code.value,
            "message": self.message,
            "retryable": self.retryable,
            "retry_after": utc_iso(self.retry_after) if self.retry_after else None,
        }


def utc_iso(moment: datetime) -> str:
    """Format an aware datetime as UTC ISO 8601 with a trailing Z, to the second.

    e.g. 2026-11-18 21:15:03-05:00 (New York) -> "2026-11-19T02:15:03Z"
    """
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
