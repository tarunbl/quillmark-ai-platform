"""Model calls: turns MCP tools into the model's tool format and asks the model.

Where it fits: loop.py calls `ask(messages)` once per round. Everything about
the model provider lives here, so the loop can be tested with a fake.

Key concept: the tool descriptions written in the server (mcp_server.py) are
passed through unchanged. They are the model's only knowledge of the tools,
which is why they work as prompts.
"""

import os
from dataclasses import dataclass, field
from datetime import date

import anthropic

MODEL = os.environ.get("QUILLMARK_CHAT_MODEL", "claude-haiku-5-5")  # cheap and fast for practice
MAX_TOKENS = 1024  # per reply; answers to staff are short

# USD per million tokens, for the running cost shown to the user. Set to your
# model's current price list; used only for the estimate, never for limits.
PRICE_IN, PRICE_OUT = float(os.environ.get("QUILLMARK_PRICE_IN", "1.0")), float(os.environ.get("QUILLMARK_PRICE_OUT", "5.0"))


def to_model_tools(mcp_tools) -> list[dict]:
    """MCP tool definitions -> the model API's `tools` list (name, description, schema)."""
    return [
        {"name": t.name, "description": t.description or "", "input_schema": t.input_schema}
        for t in mcp_tools
    ]


def system_prompt(server_instructions: str, staff_description: str, today: date) -> str:
    # The model doesn't know today's date; "last month" depends on it.
    return (
        f"{server_instructions}\n"
        f"Today is {today:%A, %B %d, %Y}. You are helping: {staff_description}.\n"
        "Keep answers short and factual. Use plain dollar amounts and dates."
    )


@dataclass
class Usage:
    """Running token count for the session, shown after each answer."""

    input_tokens: int = 0
    output_tokens: int = 0
    calls: int = 0

    @property
    def cost_usd(self) -> float:
        return (self.input_tokens * PRICE_IN + self.output_tokens * PRICE_OUT) / 1_000_000


@dataclass
class Llm:
    """A thin wrapper so the loop only sees `await llm.ask(messages)`."""

    tools: list[dict]
    system: str
    usage: Usage = field(default_factory=Usage)
    client: anthropic.AsyncAnthropic = field(default_factory=anthropic.AsyncAnthropic)

    async def ask(self, messages: list[dict]):
        """One model call. Returns the API response (stop_reason + content blocks)."""
        reply = await self.client.messages.create(
            model=MODEL, max_tokens=MAX_TOKENS, system=self.system, tools=self.tools, messages=messages,
        )
        self.usage.calls += 1
        self.usage.input_tokens += reply.usage.input_tokens
        self.usage.output_tokens += reply.usage.output_tokens
        return reply
