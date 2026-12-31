"""Tests for permissions.py: scopes (FR-6), the teller 90-day window (FR-10)
and SSN masking (NFR-3, FR-1).

Test names start with the requirement ID they cover, so P5 can trace coverage.

Rules these tests follow:
- Expected values are written out BY HAND from the requirements, never derived
  from the code under test (e.g. ALLOWED is not built from ROLE_SCOPES), so a
  wrong rule in the code makes a test fail.
- One test, one reason to fail: each unknown case changes exactly one thing
  from a valid call.
- Every assert compares against a hand-worked value; an assert that compares a
  value with itself, or asserts a non-empty string, can never fail.
- A parametrized test must use its parameter.
- Mutation testing: break the code on purpose and confirm the right tests fail
  (removing the unknown-tool check fails 2 tests; skipping masking fails 4).
"""
from datetime import date

import pytest

from quillmark_mcp.permissions import apply_role_window, is_permitted, mask_customer, mask_ssn


# --- FR-6: scopes ------------------------------------------------------------

ROLES = ["teller", "advisor", "compliance"]
TOOLS = [
    "get_customer_profile", "get_account_summary", "search_transactions",
    "flag_transaction_for_review", "get_audit_log", "search_policies",
]

# Every (role, tool) pair that SHOULD be allowed. Anything not listed must be denied.
ALLOWED = {
    ("teller", "get_customer_profile"),
    ("teller", "get_account_summary"),
    ("teller", "search_transactions"),
    ("teller", "flag_transaction_for_review"),
    ("advisor", "get_customer_profile"),
    ("advisor", "get_account_summary"),
    ("advisor", "search_transactions"),
    ("advisor", "flag_transaction_for_review"),
    ("compliance", "get_customer_profile"),
    ("compliance", "get_account_summary"),
    ("compliance", "search_transactions"),
    ("compliance", "flag_transaction_for_review"),
    ("compliance", "get_audit_log"),
    # P2: every role may ask policy questions; document-level access is P2's filter.
    ("teller", "search_policies"),
    ("advisor", "search_policies"),
    ("compliance", "search_policies"),
}

# Two parametrize decorators multiply: 3 roles x 6 tools = 18 tests.
@pytest.mark.parametrize("role", ROLES)
@pytest.mark.parametrize("tool", TOOLS)
def test_fr6_role_tool_matrix(role, tool):
    assert is_permitted(role, tool) == ((role, tool) in ALLOWED)


# Each case changes exactly ONE thing from a valid call, so each test can only
# fail for one reason (same rule as the SQL constraint rows).
@pytest.mark.parametrize("role, tool", [
    ("auditor", "search_transactions"),    # unknown role, valid tool: proves the role check
    ("teller", "export_customer_list"),    # valid role, unknown tool: proves the tool check
    ("Teller", "search_transactions"),     # wrong case on a tool tellers CAN use: exact matching
    ("", "search_transactions"),           # empty role
    ("teller", ""),                        # empty tool
])
def test_fr6_unknown_denied(role, tool):
    assert is_permitted(role, tool) is False


# --- FR-10: the teller 90-day window -------------------------------------------

# A fixed "today", passed into the function, so these tests give the same
# answer on any day they run.
TODAY = date(2026, 11, 14)
CUTOFF = date(2026, 8, 16)   # TODAY - 90 days, counted by hand (15 + 30 + 31 + 14)


def test_fr10_teller_range_trimmed_with_notice():
    start, end, notice = apply_role_window("teller", date(2026, 1, 1), TODAY, TODAY)
    assert (start, end) == (CUTOFF, TODAY)
    assert "Aug 16, 2026" in notice


# Oct 1 to TODAY: entirely inside the window, so same range back and no notice.
def test_fr10_teller_inside_window_unchanged():
    start, end, notice = apply_role_window("teller", date(2026, 10, 1), TODAY, TODAY)
    assert (start, end) == (date(2026, 10, 1), TODAY)
    assert notice is None


# Jan 1 to Mar 31: entirely too old. start must be AFTER end (so the query
# matches nothing), and there's a notice.
def test_fr10_range_entirely_old_returns_empty_with_notice():
    start, end, notice = apply_role_window("teller", date(2026, 1, 1), date(2026, 3, 31), TODAY)
    assert (start, end) == (CUTOFF, date(2026, 3, 31))
    assert start > end and "Aug 16, 2026" in notice


# The boundary: a range starting exactly on the cut-off is visible (inclusive).
def test_fr10_exactly_90_days_is_visible():
    start, end, notice = apply_role_window("teller", CUTOFF, TODAY, TODAY)
    assert (start, end) == (CUTOFF, TODAY)
    assert notice is None

# Advisors and Compliance: Jan 1 to TODAY comes back unchanged, no notice.
@pytest.mark.parametrize("role", ["advisor", "compliance"])
def test_fr10_advisor_sees_full_range(role):
    start, end, notice = apply_role_window(role, date(2026, 1, 1), TODAY, TODAY)
    assert (start, end) == (date(2026, 1, 1), TODAY) 
    assert notice is None

# A role nobody added to apply_role_window gets the teller window: fails closed.
def test_fr10_unknown_role_gets_teller_window():
    start, end, notice = apply_role_window("intern", date(2026, 1, 1), TODAY, TODAY)
    assert (start, end) == (CUTOFF, TODAY)
    assert "Aug 16, 2026" in notice


# --- NFR-3 / FR-1: SSN masking -------------------------------------------------

# Synthetic SSN: area 900-999 is never issued, so it can't match a real person.
CUSTOMER = {"cust_id": "C-0000000001", "name": "Jane Doe", "ssn": "973060730"}

def test_nfr3_ssn_shows_last_four():
    assert mask_ssn("973060730") == "***-**-0730"


# Empty, too short, a letter, too long: all fully masked, never an error.
@pytest.mark.parametrize("bad", ["", "12", "97306073X", "9730607301"])
def test_nfr3_malformed_ssn_fully_masked(bad):
    assert mask_ssn(bad) == "***-**-****"

# The most important test in this file: no full SSN for anyone but Compliance.
# "intern" and "" prove unknown roles fail closed.
@pytest.mark.parametrize("role", ["teller", "advisor", "intern", ""])
def test_nfr3_no_full_ssn_outside_compliance(role):
    result = mask_customer(role, CUSTOMER)
    assert result["ssn"] == "***-**-0730"

def test_fr1_compliance_sees_full_ssn():
    result = mask_customer("compliance", CUSTOMER)
    assert result["ssn"] == "973060730"


def test_nfr3_input_never_modified():
    # Copy BEFORE the call: comparing CUSTOMER with itself afterwards could never fail.
    original = dict(CUSTOMER)
    mask_customer("teller", CUSTOMER)
    assert original == CUSTOMER
