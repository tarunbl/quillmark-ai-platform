"""Tests for ask(): guard → search → answer → trace (design §5 flows 1–3, FR-8).

Uses the real Search (so these need search.py), a fake
model and a list as the tracer.
"""

import json

import pytest

from quillmark_rag.guard import REFUSAL_MESSAGE
from quillmark_rag.service import ask
from quillmark_rag.trace import WITHHELD, write_trace
from tests.test_search import embed_as, insert


@pytest.fixture(autouse=True)
def empty_table(db):
    db.execute("DELETE FROM policy_chunks")  # rolled back after the test


def fake_model(reply):
    calls = []

    def complete(system, user):
        calls.append(user)
        return reply

    complete.calls = calls
    return complete


def test_flow3_guard_refusal_searches_nothing_and_never_logs_the_question(db):
    traces, model = [], fake_model("should not be called")
    result = ask(db, "Customer C-0000000038 asks about the overdraft fee", "teller",
                 embed_as(1), model, tracer=traces.append)
    assert (result["answer"], result["refused"], result["reason"]) == (REFUSAL_MESSAGE, True, "guard_refused")
    assert model.calls == []
    assert traces[0]["question"] == WITHHELD
    assert "C-0000000038" not in json.dumps(traces)


def test_flow1_answer_with_citation_and_full_trace(db):
    cid = insert(db, "FEE", "all_staff", "Overdraft fee: $32 per item", topic=1, section="Table 4: Overdraft")
    traces = []
    result = ask(db, "What's the overdraft fee?", "teller", embed_as(1),
                 fake_model("The overdraft fee is $32 per item [S1]."), tracer=traces.append)
    assert result["refused"] is False
    assert result["sources"] == ["Title FEE, Table 4: Overdraft (effective 2026-10-01)"]
    t = traces[0]
    assert t["outcome"] == "answered" and t["cited_chunk_ids"] == [cid]
    assert [r["chunk_id"] for r in t["retrieved"]] == [cid]
    assert set(t["latency_ms"]) == {"search", "answer", "total"}
    assert t["prompt_version"] == "p2-answer-v1"


def test_flow2_teller_restricted_question_gets_plain_dont_know(db):
    insert(db, "MEMO", "compliance", "Q3 complaint trends findings", topic=1)
    traces, model = [], fake_model("should not be called")
    result = ask(db, "What did the Q3 complaint trends memo conclude?", "teller", embed_as(1), model,
                 tracer=traces.append)
    assert result["answer"] == "I don't know. Please ask Compliance."
    assert result["sources"] == [] and model.calls == []      # zero chunks → no model call
    assert traces[0]["retrieved"] == []


def test_fr8_trace_file_is_one_json_line_per_question(tmp_path):
    write_trace({"trace_id": "a"}, trace_dir=tmp_path)
    write_trace({"trace_id": "b"}, trace_dir=tmp_path)
    [path] = tmp_path.iterdir()
    lines = path.read_text().splitlines()
    assert [json.loads(line)["trace_id"] for line in lines] == ["a", "b"]
