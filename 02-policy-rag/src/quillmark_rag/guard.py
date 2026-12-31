"""Question guard: refuses staff questions that contain customer identifiers (requirements Q8).

Where it fits: the first P2 step after P1 has verified the caller's token (design §5,
flow 3). If it refuses, nothing is embedded, searched or sent to Claude.

Key concepts:
- Refuse, don't mask (Grace, Q8). Masking needs a perfect detector; a refusal is
  simpler, and staff learn to ask policy questions without customer details.
- The result carries a reason CODE, never the matched text. Logs and traces store
  the code, so the guard can't leak what it blocked.
- Near-misses must pass: money, day counts, dates and regulation citations are
  ordinary policy questions. Over-blocking them would make tellers stop trusting
  the tool (Dana's kill risk).
"""

import re
from dataclasses import dataclass

REFUSAL_MESSAGE = (
    "Please ask without customer details (names with account information, SSNs, "
    "account, card or customer numbers). I answer policy questions only; for a "
    "customer's records, use the account tools."
)

# Order matters only for which reason is reported; any match refuses.
_PATTERNS: list[tuple[str, re.Pattern]] = [
    # Quillmark ids: C-0000000038 (customer), A-0000000069 (account), T-... (transaction).
    # 3+ digits so a form label like "A-1" doesn't trip it.
    ("customer_or_account_id", re.compile(r"\b[CAT]-\d{3,10}\b", re.IGNORECASE)),
    ("ssn", re.compile(r"\b\d{3}-\d{2}-\d{4}\b|\b\d{9}\b")),
    # 13–19 digits, optionally grouped with spaces or dashes: 4111 1111 1111 1111.
    ("card_number", re.compile(r"\b(?:\d[ -]?){12,18}\d\b")),
    # Long digit runs: full account numbers, phone numbers written without spaces.
    ("account_number", re.compile(r"\b\d{10,17}\b")),
    ("email", re.compile(r"\b[^@\s]+@[^@\s]+\.[A-Za-z]{2,}\b")),
]
# PROD: a regex can't recognise a customer's NAME ("Mrs Patel was charged twice").
# Names need an entity detector (P4 plans Microsoft Presidio); until then the
# refusal message and staff training cover it. Named here so nobody assumes otherwise.


@dataclass(frozen=True)
class GuardResult:
    allowed: bool
    reason: str | None = None  # a code from _PATTERNS, safe to log; never the text


def check_question(question: str) -> GuardResult:
    for reason, pattern in _PATTERNS:
        if pattern.search(question):
            return GuardResult(allowed=False, reason=reason)
    return GuardResult(allowed=True)
