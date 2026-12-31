# P1 Architecture

A walk-through of one real request through every module: [process-flow.md](process-flow.md). Design rationale: [design.md](design.md) and [decisions.md](decisions.md).

```mermaid
flowchart TD
    Staff[Teller / advisor / compliance] --> Agent[Chat agent · the orchestrator<br/>calls the LLM, acts as MCP client]
    Agent <-->|reasoning| LLM[LLM]
    Agent -->|tool call| Server[mcp_server.py<br/>6 tools, descriptions as prompts]
    Server --> Pipe[pipeline.py<br/>gates in fixed order]
    Pipe --> G1[1 auth.py<br/>signed token]
    G1 --> G2[2 gates.py<br/>maintenance window]
    G2 --> G3[3 gates.py<br/>rate limit]
    G3 --> G4[4 permissions.py<br/>scope check]
    G4 --> G5[5 gates.py<br/>input validation]
    G5 --> G6[6 permissions.py<br/>90-day window · masking]
    G6 --> G7[7 db.py<br/>parameterized SQL as mcp_app]
    G7 --> PG[(Postgres<br/>baseline v2 data)]
    Pipe -->|every exit| Audit[audit.py<br/>append-only audit_log]
    Audit --> PG
    Pipe -->|JSON result or refusal| Agent
```

## Components
| Module | Responsibility |
|---|---|
| *Chat agent (orchestrator)* | *Talks to staff, calls the LLM, picks the next tool and carries the staff member's identity. Lives in [chat-agent/](../chat-agent/)* |
| `mcp_server.py` | Declares the six tools and their descriptions; no checks, no SQL |
| `pipeline.py` | Runs gates 1–7 in order; writes one audit row per call inside the same transaction; never raises |
| `auth.py` | Verifies the token's signature, issuer, audience and expiry against the request clock |
| `gates.py` | Maintenance window (America/New_York), sliding-window rate limits, Pydantic input models |
| `permissions.py` | Scopes per tool, the teller 90-day window, SSN masking (pure functions) |
| `db.py` | The only database access: four queries, computed balances, two-step flags, pooled connections |
| `audit.py` | Masks inputs, writes and reads the append-only log |
| `errors.py` | One refusal shape and six reason codes |

## Data flow
Staff message → chat agent → LLM chooses a tool → the agent calls this server with the staff member's token → identity and role → gates → query → masking → audit row → response. The full SSN is read only for Compliance; every other role gets a value built from the last 4 digits, so the full number never leaves the database for them.

## Failure modes and how they're handled
| Failure | Handling |
|---|---|
| Missing, expired or forged token | `UNAUTHENTICATED`, same message for every cause |
| Core banking batch window (1–4 am ET) | `MAINTENANCE_WINDOW` with the UTC time service resumes |
| Runaway agent | `RATE_LIMITED` (10/s per caller, 20/s total), `retryable: false`, exact reset time |
| Out-of-role call | `NOT_PERMITTED` before inputs are read, so nothing about the record leaks |
| Malformed or injected input | `INVALID_INPUT` naming the field, never echoing the value |
| Database down or slow | `UNAVAILABLE`, `retryable: true`, within 3 s (pool wait) / 2 s (statement timeout) |
| Audit write fails | `UNAVAILABLE`; the data is not returned (no audit, no answer) |
| Unexpected exception | `UNAVAILABLE`, logged server-side; no stack trace to the caller |
