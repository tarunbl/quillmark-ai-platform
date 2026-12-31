"""ask(): the whole P2 question path in one place (design §5, flow 1).

Where it fits: the P1 MCP tool `search_policies` and the eval runner both call
this, AFTER P1 has verified the caller's token, so `role` is trustworthy.

    guard → search (role filter inside) → answer (citation check) → trace

Key concept: one path for real use and for evals. If the eval runner had its own
copy of these steps, the evals could pass while the real tool behaved differently.
"""

import time
import uuid
from collections.abc import Callable

from quillmark_rag.answer import Answer, Complete, answer
from quillmark_rag.guard import REFUSAL_MESSAGE, check_question
from quillmark_rag.ingest import Embedder
from quillmark_rag.search import search
from quillmark_rag.trace import WITHHELD, write_trace

Tracer = Callable[[dict], object]


def ask(conn, question: str, role: str, embed: Embedder, complete: Complete,
        tracer: Tracer = write_trace) -> dict:
    """Answer one staff question. Always returns a dict for the caller; never raises."""
    started = time.perf_counter()
    trace: dict = {"trace_id": str(uuid.uuid4()), "role": role}

    verdict = check_question(question)
    if not verdict.allowed:
        trace.update(question=WITHHELD, outcome="guard_refused", reason=verdict.reason,
                     latency_ms=_ms(started))
        tracer(trace)
        return {"answer": REFUSAL_MESSAGE, "refused": True, "reason": "guard_refused",
                "sources": [], "trace_id": trace["trace_id"]}

    t0 = time.perf_counter()
    chunks = search(conn, question, role, embed)
    search_ms = _ms(t0)

    t1 = time.perf_counter()
    result: Answer = answer(question, chunks, complete)
    answer_ms = _ms(t1)

    usage = getattr(complete, "last_usage", None)  # set by the real LLM wrapper, None for fakes
    trace.update(
        question=question,
        retrieved=[{"chunk_id": c.chunk_id, "doc_id": c.doc_id, "section": c.section,
                    "score": round(c.score, 5)} for c in chunks],
        prompt_version=result.prompt_version,
        model=getattr(complete, "model", None),
        usage=usage,
        outcome="refused" if result.refused else "answered",
        reason=result.reason,
        cited_chunk_ids=result.cited_chunk_ids,
        answer=result.text,
        latency_ms={"search": search_ms, "answer": answer_ms, "total": _ms(started)},
    )
    tracer(trace)

    cited = {c.chunk_id: c for c in chunks}
    return {
        "answer": result.text,
        "refused": result.refused,
        "reason": result.reason,
        "sources": [cited[i].citation() for i in result.cited_chunk_ids],
        "trace_id": trace["trace_id"],
    }


def _ms(since: float) -> int:
    return round((time.perf_counter() - since) * 1000)
