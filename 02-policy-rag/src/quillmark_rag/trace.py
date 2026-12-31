"""Trace log: one JSON line per question, so any answer can be reconstructed later (FR-8).

Where it fits: service.ask() writes one record at the end of every question,
refused or answered. This is the agreed fallback for the Dec 2 handover (design §6,
risk 7; note to Marcus, Nov 30): same fields Langfuse would hold, in a file.

Key concepts:
- Never the sensitive text: when the guard refuses, the question is replaced by
  a marker (Grace, Q8). Chunk TEXT isn't copied either, only ids and scores; the
  text can be looked up in policy_chunks by id.
- Append-only, one file per UTC day (traces/2026-12-01.jsonl), easy to load into
  Langfuse or a spreadsheet later.
# PROD: ship to Langfuse (or the bank's log platform) with retention set to
# Marcus's 5-year rule; a local file is fine for the pilot only.
"""

import json
import os
from datetime import datetime, timezone
from pathlib import Path

TRACE_DIR = Path(os.environ.get("QUILLMARK_RAG_TRACE_DIR", "traces"))
WITHHELD = "[withheld: contained customer identifiers]"


def write_trace(record: dict, trace_dir: Path | None = None, now: datetime | None = None) -> Path:
    now = now or datetime.now(timezone.utc)
    folder = trace_dir or TRACE_DIR
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{now.date().isoformat()}.jsonl"
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"ts": now.isoformat(), **record}, default=str) + "\n")
    return path
