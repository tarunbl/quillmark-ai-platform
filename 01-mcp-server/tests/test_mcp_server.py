"""Tests for mcp_server.py: the tool list and descriptions (FR-9), and that every
tool goes through the pipeline."""

import asyncio

import pytest

from quillmark_mcp import mcp_server
from quillmark_mcp.permissions import TOOL_SCOPES


def _tools():
    return {t.name: t for t in asyncio.run(mcp_server.server.list_tools())}


def test_tool_list_matches_the_scope_table():
    # A tool without a scope would be denied by permissions.py; a scope without a
    # tool is dead config. The two lists must be identical.
    assert set(_tools()) == set(TOOL_SCOPES)


def test_fr9_descriptions_define_payment_and_untrusted_text():
    d = _tools()["search_transactions"].description
    assert "PAID OFF" in d and "untrusted" in d


def test_fr9_flag_description_requires_human_confirmation():
    d = _tools()["flag_transaction_for_review"].description
    assert "TWO calls" in d and "Never confirm on your own" in d


def test_fr9_balance_meaning_explained():
    d = _tools()["get_account_summary"].description
    assert "OWES" in d and "HOLDS" in d


def test_min_amount_is_a_string_not_a_float():
    # JSON numbers become Python floats; money must stay exact (Decimal from a string).
    schema = _tools()["search_transactions"].input_schema["properties"]["min_amount"]
    assert "number" not in str(schema)


def test_every_tool_goes_through_the_pipeline_instance(monkeypatch):
    calls = []

    class FakePipeline:
        def handle(self, tool, token, args):
            calls.append((tool, args))
            return {"ok": True}

    monkeypatch.setattr(mcp_server, "_pipeline", lambda: FakePipeline())
    monkeypatch.setattr(mcp_server, "_token", lambda: "tok")
    mcp_server.get_customer_profile("C-0000000001")
    mcp_server.search_transactions("A-0000000001", "2026-10-01", "2026-10-31")
    assert calls == [
        ("get_customer_profile", {"customer_id": "C-0000000001"}),
        ("search_transactions", {"account_id": "A-0000000001", "start_date": "2026-10-01", "end_date": "2026-10-31"}),
    ]  # optional arguments left out, not sent as None


def test_dev_mode_must_be_switched_on(monkeypatch):
    monkeypatch.delenv("QUILLMARK_DEV_MODE", raising=False)
    with pytest.raises(RuntimeError):
        mcp_server._token()
