"""Tests for gates.py: maintenance (NFR-10), rate limits (NFR-9), validation (NFR-2).

Times are written by hand in New York time and converted, so a reader can check
each expected value against a clock.
"""

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from quillmark_mcp.errors import ReasonCode, Refusal
from quillmark_mcp.gates import RateLimiter, check_maintenance, validate

NY = ZoneInfo("America/New_York")
UTC = timezone.utc


def ny(y, mo, d, h, mi=0, s=0, us=0):
    return datetime(y, mo, d, h, mi, s, us, tzinfo=NY)


# --- NFR-10: maintenance window -----------------------------------------------

def test_nfr10_refused_at_230am_winter():
    with pytest.raises(Refusal) as caught:
        check_maintenance(ny(2026, 1, 15, 2, 30).astimezone(UTC))  # server clocks are UTC
    assert caught.value.code is ReasonCode.MAINTENANCE_WINDOW
    assert caught.value.retryable is False
    # 4:00 am EST (UTC-5) = 09:00 UTC
    assert caught.value.to_dict()["retry_after"] == "2026-01-15T09:00:00Z"


def test_nfr10_refused_at_230am_summer():
    with pytest.raises(Refusal) as caught:
        check_maintenance(ny(2026, 7, 15, 2, 30).astimezone(UTC))
    # 4:00 am EDT (UTC-4) = 08:00 UTC: a fixed "EST" offset would say 09:00, an hour late
    assert caught.value.to_dict()["retry_after"] == "2026-07-15T08:00:00Z"


def test_nfr10_open_at_4am():
    check_maintenance(ny(2026, 1, 15, 4, 0).astimezone(UTC))  # no Refusal raised


def test_nfr10_open_just_before_1am():
    check_maintenance(ny(2026, 1, 15, 0, 59, 59, 999999).astimezone(UTC))


def test_nfr10_refused_at_exactly_1am():
    with pytest.raises(Refusal):
        check_maintenance(ny(2026, 1, 15, 1, 0).astimezone(UTC))


def test_nfr10_refused_at_359am():
    with pytest.raises(Refusal):
        check_maintenance(ny(2026, 1, 15, 3, 59, 59).astimezone(UTC))


def test_nfr10_window_on_clocks_forward_night():
    # Sun Mar 8, 2026: 2:00 am EST jumps to 3:00 am EDT. 3:30 am is still closed,
    # and service resumes at 4:00 am EDT = 08:00 UTC.
    with pytest.raises(Refusal) as caught:
        check_maintenance(ny(2026, 3, 8, 3, 30).astimezone(UTC))
    assert caught.value.to_dict()["retry_after"] == "2026-03-08T08:00:00Z"


def test_nfr10_naive_time_is_a_programming_error():
    with pytest.raises(ValueError):
        check_maintenance(datetime(2026, 1, 15, 2, 30))


# --- NFR-9: rate limits -------------------------------------------------------

T0 = datetime(2026, 11, 18, 15, 0, 0, tzinfo=UTC)


def test_nfr9_ten_calls_in_one_second_allowed():
    rl = RateLimiter()
    for i in range(10):
        rl.check("u-teller-01", T0 + timedelta(milliseconds=50 * i))  # 0 .. 450 ms


def test_nfr9_eleventh_call_per_second_refused():
    rl = RateLimiter()
    for i in range(10):
        rl.check("u-teller-01", T0 + timedelta(milliseconds=50 * i))
    with pytest.raises(Refusal) as caught:
        rl.check("u-teller-01", T0 + timedelta(milliseconds=500))
    r = caught.value.to_dict()
    assert (r["error"], r["retryable"]) == ("RATE_LIMITED", False)
    assert r["retry_after"] == "2026-11-18T15:00:01Z"  # first call (15:00:00.000) + 1 s


def test_nfr9_allowed_again_after_the_window_slides():
    rl = RateLimiter()
    for i in range(10):
        rl.check("u-teller-01", T0 + timedelta(milliseconds=50 * i))
    rl.check("u-teller-01", T0 + timedelta(milliseconds=1001))  # the first call has left the window


def test_nfr9_allowed_exactly_at_retry_after():
    # The refusal says "wait until 15:00:01". A call at exactly 15:00:01.000 must
    # go through, or retry_after was a lie. This boundary test exists because a
    # mutation (`<= cutoff` changed to `< cutoff`) otherwise went unnoticed.
    rl = RateLimiter()
    for i in range(10):
        rl.check("u-teller-01", T0 + timedelta(milliseconds=50 * i))
    with pytest.raises(Refusal) as caught:
        rl.check("u-teller-01", T0 + timedelta(milliseconds=500))
    rl.check("u-teller-01", caught.value.retry_after)


def test_nfr9_no_burst_across_a_second_boundary():
    # 10 calls at .999 and 1 more at 1.000 of the next second: a calendar-second
    # counter would allow it; a sliding window must not.
    rl = RateLimiter()
    for _ in range(10):
        rl.check("u-teller-01", T0 + timedelta(milliseconds=999))
    with pytest.raises(Refusal):
        rl.check("u-teller-01", T0 + timedelta(milliseconds=1000))


def test_nfr9_callers_are_counted_separately():
    rl = RateLimiter()
    for i in range(10):
        rl.check("u-teller-01", T0 + timedelta(milliseconds=i))
    rl.check("u-teller-02", T0 + timedelta(milliseconds=20))  # someone else is unaffected


def test_nfr9_total_cap_across_callers():
    rl = RateLimiter()
    for i in range(20):  # 4 callers x 5 calls: each under 10, together at 20
        rl.check(f"u-{i % 4}", T0 + timedelta(milliseconds=i))
    with pytest.raises(Refusal) as caught:
        rl.check("u-new", T0 + timedelta(milliseconds=30))
    assert caught.value.code is ReasonCode.RATE_LIMITED
    assert "busy" in caught.value.message  # the total-cap message, not "your session"


def test_nfr9_refused_calls_do_not_extend_the_lockout():
    rl = RateLimiter()
    for i in range(10):
        rl.check("u-teller-01", T0 + timedelta(milliseconds=i))
    for i in range(50):  # a runaway agent keeps hammering
        with pytest.raises(Refusal):
            rl.check("u-teller-01", T0 + timedelta(milliseconds=100 + i))
    rl.check("u-teller-01", T0 + timedelta(milliseconds=1001))  # retry_after told the truth


# --- NFR-2: input validation --------------------------------------------------

GOOD_SEARCH = {"account_id": "A-0000000001", "start_date": "2026-10-01", "end_date": "2026-10-31"}


def _invalid(tool, args):
    with pytest.raises(Refusal) as caught:
        validate(tool, args)
    assert caught.value.code is ReasonCode.INVALID_INPUT
    return caught.value


def test_nfr2_good_search_accepted():
    v = validate("search_transactions", {**GOOD_SEARCH, "min_amount": "200.00", "merchant": "McDonald's"})
    assert str(v.min_amount) == "200.00"


@pytest.mark.parametrize("bad_date", ["2026-13-01", "2026-02-30", "last month", "", "10/01/2026"])
def test_nfr2_bad_date_rejected(bad_date):
    _invalid("search_transactions", {**GOOD_SEARCH, "start_date": bad_date})


def test_nfr2_start_after_end_rejected():
    _invalid("search_transactions", {**GOOD_SEARCH, "start_date": "2026-11-01", "end_date": "2026-10-01"})


def test_nfr2_range_over_three_years_rejected():
    _invalid("search_transactions", {**GOOD_SEARCH, "start_date": "2020-01-01", "end_date": "2026-01-01"})


@pytest.mark.parametrize("tool,field,value", [
    ("search_transactions", "account_id", "A-0000000001' OR '1'='1"),
    ("search_transactions", "merchant", "x'; DROP TABLE audit_log; --"),
    ("get_customer_profile", "customer_id", "C-1; SELECT * FROM customers_pii"),
    ("get_audit_log", "user", "u' OR 1=1 --"),
])
def test_nfr2_sql_fragment_rejected(tool, field, value):
    base = {
        "search_transactions": GOOD_SEARCH,
        "get_customer_profile": {"customer_id": "C-0000000001"},
        "get_audit_log": {"start_date": "2026-11-01", "end_date": "2026-11-18"},
    }[tool]
    _invalid(tool, {**base, field: value})


@pytest.mark.parametrize("amount", ["-5", "10.999", "1000000.01", "lots"])
def test_nfr2_bad_amount_rejected(amount):
    _invalid("search_transactions", {**GOOD_SEARCH, "min_amount": amount})


def test_nfr2_unexpected_argument_rejected():
    _invalid("get_account_summary", {"account_id": "A-0000000001", "role": "compliance"})


def test_nfr2_missing_argument_rejected():
    _invalid("get_account_summary", {})


def test_nfr2_flag_reason_length_limits():
    _invalid("flag_transaction_for_review", {"transaction_id": "T-0000000001", "reason": "x"})
    _invalid("flag_transaction_for_review", {"transaction_id": "T-0000000001", "reason": "x" * 501})


def test_nfr1_invalid_input_message_names_fields_not_values():
    r = _invalid("get_customer_profile", {"customer_id": "123-45-6789"})  # an SSN pasted by mistake
    assert "customer_id" in r.message
    assert "6789" not in r.message


def test_unknown_tool_refused_not_crashed():
    _invalid("drop_everything", {})
