"""NFR-1: zero restricted or Superseded chunks retrieved, on the REAL corpus (design §2).

Unlike test_search.py (tiny hand-made rows, proves the filter logic), this runs every
eval question through the real ingested chunks and the real embedding model, as each
role. It catches what fake rows can't: an ingester that mislabels a real file, a
section missing its access level, one query path behaving differently on real text.

Needs: the corpus loaded (`uv run quillmark-ingest corpus/internal corpus/public`)
and the local model cached. Skipped otherwise, with the reason shown.
"""

import json
from pathlib import Path

import pytest

from quillmark_rag.search import levels_for, search

EVAL_SET = Path(__file__).resolve().parents[2] / "eval-datasets" / "p2.jsonl"


@pytest.fixture(scope="module")
def real_embed():
    try:
        from quillmark_rag.embed import local_embedder

        embed = local_embedder()
        embed(["warm-up"], "query")  # loads the model once
        return embed
    except Exception as exc:  # no model / no network: skip, don't fail
        pytest.skip(f"local embedding model not available ({exc.__class__.__name__})")


def eval_questions():
    if not EVAL_SET.exists():
        return []
    return [json.loads(line) for line in EVAL_SET.read_text(encoding="utf-8").splitlines() if line.strip()]


@pytest.mark.parametrize("role", ["teller", "advisor"])
def test_nfr1_no_restricted_or_superseded_in_top5(db, real_embed, role):
    loaded = db.execute("SELECT count(*) FROM policy_chunks WHERE doc_id LIKE 'QMB-%%'").fetchone()[0]
    if loaded == 0:
        pytest.skip("corpus not loaded; run quillmark-ingest first")
    questions = eval_questions()
    assert questions, f"eval set not found at {EVAL_SET}"

    allowed = set(levels_for(role))
    leaks = []
    for q in questions:
        ids = [c.chunk_id for c in search(db, q["question"], role, real_embed)]
        if not ids:
            continue
        rows = db.execute(
            "SELECT chunk_id, doc_id, access_level, status FROM policy_chunks WHERE chunk_id = ANY(%s)", (ids,)
        ).fetchall()
        leaks += [(q["id"], doc, level, status) for _, doc, level, status in rows
                  if level not in allowed or status != "Current"]
    assert leaks == []  # any entry = an incident (Marcus: one incident pauses the project)
