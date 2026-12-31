"""The contract for loop.run_turn (CA-1, CA-3): what the agent loop must do.

A FakeLlm replays scripted model replies and FakeTools records every tool call,
so these tests need no API key, no money and no database.
"""

import asyncio
import json
from types import SimpleNamespace as NS

from quillmark_chat.loop import LIMIT_MESSAGE, MAX_ROUNDS, run_turn


def text(t):
    return NS(type="text", text=t)


def tool_use(id_, name, **inputs):
    return NS(type="tool_use", id=id_, name=name, input=inputs)


def reply(*blocks):
    stop = "tool_use" if any(b.type == "tool_use" for b in blocks) else "end_turn"
    return NS(stop_reason=stop, content=list(blocks))


class FakeLlm:
    def __init__(self, *replies, forever=None):
        self.replies = list(replies)
        self.forever = forever          # a reply to repeat once the script runs out
        self.seen = []                  # a copy of `messages` at every call

    async def ask(self, messages):
        self.seen.append(list(messages))
        return self.replies.pop(0) if self.replies else self.forever


class FakeTools:
    def __init__(self):
        self.calls = []

    async def call(self, name, args):
        self.calls.append((name, args))
        return {"tool": name, "ok": True}


def run(history, user_text, llm, tools):
    return asyncio.run(run_turn(history, user_text, llm, tools.call))


def assert_history_valid(history):
    """Every tool_use the model made is answered by a tool_result in the very next message."""
    for i, msg in enumerate(history):
        if msg["role"] != "assistant":
            continue
        ids = [b.id for b in msg["content"] if b.type == "tool_use"]
        if ids:
            answered = [r["tool_use_id"] for r in history[i + 1]["content"]]
            assert answered == ids


def test_ca3_answer_without_tools():
    llm, tools, history = FakeLlm(reply(text("Hello!"))), FakeTools(), []
    r = run(history, "hi", llm, tools)
    assert (r.text, r.tool_rounds, r.hit_limit) == ("Hello!", 0, False)
    assert tools.calls == []
    assert [m["role"] for m in history] == ["user", "assistant"]


def test_ca3_one_tool_round_then_answer():
    llm = FakeLlm(reply(tool_use("t1", "get_account_summary", account_id="A-0000000069")),
                  reply(text("She owes $120.00.")))
    tools, history = FakeTools(), []
    r = run(history, "balance?", llm, tools)
    assert tools.calls == [("get_account_summary", {"account_id": "A-0000000069"})]
    assert (r.text, r.tool_rounds) == ("She owes $120.00.", 1)
    tool_msg = history[2]
    assert tool_msg["role"] == "user"
    assert tool_msg["content"] == [{"type": "tool_result", "tool_use_id": "t1",
                                    "content": json.dumps({"tool": "get_account_summary", "ok": True})}]
    assert_history_valid(history)


def test_ca3_two_tools_in_one_reply_are_both_run_in_order():
    llm = FakeLlm(reply(tool_use("a", "get_customer_profile", customer_id="C-0000000038"),
                        tool_use("b", "get_account_summary", account_id="A-0000000069")),
                  reply(text("Done.")))
    tools, history = FakeTools(), []
    run(history, "q", llm, tools)
    assert [c[0] for c in tools.calls] == ["get_customer_profile", "get_account_summary"]
    assert [r["tool_use_id"] for r in history[2]["content"]] == ["a", "b"]  # ONE message, both results
    assert_history_valid(history)


def test_ca3_model_sees_tool_results_on_the_next_call():
    llm = FakeLlm(reply(tool_use("t1", "get_account_summary", account_id="A-0000000069")), reply(text("ok")))
    run([], "q", llm, FakeTools())
    second_call = llm.seen[1]
    assert second_call[-1]["content"][0]["tool_use_id"] == "t1"


def test_ca3_stops_after_max_rounds():
    llm = FakeLlm(forever=reply(tool_use("again", "search_transactions", account_id="A-0000000069")))
    tools, history = FakeTools(), []
    r = run(history, "loop forever", llm, tools)
    assert len(tools.calls) == MAX_ROUNDS            # 6 rounds of tools were run, no more
    assert len(llm.seen) == MAX_ROUNDS + 1           # the 7th reply asked for more and was refused
    assert (r.text, r.tool_rounds, r.hit_limit) == (LIMIT_MESSAGE, MAX_ROUNDS, True)
    assert_history_valid(history)                    # the unanswered 7th request still got a result


def test_ca1_history_carries_across_turns():
    llm = FakeLlm(reply(text("First answer.")), reply(text("Second answer.")))
    tools, history = FakeTools(), []
    run(history, "first question", llm, tools)
    run(history, "and a follow-up?", llm, tools)
    contents = [m["content"] for m in llm.seen[1] if m["role"] == "user"]
    assert contents == ["first question", "and a follow-up?"]  # the model remembers turn 1


def test_ca3_text_from_several_blocks_is_joined():
    llm = FakeLlm(reply(text("Two purchases."), text("Total $690.62.")))
    assert run([], "q", llm, FakeTools()).text == "Two purchases.\nTotal $690.62."

def test_ca3_answer_on_last_allowed_round():
    script = [reply(tool_use("t", "search_transactions", account_id="A-0000000069"))] * MAX_ROUNDS + [reply(text("Found it."))]

    llm = FakeLlm(*script)
    tools, history = FakeTools(), []
    r = run(history, "find the charge", llm, tools)
    assert len(tools.calls) == MAX_ROUNDS
    assert len(llm.seen) == MAX_ROUNDS + 1
    assert (r.text, r.tool_rounds, r.hit_limit) == ("Found it.", MAX_ROUNDS, False)
    assert_history_valid(history)