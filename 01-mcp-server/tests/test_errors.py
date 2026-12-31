"""Tests for errors.py: the shared refusal format (design §5.2).

Expected values are written by hand, not computed with the code under test.
"""

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest

from quillmark_mcp.errors import Refusal, ReasonCode, utc_iso


def test_nfr9_rate_limited_is_not_retryable():
    assert Refusal(ReasonCode.RATE_LIMITED, "slow down").retryable is False


def test_nfr10_maintenance_is_not_retryable():
    assert Refusal(ReasonCode.MAINTENANCE_WINDOW, "offline").retryable is False


def test_nfr5_unavailable_is_retryable():
    assert Refusal(ReasonCode.UNAVAILABLE, "database busy").retryable is True


@pytest.mark.parametrize("code", [
    ReasonCode.UNAUTHENTICATED, ReasonCode.NOT_PERMITTED, ReasonCode.INVALID_INPUT,
])
def test_other_codes_are_not_retryable(code):
    assert Refusal(code, "no").retryable is False


def test_refusal_retry_after_is_utc_iso():
    # 9:15:03 pm in New York in November (EST, UTC-5) is 2:15:03 am UTC next day.
    ny = datetime(2026, 11, 18, 21, 15, 3, tzinfo=ZoneInfo("America/New_York"))
    assert Refusal(ReasonCode.RATE_LIMITED, "x", retry_after=ny).to_dict()["retry_after"] == "2026-11-19T02:15:03Z"


def test_refusal_to_dict_has_exactly_the_four_fields():
    d = Refusal(ReasonCode.NOT_PERMITTED, "You don't have access to this tool.").to_dict()
    assert d == {
        "error": "NOT_PERMITTED",
        "message": "You don't have access to this tool.",
        "retryable": False,
        "retry_after": None,
    }


def test_refusal_rejects_a_plain_string_code():
    with pytest.raises(TypeError):
        Refusal("RATE_LIMITTED", "typo")  # misspelled on purpose


def test_refusal_rejects_naive_retry_after():
    with pytest.raises(ValueError):
        Refusal(ReasonCode.RATE_LIMITED, "x", retry_after=datetime(2026, 11, 18, 21, 0))


def test_utc_iso_drops_microseconds():
    assert utc_iso(datetime(2026, 1, 2, 3, 4, 5, 999999, tzinfo=timezone.utc)) == "2026-01-02T03:04:05Z"
