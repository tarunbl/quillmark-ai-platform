"""Permission rules for the Quillmark MCP server: who may call which tool, which
dates they may see, and which fields they may see in full.

Where it fits: the request pipeline in docs/design.md (section 5.1).
- `is_permitted`      -> gate 4, scope check (FR-6)
- `apply_role_window` -> gate 6, role rules: the teller 90-day window (FR-10)
- `mask_ssn`, `mask_customer` -> gate 7, masking applied to every result (NFR-3, NFR-1)

Key concept: deny by default. Every function here names who gets a privilege
(an allowlist); anyone else, including roles or tools added later and forgotten
here, gets the restricted answer. When unsure, a security function returns LESS.

Pure functions: no database, no network, no clock. "Today" is passed in by the
caller, so every rule can be tested with fixed inputs (tests/test_permissions.py).

Written by hand as the core security module of this project (see the README,
"How it was built").
"""

from datetime import date, timedelta

# --- Gate 4: scopes (FR-6) -------------------------------------------------

# Each tool declares the ONE scope it needs. Grace's team approves this list
# and ROLE_SCOPES, not every role x tool combination.
# A scope name is a promise about what it allows. The flag tool writes a
# row to `transaction_flags` and never changes a transaction, so it needs
# `flags:write`, not `transactions:update` (decisions.md, 2026-11-14).
TOOL_SCOPES: dict[str, str] = {
    "get_customer_profile": "customers:read",
    "get_account_summary": "accounts:read",
    "search_transactions": "transactions:read",
    "flag_transaction_for_review": "flags:write",
    "get_audit_log": "audit:read",
    # P2 (added 2026-11-30): policy questions. Every role may ask; WHICH documents
    # each role may see is decided inside the search query (P2 search.py, FR-4).
    "search_policies": "policies:read",
}

# Each role is granted a set of scopes. Anything not listed is denied.
# An AI agent has no row of its own: it acts AS the person it helps and carries
# that person's role (requirements section 2), so it can never see more.
# PROD: these sets are mutable, so any code could run
# ROLE_SCOPES["teller"].add("audit:read") at runtime. frozenset would make them
# read-only; worth doing before production.
ROLE_SCOPES: dict[str, set[str]] = {
    # Tellers: look up the customer they're serving, and flag odd charges (Dana).
    # The 90-day limit isn't a scope; it's applied later, in gate 6 (FR-10).
    "teller": {"customers:read", "accounts:read", "transactions:read", "flags:write", "policies:read"},
    # Advisors: same scopes as tellers; full history is applied in gate 6.
    "advisor": {"customers:read", "accounts:read", "transactions:read", "flags:write", "policies:read"},
    # Compliance: everything tellers and advisors have, plus the audit log (FR-8).
    "compliance": {"customers:read", "accounts:read", "transactions:read", "flags:write", "audit:read",
                   "policies:read"},
}


def is_permitted(role: str, tool: str) -> bool:
    """Return True only if `role` is granted the scope `tool` needs (FR-6).

    Deny by default: an unknown role or an unknown tool returns False, never raises.
    """
    # Both checks come BEFORE any dictionary lookup. Without them,
    # TOOL_SCOPES[tool] raises KeyError for an unknown tool, and the server
    # crashes instead of refusing. A mutation test confirms it: removing the tool
    # check makes exactly the two unknown-tool tests fail, with KeyError.
    # Matching is exact. "Teller" is not "teller", so a misconfigured
    # identity provider gets refused, not silently mapped to a role.
    if role not in ROLE_SCOPES:
        return False

    if tool not in TOOL_SCOPES:
        return False

    # `in` on a set already returns True/False, so no if/else is needed.
    return TOOL_SCOPES[tool] in ROLE_SCOPES[role]


# --- Gate 6: the teller 90-day window (FR-10) -------------------------------

TELLER_WINDOW_DAYS = 90  # FR-10, from Dana in the discovery meeting


def apply_role_window(role: str, start: date, end: date, today: date) -> tuple[date, date, str | None]:
    """Trim a transaction date range to what the role may see (FR-10).

    Returns (start, end, notice). Tellers see the last 90 days, inclusive; if the
    request starts earlier, start moves to the cut-off and notice explains why.
    A request entirely older than the cut-off returns a range that matches nothing.
    Advisors and Compliance get the range back unchanged, with notice None.
    """
    # `today` is an argument, not date.today(). The server passes the real
    # date; tests pass a fixed one, so they give the same answer every day.

    # Name the roles that get full history; everyone else (including any role
    # added later, e.g. "intern") falls through to the teller window.
    # `if role != "teller"` would FAIL OPEN: a forgotten new role would get
    # full history. Naming the privileged roles fails closed.
    if role in ("advisor", "compliance"):
        return start, end, None

    # Inclusive: a transaction from exactly 90 days ago is visible.
    # The database layer must therefore query tran_dt >= start (not >).
    cutoff = today - timedelta(days=TELLER_WINDOW_DAYS)

    if start >= cutoff:
        return start, end, None  # whole request is inside the window

    # Decision (decisions.md, FR-10): partial results WITH a notice, never silent
    # truncation. A silently trimmed list makes the teller believe they saw
    # everything. The notice states the actual date so it can be read to the
    # customer without any arithmetic mid-call.
    notice = (
        f"Showing transactions from {cutoff:%b %d, %Y}. "
        "Tellers can see the last 90 days; older history requires an advisor."
    )

    if end < cutoff:
        # Entirely too old: return a range where start is AFTER end, so
        # `BETWEEN start AND end` matches nothing.
        # Returning the original start here would hand the teller exactly
        # the history they're not allowed to see.
        # This branch returns the same as the line below; it's kept so the case
        # is documented where reviewers will look for it.
        return cutoff, end, notice

    # Partly too old: keep the visible part, from the cut-off onwards.
    return cutoff, end, notice


# --- Gate 7: masking (NFR-3, NFR-1) -----------------------------------------

def mask_ssn(ssn: str) -> str:
    """Return an SSN showing only its last 4 digits, e.g. '***-**-6789' (NFR-3).

    Anything that isn't exactly 9 digits comes back fully masked, never raises.
    """
    # Masking runs last, on data already fetched, while a customer is on
    # the line. Raising here would break the whole lookup over one bad field, and
    # an error like "SSN must be 9 digits, got 97306" leaks digits (NFR-1).
    # Fully masked reveals nothing and crashes nothing. Bad data is caught
    # upstream by check_pii() in shared/data.
    if len(ssn) != 9 or not ssn.isdigit():
        return "***-**-****"

    return f"***-**-{ssn[-4:]}"


def mask_customer(role: str, customer: dict) -> dict:
    """Return a copy of `customer` that is safe for `role` to see (NFR-3, NFR-1).

    Compliance sees the full SSN; every other role, including unknown ones,
    sees only the last 4 digits. The input dict is never modified.
    """
    # Work on a copy. If the original dict were changed in place, and it
    # was also being written to the audit log or reused elsewhere, masking would
    # leak into (or out of) places it shouldn't. A shallow copy is enough: the
    # only nested value (the accounts list) is shared but never modified here.
    safe = customer.copy()

    # Name the one role that sees full values; everyone else is masked.
    if role == "compliance":
        return safe

    safe["ssn"] = mask_ssn(safe["ssn"])
    # Decision (decisions.md, 2026-11-16): `acct_id` is NOT masked. It's an
    # internal reference (surrogate key), not a real account number, and it's the
    # input to search_transactions(account_id). NFR-3's account-number rule applies
    # to real account/routing numbers, which P1's data doesn't hold.

    return safe
