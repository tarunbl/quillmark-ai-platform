"""The terminal chat: sign in, then talk to the bank's agent.

Run (from 01-mcp-server/chat-agent, Docker running, .env with ANTHROPIC_API_KEY
and QUILLMARK_JWT_SECRET):
    uv run quillmark-chat

Commands: /quit to leave, /usage for the session's token count and cost.
"""

import asyncio
from datetime import datetime
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

from quillmark_chat.guard import ConfirmationGuard
from quillmark_chat.llm import Llm, system_prompt, to_model_tools
from quillmark_chat.loop import run_turn
from quillmark_chat.mcp_link import McpLink
from quillmark_chat.staff import STAFF, StaffMember


def sign_in() -> StaffMember:
    print("Quillmark Bank · staff assistant (development sign-in)\n")
    for i, s in enumerate(STAFF, 1):
        print(f"  {i}. {s.user_id:<16} {s.description}")
    while True:
        choice = input("\nSign in as (number): ").strip()
        if choice.isdigit() and 1 <= int(choice) <= len(STAFF):
            return STAFF[int(choice) - 1]
        print("Pick one of the numbers above.")


def ask_human(question: str) -> bool:
    # Only an explicit "yes" or "y" counts. Anything else, including Enter, is no.
    return input(f"\n  ⚠ {question}\n  Type yes to confirm: ").strip().lower() in ("yes", "y")


async def chat(staff: StaffMember) -> None:
    async with McpLink(staff) as link:
        today = datetime.now(ZoneInfo("America/New_York")).date()  # the bank's day
        llm = Llm(tools=to_model_tools(link.tools), system=system_prompt(link.instructions, staff.description, today))
        guard = ConfirmationGuard(link.call, ask_human)
        history: list[dict] = []  # the conversation, kept in memory only; never written to disk
        print(f"\nSigned in as {staff.user_id} ({staff.role}). {len(link.tools)} tools available. /quit to leave.\n")
        while True:
            text = input("you › ").strip()
            if not text:
                continue
            if text == "/quit":
                break
            if text == "/usage":
                u = llm.usage
                print(f"  {u.calls} model calls · {u.input_tokens:,} in / {u.output_tokens:,} out tokens · ~${u.cost_usd:.4f}\n")
                continue
            result = await run_turn(history, text, llm, guard.call)
            print(f"\nagent › {result.text}\n")


def main() -> None:
    load_dotenv()  # ANTHROPIC_API_KEY, QUILLMARK_JWT_SECRET from chat-agent/.env
    try:
        asyncio.run(chat(sign_in()))
    except (KeyboardInterrupt, EOFError):
        print("\nSigned out.")
