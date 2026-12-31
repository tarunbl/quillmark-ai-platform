# Technical Design

*Written before any code and reviewed before implementation. Kept to 1–2 pages.*

## 1. Summary
An MCP server that gives Quillmark tellers, advisors and their AI assistants one way to look up customer profiles, account balances and card transactions, replacing the switch between core banking and the CRM. Every call is authenticated, limited to what the caller's role may see (tellers see 90 days; SSNs and account numbers are masked outside Compliance), and audited; the only change it can make is flagging a transaction for review, after confirmation. Success means lookups under 1 minute in the demo, p95 response under 300 ms, and zero out-of-role data across the test suite.

## 2. Requirements coverage
| Requirement ID        | How the design meets it                                                                         | How it will be tested                                                                                                                       |
| --------------------- | ----------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------- |
| FR-10                 | Gate 6 trims the date range for tellers and adds a `notice`; audit reason `OUTSIDE_ROLE_WINDOW` | `test_fr10_teller_range_trimmed_with_notice`, `test_fr10_advisor_sees_full_range`, `test_fr10_range_entirely_old_returns_empty_with_notice` |
| NFR-9                 | Gate 3, per-caller and total limits, `retryable: false` + `retry_after`                         | `test_nfr9_eleventh_call_per_second_refused`, `test_nfr9_total_cap_across_callers`, `test_nfr9_refusal_audited`                             |
| NFR-10                | Gate 2, window checked in `America/New_York` with times stored in UTC                           | `test_nfr10_refused_at_230am_winter`, `test_nfr10_refused_at_230am_summer`, `test_nfr10_open_at_4am`                                        |
| FR-7                  | Audit wraps the pipeline; one record per call, every exit                                       | `test_fr7_every_refusal_code_writes_one_audit_record`                                                                                       |
| FR-1 | Tool in `mcp_server.py`; profile query in `db.py`; masked by role in `permissions.py` | `test_fr1_teller_profile_masked`, `test_fr1_compliance_profile_unmasked` |
| FR-2 | Balance computed in `db.py` per account type (section 4), with `pending_total` | `test_fr2_credit_card_balance_owed`, `test_fr2_checking_balance_held`, `test_fr2_pending_returned_separately` |
| FR-3 | Parameterized query, capped at 100 rows, deposits included | `test_fr3_filters_by_amount_and_merchant`, `test_fr3_capped_at_100` |
| FR-4 | `transaction_flags` with `pending_confirmation` → `confirmed`, 5-minute expiry | `test_fr4_flag_needs_confirmation`, `test_fr4_expired_flag_cannot_be_confirmed` |
| FR-5 | Gate 1 in `auth.py`: signature and expiry | `test_fr5_missing_token_rejected`, `test_fr5_expired_token_rejected` |
| FR-6 | Gate 4: scopes per tool in `permissions.py`, deny by default | `test_fr6_scope_denied` (generated for every role × tool) |
| FR-8 | `get_audit_log` for Compliance only | `test_fr8_compliance_reads_audit`, `test_fr8_teller_denied_and_denial_audited` |
| FR-9 | Tool descriptions define terms (e.g. "payment" = paying off a card) and mark returned text as untrusted | Reviewed by hand; agent acceptance query on Saturday |
| NFR-1 | Same `NOT_PERMITTED` answer whatever the inputs; messages never include out-of-role data | `test_nfr1_forbidden_call_reveals_nothing` |
| NFR-2 | Gate 5: Pydantic models; parameterized SQL only | `test_nfr2_bad_date_rejected`, `test_nfr2_sql_fragment_rejected` |
| NFR-3 | Masking in `permissions.py`, applied to every result | `test_nfr3_no_full_ssn_outside_compliance` |
| NFR-4 | Duration recorded in every audit record | p95 script over a few hundred calls; result in README |
| NFR-5 | Query timeout; `UNAVAILABLE`, `retryable: true` | `test_nfr5_db_down_returns_clean_error` |
| NFR-6 | `mcp_app` has INSERT and SELECT only, plus a trigger | `test_nfr6_audit_update_rejected`, `test_nfr6_audit_delete_rejected` |
| NFR-7 | Terraform apply and destroy | Run from a clean checkout on Sunday |
| NFR-8 | Synthetic data only (baseline v2) | Inspection |

## 3. Components
*A one-page walk-through of a real request through every module: `process-flow.md`.*

| Module | Responsibility | Requirements |
|---|---|---|
| *Chat agent* (separate component, the orchestrator) | Talks to staff, calls the LLM, chooses tools, and calls this server with the staff member's identity. Owns the model and the conversation; the server never calls a model. | FR-9, acceptance |
| `mcp_server.py` | Defines the four tools and their descriptions (the "prompts" the LLM reads). Each tool only declares its inputs and calls the pipeline; no checks or SQL here. | FR-1–4, FR-8, FR-9 |
| `pipeline.py` | Runs the gates in order (design §5.1) for every call and wraps them in the audit (`try/finally`), so every exit writes exactly one record. | FR-7, ordering |
| `auth.py` | Checks the token's signature and expiry; returns the caller's identity and role. | FR-5 |
| `gates.py` | Operational gates: maintenance window (`America/New_York`), rate limiter (per caller and total), input validation (Pydantic models). | NFR-2, NFR-9, NFR-10 |
| `permissions.py` | Scope check per tool, the teller 90-day window, and field masking by role. Pure functions, no I/O, so every rule is unit-tested. | FR-6, FR-10, NFR-1, NFR-3 |
| `db.py` | The only module that talks to Postgres. Parameterized queries only; result caps; database errors become a retryable `UNAVAILABLE`. | NFR-2, NFR-5 |
| `audit.py` | Writes one append-only audit record per call (identity, role, tool, masked inputs, outcome, reason code, duration); serves `get_audit_log` for Compliance. | FR-7, FR-8, NFR-6 |
| `errors.py` | The shared refusal format (design §5.2) and the list of reason codes. | NFR-1, NFR-5 |

Not in the server: presenting answers to staff. That's the job of the AI assistant (the MCP client), which reads the structured JSON the server returns.

## 4. Data model

**Reused from `shared/db` :** `customers` (SSN last 4 only), `customers_pii` (full SSN, Compliance only), `accounts`, `transactions`, `refunds`. Change for P1: `deposit` added to the transaction `type` CHECK, with deposits on checking and savings in **synthetic data baseline v2** (v1 stays frozen). Agreed with Dana, Nov 10.

**New: `transaction_flags`** (FR-4)
| Column | Type | Notes |
|---|---|---|
| `flag_id` | TEXT PK | A transaction can be flagged more than once over time |
| `tran_id` | TEXT FK → transactions | |
| `reason` | TEXT NOT NULL | Treated as data, never instructions |
| `status` | TEXT CHECK | `pending_confirmation` → `confirmed` \| `cancelled` \| `expired` |
| `requested_by`, `requested_role` | TEXT NOT NULL | The person the agent acts for |
| `created_at`, `expires_at` | TIMESTAMPTZ NOT NULL | `expires_at` = created + 5 minutes |
| `confirmed_at` | TIMESTAMPTZ | Empty until confirmed |

**New: `audit_log`** (FR-7, NFR-6), append-only
| Column | Type | Notes |
|---|---|---|
| `audit_id` | BIGINT identity PK | |
| `ts` | TIMESTAMPTZ NOT NULL | Stored in UTC |
| `caller_id`, `role` | TEXT NOT NULL | `acting_for` set when an agent calls on a person's behalf |
| `tool` | TEXT NOT NULL | |
| `inputs` | JSONB | PII masked before writing |
| `outcome` | TEXT CHECK | `allowed` \| `refused` \| `error` |
| `reason_code` | TEXT | e.g. `RATE_LIMITED`, `OUTSIDE_ROLE_WINDOW`; empty when allowed with no notice |
| `duration_ms` | INTEGER | Feeds the p95 measurement (NFR-4) |

Append-only enforcement: the server connects as `mcp_app` with INSERT and SELECT only; the table is owned by a separate migration role; a `BEFORE UPDATE OR DELETE` trigger raises an error; TRUNCATE is revoked.

**Computed balance** (FR-2), completed transactions only, `pending_total` returned alongside:
- Credit card (amount owed) = purchases + fees − payments − completed refunds
- Checking, savings (money held) = deposits − fees − purchases *(corrected 2026-11-20 for baseline v2; see decisions.md)*

**Resolved (baseline v2):** debit-card accounts were removed; checking holds purchases directly.

## 5. Key flows

### 5.1 Request pipeline (every tool call)
Every tool call passes the same gates, in this order. A call stops at the first gate it fails.

| #   | Gate                                                                      | Why it sits here                                                                                                                                                                                                           | On failure                       |
| --- | ------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------- |
| 1   | **Authenticate** the token (FR-5)                                         | Every later gate needs to know who is calling. A local signature check, so it works even while core banking is offline. Unauthenticated callers learn nothing, not even that the system is down.                           | `UNAUTHENTICATED`                |
| 2   | **Maintenance window** (NFR-10)                                           | Cheap, and reveals nothing about customers. No point doing more work if core banking is offline 1–4 am `America/New_York`.                                                                                                 | `MAINTENANCE_WINDOW`             |
| 3   | **Rate limit**: per caller (10/s), then total (20/s) (NFR-9)              | Needs the caller's identity from gate 1. Stops a runaway agent before it costs anything.                                                                                                                                   | `RATE_LIMITED`                   |
| 4   | **Scope check** (FR-6)                                                    | Refuse callers who may not use this tool before doing any work for them (cost) and before error messages reveal how the tool works or whether a record exists (leakage, NFR-1). Every forbidden call gets the same answer. | `NOT_PERMITTED`                  |
| 5   | **Validate inputs** (NFR-2)                                               | Reject bad dates, oversized limits or SQL fragments before any logic or query sees them. The 90-day rule needs a real date.                                                                                                | `INVALID_INPUT`                  |
| 6   | **Apply role rules**: 90-day teller window (FR-10), field masking (NFR-3) | Needs a valid date and a known role. The window trims the range and adds a notice; it doesn't refuse.                                                                                                                      | notice, not an error             |
| 7   | **Query, then mask the result**                                           | Only after every gate has passed. Parameterized SQL only.                                                                                                                                                                  | `UNAVAILABLE` (retryable, NFR-5) |
| ∞   | **Audit** (FR-7)                                                          | Wraps gates 1–7 like `try/finally`, so every exit, allowed or refused, writes exactly one record with its reason code. Auditing only at the end would skip every early refusal.                                            | (always runs)                    |

### 5.2 One refusal format for every tool
All refusals share one shape, so callers (and AI agents) handle them the same way and the audit log can count them by reason:

```json
{
  "error": "RATE_LIMITED",
  "message": "Too many requests from your session. Try again after 2026-11-06T21:15:03Z.",
  "retryable": false,
  "retry_after": "2026-11-06T21:15:03Z"
}
```

- `error`: a fixed reason code from the table above.
- `message`: plain language for staff; never includes data the caller isn't entitled to (NFR-1).
- `retryable`: `false` for rate limit and maintenance, so agents don't retry in a loop; `true` only for transient database errors (NFR-5).
- `retry_after`: UTC time, when known.

The 90-day window isn't a refusal; it returns results plus a `notice` field, e.g. `"Showing transactions from 2026-08-08. Older history requires an advisor."`

## 6. Risks and how you'll handle them
| # | Risk | Mitigation |
|---|---|---|
| 1 | **Postgres slow or down** | Every query has a timeout; a failure returns `UNAVAILABLE` with `retryable: true` and no stack trace (NFR-5); the audit records it. |
| 2 | **Prompt injection** via text the server returns (merchant names, descriptions, flag reasons) | The server can't stop an agent being fooled, so it **contains** the damage: every call is limited to the person's role, nothing moves money, and the one write action needs human confirmation (FR-4). Returned text is data, never instructions; tool descriptions say these fields are untrusted (FR-9). Attack tests in P5. |
| 3 | **Wrong permissions** expose data to the wrong role (reads are the bigger risk than writes) | Deny by default: an unlisted role or tool gets `NOT_PERMITTED`. Tests generated from a role × tool table, so every combination is checked. Masking applied to every result after the query (NFR-3). Acceptance test: no unmasked SSN in any non-Compliance response. |
| 4 | **Bad synthetic data** makes the demo look wrong (negative checking balances with no deposits; debit purchases that never reduce checking; messy merchant names, per Priya) | Baseline v2 adds deposits and fixes the debit card link; the generator's `check()` asserts that balances are mostly positive and that every debit purchase reduces a checking account. Baseline frozen once checks pass. |
| 5 | **Gates run in the wrong order**, so a caller gets the wrong refusal or learns something it shouldn't | One test per case where order changes the answer, e.g. a teller calling `get_audit_log` at 2:30 am gets `MAINTENANCE_WINDOW`, not `NOT_PERMITTED`; an unauthenticated call at 2:30 am gets `UNAUTHENTICATED`. |

