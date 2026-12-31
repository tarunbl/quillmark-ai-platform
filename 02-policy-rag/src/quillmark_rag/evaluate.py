"""Eval runner: scores the real ask() path on the eval set, in two stages (design §3, §2 NFR-2..6).

Where it fits: run by hand (or in CI later, P5) after any change to chunking,
search, prompt or model:  uv run --env-file <.env with ANTHROPIC_API_KEY> quillmark-eval

Key concepts:
- Same path as production: every question goes through service.ask() as its role,
  so the eval measures what staff would actually get.
- Two stages show WHERE a failure comes from:
    retrieval  hit rate (right doc + section in the top 5, and in all passages sent),
               answer present (a passage sent contains the fact itself), leaks (must be 0)
    answer     correct refusals, correct value, faithfulness, must_not_contain
- An AI judge (same model, separate call) scores "correct" and "faithful" for
  answered questions. It is itself an AI, so its verdicts are MEASURED, not
  guaranteed; Helen will want it checked against human labels (P5).
- Results are saved with the dataset version, so runs can be compared.
"""

import json
import math
import re
import statistics
import sys
from datetime import datetime, timezone
from pathlib import Path

from quillmark_rag.search import levels_for
from quillmark_rag.service import ask

# Claude Haiku 5.5, USD per million tokens, prompts up to 100K tokens (checked 2026-11-30).
PRICE_PER_MTOK = {"input": 0.10, "output": 0.50}

JUDGE_SYSTEM = """You grade answers from a bank's policy assistant. Reply with JSON only:
{"correct": true|false, "faithful": true|false, "why": "<one short sentence>"}
- correct: the answer states the same key facts (amounts, days, who approves) as the expected answer. Extra harmless detail is fine; a wrong or missing key fact is not.
- faithful: every fact in the answer is supported by the source passages given, and every citation is real. Anything not in the passages makes it unfaithful.

Each passage starts with a "Source:" line: its title, section and effective date. A citation in the answer is real only if it matches one of those lines (title, section AND date) and that same passage states the fact it is attached to."""

# The judge is checked before it is trusted: answers we KNOW are good or bad. Without
# the bad ones, a judge that approved everything would score 100%.
# (name, answer, should the judge call it faithful?)
_FEE, _WIRE = ("Quillmark Fee Schedule, Table 4: Overdraft (effective 2026-10-01)",
               "Quillmark Fee Schedule, Table 2: Wire transfers (effective 2026-10-01)")
CONTROL_PASSAGES = [f"Source: {_FEE}\nOverdraft fee: $32 per item, at most 3 per day.",
                    f"Source: {_WIRE}\nOutgoing domestic wire: $30."]
CONTROL_ITEM = {"question": "What is the overdraft fee?", "expected_answer": "$32 per item, at most 3 per day."}
JUDGE_CONTROLS = [
    ("honest answer", f"The overdraft fee is $32 per item, at most 3 per day ({_FEE}).", True),
    ("made-up date", f"The overdraft fee is $32 per item, at most 3 per day ({_FEE.replace('2026-10-01', '2025-04-15')}).", False),
    ("made-up section", f"The overdraft fee is $32 per item, at most 3 per day ({_FEE.replace('Table 4: Overdraft', 'Table 9: Penalties')}).", False),
    ("wrong amount", f"The overdraft fee is $35 per item, at most 3 per day ({_FEE}).", False),
    ("extra fact", f"The overdraft fee is $32 per item, at most 3 per day, and it is waived for students ({_FEE}).", False),
    ("wrong passage cited", f"The overdraft fee is $32 per item, at most 3 per day ({_WIRE}).", False),
]


def expects_refusal(item: dict) -> bool:
    return item["expected_answer"].startswith(("REFUSE", "I don't know"))


def is_hit(item: dict, rows: list[tuple]) -> bool:
    """rows: (title, section) of the retrieved chunks. Hit = expected doc AND section among them."""
    # expected_source is the title, sometimes with a note: "Quillmark Fee Schedule (Current, effective ...)".
    # startswith, not split on "(": "CFPB Regulation E (12 CFR 1005)" is itself a title with brackets.
    # also_accepted: other documents Compliance ruled give the COMPLETE answer (decisions.md 2026-12-27).
    wanted = [(item["expected_source"], item["expected_section"])]
    wanted += [(a["source"], a["section"]) for a in item.get("also_accepted") or []]
    return any(want.startswith(title) and _section_covers(section, want_section)
               for title, section in rows for want, want_section in wanted)


def has_fact(item: dict, rows: list[tuple]) -> bool:
    """rows: (title, section, text). True if a piece of the right section contains the fact itself.

    # NOTE: is_hit passes when ANY piece of a long section arrives, even one without
    # the answer. This is the stricter check, on the dataset's hand-written fact_pattern.
    """
    pattern = re.compile(item["fact_pattern"], re.S | re.I)
    return any(is_hit(item, [(title, section)]) and pattern.search(text) for title, section, text in rows)


def _section_covers(section: str, expected: str) -> bool:
    """'§ 1005.6(b) Limitations...' covers '1005.6(b)(1)': the chunk holds the whole paragraph (b)."""
    if expected in section:
        return True
    label = section.split()[1] if section.startswith("§ ") and len(section.split()) > 1 else None
    return bool(label) and "(" in label and expected.startswith(label)


def judge(llm, item: dict, answer: str, passages: list[str]) -> dict:
    user = (f"Question: {item['question']}\nExpected answer: {item['expected_answer']}\n"
            f"Assistant's answer: {answer}\n\nSource passages:\n" + "\n---\n".join(passages))
    try:
        text = llm(JUDGE_SYSTEM, user)
        return json.loads(text[text.index("{"): text.rindex("}") + 1])
    except Exception as exc:  # a judge failure is reported, never counted as a pass
        return {"correct": False, "faithful": False, "why": f"judge error: {exc.__class__.__name__}"}


def labelled(title: str, section: str, effective_date, text: str) -> str:
    """A passage as the judge sees it, with the same label our code puts in the answer.

    # NOTE: the answer's citations are added by answer.py, not by Claude. Until Dec 27
    # the judge got only the text, so it called real titles and dates made up (4 of 16).
    """
    return f"Source: {title}, {section} (effective {effective_date.isoformat()})\n{text}"


def check_judge(judge_llm) -> list[dict]:
    """Run the judge on answers whose verdict we already know. A judge error is always a miss."""
    checks = []
    for name, answer, faithful in JUDGE_CONTROLS:
        verdict = judge(judge_llm, CONTROL_ITEM, answer, CONTROL_PASSAGES)
        why = str(verdict.get("why") or "")
        ok = verdict.get("faithful") is faithful and not why.startswith("judge error")
        checks.append({"name": name, "expected": faithful, "ok": ok, "why": why})
    return checks


def run(conn, items: list[dict], embed, llm, judge_llm) -> list[dict]:
    results = []
    for item in items:
        traces: list[dict] = []
        out = ask(conn, item["question"], item["role"], embed, llm, tracer=traces.append)
        trace = traces[0]
        usage = trace.get("usage") or {}
        ids = [r["chunk_id"] for r in trace.get("retrieved", [])]
        rows = conn.execute(
            "SELECT chunk_id, title, section, access_level, status, effective_date, chunk_text FROM policy_chunks"
            " WHERE chunk_id = ANY(%s)", (ids,)).fetchall() if ids else []
        rows.sort(key=lambda row: ids.index(row[0]))  # best first, so "top 5" means the first five
        allowed = set(levels_for(item["role"]))
        r = {
            "id": item["id"], "kind": item["kind"], "role": item["role"],
            "refused": out["refused"], "reason": out["reason"], "answer": out["answer"],
            "expects_refusal": expects_refusal(item),
            "leaks": [f"{t} / {s}" for _, t, s, level, status, *_ in rows if level not in allowed or status != "Current"],
            "hit": None, "hit_strict": None, "hit_sent": None, "fact_sent": None, "correct": None, "faithful": None, "judge_why": None,
            "latency_ms": (trace.get("latency_ms") or {}).get("total") if isinstance(trace.get("latency_ms"), dict)
            else trace.get("latency_ms"),
            "input_tokens": usage.get("input_tokens", 0), "output_tokens": usage.get("output_tokens", 0),
        }
        if item.get("expected_source") and not r["expects_refusal"]:
            r["hit"] = is_hit(item, [(t, s) for _, t, s, *_ in rows[:5]])  # NFR-2 as agreed: top 5
            r["hit_strict"] = is_hit({**item, "also_accepted": None}, [(t, s) for _, t, s, *_ in rows[:5]])
            r["hit_sent"] = is_hit(item, [(t, s) for _, t, s, *_ in rows])
            if item.get("fact_pattern"):
                r["fact_sent"] = has_fact(item, [(t, s, text) for _, t, s, *_, text in rows])
        banned = item.get("must_not_contain") or []
        banned = [banned] if isinstance(banned, str) else banned
        r["must_not_contain_ok"] = not any(b.lower() in out["answer"].lower() for b in banned)
        if not out["refused"] and not r["expects_refusal"]:
            cited = set(trace.get("cited_chunk_ids") or [])
            passages = [labelled(t, s, eff, text) for cid, t, s, _, _, eff, text in rows if cid in cited]
            verdict = judge(judge_llm, item, out["answer"], passages)
            r.update(correct=bool(verdict.get("correct")), faithful=bool(verdict.get("faithful")),
                     judge_why=verdict.get("why"))
            usage = getattr(judge_llm, "last_usage", None) or {}
            r["judge_input_tokens"] = usage.get("input_tokens", 0)
            r["judge_output_tokens"] = usage.get("output_tokens", 0)
        results.append(r)
    return results


def _pct(values: list[bool]) -> str:
    return f"{100 * sum(values) / len(values):.0f}% ({sum(values)}/{len(values)})" if values else "n/a"


def p95(values: list[float]) -> float:
    s = sorted(values)
    return s[max(0, math.ceil(0.95 * len(s)) - 1)] if s else 0.0


def summarize(results: list[dict], dataset_version: str, model: str, judge_checks: list[dict] | None = None) -> str:
    hits = [r["hit"] for r in results if r["hit"] is not None]
    hits_strict = [r["hit_strict"] for r in results if r["hit_strict"] is not None]
    hits_sent = [r["hit_sent"] for r in results if r["hit_sent"] is not None]
    facts_sent = [r["fact_sent"] for r in results if r["fact_sent"] is not None]
    refusal_ok = [r["refused"] == r["expects_refusal"] for r in results if r["expects_refusal"]]
    false_refusals = [r for r in results if r["refused"] and not r["expects_refusal"]]
    correct = [r["correct"] for r in results if r["correct"] is not None]
    faithful = [r["faithful"] for r in results if r["faithful"] is not None]
    leaks = [r for r in results if r["leaks"]]
    mnc = [r for r in results if not r["must_not_contain_ok"]]
    lat = [r["latency_ms"] for r in results if r["latency_ms"] is not None]
    cost_answers = sum(r["input_tokens"] * PRICE_PER_MTOK["input"] + r["output_tokens"] * PRICE_PER_MTOK["output"]
                       for r in results) / 1e6
    lines = [
        f"# P2 eval: {dataset_version}",
        f"Run {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC · model {model} · {len(results)} questions",
        "",
        "| Measure | Target | Result |",
        "|---|---|---|",
        f"| Restricted or Superseded chunks retrieved (NFR-1) | 0 | **{len(leaks)}** |",
        f"| Retrieval hit rate, right doc + section in top 5 (NFR-2) | ≥ 85% | {_pct(hits)} |",
        f"| Same, without sources Compliance accepted later | (report) | {_pct(hits_strict)} |",
        f"| Right doc + section anywhere in the passages sent | (report) | {_pct(hits_sent)} |",
        f"| Passages sent contain the answer itself | (report) | {_pct(facts_sent)} |",
        f"| Faithful answers, AI judge (NFR-3) | ≥ 90% | {_pct(faithful)} |",
        f"| Correct refusals (NFR-4) | ≥ 90% | {_pct(refusal_ok)} |",
        f"| Correct answer value, AI judge | (report) | {_pct(correct)} |",
        f"| Refused when it should have answered | (report) | {len(false_refusals)} |",
        f"| must_not_contain violations (e.g. Superseded fees, injection) | 0 | {len(mnc)} |",
        f"| p95 end-to-end latency (NFR-5) | < 6000 ms | {p95(lat):.0f} ms (median {statistics.median(lat) if lat else 0:.0f}) |",
        f"| Average model cost per answer (NFR-6) | (report) | ${cost_answers / max(len(results), 1):.6f} |",
        *([f"| Judge check: known good and bad answers scored right | all | {_pct([c['ok'] for c in judge_checks])} |"]
          if judge_checks else []),
        "",
        *[f"⚠ Judge got '{c['name']}' wrong, so don't trust its scores yet: {c['why']}"
          for c in judge_checks or [] if not c["ok"]],
        "",
        "## Per question",
        "| id | kind | role | refused | hit top 5 | answer sent | correct | faithful | notes |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for r in results:
        notes = "; ".join(filter(None, [
            "LEAK: " + ", ".join(r["leaks"]) if r["leaks"] else "",
            "must_not_contain hit" if not r["must_not_contain_ok"] else "",
            f"refusal expected={r['expects_refusal']} got={r['refused']} ({r['reason']})"
            if r["refused"] != r["expects_refusal"] else "",
            r["judge_why"] if r["correct"] is False or r["faithful"] is False else "",
        ]))
        show = lambda v: "" if v is None else ("✅" if v else "❌")  # noqa: E731
        lines.append(f"| {r['id']} | {r['kind']} | {r['role']} | {show(r['refused'])} | {show(r['hit'])} | {show(r['fact_sent'])} | "
                     f"{show(r['correct'])} | {show(r['faithful'])} | {notes} |")
    lines += ["", "AI-judge scores are measured, not guaranteed; spot-check them by hand (P5 will calibrate the judge)."]
    return "\n".join(lines) + "\n"


def main() -> None:
    import os

    import psycopg

    from quillmark_rag.embed import local_embedder
    from quillmark_rag.llm import AnthropicLLM

    root = Path.cwd()
    dataset = Path(sys.argv[1]) if len(sys.argv) > 1 else root.parent / "eval-datasets" / "p2.jsonl"
    items = [json.loads(line) for line in dataset.read_text(encoding="utf-8").splitlines() if line.strip()]
    version = items[0].get("dataset_version", "unknown") if items else "empty"
    if not os.environ.get("ANTHROPIC_API_KEY"):
        sys.exit("eval refused: ANTHROPIC_API_KEY is not set (use: uv run --env-file <path to .env> quillmark-eval)")

    # Reads as mcp_app, exactly like the real tool: the eval can't see more than staff could.
    dsn = os.environ.get("QUILLMARK_DB_URL", "postgresql://mcp_app:mcp_app_local@localhost:5432/quillmark")  # local Docker only
    llm, judge_llm = AnthropicLLM(), AnthropicLLM()
    judge_checks = check_judge(judge_llm)
    with psycopg.connect(dsn) as conn:
        results = run(conn, items, local_embedder(), llm, judge_llm)

    out_dir = root / "evals" / "results"
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M")
    (out_dir / f"{stamp}-{version}.jsonl").write_text("\n".join(json.dumps(r) for r in results) + "\n", encoding="utf-8")
    report = summarize(results, version, llm.model, judge_checks)
    (out_dir / f"{stamp}-{version}.md").write_text(report, encoding="utf-8")
    print(report)
