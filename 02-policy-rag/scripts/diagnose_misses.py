"""Diagnose eval misses: what did search return, and why did Claude stop?

Where it fits: a one-off debugging tool for the P2 hit-rate investigation (Dec 2).
It reuses the real search and prompt, so what it shows is exactly what staff get.

Run (from 02-policy-rag, Docker running):
    uv run --env-file ../01-mcp-server/chat-agent/.env python scripts/diagnose_misses.py
    uv run --env-file ../01-mcp-server/chat-agent/.env python scripts/diagnose_misses.py p2-008

For each question it prints:
  1. the keyword list and the vector list (top 8 each), then the merged top 5
     (★ = the section the eval expects);
  2. one Claude call with the real prompt: stop_reason, the content block types,
     output tokens, and the start of the text.

Key concept: two stages, two kinds of failure. If ★ is missing from the top 5,
search is the problem. If ★ is there but the answer is still "I don't know",
the answer step is the problem.
"""

import json
import os
import sys
from pathlib import Path

import anthropic
import psycopg

from quillmark_rag.answer import SYSTEM_PROMPT, build_prompt
from quillmark_rag.embed import local_embedder
from quillmark_rag.evaluate import is_hit
from quillmark_rag.ingest import _vector_literal
from quillmark_rag.llm import MAX_TOKENS, MODEL
from quillmark_rag.search import KEYWORD_SQL, VECTOR_SQL, _exact_vector_search, levels_for, search

DEFAULT_IDS = ["p2-001", "p2-002", "p2-003", "p2-004", "p2-005", "p2-008"]
ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT.parent / "eval-datasets" / "p2.jsonl"


def star(item: dict, title: str, section: str) -> str:
    return "★" if is_hit(item, [(title, section)]) else " "


def show(item: dict, conn, embed, client) -> None:
    q, role = item["question"], item["role"]
    print("\n" + "=" * 100)
    print(f"{item['id']} ({role}): {q}")
    print(f"expected: {item['expected_source']} · {item['expected_section']}")

    params = {"levels": levels_for(role), "question": q, "candidates": 8,
              "vector": _vector_literal(embed([q], "query")[0])}
    with conn.transaction():
        kw = conn.execute(KEYWORD_SQL, params).fetchall()
        _exact_vector_search(conn)
        vec = conn.execute(VECTOR_SQL, params).fetchall()
    for name, rows in (("KEYWORD", kw), ("VECTOR", vec)):
        print(f"\n  {name} top {len(rows)}:")
        for i, r in enumerate(rows, 1):
            print(f"   {i}. {star(item, r[2], r[5])} {r[2][:40]:<40} | {r[5][:55]}")

    chunks = search(conn, q, role, embed)
    print("\n  MERGED top 5 (what Claude sees):")
    for i, c in enumerate(chunks, 1):
        print(f"   S{i} {star(item, c.title, c.section)} {c.title[:40]:<40} | {c.section[:55]} (score {c.score:.4f})")

    reply = client.messages.create(model=MODEL, max_tokens=MAX_TOKENS, system=SYSTEM_PROMPT,
                                   messages=[{"role": "user", "content": build_prompt(q, chunks)}])
    text = "".join(b.text for b in reply.content if b.type == "text").strip()
    print(f"\n  CLAUDE: stop_reason={reply.stop_reason} · blocks={[b.type for b in reply.content]} "
          f"· output_tokens={reply.usage.output_tokens} (limit {MAX_TOKENS})")
    print(f"  text: {text[:300]!r}")


def main() -> None:
    ids = sys.argv[1:] or DEFAULT_IDS
    items = {json.loads(l)["id"]: json.loads(l) for l in DATASET.read_text().splitlines() if l.strip()}
    dsn = os.environ.get("QUILLMARK_DB_URL", "postgresql://mcp_app:mcp_app_local@localhost:5432/quillmark")  # local Docker only
    client = anthropic.Anthropic(timeout=30, max_retries=0)
    embed = local_embedder()
    with psycopg.connect(dsn) as conn:
        for i in ids:
            show(items[i], conn, embed, client)


if __name__ == "__main__":
    main()
