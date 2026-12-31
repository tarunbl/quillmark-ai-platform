"""Measure p50/p95/p99 latency of the read tools on the local data (NFR-4: p95 < 300 ms).

What: runs a few hundred real calls through RequestPipeline.handle(): every gate, the
real database, and the audit write (it's part of every call, so it's part of the
latency). No LLM is involved: this measures the SERVER, not the model.

Run (Docker up, from 01-mcp-server):
    QUILLMARK_JWT_SECRET=local-dev-secret-change-me-32-bytes-min!! uv run python scripts/p95.py

Note: the audit rows are real and permanent (append-only). They're written as
caller "bench-p95" so Compliance can tell them apart from staff activity.

Why p95 and not the average: p95 is the time 95% of calls beat. Averages hide the slow calls staff remember;
p95 is what "it feels slow sometimes" looks like in numbers.
"""

import random
import statistics
import sys
import time

from quillmark_mcp import db
from quillmark_mcp.auth import issue_token
from quillmark_mcp.gates import RateLimiter
from quillmark_mcp.pipeline import RequestPipeline

CALLS = 300
SEED = 7  # same mix of calls every run, so numbers are comparable


def main() -> int:
    rng = random.Random(SEED)
    # A limiter with huge limits: we're timing the read path, not testing rate limits.
    pipeline = RequestPipeline(limiter=RateLimiter(per_caller=10**6, total=10**6))
    with db.pool().connection() as conn:
        customers = [r[0] for r in conn.execute("SELECT cust_id FROM customers ORDER BY cust_id")]
        accounts = [r[0] for r in conn.execute("SELECT acct_id FROM accounts ORDER BY acct_id")]

    token = issue_token("bench-p95", "advisor")  # 15 minutes is plenty for 300 calls
    calls = []
    for _ in range(CALLS):
        pick = rng.random()
        if pick < 0.3:
            calls.append(("get_customer_profile", {"customer_id": rng.choice(customers)}))
        elif pick < 0.6:
            calls.append(("get_account_summary", {"account_id": rng.choice(accounts)}))
        else:
            calls.append(("search_transactions", {"account_id": rng.choice(accounts),
                                                  "start_date": "2026-08-01", "end_date": "2026-11-20"}))

    pipeline.handle(calls[0][0], token, calls[0][1])  # warm-up: opens the pool's first connection
    timings, errors = {}, 0
    for tool, args in calls:
        t0 = time.perf_counter()
        result = pipeline.handle(tool, token, args)
        ms = (time.perf_counter() - t0) * 1000
        if "error" in result:
            errors += 1
        timings.setdefault(tool, []).append(ms)
        timings.setdefault("ALL", []).append(ms)

    print(f"{'tool':<22} {'n':>4} {'p50 ms':>8} {'p95 ms':>8} {'p99 ms':>8} {'max ms':>8}")
    for tool, ms in sorted(timings.items()):
        q = statistics.quantiles(ms, n=100, method="inclusive")  # q[49]=p50, q[94]=p95, q[98]=p99; inclusive: never beyond the real min/max
        print(f"{tool:<22} {len(ms):>4} {q[49]:>8.1f} {q[94]:>8.1f} {q[98]:>8.1f} {max(ms):>8.1f}")
    p95 = statistics.quantiles(timings["ALL"], n=100, method="inclusive")[94]
    print(f"\nerrors: {errors}   NFR-4 target p95 < 300 ms: {'PASS' if p95 < 300 and errors == 0 else 'FAIL'} ({p95:.1f} ms)")
    return 0 if p95 < 300 and errors == 0 else 1


if __name__ == "__main__":
    try:
        code = main()
    finally:
        db.pool().close()  # stop the pool's background threads cleanly
    sys.exit(code)
