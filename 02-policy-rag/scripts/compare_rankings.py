"""Compare ways of choosing the top passages, before changing search.py.

Where it fits: a one-off experiment for the P2 hit-rate decision (fixes B and C).
It only READS the database and makes no Claude calls, so it is free and safe to
re-run. The access filter is the real one from search.py, in every variant.

Round 1 (Dec 26): cap, whole sections, top 10, title. Title gave the most for the fewest
words; a cap of 1 lost p2-002's answer. Round 2 (below): word fix and passage count.

Run (from 02-policy-rag, Docker running):
    uv run python scripts/compare_rankings.py

For each variant it reports:
  section  the right document + section is in what we'd send (today's hit rate)
  answer   the passage that contains the actual fact is in what we'd send
  words    average words sent to Claude per question (a stand-in for token cost)

Key concept: a metric can hide the risk you care about. `section` counts a hit
when ANY piece of the right section arrives, even the wrong piece. `answer` checks
the fact itself, which is what a cap of 1 or 2 pieces per section could lose.
"""

import json
import os
import re
from pathlib import Path

import psycopg

from quillmark_rag.evaluate import expects_refusal, is_hit
from quillmark_rag.ingest import _vector_literal
from quillmark_rag.search import ACCESS_FILTER, RRF_K, _exact_vector_search, levels_for

DATASET = Path(__file__).resolve().parents[2] / "eval-datasets" / "p2.jsonl"
CANDIDATES = 20  # same as search.py

# The words that must be in a passage for it to answer the question. Written by hand
# from the documents, so the check doesn't depend on an AI judge.
FACTS = {
    "p2-001": r"within two business days after learning.*\$50",
    "p2-002": r"within 10 business days.*45 days",
    "p2-003": r"no later than 60 days after the institution sends the periodic statement",
    "p2-004": r"no later than 60 days after the creditor transmitted",
    "p2-005": r"2 complete billing cycles.*90 days",
    "p2-006": r"\$500",
    "p2-007": r"3%",
    "p2-008": r"after the 6th.*\$10",
    "p2-009": r"questionnaire",
    "p2-010": r"\$45.*\$25",
    "p2-011": r"\$30",
    "p2-012": r"\$25",
    "p2-013": r"\$12",
    "p2-014": r"\$32",
    "p2-018": r"\$2,500",
    "p2-021": r"\$40",
}

QUERY = "to_tsquery('english', replace(plainto_tsquery('english', %(question)s)::text, '&', '|'))"  # as in search.py
# Round 2: plainto_tsquery already shortened the words, so don't shorten them again
# (today "financial" -> "financi" -> "financ", which never matches the stored "financi").
QUERY_FIXED = "replace(plainto_tsquery('english', %(question)s)::text, '&', '|')::tsquery"
TEXT_ONLY = "to_tsvector('english', chunk_text)"  # "today" = before db/002 added the title to search_text
WITH_TITLE = "to_tsvector('english', title || ' ' || chunk_text)"
TITLE_FIXED = "title + word fix"  # WITH_TITLE searched with QUERY_FIXED


# No tie-breaker on purpose: "today" must behave exactly like search.py did, which had none.
def keyword_sql(document: str, query: str = QUERY) -> str:
    return f"""SELECT chunk_id FROM policy_chunks WHERE {ACCESS_FILTER} AND {document} @@ {query}
               ORDER BY ts_rank({document}, {query}) DESC LIMIT %(candidates)s"""


VECTOR_SQL = f"""SELECT chunk_id FROM policy_chunks WHERE {ACCESS_FILTER}
                 ORDER BY embedding <=> %(vector)s::vector LIMIT %(candidates)s"""


def pick(keyword: list[int], vector: list[int], rows: dict, top_k: int = 5,
         cap: int | None = None, vector_weight: float = 1.0) -> list[int]:
    """Merge the two rankings (as search.py does), then take the best top_k.

    cap: most pieces allowed from one section. vector_weight: how much more a place
    in the meaning ranking counts than the same place in the keyword ranking.
    """
    scores: dict[int, float] = {}
    for ranking, weight in ((keyword, 1.0), (vector, vector_weight)):
        for rank, cid in enumerate(ranking, start=1):
            scores[cid] = scores.get(cid, 0.0) + weight / (RRF_K + rank)
    chosen: list[int] = []
    per_section: dict[tuple, int] = {}
    for cid in sorted(scores, key=lambda c: (-scores[c], c)):
        section = (rows[cid]["title"], rows[cid]["section"])
        if cap is not None and per_section.get(section, 0) >= cap:
            continue
        per_section[section] = per_section.get(section, 0) + 1
        chosen.append(cid)
        if len(chosen) == top_k:
            break
    return chosen


def whole_sections(chosen: list[int], rows: dict) -> list[int]:
    """Option 2: replace each chosen piece with every piece of its section."""
    wanted = {(rows[c]["title"], rows[c]["section"]) for c in chosen}
    return [c for c, r in rows.items() if (r["title"], r["section"]) in wanted]


# name → (keyword document, settings for pick, send whole sections?)
VARIANTS = {
    "today": (TEXT_ONLY, {}, False),
    "title": (WITH_TITLE, {}, False),
    "title+fix, top 5": (TITLE_FIXED, {}, False),
    "title+fix, top 6": (TITLE_FIXED, {"top_k": 6}, False),
    "title+fix, top 7": (TITLE_FIXED, {"top_k": 7}, False),
    "title+fix, top 8": (TITLE_FIXED, {"top_k": 8}, False),
    "title+fix, top 10": (TITLE_FIXED, {"top_k": 10}, False),
    "title+fix, top 8, cap 2": (TITLE_FIXED, {"top_k": 8, "cap": 2}, False),
}


def has_fact(item: dict, sent: list[int], rows: dict) -> bool:
    """The right section arrived AND one of its pieces contains the fact."""
    pattern = re.compile(FACTS[item["id"]], re.S | re.I)
    return any(is_hit(item, [(rows[c]["title"], rows[c]["section"])]) and pattern.search(rows[c]["text"])
               for c in sent)


def compare(conn, items: list[dict], embed) -> dict:
    rows = {r[0]: {"title": r[1], "section": r[2], "text": r[3]} for r in conn.execute(
        "SELECT chunk_id, title, section, chunk_text FROM policy_chunks WHERE status = 'Current' ORDER BY chunk_id")}
    results: dict = {name: {} for name in [*VARIANTS, "_ranks"]}
    for item in items:
        params = {"levels": levels_for(item["role"]), "question": item["question"], "candidates": CANDIDATES,
                  "vector": _vector_literal(embed([item["question"]], "query")[0])}
        with conn.transaction():
            keyword = {doc: [r[0] for r in conn.execute(keyword_sql(doc), params)] for doc in (TEXT_ONLY, WITH_TITLE)}
            keyword[TITLE_FIXED] = [r[0] for r in conn.execute(keyword_sql(WITH_TITLE, QUERY_FIXED), params)]
            _exact_vector_search(conn)
            vector = [r[0] for r in conn.execute(VECTOR_SQL, params)]
        for name, (document, settings, whole) in VARIANTS.items():
            sent = pick(keyword[document], vector, rows, **settings)
            if whole:
                sent = whole_sections(sent, rows)
            results[name][item["id"]] = {
                "section": is_hit(item, [(rows[c]["title"], rows[c]["section"]) for c in sent]),
                "answer": has_fact(item, sent, rows),
                "words": sum(len(rows[c]["text"].split()) for c in sent),
            }
        merged = pick(keyword[TITLE_FIXED], vector, rows, top_k=2 * CANDIDATES)
        results["_ranks"][item["id"]] = [first_answer(item, ranking, rows)
                                         for ranking in (keyword[TITLE_FIXED], vector, merged)]
    return results


def first_answer(item: dict, ranking: list[int], rows: dict) -> int | None:
    """Place of the first passage holding the fact, or None if it isn't in the list."""
    return next((n for n, c in enumerate(ranking, 1) if has_fact(item, [c], rows)), None)


def load_items() -> list[dict]:
    items = [json.loads(line) for line in DATASET.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [i for i in items if i.get("expected_source") and not expects_refusal(i)]


def main() -> None:
    from quillmark_rag.embed import local_embedder

    dsn = os.environ.get("QUILLMARK_RAG_ADMIN_DB_URL", "postgresql://quillmark:quillmark@localhost:5432/quillmark")
    try:
        # Read-only: an experiment must not be able to change the corpus.
        # autocommit: each question gets its own transaction, as in production.
        conn = psycopg.connect(dsn, connect_timeout=3, autocommit=True,
                               options="-c default_transaction_read_only=on")
    except psycopg.OperationalError:
        raise SystemExit("can't reach the database. Is Docker running? Try: docker start quillmark-db") from None
    items = load_items()
    with conn:
        results = compare(conn, items, local_embedder())

    n = len(items)
    ranks = results.pop("_ranks")
    print(f"\n{'variant':<28}{'section':>12}{'answer':>12}{'words':>8}   missed (answer)")
    for name, by_id in results.items():
        section = sum(r["section"] for r in by_id.values())
        answer = sum(r["answer"] for r in by_id.values())
        words = sum(r["words"] for r in by_id.values()) // n
        missed = " ".join(i[3:] for i, r in by_id.items() if not r["answer"])
        print(f"{name:<28}{f'{section}/{n} {section / n:.0%}':>12}{f'{answer}/{n} {answer / n:.0%}':>12}{words:>8}   {missed}")
    print(f"\nWhere the answer sits with title+fix (each search looks at {CANDIDATES}; - = not found)")
    for i, (k, v, m) in ranks.items():
        if m is None or m > 5:
            print(f"  {i}  keyword {k or '-'}  meaning {v or '-'}  merged {m or '-'}")
    print(f"\nTarget: 85% means at least 14 of {n}. One question is worth about {1 / n:.0%}.")


if __name__ == "__main__":
    main()
