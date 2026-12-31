"""The agent loop: one staff message in, one answer out, with tool calls in between (CA-1, CA-3).

Where it fits: cli.py calls run_turn() for every message the staff member types.
This is the orchestrator's core: it asks the model, runs the tools the model asks
for (through the confirmation guard and the MCP server), feeds the results back,
and repeats until the model answers in plain text, or the round limit is hit.

Contract: tests/test_loop.py.
"""

import json
from dataclasses import dataclass

MAX_ROUNDS = 6  # tool rounds per staff message; stops runaway loops (decisions.md 2026-11-22)
LIMIT_MESSAGE = "I couldn't finish this in 6 steps, so I stopped. Try a narrower question."


@dataclass
class TurnResult:
    text: str          # what the staff member sees
    tool_rounds: int   # how many rounds of tool calls ran
    hit_limit: bool    # True if the round limit stopped the turn


async def run_turn(history: list[dict], user_text: str, llm, call_tool) -> TurnResult:
    """Answer one staff message.

    history:   the conversation so far, in the model API's message format. Updated IN
               PLACE, so the next turn remembers this one.
    llm:       has `await llm.ask(messages)`, returning a reply with `.stop_reason`
               ("tool_use" or something else) and `.content` (a list of blocks; each
               has `.type`: "text" blocks have `.text`, "tool_use" blocks have
               `.id`, `.name`, `.input`).
    call_tool: `await call_tool(name, args)` returns a dict (the guard -> MCP server).
    """
    # The LLM is stateless; the history list is its only memory, so we resend all of it on every call.
    history.append({"role": "user", "content": user_text})

    for rounds in range(MAX_ROUNDS + 1):
        reply = await llm.ask(history)
        history.append({"role": "assistant", "content": reply.content})

        # No tool requested: this is the answer.
        if reply.stop_reason != "tool_use":
            text = "\n".join(
                block.text for block in reply.content if block.type == "text"
            )
            return TurnResult(text=text, tool_rounds=rounds, hit_limit=False)

        # Every tool_use must be answered in the next message, or the model API rejects
        # the history on the next turn. So at the round limit we still send a result: an error.
        tool_results = []
        for block in reply.content:
            if block.type != "tool_use":
                continue

            if rounds == MAX_ROUNDS:
                result = {
                    "error": "ROUND_LIMIT",
                    "message": "Stopped: too many steps.",
                }
            else:
                result = await call_tool(block.name, block.input)

            tool_results.append({
                "type": "tool_result",
                "tool_use_id": block.id,
                "content": json.dumps(result),
            })

        history.append({"role": "user", "content": tool_results})

        if rounds == MAX_ROUNDS:
            return TurnResult(text=LIMIT_MESSAGE, tool_rounds=MAX_ROUNDS, hit_limit=True)
