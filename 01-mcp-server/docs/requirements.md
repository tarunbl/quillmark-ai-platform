# P1 Requirements · MCP Server for Core Banking Data

**Client:** Quillmark Bank (fictional) · **Requested by:** Head of Digital Operations · **Status:** Agreed for build

## 1. Background
Quillmark staff waste time switching between the core banking system and the CRM to answer customer questions. The bank wants AI assistants to look up account information for staff. Compliance will only approve this if every lookup is controlled by role, masks personal data and leaves an audit trail. This server is the **only** way any Quillmark AI agent may reach customer data.

## 2. Users and roles
| Role | Who | May see |
|---|---|---|
| Teller | Branch staff | Account balances and the last 90 days of transactions for the customer they're serving. Masked SSN and account numbers. |
| Advisor | Relationship managers | Everything a teller sees, plus full transaction history and product holdings. Still masked. |
| Compliance | Compliance analysts | Everything, unmasked, plus the audit log. |
| Agent (service) | An AI agent acting for a staff member | Exactly what the staff member it acts for may see. Never more. |

## 3. Functional requirements
| ID    | Requirement                                                                                                                                                                                                                                                                                                                                                                                                        |
| ----- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| FR-1  | Expose an MCP tool `get_customer_profile(customer_id)` returning name, contact details and products, masked by role.                                                                                                                                                                                                                                                                                               |
| FR-2  | Expose `get_account_summary(account_id)` returning balance, status and account type.                                                                                                                                                                                                                                                                                                                               |
| FR-3  | Expose `search_transactions(account_id, start_date, end_date, min_amount?, merchant?)` returning matching card transactions, capped at 100 results.                                                                                                                                                                                                                                                                |
| FR-4  | Expose `flag_transaction_for_review(transaction_id, reason)`. This is the only write tool. It requires an explicit confirmation step before it takes effect.                                                                                                                                                                                                                                                       |
| FR-5  | Every request carries an authenticated identity (OAuth token) with a role; requests without a valid token are rejected.                                                                                                                                                                                                                                                                                            |
| FR-6  | Each tool declares the scopes it needs; a caller without the scope gets a clear "not permitted" error.                                                                                                                                                                                                                                                                                                             |
| FR-7  | Every tool call, allowed or denied, writes an audit record: timestamp, caller identity, role, tool, inputs (with PII masked), outcome, duration.                                                                                                                                                                                                                                                                   |
| FR-8  | Compliance users can query the audit log through a tool `get_audit_log(start, end, user?)`.                                                                                                                                                                                                                                                                                                                        |
| FR-9  | Tool descriptions are written so an LLM picks the right tool and arguments (they are effectively prompts).                                                                                                                                                                                                                                                                                                         |
| FR-10 | Tellers (and agents acting for them) see transactions from the last 90 days only. If a requested range starts earlier, return the 90-day portion with an explicit notice stating the cut-off date and that older history needs an advisor. A range entirely older than 90 days returns no rows plus the same notice. The audit record carries reason code `OUTSIDE_ROLE_WINDOW`. *(Source: Dana, discovery Nov 1)* |

## 4. Non-functional requirements
| ID | Category | Requirement |
|---|---|---|
| NFR-1 | Security | Least privilege: a role never receives fields it isn't entitled to, including in error messages. |
| NFR-2 | Security | All inputs are validated (types, ranges, formats); malformed input is rejected before it reaches the database. No string-built SQL. |
| NFR-3 | Privacy | SSNs show only the last 4 digits and real account numbers only the last 4, except for Compliance. `acct_id` is an internal reference, not an account number, and is shown in full (decisions.md, 2026-11-16). |
| NFR-4 | Performance | p95 response under 300 ms for read tools on the local synthetic dataset. |
| NFR-5 | Reliability | Database failures return a clean, retryable error. The server never crashes or leaks a stack trace to the caller. |
| NFR-6 | Auditability | Audit records are append-only; no tool can modify or delete them. |
| NFR-7 | Deployability | One command deploys to AWS with Terraform; one command tears everything down. Secrets are never stored in code. |
| NFR-8 | Data | Synthetic data only. |
| NFR-9 | Performance / Protection | Rate limits protect the shared core banking API (~50 req/s bank-wide): 10 requests/second per caller and 20 requests/second across the server. An over-limit call is refused with reason code `RATE_LIMITED`, `retryable: false`, and the exact UTC time the limit resets. Refusals are audited. *(Source: Grace, discovery Nov 1)* |
| NFR-10 | Availability | Between 1:00 and 4:00 am `America/New_York` (core banking batch window), tools refuse with reason code `MAINTENANCE_WINDOW`, `retryable: false`, a plain message that the service is offline, and the UTC time it is back. Refusals are audited. Times are stored in UTC; the window is checked in `America/New_York` so daylight saving is handled. *(Source: Grace, discovery Nov 1)* |

## 5. Out of scope
Moving money, opening or closing accounts, a user interface, real identity-provider integration (a local OAuth server or signed test tokens is acceptable).

## 6. Acceptance criteria
- [x] An agent answers "I'm serving customer C-0000000038. What were her credit card purchases over $200 last month?" correctly using the tools. *(Reworded 2026-11-20: no tool searches by name; the teller has already identified the customer. Passed 2026-11-20 in Claude Desktop: $406.19 Cook-Vargas Oct 1 and $284.43 Morris, Fitzgerald and Estrada Oct 27, total $690.62. Re-run 2026-11-23 through the bank's own chat agent, signed in as a teller: same two purchases.)*
- [x] A teller token calling `get_audit_log` is denied, and the denial is itself in the audit log.
- [x] No unmasked SSN appears in any non-Compliance response across the test suite.
- [x] Malformed inputs (bad dates, SQL fragments, huge limits) are rejected with clear errors.
- [x] p95 latency under 300 ms is measured and reported in the README. *(Local 2.6 ms; AWS t3.small 6.3 ms, 300 calls, 0 errors, 2026-11-24.)*
- [x] Deploy and tear-down on AWS both work from a clean checkout. *(2026-11-24: `terraform apply` → 14 resources; a fresh instance built from the repo passed all 160 tests and the acceptance query through the chat agent; `terraform destroy` → 14 destroyed, verified empty by tag.)*
- [x] A teller asking for Jan 1 to today gets only the last 90 days plus a notice naming the cut-off date; the audit record shows `OUTSIDE_ROLE_WINDOW`. An advisor asking the same gets the full range.
- [x] The 11th call in one second from one caller is refused with `RATE_LIMITED`, `retryable: false` and a reset time; the refusal is audited.
- [x] With the clock set to 2:30 am New York time (in both winter and summer), every tool returns `MAINTENANCE_WINDOW` with the time service resumes; at 4:00 am it works again.

## 7. Dependencies
Synthetic data and the database from `shared/` . P2 will add a `search_policies` tool to this server.

## 8. Open questions for the client
*Questions raised with the client while scoping P1, with the agreed answers.*

**Q1 (Nov 10, to Dana): Deposits in phase one.** Deposits are phase two, but without them every checking and savings account shows only fees, so tellers would see negative balances in the pilot. Options: add realistic deposits to the synthetic data now, or give each account a starting balance. Recommendation: deposits.
**Agreed answer (Dana):** add deposits, on three conditions: (1) for realistic balances only, with no deposit tools and nothing that moves money; tellers see deposits as read-only lines in the history; (2) realistic pattern: paychecks every two weeks, the odd larger deposit, balances mostly positive; (3) no more than about a day of work, or raise it with Dana. Reason: deposits carry into phase two; a starting balance would be thrown away. → FR-2 and FR-3 updated; synthetic data moves to baseline v2.
