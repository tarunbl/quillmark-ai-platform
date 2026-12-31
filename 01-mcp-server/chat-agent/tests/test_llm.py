"""Model-side helpers: tool conversion and the system prompt."""

from datetime import date
from types import SimpleNamespace as NS

from quillmark_chat.llm import Usage, system_prompt, to_model_tools


def test_mcp_tools_pass_through_unchanged():
    schema = {"type": "object", "properties": {"account_id": {"type": "string"}}, "required": ["account_id"]}
    tools = to_model_tools([NS(name="get_account_summary", description="Balance...", input_schema=schema)])
    assert tools == [{"name": "get_account_summary", "description": "Balance...", "input_schema": schema}]


def test_system_prompt_gives_the_model_todays_date():
    p = system_prompt("Server rules.", "Teller, Main Street branch", date(2026, 11, 22))
    assert "Sunday, November 22, 2026" in p and "Server rules." in p and "Teller" in p


def test_usage_cost_estimate():
    u = Usage(input_tokens=1_000_000, output_tokens=200_000)
    assert round(u.cost_usd, 2) == round(1.0 + 0.2 * 5.0, 2)  # default prices: $1 in, $5 out per million
