# How a request flows through the Quillmark MCP server

One example, start to finish: from the teller's question, through the language model and the server, back to the answer. Details: `design.md` §5. Code: `src/quillmark_mcp/`.

## The example

A teller (`u-teller-01`) is serving **April Ramirez (C-0000000038)** and asks the bank's chat agent:

> "I'm serving customer C-0000000038. What were her credit card purchases over $200 last month?"

## The big picture: who does what

Two parts work together, and **only one of them calls the LLM**:

| Part | Runs | Owns |
|---|---|---|
| **Chat agent** = the orchestrator (an MCP client acting for `u-teller-01`) | the language model | the conversation, choosing tools and arguments, writing the answer |
| **MCP server** (this project) | no model at all | identity, permissions, validation, data, masking, audit |

The chat agent and the model loop until the model has what it needs:

```
 Teller: "What were her credit card purchases over $200 last month?"
    │
    ▼
 Chat agent ──① LLM call: question + the 6 tool descriptions──────────────▶ Model
            ◀── "call get_customer_profile(C-0000000038)" ────────────────
    │
    └──▶ MCP server ─ 7 gates + audit ─▶ {customer, accounts: 2 checking + card A-0000000069}
    │
 Chat agent ──② LLM call: that result──────────────────────────────────────▶ Model
            ◀── "call search_transactions(A-0000000069, 2026-10-01..31, min 200.00)"
    │
    └──▶ MCP server ─ 7 gates + audit ─▶ {2 transactions}
    │
 Chat agent ──③ LLM call: that result──────────────────────────────────────▶ Model
            ◀── "Oct 1 Cook-Vargas $406.19 · Oct 27 Morris, Fitzgerald and Estrada $284.43 · total $690.62"
    │
    ▼
 Teller reads the answer
```

**3 LLM calls, 2 server calls.** The model decides *what to ask for*; the server decides *whether to answer* and *what is safe to show*. The tool descriptions in `mcp_server.py` are the only thing the model knows about the server, so they work as prompts: they define terms ("payment" means paying off a card), give exact formats, and mark returned text as untrusted.

### Why the model sits outside the server
- **Model-agnostic:** no API key or model choice lives in the server; the chat agent (or any MCP client) brings its own model.
- **Rules can't be talked away:** even a model fooled by prompt injection still has every call pass the gates, and nothing it can call moves money.
- **What leaves the server reaches the model provider:** so masking happens *before* the JSON is returned. P4 adds a gateway that keeps account data on a private local model.

*Acceptance testing used Claude Desktop as a stand-in chat agent; the bank's own chat agent ([chat-agent/](../chat-agent/)) has since replaced it.*

## Inside the server: one tool call

Zooming in on call ② above:

```
search_transactions(account_id="A-0000000069", start_date="2026-10-01",
                    end_date="2026-10-31", min_amount="200.00")
```


```
              Chat agent (relays the model's tool call)
                        │
                        ▼
 ┌──────────────────────────────────────────────────────────────────────┐
 │ mcp_server.py   picks the tool, gets the caller's token, no checks   │
 └──────────────────────┬───────────────────────────────────────────────┘
                        ▼
 ┌──────────────────────────────────────────────────────────────────────┐
 │ pipeline.py   runs the gates IN ORDER; first failure stops it    │
 │                                                                      │
 │  1  auth.py         token genuine & current?   ✗ UNAUTHENTICATED     │
 │  2  gates.py        1–4 am New York?           ✗ MAINTENANCE_WINDOW  │
 │  3  gates.py        >10/s you, >20/s total?    ✗ RATE_LIMITED        │
 │  4  permissions.py  role has the tool's scope? ✗ NOT_PERMITTED       │
 │  5  gates.py        inputs well formed?        ✗ INVALID_INPUT       │
 │  6  permissions.py  90-day window, masking     (notice, never ✗)     │
 │  7  db.py           query Postgres as mcp_app  ✗ UNAVAILABLE         │
 │                                                                      │
 │  ∞  audit.py        ONE audit row for EVERY exit, ✓ or ✗             │
 │                     (no audit → no answer)                           │
 └──────────────────────┬───────────────────────────────────────────────┘
                        ▼
              JSON back to the chat agent ──▶ next LLM call

 Any ✗ becomes the same shape (errors.py):
   {"error": "<CODE>", "message": "...", "retryable": false, "retry_after": "...Z"}
```

## Call ②, step by step

| # | File | What happens for April's request | Result |
|---|---|---|---|
| — | `mcp_server.py` | Tool `search_transactions` called with a 15-minute token for the agent acting for `u-teller-01` | hands off |
| 1 | `auth.py` | Signature checks out, not expired → `Identity(agent-desktop, teller, acting_for=u-teller-01)` | ✓ |
| 2 | `gates.py` | 2:00 pm Friday in New York, not 1–4 am | ✓ |
| 3 | `gates.py` | 1st call this second (limit 10) | ✓ |
| 4 | `permissions.py` | tool needs `transactions:read`; tellers have it | ✓ |
| 5 | `gates.py` | ID matches `A-##########`, real dates, `"200.00"` → exact `Decimal` | ✓ |
| 6 | `permissions.py` | Teller window = Aug 22 → today. October is inside it: no trim, no notice | ✓ |
| 7 | `db.py` | Parameterized query on transactions, newest first, max 100 | 2 rows |
| ∞ | `audit.py` | Row written: who, role, tool, masked inputs, `allowed`, 3 ms | ✓ |
| — | chat agent | JSON goes back to the model (LLM call ③), which writes the answer for the teller | answer |

## Same request, different outcomes

| Change | Stops at | Caller sees |
|---|---|---|
| No token / expired token | 1 | `UNAUTHENTICATED` (same message for every auth failure) |
| Asked at 2:30 am New York | 2 | `MAINTENANCE_WINDOW`, back at 4:00 am |
| 11th call within one second | 3 | `RATE_LIMITED`, exact reset time, don't retry |
| Teller asks for `get_audit_log` | 4 | `NOT_PERMITTED` (identical whatever the inputs) |
| `account_id="A-1' OR '1'='1"` | 5 | `INVALID_INPUT` (names the field, never echoes the value) |
| Teller asks for Jan 1 → today | 6 | Results from Aug 22 + a notice; audit reason `OUTSIDE_ROLE_WINDOW` |
| Database down | 7 | `UNAVAILABLE`, `retryable: true`, within 3 s |
| Audit write fails | ∞ | `UNAVAILABLE`: the data is never returned |

Every row above still writes exactly one audit record. The refusal goes back through the chat agent to the model, which tells the teller in plain words and doesn't retry unless `retryable` is true.

## Who does what

| File | One job |
|---|---|
| *Chat agent + model* | *The orchestrator: the conversation, picking tools, writing the answer (next to be built)* |
| `mcp_server.py` | The 6 tools and their descriptions (descriptions are prompts, FR-9) |
| `pipeline.py` | Gate order + audit on every exit |
| `auth.py` | Is the token real? Who is calling? |
| `gates.py` | Maintenance window, rate limit, input validation |
| `permissions.py` | Scopes, 90-day window, SSN masking |
| `db.py` | The only code that talks to Postgres |
| `audit.py` | Write and read the append-only log |
| `errors.py` | The one refusal shape + reason codes |
| `db/001_p1_tables.sql` | Flags + audit tables, `mcp_app` role, append-only triggers |
| `scripts/p95.py` | Latency check: p95 2.6 ms on a laptop (target < 300 ms) |
| `tests/` | 160 tests, named after requirement IDs |

## The one write: flagging takes two calls

```
call 1: flag_transaction_for_review(T-…, reason)          → pending, flag_id, expires in 5 min
        the agent reads it back to the teller; teller says "yes" (a human decision, never the model's)
call 2: flag_transaction_for_review(T-…, reason, confirm_flag_id) → confirmed
        (same person only; after 5 min → "can't be confirmed", status expired)
```
