"""Tests for audit.py (FR-7, FR-8, NFR-6). Database tests use the `db` fixture
(connected as mcp_app, rolled back afterwards)."""

from datetime import date, datetime, timezone
from decimal import Decimal

import psycopg
import pytest

from quillmark_mcp import audit
from quillmark_mcp.audit import AuditRecord, mask_inputs
from quillmark_mcp.errors import ReasonCode, Refusal

# A fixed, recognisable day far from real data, so reads only see this test's rows.
TEST_DAY = date(2031, 3, 14)
TS = datetime(2031, 3, 14, 15, 0, 0, tzinfo=timezone.utc)


def record(**overrides):
    base = dict(
        ts=TS, caller_id="u-teller-01", role="teller", acting_for=None,
        tool="get_account_summary", inputs={"account_id": "A-0000000001"},
        outcome="allowed", reason_code=None, duration_ms=12,
    )
    return AuditRecord(**{**base, **overrides})


# --- masking (pure, no database) ----------------------------------------------

@pytest.mark.parametrize("text", ["123-45-6789", "123 45 6789", "123456789"])
def test_fr7_ssn_in_inputs_is_masked(text):
    assert mask_inputs({"reason": f"customer {text} called"}) == {"reason": "customer ***-**-**** called"}


def test_fr7_ids_are_not_mistaken_for_ssns():
    ids = {"account_id": "A-0000000001", "transaction_id": "T-0000123456", "card": "4111111111111111"}
    assert mask_inputs(ids) == ids


def test_fr7_nested_inputs_are_masked():
    assert mask_inputs({"a": ["x 123456789"]}) == {"a": ["x ***-**-****"]}


def test_fr7_masking_returns_a_copy():
    raw = {"reason": "123-45-6789"}
    mask_inputs(raw)
    assert raw == {"reason": "123-45-6789"}  # the pipeline still needs the original


def test_fr7_dates_and_money_stored_as_exact_text():
    assert mask_inputs({"d": date(2026, 10, 1), "m": Decimal("200.00")}) == {"d": "2026-10-01", "m": "200.00"}


def test_fr7_long_text_is_cut():
    assert len(mask_inputs({"reason": "x" * 5000})["reason"]) == 500


def test_unknown_types_store_their_type_not_contents():
    assert mask_inputs({"blob": object()}) == {"blob": "<object>"}


# --- writing and reading (database) ------------------------------------------

def test_fr7_write_then_read_back(db):
    audit.write(db, record(inputs={"reason": "SSN 123-45-6789"}, reason_code="OUTSIDE_ROLE_WINDOW"))
    rows = audit.read(db, TEST_DAY, TEST_DAY, user="u-teller-01")
    assert len(rows) == 1
    row = rows[0]
    assert (row["tool"], row["outcome"], row["reason_code"]) == ("get_account_summary", "allowed", "OUTSIDE_ROLE_WINDOW")
    assert row["inputs"] == {"reason": "SSN ***-**-****"}  # masked before it reached the database
    assert row["ts"] == "2031-03-14T15:00:00+00:00"


def test_fr8_user_filter_includes_agent_calls_on_their_behalf(db):
    audit.write(db, record(caller_id="u-teller-01"))
    audit.write(db, record(caller_id="agent-assist-7", acting_for="u-teller-01"))
    audit.write(db, record(caller_id="u-advisor-02", role="advisor"))
    callers = sorted(r["caller_id"] for r in audit.read(db, TEST_DAY, TEST_DAY, user="u-teller-01"))
    assert callers == ["agent-assist-7", "u-teller-01"]


def test_fr8_end_date_is_inclusive(db):
    audit.write(db, record(ts=datetime(2031, 3, 14, 23, 59, 59, tzinfo=timezone.utc)))
    assert len(audit.read(db, TEST_DAY, TEST_DAY)) == 1
    assert audit.read(db, date(2031, 3, 15), date(2031, 3, 15)) == []


def test_fr8_newest_first(db):
    audit.write(db, record(ts=datetime(2031, 3, 14, 9, 0, tzinfo=timezone.utc), tool="first"))
    audit.write(db, record(ts=datetime(2031, 3, 14, 10, 0, tzinfo=timezone.utc), tool="second"))
    assert [r["tool"] for r in audit.read(db, TEST_DAY, TEST_DAY)] == ["second", "first"]


def test_nfr6_audit_update_rejected(db):
    # As mcp_app (the server's own role): no UPDATE privilege.
    audit.write(db, record())
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        db.execute("UPDATE audit_log SET outcome = 'refused' WHERE ts = %s", (TS,))


def test_nfr6_audit_delete_rejected(db):
    audit.write(db, record())
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        db.execute("DELETE FROM audit_log WHERE ts = %s", (TS,))


def test_fr7_database_failure_becomes_unavailable(db):
    # An outcome the CHECK constraint rejects makes the INSERT fail.
    with pytest.raises(Refusal) as caught:
        audit.write(db, record(outcome="maybe"))
    assert caught.value.code is ReasonCode.UNAVAILABLE
    assert caught.value.retryable is True
    assert "maybe" not in caught.value.message  # no database detail leaks to the caller
