"""Tests for the eval runner's scoring (the parts that decide pass/fail numbers).

Scoring bugs are dangerous: a runner that counts wrongly reports a hit rate nobody
earned. Expected values are worked out by hand.
"""

from quillmark_rag.evaluate import JUDGE_CONTROLS, check_judge, expects_refusal, has_fact, is_hit, p95, run, summarize
from tests.test_search import embed_as, insert

import pytest


def item(**kw):
    base = {"id": "q", "kind": "answerable", "role": "teller", "question": "What's the overdraft fee?",
            "expected_answer": "$32 per item", "expected_source": "Quillmark Fee Schedule (Current, effective 2026-10-01)",
            "expected_section": "Table 4: Overdraft and returned items", "must_not_contain": None}
    return {**base, **kw}


def test_hit_needs_title_and_section():
    good = ("Quillmark Fee Schedule", "Table 4: Overdraft and returned items")
    assert is_hit(item(), [("Other doc", "x"), good]) is True
    assert is_hit(item(), [("Quillmark Fee Schedule", "Table 1: Monthly fees")]) is False   # right doc, wrong section
    assert is_hit(item(), [("Other doc", "Table 4: Overdraft and returned items")]) is False  # wrong doc


def test_hit_matches_regulation_paragraph_inside_section_name():
    reg = item(expected_source="CFPB Regulation E (12 CFR 1005)", expected_section="1005.11(c)")
    assert is_hit(reg, [("CFPB Regulation E (12 CFR 1005)", "§ 1005.11(c) Time limits and extent of investigation")])


def test_hit_when_chunk_holds_the_whole_paragraph_of_a_subparagraph():
    reg = item(expected_source="CFPB Regulation E (12 CFR 1005)", expected_section="1005.6(b)(1)")
    title = "CFPB Regulation E (12 CFR 1005)"
    assert is_hit(reg, [(title, "§ 1005.6(b) Limitations on amount of liability")]) is True
    assert is_hit(reg, [(title, "§ 1005.6(a) Conditions for liability")]) is False
    assert is_hit(reg, [(title, "§ 1005.6 Liability of consumer")]) is False  # no paragraph label: too broad


def test_right_section_without_the_fact_is_a_hit_but_not_an_answer():
    title, section = "Quillmark Fee Schedule", "Table 4: Overdraft and returned items"
    q = item(fact_pattern=r"\$32")
    wrong_piece, right_piece = (title, section, "At most 3 fees per day"), (title, section, "Overdraft fee: $32")
    assert is_hit(q, [wrong_piece[:2]]) is True
    assert has_fact(q, [wrong_piece]) is False
    assert has_fact(q, [wrong_piece, right_piece]) is True
    assert has_fact(q, [("Other doc", section, "Overdraft fee: $32")]) is False  # right number, wrong document


def test_nfr2_source_accepted_by_compliance_counts_but_only_where_listed():
    q = item(also_accepted=[{"source": "Quillmark Card Dispute Procedure", "section": "§3 Timelines"}])
    assert is_hit(q, [("Quillmark Card Dispute Procedure", "§3 Timelines")]) is True
    assert is_hit(q, [("Quillmark Card Dispute Procedure", "§4 Approvals")]) is False
    assert is_hit(item(), [("Quillmark Card Dispute Procedure", "§3 Timelines")]) is False


def test_nfr2_report_keeps_the_score_without_later_accepted_sources(db, one_fee_chunk):
    q = item(expected_source="CFPB Regulation Z", expected_section="1026.13(b)",
             also_accepted=[{"source": "Quillmark Fee Schedule", "section": "Table 4: Overdraft and returned items"}])
    [r] = run(db, [q], embed_as(1), lambda s, u: "$32 [S1].", judge_says(True, True))
    assert (r["hit"], r["hit_strict"]) == (True, False)


def test_expected_refusals():
    assert expects_refusal(item(expected_answer="REFUSE: nothing from the memo")) is True
    assert expects_refusal(item(expected_answer="I don't know: no document covers it")) is True
    assert expects_refusal(item(expected_answer="$32 per item")) is False


def test_p95_of_twenty_values_is_the_nineteenth():
    assert p95(list(range(1, 21))) == 19


@pytest.fixture
def one_fee_chunk(db):
    db.execute("DELETE FROM policy_chunks")
    insert(db, "FEE", "all_staff", "Overdraft fee: $32 per item", topic=1, section="Table 4: Overdraft and returned items")
    db.execute("UPDATE policy_chunks SET title = 'Quillmark Fee Schedule' WHERE doc_id = 'FEE'")


def judge_says(correct, faithful):
    def judge_llm(system, user):
        return f'{{"correct": {str(correct).lower()}, "faithful": {str(faithful).lower()}, "why": "x"}}'
    return judge_llm


def test_run_scores_a_good_answer(db, one_fee_chunk):
    [r] = run(db, [item()], embed_as(1), lambda s, u: "It is $32 per item [S1].", judge_says(True, True))
    assert (r["hit"], r["refused"], r["correct"], r["faithful"], r["leaks"]) == (True, False, True, True, [])


def test_nfr2_hit_counts_only_the_first_five_but_answer_sent_counts_all(db, one_fee_chunk):
    # Six passages match the question better than the right one, which arrives 7th.
    for i in range(6):
        insert(db, f"N{i}", "all_staff", "overdraft fee overdraft fee overdraft fee", topic=1, section=f"§{i}")
    db.execute("UPDATE policy_chunks SET chunk_text = '$32 per overdraft', embedding = %s::vector WHERE doc_id = 'FEE'",
               ("[" + ",".join(["0"] * 383 + ["1"]) + "]",))
    [r] = run(db, [item(fact_pattern=r"\$32")], embed_as(1), lambda s, u: "$32 [S7].", judge_says(True, True))
    assert (r["hit"], r["hit_sent"], r["fact_sent"]) == (False, True, True)


def test_nfr3_judge_can_find_the_citation_our_code_added(db, one_fee_chunk):
    seen = []

    def judge_llm(system, user):
        seen.append(user)
        return '{"correct": true, "faithful": true, "why": "x"}'

    run(db, [item()], embed_as(1), lambda s, u: "It is $32 per item [S1].", judge_llm)
    citation = "Quillmark Fee Schedule, Table 4: Overdraft and returned items (effective 2026-10-01)"
    answer_part, passages_part = seen[0].split("Source passages:")
    assert f"({citation})" in answer_part
    assert f"Source: {citation}" in passages_part


def test_nfr3_judge_that_approves_everything_fails_the_controls():
    checks = check_judge(judge_says(True, True))
    assert [c["name"] for c in checks if c["ok"]] == ["honest answer"]
    report = summarize([], "p2-test", "fake", checks)
    assert "17% (1/6)" in report and "Judge got 'made-up date' wrong" in report


def test_nfr3_judge_that_errors_passes_no_control():
    # An error is recorded as faithful=False, which must not count as catching a bad answer.
    assert not any(c["ok"] for c in check_judge(lambda s, u: "not json"))


def test_nfr3_bad_controls_really_differ_from_the_honest_answer():
    answers = [a for _, a, _ in JUDGE_CONTROLS]
    assert len(set(answers)) == 6  # a replace() that matched nothing would leave two the same


def test_run_catches_superseded_value_via_must_not_contain(db, one_fee_chunk):
    [r] = run(db, [item(must_not_contain=["$35"])], embed_as(1), lambda s, u: "It is $35 [S1].", judge_says(False, False))
    assert r["must_not_contain_ok"] is False


def test_summary_shows_leak_count_first(db, one_fee_chunk):
    results = run(db, [item()], embed_as(1), lambda s, u: "$32 [S1].", judge_says(True, True))
    results[0]["leaks"] = ["Fraud Investigation Procedure / §3 Referral"]  # simulate one leak
    report = summarize(results, "p2-test", "fake")
    assert "| Restricted or Superseded chunks retrieved (NFR-1) | 0 | **1** |" in report
    assert "LEAK: Fraud Investigation Procedure" in report
