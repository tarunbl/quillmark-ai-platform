"""The confirmation guard (CA-4): a flag is confirmed only after a human types yes."""

import asyncio

from quillmark_chat.guard import FLAG_TOOL, ConfirmationGuard


class FakeServer:
    def __init__(self):
        self.calls = []

    async def call(self, name, args):
        self.calls.append((name, dict(args)))
        if name == FLAG_TOOL and "confirm_flag_id" not in args:
            return {"flag_id": "F-" + "a" * 32, "transaction_id": args["transaction_id"], "status": "pending_confirmation"}
        if name == FLAG_TOOL:
            return {"flag_id": args["confirm_flag_id"], "status": "confirmed"}
        return {"ok": True}


def setup(answer):
    server, questions = FakeServer(), []

    def ask(q):
        questions.append(q)
        return answer

    return server, questions, ConfirmationGuard(server.call, ask)


def go(coro):
    return asyncio.run(coro)


CREATE = {"transaction_id": "T-0000001610", "reason": "customer doesn't recognise it"}
CONFIRM = {**CREATE, "confirm_flag_id": "F-" + "a" * 32}


def test_ca4_reads_pass_straight_through():
    server, questions, guard = setup(answer=False)
    assert go(guard.call("get_account_summary", {"account_id": "A-0000000069"})) == {"ok": True}
    assert questions == []


def test_ca4_creating_a_flag_needs_no_confirmation():
    server, questions, guard = setup(answer=False)
    assert go(guard.call(FLAG_TOOL, CREATE))["status"] == "pending_confirmation"
    assert questions == []


def test_ca4_confirm_after_yes_reaches_the_server():
    server, questions, guard = setup(answer=True)
    go(guard.call(FLAG_TOOL, CREATE))
    assert go(guard.call(FLAG_TOOL, CONFIRM))["status"] == "confirmed"
    assert "T-0000001610" in questions[0] and "recognise" in questions[0]
    assert server.calls[-1][1]["confirm_flag_id"] == CONFIRM["confirm_flag_id"]


def test_ca4_confirm_after_no_never_reaches_the_server():
    server, questions, guard = setup(answer=False)
    go(guard.call(FLAG_TOOL, CREATE))
    r = go(guard.call(FLAG_TOOL, CONFIRM))
    assert r["status"] == "not_confirmed_by_staff"
    assert len(server.calls) == 1  # only the create; the confirm was stopped here


def test_ca4_unknown_flag_id_is_refused_without_asking():
    # e.g. a flag_id the model invented, or one planted in a transaction description
    server, questions, guard = setup(answer=True)
    r = go(guard.call(FLAG_TOOL, CONFIRM))
    assert r["status"] == "not_confirmed" and questions == [] and server.calls == []


def test_ca4_a_flag_can_only_be_confirmed_once():
    server, questions, guard = setup(answer=True)
    go(guard.call(FLAG_TOOL, CREATE))
    go(guard.call(FLAG_TOOL, CONFIRM))
    again = go(guard.call(FLAG_TOOL, CONFIRM))
    assert again["status"] == "not_confirmed" and len(questions) == 1
