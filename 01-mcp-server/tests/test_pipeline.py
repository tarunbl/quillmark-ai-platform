"""End-to-end tests of the request pipeline (design §5.1) against the real database.

Each test calls RequestPipeline.handle() exactly as mcp_server.py will, with a fixed
clock, a fresh rate limiter, and the rolled-back `db` connection (conftest.py).
Test names follow the requirement IDs in design §2.
"""

import json
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import psycopg
import pytest

from quillmark_mcp import audit, auth
from quillmark_mcp.auth import issue_token
from quillmark_mcp.errors import ReasonCode, Refusal
from quillmark_mcp.gates import RateLimiter
from quillmark_mcp.pipeline import RequestPipeline, fixed_connection
from quillmark_mcp.permissions import ROLE_SCOPES, TOOL_SCOPES, is_permitted

# Fri Nov 20, 2026, 10:00 am New York: inside business hours. The microseconds make
# this test's audit rows easy to find (no real call lands on exactly this instant).
CLOCK = datetime(2026, 11, 20, 15, 0, 0, 424242, tzinfo=timezone.utc)
SECRET = "test-secret-that-is-at-least-32-bytes-long!!"
NINE_DIGITS = re.compile(r"(?<!\d)\d{9}(?!\d)")


@pytest.fixture(autouse=True)
def _secret(monkeypatch):
    monkeypatch.setenv(auth.SECRET_ENV, SECRET)


@pytest.fixture
def pipeline(db):
    return RequestPipeline(connection=fixed_connection(db), limiter=RateLimiter(), clock=lambda: CLOCK)


def token(role, who=None, acting_for=None):
    return issue_token(who or f"u-{role}-01", role, acting_for=acting_for, now=CLOCK - timedelta(minutes=1))


def audit_rows(db):
    cur = db.execute("SELECT caller_id, role, tool, outcome, reason_code, inputs FROM audit_log WHERE ts = %s ORDER BY audit_id", (CLOCK,))
    cols = [c.name for c in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def one(db, sql, *params):
    return db.execute(sql, params).fetchone()


# A checking and a credit card account with plenty of history (picked by query, so
# the tests follow the baseline data rather than a hard-coded guess).
@pytest.fixture
def checking(db):
    return one(db, """SELECT a.acct_id FROM accounts a JOIN transactions t USING (acct_id)
                      WHERE a.acct_type = 'checking' GROUP BY a.acct_id ORDER BY count(*) DESC, a.acct_id LIMIT 1""")[0]


@pytest.fixture
def card(db):
    return one(db, """SELECT a.acct_id FROM accounts a JOIN transactions t USING (acct_id)
                      WHERE a.acct_type = 'credit card' GROUP BY a.acct_id ORDER BY count(*) DESC, a.acct_id LIMIT 1""")[0]


# --- gate 1: authentication (FR-5) --------------------------------------------

def test_fr5_missing_token_refused_and_audited(pipeline, db):
    r = pipeline.handle("get_account_summary", None, {"account_id": "A-0000000001"})
    assert r["error"] == "UNAUTHENTICATED"
    assert [(a["caller_id"], a["outcome"], a["reason_code"]) for a in audit_rows(db)] == [("anonymous", "refused", "UNAUTHENTICATED")]


# --- gate 2: maintenance (NFR-10) ---------------------------------------------

def test_nfr10_maintenance_refusal_is_audited(db):
    night = datetime(2026, 11, 20, 7, 30, tzinfo=timezone.utc)  # 2:30 am New York (EST)
    o = RequestPipeline(connection=fixed_connection(db), clock=lambda: night)
    r = o.handle("get_account_summary", issue_token("u-teller-01", "teller", now=night), {"account_id": "A-0000000001"})
    assert (r["error"], r["retry_after"]) == ("MAINTENANCE_WINDOW", "2026-11-20T09:00:00Z")
    n = one(db, "SELECT count(*) FROM audit_log WHERE ts = %s AND reason_code = 'MAINTENANCE_WINDOW'", night)[0]
    assert n == 1


# --- gate 3: rate limit (NFR-9) -----------------------------------------------

def test_nfr9_refusal_audited(pipeline, db):
    t = token("teller")
    for _ in range(10):  # the fixed clock means all 11 calls land in the same instant
        assert "error" not in pipeline.handle("get_account_summary", t, {"account_id": "A-0000000001"})
    r = pipeline.handle("get_account_summary", t, {"account_id": "A-0000000001"})
    assert (r["error"], r["retryable"]) == ("RATE_LIMITED", False)
    assert [a["reason_code"] for a in audit_rows(db)] == [None] * 10 + ["RATE_LIMITED"]


# --- gate 4: scopes (FR-6, NFR-1) ---------------------------------------------

ROLES = sorted(ROLE_SCOPES) + ["supervisor"]  # plus one unknown role
# Generated from every role x tool; permissions.py's own tests check the full
# table by hand. Here: every forbidden pair is refused END TO END.
FORBIDDEN = [(r, t) for r in ROLES for t in sorted(TOOL_SCOPES) if not is_permitted(r, t)]


@pytest.mark.parametrize("role,tool", FORBIDDEN)
def test_fr6_scope_denied(pipeline, role, tool):
    r = pipeline.handle(tool, token(role), {})
    assert r == {"error": "NOT_PERMITTED", "message": "Your role doesn't have access to this tool.",
                 "retryable": False, "retry_after": None}


def test_nfr1_forbidden_call_reveals_nothing(pipeline):
    # Valid inputs, nonsense inputs, no inputs: a teller gets the identical answer,
    # because the scope check runs BEFORE inputs are even looked at.
    t = token("teller")
    answers = {json.dumps(pipeline.handle("get_audit_log", t, args), sort_keys=True) for args in [
        {"start_date": "2026-11-01", "end_date": "2026-11-20"},
        {"start_date": "garbage"},
        {},
    ]}
    assert len(answers) == 1


def test_fr8_teller_denied_and_denial_audited(pipeline, db):
    pipeline.handle("get_audit_log", token("teller"), {"start_date": "2026-11-01", "end_date": "2026-11-20"})
    assert [(a["tool"], a["outcome"], a["reason_code"]) for a in audit_rows(db)] == [("get_audit_log", "refused", "NOT_PERMITTED")]


def test_fr8_compliance_reads_audit(pipeline, db):
    pipeline.handle("get_audit_log", token("teller"), {"start_date": "2026-11-20", "end_date": "2026-11-20"})
    r = pipeline.handle("get_audit_log", token("compliance"), {"start_date": "2026-11-20", "end_date": "2026-11-20", "user": "u-teller-01"})
    mine = [e for e in r["entries"] if e["ts"] == CLOCK.isoformat()]
    assert [(e["caller_id"], e["reason_code"]) for e in mine] == [("u-teller-01", "NOT_PERMITTED")]


# --- gate 5: validation (NFR-2) -----------------------------------------------

def test_nfr2_invalid_input_refused_and_audited_masked(pipeline, db):
    r = pipeline.handle("get_customer_profile", token("teller"), {"customer_id": "123-45-6789"})
    assert r["error"] == "INVALID_INPUT"
    [row] = audit_rows(db)
    assert row["inputs"] == {"customer_id": "***-**-****"}  # the pasted SSN never reached the log


# --- FR-7: every exit writes exactly one record -------------------------------

def test_fr7_every_refusal_code_writes_one_audit_record(db, monkeypatch):
    night = datetime(2026, 11, 20, 7, 30, tzinfo=timezone.utc)
    cases = []

    def run(clock, tok, tool, args, limiter=None):
        o = RequestPipeline(connection=fixed_connection(db), limiter=limiter or RateLimiter(), clock=lambda: clock)
        return o.handle(tool, tok, args)["error"]

    cases.append(run(CLOCK, None, "get_account_summary", {}))
    cases.append(run(night, issue_token("u-a", "teller", now=night), "get_account_summary", {}))
    full = RateLimiter()
    for _ in range(10):
        full.check("u-teller-01", CLOCK)  # this caller has used up their 10 for this second
    cases.append(run(CLOCK, token("teller"), "get_account_summary", {}, limiter=full))
    cases.append(run(CLOCK, token("teller"), "get_audit_log", {}))
    cases.append(run(CLOCK, token("teller"), "get_account_summary", {"account_id": "nope"}))
    monkeypatch.setattr("quillmark_mcp.db.get_account_summary",
                        lambda *a, **k: (_ for _ in ()).throw(Refusal(ReasonCode.UNAVAILABLE, "db down")))
    cases.append(run(CLOCK, token("teller"), "get_account_summary", {"account_id": "A-0000000001"}))

    assert cases == [c.value for c in ReasonCode]  # all six codes, in gate order
    by_code = db.execute(
        "SELECT reason_code, count(*) FROM audit_log WHERE ts IN (%s, %s) GROUP BY reason_code", (CLOCK, night)
    ).fetchall()
    assert dict(by_code) == {c.value: 1 for c in ReasonCode}


def test_fr7_no_audit_no_answer(pipeline, monkeypatch, card):
    def broken_write(conn, record):
        raise Refusal(ReasonCode.UNAVAILABLE, "The service couldn't record this request, so it wasn't completed. Try again shortly.")
    monkeypatch.setattr("quillmark_mcp.audit.write", broken_write)
    r = pipeline.handle("get_account_summary", token("teller"), {"account_id": card})
    assert r["error"] == "UNAVAILABLE" and "account" not in r


def test_nfr5_db_down_returns_clean_error():
    def no_db():
        raise psycopg.OperationalError("connection refused to host 10.0.0.5 user mcp_app")
    r = RequestPipeline(connection=no_db, clock=lambda: CLOCK).handle("get_account_summary", token("teller"), {"account_id": "A-0000000001"})
    assert (r["error"], r["retryable"]) == ("UNAVAILABLE", True)
    assert "10.0.0.5" not in r["message"] and "mcp_app" not in r["message"]


# --- FR-1 / NFR-3: profile and masking ----------------------------------------

def test_fr1_teller_profile_masked(pipeline, db):
    last4 = one(db, "SELECT ssn_last4 FROM customers WHERE cust_id = 'C-0000000001'")[0]
    r = pipeline.handle("get_customer_profile", token("teller"), {"customer_id": "C-0000000001"})
    assert r["customer"]["ssn"] == f"***-**-{last4}"
    assert r["customer"]["accounts"]  # products are listed


def test_fr1_compliance_profile_unmasked(pipeline, db):
    full = one(db, "SELECT ssn FROM customers_pii WHERE cust_id = 'C-0000000001'")[0]
    r = pipeline.handle("get_customer_profile", token("compliance"), {"customer_id": "C-0000000001"})
    assert r["customer"]["ssn"] == full


def test_fr1_unknown_customer_is_a_plain_not_found(pipeline):
    r = pipeline.handle("get_customer_profile", token("teller"), {"customer_id": "C-9999999999"})
    assert r == {"found": False, "message": "No customer with that ID."}


@pytest.mark.parametrize("role", ["teller", "advisor"])
def test_nfr3_no_full_ssn_outside_compliance(pipeline, db, role):
    ids = [r[0] for r in db.execute("SELECT cust_id FROM customers ORDER BY cust_id LIMIT 25").fetchall()]
    o = RequestPipeline(connection=pipeline.connection, limiter=RateLimiter(per_caller=1000, total=1000), clock=lambda: CLOCK)
    for cid in ids:
        body = json.dumps(o.handle("get_customer_profile", token(role), {"customer_id": cid}))
        assert not NINE_DIGITS.search(body), cid


# --- FR-2: balances ------------------------------------------------------------

def _expected_balance(db, acct_id):
    """Recompute in Python, a different method from the SQL in db.py."""
    acct_type = one(db, "SELECT acct_type FROM accounts WHERE acct_id = %s", acct_id)[0]
    done, pending = Decimal("0"), Decimal("0")
    for typ, amt, status in db.execute("SELECT type, tran_amt, tran_status FROM transactions WHERE acct_id = %s", (acct_id,)):
        if acct_type == "credit card":
            signed = -amt if typ == "payment" else amt
        else:
            signed = amt if typ == "deposit" else -amt
        if status == "completed":
            done += signed
        else:
            pending += signed
    return f"{done:.2f}", f"{pending:.2f}"


def test_fr2_credit_card_balance_owed(pipeline, db, card):
    r = pipeline.handle("get_account_summary", token("teller"), {"account_id": card})["account"]
    assert (r["balance"], r["pending_total"]) == _expected_balance(db, card)
    assert r["balance_meaning"] == "amount owed on the card"


def test_fr2_checking_balance_held(pipeline, db, checking):
    r = pipeline.handle("get_account_summary", token("teller"), {"account_id": checking})["account"]
    assert (r["balance"], r["pending_total"]) == _expected_balance(db, checking)
    assert r["balance_meaning"] == "money held in the account"


def test_fr2_checking_purchases_reduce_the_balance(pipeline, db, checking):
    # Regression test: an earlier version of the balance rule left out purchases.
    deposits, fees, purchases = one(db, """
        SELECT SUM(tran_amt) FILTER (WHERE type='deposit'), SUM(tran_amt) FILTER (WHERE type='fee'),
               SUM(tran_amt) FILTER (WHERE type='purchase')
          FROM transactions WHERE acct_id = %s AND tran_status = 'completed'""", checking)
    r = pipeline.handle("get_account_summary", token("teller"), {"account_id": checking})["account"]
    assert Decimal(r["balance"]) == deposits - fees - purchases


# --- FR-3 / FR-10: search and the teller window --------------------------------

def test_fr3_filters_by_amount_and_merchant(pipeline, db, card):
    merchant = one(db, "SELECT merchant_name FROM transactions WHERE acct_id = %s AND merchant_name IS NOT NULL ORDER BY tran_dt DESC LIMIT 1", card)[0]
    r = pipeline.handle("search_transactions", token("advisor"), {
        "account_id": card, "start_date": "2024-01-01", "end_date": "2026-11-20",
        "min_amount": "1.00", "merchant": merchant.split()[0]})
    assert r["count"] >= 1
    assert all(Decimal(t["tran_amt"]) >= Decimal("1.00") for t in r["transactions"])
    assert all(merchant.split()[0].lower() in t["merchant_name"].lower() for t in r["transactions"])


def test_fr3_capped_at_100(pipeline, checking, monkeypatch):
    # No baseline v2 account has more than 48 transactions,
    # so the real cap of 100 can't trigger on this data. Lower it to 10 to prove
    # the MECHANISM: cap applied, "truncated" set, notice added.
    monkeypatch.setattr("quillmark_mcp.db.MAX_TRANSACTIONS", 10)
    r = pipeline.handle("search_transactions", token("advisor"), {"account_id": checking, "start_date": "2024-01-01", "end_date": "2026-11-20"})
    assert (r["count"], r["truncated"]) == (10, True)
    assert "notice_truncated" in r


def test_fr3_not_truncated_when_under_the_cap(pipeline, checking):
    r = pipeline.handle("search_transactions", token("advisor"), {"account_id": checking, "start_date": "2024-01-01", "end_date": "2026-11-20"})
    assert r["truncated"] is False and "notice_truncated" not in r


def test_fr10_teller_range_trimmed_with_notice(pipeline, db, checking):
    r = pipeline.handle("search_transactions", token("teller"), {"account_id": checking, "start_date": "2026-01-01", "end_date": "2026-11-20"})
    # Nov 20, 2026 minus 90 days = Aug 22, 2026 (counted by hand: 20 + 31 + 30 + 9).
    assert "Aug 22, 2026" in r["notice"]
    assert all(t["tran_dt"] >= "2026-08-22" for t in r["transactions"])
    assert audit_rows(db)[-1]["reason_code"] == "OUTSIDE_ROLE_WINDOW"


def test_fr10_advisor_sees_full_range(pipeline, checking):
    r = pipeline.handle("search_transactions", token("advisor"), {"account_id": checking, "start_date": "2026-01-01", "end_date": "2026-08-21", "min_amount": "500"})
    assert "notice" not in r
    assert r["count"] >= 1  # history before the teller cut-off exists, and advisors see it


def test_fr10_range_entirely_old_returns_empty_with_notice(pipeline, checking):
    r = pipeline.handle("search_transactions", token("teller"), {"account_id": checking, "start_date": "2026-01-01", "end_date": "2026-03-31"})
    assert r["count"] == 0 and "notice" in r


# --- FR-4: two-step flag ---------------------------------------------------------

def _a_transaction(db):
    return one(db, "SELECT tran_id FROM transactions ORDER BY tran_id LIMIT 1")[0]


def test_fr4_flag_needs_confirmation(pipeline, db):
    tid = _a_transaction(db)
    step1 = pipeline.handle("flag_transaction_for_review", token("teller"), {"transaction_id": tid, "reason": "customer doesn't recognise it"})
    assert step1["status"] == "pending_confirmation"
    assert one(db, "SELECT status FROM transaction_flags WHERE flag_id = %s", step1["flag_id"])[0] == "pending_confirmation"
    step2 = pipeline.handle("flag_transaction_for_review", token("teller"), {"transaction_id": tid, "reason": "confirmed by teller", "confirm_flag_id": step1["flag_id"]})
    assert step2["status"] == "confirmed"


def test_fr4_expired_flag_cannot_be_confirmed(db):
    tid = _a_transaction(db)
    o1 = RequestPipeline(connection=fixed_connection(db), clock=lambda: CLOCK)
    step1 = o1.handle("flag_transaction_for_review", token("teller"), {"transaction_id": tid, "reason": "not mine"})
    later = CLOCK + timedelta(minutes=5)  # expiry is exclusive: at exactly 5 minutes it's gone
    o2 = RequestPipeline(connection=fixed_connection(db), clock=lambda: later)
    step2 = o2.handle("flag_transaction_for_review", issue_token("u-teller-01", "teller", now=later),
                      {"transaction_id": tid, "reason": "too late", "confirm_flag_id": step1["flag_id"]})
    assert step2["status"] == "not_confirmed"
    assert one(db, "SELECT status FROM transaction_flags WHERE flag_id = %s", step1["flag_id"])[0] == "expired"


def test_fr4_someone_else_cannot_confirm_my_flag(pipeline, db):
    tid = _a_transaction(db)
    step1 = pipeline.handle("flag_transaction_for_review", token("teller", who="u-teller-01"), {"transaction_id": tid, "reason": "not mine"})
    step2 = pipeline.handle("flag_transaction_for_review", token("teller", who="u-teller-99"),
                        {"transaction_id": tid, "reason": "hijack", "confirm_flag_id": step1["flag_id"]})
    assert step2["status"] == "not_confirmed"


def test_fr4_agent_flag_is_owned_by_the_person(pipeline, db):
    tid = _a_transaction(db)
    t = token("teller", who="agent-assist-7", acting_for="u-teller-01")
    step1 = pipeline.handle("flag_transaction_for_review", t, {"transaction_id": tid, "reason": "customer disputes"})
    assert one(db, "SELECT requested_by FROM transaction_flags WHERE flag_id = %s", step1["flag_id"])[0] == "u-teller-01"
