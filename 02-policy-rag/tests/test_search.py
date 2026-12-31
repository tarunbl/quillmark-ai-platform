"""Tests for Search (design §2 rows FR-3, FR-4). They check the access rules and the merge.

Each test inserts a few tiny chunks with hand-made vectors, so we control exactly
which chunk is "close in meaning" and which shares keywords. Expected results are
written by hand.
"""

from datetime import date

import pytest

from quillmark_rag.search import KEYWORD_SQL, ROLE_LEVELS, choose_passages, levels_for, merge_rankings, search

DIM = 384


def vec(topic: int) -> list[float]:
    """A unit vector pointing at one 'topic'. Same topic = identical meaning; different = unrelated."""
    v = [0.0] * DIM
    v[topic] = 1.0
    return v


def literal(v):
    return "[" + ",".join(str(x) for x in v) + "]"


def insert(db, doc_id, level, text, topic, status="Current", section="§1"):
    return db.execute(
        "INSERT INTO policy_chunks (doc_id, source, title, version, effective_date, section, chunk_index,"
        " chunk_text, embedding, access_level, status) VALUES (%s, 't.md', %s, '1', %s, %s, 0, %s, %s::vector, %s, %s)"
        " RETURNING chunk_id",
        (doc_id, f"Title {doc_id}", date(2026, 10, 1), section, text, literal(vec(topic)), level, status),
    ).fetchone()[0]


@pytest.fixture(autouse=True)
def empty_table(request):
    """Start each DB test from an empty policy_chunks, so a loaded corpus can't change results.

    The delete happens inside the test's transaction, which is rolled back afterwards:
    the real corpus is back the moment the test ends.
    """
    if "db" in request.fixturenames:
        request.getfixturevalue("db").execute("DELETE FROM policy_chunks")


def embed_as(topic):
    """A fake embedder that says every question means `topic`."""
    return lambda texts, kind: [vec(topic) for _ in texts]


# ---------- FR-4: role → levels ----------

def test_fr4_role_levels_are_exactly_as_designed():
    assert ROLE_LEVELS == {
        "teller": ["all_staff"],
        "advisor": ["all_staff", "advisor"],
        "compliance": ["all_staff", "advisor", "compliance"],
    }


@pytest.mark.parametrize("role", ["auditor", "", "Teller", "compliance ", "admin"])
def test_fr4_unknown_role_gets_no_levels(role):
    assert levels_for(role) == []


@pytest.mark.parametrize("role, expected", [
    ("teller", ["all_staff"]),
    ("advisor", ["all_staff", "advisor"]),
    ("compliance", ["all_staff", "advisor", "compliance"]),
])
def test_fr4_known_roles_get_their_levels(role, expected):
    assert levels_for(role) == expected


# ---------- FR-4: the filter inside the queries ----------

@pytest.fixture
def three_levels(db):
    """Three chunks about the same thing (same words, same meaning), one per level."""
    return {
        "all_staff": insert(db, "T-ALL", "all_staff", "overdraft fee rules", topic=1),
        "advisor": insert(db, "T-ADV", "advisor", "overdraft fee rules", topic=1),
        "compliance": insert(db, "T-CMP", "compliance", "overdraft fee rules", topic=1),
    }


@pytest.mark.parametrize("role, expected_docs", [
    ("teller", {"T-ALL"}),
    ("advisor", {"T-ALL", "T-ADV"}),
    ("compliance", {"T-ALL", "T-ADV", "T-CMP"}),
    ("auditor", set()),
])
def test_fr4_each_role_sees_only_its_levels(db, three_levels, role, expected_docs):
    found = {c.doc_id for c in search(db, "overdraft fee", role, embed_as(1))}
    assert found == expected_docs


def test_fr4_teller_blocked_on_both_search_paths(db):
    insert(db, "OK", "all_staff", "general account information", topic=9)
    insert(db, "CMP-KEYWORD", "compliance", "overdraft review findings", topic=50)  # keyword match only
    insert(db, "CMP-MEANING", "compliance", "unrelated wording entirely", topic=1)  # meaning match only
    found = {c.doc_id for c in search(db, "overdraft", "teller", embed_as(1))}
    assert found == {"OK"}


def test_fr4_restricted_near_matches_dont_starve_teller_results(db):
    # 60 compliance chunks sit right next to the question in vector space; the one
    # all_staff chunk is far away. The index must still hand the teller that one.
    for i in range(60):
        insert(db, f"CMP-{i}", "compliance", f"memo paragraph {i}", topic=1, section=f"§{i}")
    insert(db, "OK", "all_staff", "general account information", topic=2)
    found = [c.doc_id for c in search(db, "zzz", "teller", embed_as(1))]
    assert found == ["OK"]


def test_fr4_superseded_never_returned(db):
    insert(db, "FEE", "all_staff", "overdraft fee is $32", topic=1, status="Current", section="new")
    insert(db, "FEE-OLD", "all_staff", "overdraft fee is $35", topic=1, status="Superseded", section="old")
    found = {c.doc_id for c in search(db, "overdraft fee", "compliance", embed_as(1))}
    assert found == {"FEE"}


# ---------- FR-3: hybrid search ----------

def test_fr3_keyword_only_match_found(db):
    target = insert(db, "REG-E", "all_staff", "Regulation E error resolution", topic=200)  # far in meaning
    for i in range(8):
        insert(db, f"NEAR-{i}", "all_staff", f"filler text number {i}", topic=1, section=f"§{i}")
    ids = [c.chunk_id for c in search(db, "Regulation E", "teller", embed_as(1))]
    assert target in ids


def test_fr3_meaning_only_match_found(db):
    target = insert(db, "OD", "all_staff", "Overdraft fee: $32 per item", topic=7)
    insert(db, "OTHER", "all_staff", "account goes negative customer handbook", topic=99)
    ids = [c.chunk_id for c in search(db, "what happens when an account goes negative", "teller", embed_as(7))]
    assert target in ids


def test_fr3_merge_counts_both_lists_and_never_duplicates():
    # keyword ranks: 1→1st, 2→2nd, 3→3rd; vector ranks: 2→1st, 4→2nd.
    # scores: 2 = 1/62 + 1/61 (both lists), 1 = 1/61, 4 = 1/62, 3 = 1/63
    assert [cid for cid, _ in merge_rankings([1, 2, 3], [2, 4], top_k=10)] == [2, 1, 4, 3]


def test_fr3_each_searchs_best_two_always_get_in():
    # Both searches found 1-4; only meaning found 50 and 51 (its 1st and 2nd).
    # Plain merge: 1-4 each score about 2/64 = 0.031, and 50 only 1/61 = 0.016, so 50 loses.
    keyword, meaning = [1, 2, 3, 4], [50, 51, 1, 2, 3, 4]
    assert [cid for cid, _ in merge_rankings(keyword, meaning, top_k=4)] == [1, 2, 3, 4]
    assert [cid for cid, _ in choose_passages(keyword, meaning, top_k=4, reserved=2)] == [1, 2, 50, 51]


def test_fr3_reserved_places_work_for_keyword_too():
    keyword, meaning = [50, 51, 1, 2, 3, 4], [1, 2, 3, 4]
    assert [cid for cid, _ in choose_passages(keyword, meaning, top_k=4, reserved=2)] == [1, 2, 50, 51]


def test_fr3_reserved_passage_found_by_both_takes_one_place():
    # 1 and 2 are the top two of both lists, so a third place is free: 3 and 4 tie, lower id wins.
    assert [cid for cid, _ in choose_passages([1, 2, 3], [2, 1, 4], top_k=3, reserved=2)] == [1, 2, 3]


def keyword_ids(db, question):
    params = {"levels": ["all_staff"], "question": question, "candidates": 20}
    return [r[0] for r in db.execute(KEYWORD_SQL, params).fetchall()]


def test_fr3_keyword_search_sees_the_title(db):
    # insert() titles this "Title SAVINGS"; the text never mentions savings.
    target = insert(db, "SAVINGS", "all_staff", "Each withdrawal after the 6th costs $10", topic=1)
    assert keyword_ids(db, "savings") == [target], "has db/002_search_text_includes_title.sql been run?"


def test_fr3_question_words_are_shortened_only_once(db):
    target = insert(db, "FCU", "all_staff", "refer to the Financial Crimes Unit", topic=1)
    assert keyword_ids(db, "financial") == [target]


def test_fr3_sends_eight_passages_by_default(db):
    for i in range(12):
        insert(db, f"D{i}", "all_staff", "overdraft fee", topic=1, section=f"§{i}")
    assert len(search(db, "overdraft fee", "teller", embed_as(1))) == 8


def test_fr3_returns_at_most_top_k(db):
    for i in range(9):
        insert(db, f"D{i}", "all_staff", "overdraft fee", topic=1, section=f"§{i}")
    assert len(search(db, "overdraft fee", "teller", embed_as(1), top_k=5)) == 5


def test_fr5_results_carry_citation_fields(db):
    insert(db, "FEE", "all_staff", "overdraft fee is $32", topic=1, section="Table 4: Overdraft")
    [chunk] = search(db, "overdraft fee", "teller", embed_as(1))
    assert (chunk.doc_id, chunk.title, chunk.section, chunk.effective_date) == (
        "FEE", "Title FEE", "Table 4: Overdraft", date(2026, 10, 1))
