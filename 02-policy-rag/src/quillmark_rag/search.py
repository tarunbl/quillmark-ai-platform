"""Search: hybrid keyword + vector retrieval with the access filter INSIDE both queries.

Where it fits: design §5 flow 1, step 4. P1 has verified the token (so `role` is
trustworthy) and the guard has passed the question. What this returns is ALL the
Answerer will ever see, so anything this filters out can never reach Claude.

Key concepts:
- Filter inside the query (FR-4): restricted and Superseded rows never leave
  Postgres. Filtering afterwards in Python would mean one forgotten line leaks.
- Deny by default: an unknown role gets no levels, and no levels → no rows.
- Hybrid (FR-3): keyword search finds exact terms ("Regulation E", "1005.11");
  vector search finds meaning ("account goes negative" → overdraft). Each makes a
  ranked list; the merge combines them.
- Reserved places: agreement between the searches shouldn't veto one search's best
  find, so each search's top 2 always get in (decisions.md 2026-12-26).
"""

from quillmark_rag.chunks import RetrievedChunk
from quillmark_rag.ingest import Embedder, _vector_literal

# ---------------------------------------------------------------------------
# Which access levels each role may see (design §4).
# Levels stack: a teller sees all_staff; an advisor adds advisor; compliance sees all.
# NOTE: same pattern as ROLE_SCOPES in P1's permissions.py.
ROLE_LEVELS: dict[str, list[str]] = {
    "teller": ["all_staff"],
    "advisor": ["all_staff", "advisor"],
    "compliance": ["all_staff", "advisor", "compliance"]
}


def levels_for(role: str) -> list[str]:
    """The access levels `role` may see. Unknown role → [] (deny by default)."""
    return list(ROLE_LEVELS.get(role, []))


# ---------------------------------------------------------------------------
# The access filter, used by BOTH queries below.
# It must keep only rows whose access_level is in the caller's levels (%(levels)s,
# a Python list) AND whose status is Current.
ACCESS_FILTER = "access_level = ANY(%(levels)s) AND status = 'Current'"
# ---------------------------------------------------------------------------

_COLUMNS = "chunk_id, doc_id, title, version, effective_date, section, chunk_text"

# plainto_tsquery already shortens words to their stem ("financial" -> "financi").
# Cast with ::tsquery; to_tsquery() would shorten them AGAIN ("financ"), which
# matches nothing stored. No error, just missing results.
_ANY_WORD = "replace(plainto_tsquery('english', %(question)s)::text, '&', '|')::tsquery"

# Keyword: words joined with OR (|), so "What's the overdraft fee?" matches chunks
# containing "overdraft" OR "fee", ranked by how well they match. search_text is the
# title + chunk text (db/002), so a question can match on the document's name.
KEYWORD_SQL = f"""
SELECT {_COLUMNS}
FROM policy_chunks
WHERE {ACCESS_FILTER}
  AND search_text @@ {_ANY_WORD}
ORDER BY ts_rank(search_text, {_ANY_WORD}) DESC
LIMIT %(candidates)s
"""

# Vector: closest meaning first (<=> is cosine distance; smaller = closer).
VECTOR_SQL = f"""
SELECT {_COLUMNS}
FROM policy_chunks
WHERE {ACCESS_FILTER}
ORDER BY embedding <=> %(vector)s::vector
LIMIT %(candidates)s
"""

RRF_K = 60  # standard constant for reciprocal rank fusion
TOP_K = 8  # passages sent to Claude; 10 cost ~350 more words and found no more answers
RESERVED = 2  # places each search is guaranteed, whatever the other one thinks


def _exact_vector_search(conn) -> None:
    """Make the next query compare against EVERY allowed row instead of using the HNSW index.

    # NOTE: an HNSW index first finds its nearest few dozen vectors, THEN the WHERE
    # filter runs. If those are all restricted (or deleted rows the index still holds
    # until cleanup), a teller gets fewer than 5 results, even zero, with no error:
    # a silent recall failure for the users with the least access.
    # An exact scan can't do that. At pilot size (hundreds of chunks; a few thousand
    # at ~400 docs) it takes milliseconds.
    # PROD: past ~100k chunks, switch back to the index with pgvector 0.8+'s
    # hnsw.iterative_scan, and keep test_fr4_restricted_near_matches_dont_starve_teller_results.
    """
    conn.execute("SELECT set_config('enable_indexscan', 'off', true)")  # this transaction only


def merge_rankings(keyword_ids: list[int], vector_ids: list[int], top_k: int) -> list[tuple[int, float]]:
    """Reciprocal rank fusion: each list gives 1/(60 + rank) to each chunk; scores add up.

    # NOTE: ranks, not raw scores, are combined. Keyword ranks and cosine
    # distances are on different scales; ranks are comparable. A chunk found by
    # both searches gets two contributions and rises to the top, and appears once.
    """
    scores: dict[int, float] = {}
    for ranking in (keyword_ids, vector_ids):
        for rank, chunk_id in enumerate(ranking, start=1):
            scores[chunk_id] = scores.get(chunk_id, 0.0) + 1.0 / (RRF_K + rank)
    return sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))[:top_k]


def choose_passages(keyword_ids: list[int], vector_ids: list[int], top_k: int = TOP_K,
                    reserved: int = RESERVED) -> list[tuple[int, float]]:
    """Each search's top `reserved` passages first, then the best of the merge.

    # NOTE: in the merge, 1st in one list scores 1/61 = 0.016, but 20th in BOTH
    # scores 2/80 = 0.025. So a mediocre passage both searches found always beats one
    # search's best. That hurts when staff don't use the regulation's words: only the
    # meaning search finds the answer. Both lists are already filtered by role, so a
    # reserved place can't let a restricted passage in.
    """
    merged = merge_rankings(keyword_ids, vector_ids, top_k=len(keyword_ids) + len(vector_ids))
    guaranteed = {*keyword_ids[:reserved], *vector_ids[:reserved]}  # a set: found by both = one place
    first = [pair for pair in merged if pair[0] in guaranteed]
    rest = [pair for pair in merged if pair[0] not in guaranteed]
    return [*first, *rest][:top_k]


def search(conn, question: str, role: str, embed: Embedder, top_k: int = TOP_K,
           candidates: int = 20) -> list[RetrievedChunk]:
    """Top chunks for `question` that `role` may see, best first."""
    levels = levels_for(role)
    if not levels:
        return []  # deny by default: no query runs at all
    params = {
        "levels": levels,
        "question": question,
        "vector": _vector_literal(embed([question], "query")[0]),
        "candidates": candidates,
    }
    # One transaction, so the settings above apply only to these two queries.
    with conn.transaction():
        keyword_rows = conn.execute(KEYWORD_SQL, params).fetchall()
        _exact_vector_search(conn)
        vector_rows = conn.execute(VECTOR_SQL, params).fetchall()

    by_id = {row[0]: row for row in [*keyword_rows, *vector_rows]}
    merged = choose_passages([r[0] for r in keyword_rows], [r[0] for r in vector_rows], top_k)
    return [
        RetrievedChunk(chunk_id=cid, doc_id=r[1], title=r[2], version=r[3], effective_date=r[4],
                       section=r[5], text=r[6], score=score)
        for cid, score in merged
        for r in [by_id[cid]]
    ]
