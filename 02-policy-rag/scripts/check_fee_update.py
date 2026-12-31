"""Acceptance check: change a fee, reload the document, and the answer changes (FR-2).

Where it fits: requirements §7, "Updating the fee schedule and re-ingesting changes
the answer, with no stale chunks left". Uses the real search, model and prompt.

Everything happens in ONE database transaction that is rolled back at the end, so the
real fee schedule is untouched and the check can be run again.

Run (from 02-policy-rag, Docker running; two Claude calls, well under a cent):
    uv run --env-file ../01-mcp-server/chat-agent/.env python scripts/check_fee_update.py

Key concept: outdated answers are Marcus's biggest worry. The new version must win the
moment it is loaded, and the old one must not be reachable at all.
"""

import os
import sys
from pathlib import Path

import psycopg

from quillmark_rag.ingest import ingest_text
from quillmark_rag.service import ask

QUESTION = "What is the overdraft fee?"
FEE_FILE = Path(__file__).resolve().parents[1] / "corpus" / "internal" / "fee-schedule-2026-10.md"


def next_schedule(raw: str) -> str:
    """The current schedule as a made-up January 2027 version: overdraft $32 -> $27."""
    changes = [('version: "2026.2"', 'version: "2027.1"'),
               ("effective_date: 2026-10-01", "effective_date: 2027-01-01"),
               ("| Overdraft fee | $32 per item", "| Overdraft fee | $27 per item")]
    for old, new in changes:
        if raw.count(old) != 1:  # a replace that matches nothing would make this check meaningless
            raise SystemExit(f"expected exactly one {old!r} in {FEE_FILE.name}; update this script")
        raw = raw.replace(old, new)
    return raw


def check(conn, embed, llm) -> bool:
    before = ask(conn, QUESTION, "teller", embed, llm, tracer=lambda t: None)["answer"]
    ingest_text(conn, next_schedule(FEE_FILE.read_text(encoding="utf-8")), "check_fee_update", embed)
    after = ask(conn, QUESTION, "teller", embed, llm, tracer=lambda t: None)["answer"]
    current = conn.execute("SELECT DISTINCT version FROM policy_chunks"
                           " WHERE doc_id = 'QMB-FEE-001' AND status = 'Current'").fetchall()
    print(f"before: {before}\nafter:  {after}\ncurrent versions: {[v for (v,) in current]}")
    results = {
        "the old answer said $32": "$32" in before,
        "the new answer says $27": "$27" in after,
        "the new answer never mentions the old fee": "$32 per item, at most" not in after,
        "only the new version is Current": current == [("2027.1",)],
    }
    for name, ok in results.items():
        print("PASS" if ok else "FAIL", name)
    return all(results.values())


def main() -> None:
    from quillmark_rag.embed import local_embedder
    from quillmark_rag.llm import AnthropicLLM

    if not os.environ.get("ANTHROPIC_API_KEY"):
        sys.exit("ANTHROPIC_API_KEY is not set (use: uv run --env-file <path to .env> python scripts/check_fee_update.py)")
    dsn = os.environ.get("QUILLMARK_RAG_ADMIN_DB_URL", "postgresql://quillmark:quillmark@localhost:5432/quillmark")
    try:
        conn = psycopg.connect(dsn, connect_timeout=3)
    except psycopg.OperationalError:
        sys.exit("can't reach the database. Is Docker running? Try: docker start quillmark-db")
    try:
        conn.execute("SELECT 1")  # open the outer transaction, so nothing inside can commit
        ok = check(conn, local_embedder(), AnthropicLLM())
    finally:
        conn.rollback()
        conn.close()
    print("Rolled back: the real fee schedule is unchanged.")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
