# P1 Decisions Log

One entry per important choice: the options, the decision and the trade-off behind it.

### 2026-11-06 · Teller 90-day window: partial results with a notice (FR-10)
- **Context:** tellers may see only the last 90 days; a request can span the cut-off.
- **Options:** (a) refuse the whole request; (b) return the 90-day portion with an explicit notice; (c) silently truncate.
- **Decision:** (b).
- **Why:** silent truncation makes a teller believe they saw everything. A full refusal forces a retry mid-call. Partial results plus a notice answer the customer now and say what's missing. Reason code `OUTSIDE_ROLE_WINDOW` lets us count how often staff need older history.
- **Revisit if:** Dana's pilot shows tellers ignore the notice, or most refusals come from one question type that advisors should own.

### 2026-11-06 · Rate limits: per caller and total, no automatic retry (NFR-9)
- **Context:** core banking allows ~50 req/s for the whole bank, shared by every system. An AI agent told "rate limited" tends to retry immediately.
- **Options:** total cap only; per-caller cap only; both.
- **Decision:** both: 10/s per caller, 20/s total. Errors carry `retryable: false` and the exact reset time.
- **Why:** per caller stops one runaway agent; the total cap keeps all callers together under our share of the bank-wide limit. Telling the agent not to retry and when the limit resets prevents a retry storm.
- **Revisit if:** load tests or the real core banking contract show a different share is available.

### 2026-11-06 · Maintenance window in America/New_York, not "EST" (NFR-10)
- **Context:** core banking is offline 1–4 am Eastern for batch processing.
- **Options:** fixed UTC offset (EST, UTC-5); server local time; named zone `America/New_York`.
- **Decision:** store times in UTC; check the window in `America/New_York`.
- **Why:** EST is wrong for eight months of the year (EDT, UTC-4), and server local time depends on where it's deployed. The named zone handles daylight saving.
- **Revisit if:** the vendor changes the batch window or publishes it in UTC.

### 2026-11-10 · Deposits in the synthetic data, not starting balances (FR-2)
- **Context:** without deposits, every checking and savings balance is negative (fees only), which would make tellers distrust the pilot on day one.
- **Options:** show balances only for credit cards; a starting balance per account; realistic deposits.
- **Decision:** realistic deposits (paychecks every two weeks, occasional larger ones), read-only. Agreed with Dana.
- **Why:** deposits carry into phase two, whereas a starting balance is throwaway; and tellers can answer "Did my paycheck arrive?". Cost: generator change, `deposit` added to the transaction type CHECK, new frozen baseline v2 (v1 is never overwritten).
- **Revisit if:** the work takes more than about a day (Dana's condition).

### 2026-11-10 · Balance definition and pending activity (FR-2)
- **Context:** all amounts are positive; the meaning of "balance" differs by account type.
- **Decision:** credit card = amount owed (purchases + fees − payments − completed refunds); checking/savings = money held (deposits − fees − purchases). *Corrected 2026-11-20: the original text said deposits − fees, written before baseline v2 removed debit-card accounts; checking now holds purchases directly (7,375 in v2), and the generator's own check uses deposits − fees − purchases. Caught before `db.py` was written; regression test `test_fr2_checking_purchases_reduce_the_balance`.* Completed transactions only; pending returned separately as `pending_total`.
- **Why:** computed, not stored (data model decision); returning pending separately follows the same rule as FR-10: never hide what the teller can't see.
- **Revisit if:** Dana wants an "available balance" (current minus pending) instead.

### 2026-11-10 · Flags keyed by flag_id with a status (FR-4)
- **Context:** a transaction may be flagged more than once over time, and FR-4 needs a confirmation step.
- **Options:** key by `tran_id` (one flag ever); own `flag_id` with status.
- **Decision:** `flag_id` key; `tran_id` and `status` (`pending_confirmation` → `confirmed` | `cancelled` | `expired` after 5 minutes) as columns.
- **Why:** repeat flags are legitimate; expiry stops a forgotten request being confirmed hours later.
- **Revisit if:** Compliance wants one open flag per transaction at a time (add a partial unique index).

### 2026-11-10 · Append-only audit: privileges plus trigger (NFR-6)
- **Context:** Postgres constraints check values, not operations, so they can't stop UPDATE or DELETE.
- **Decision:** the server connects as `mcp_app`, which has only INSERT and SELECT on `audit_log`; the table is owned by a separate migration role. A `BEFORE UPDATE OR DELETE` trigger raises an error, and TRUNCATE is revoked.
- **Why:** defense in depth. The table owner (or a superuser) bypasses privileges, so the trigger is a second, independent lock.
- **Revisit if:** audit moves to a managed append-only store (e.g. S3 Object Lock) in production.

### 2026-11-14 · Scopes named after what they write: `flags:write`, not `transactions:update` (FR-6)
- **Context:** the flag tool adds a row to `transaction_flags`; it never changes a transaction.
- **Options:** `transactions:update`; `flags:write`.
- **Decision:** `flags:write`.
- **Why:** a scope name is a promise. A reviewer reading "tellers have `transactions:update`" would assume tellers can edit transactions.
- **Revisit if:** a tool is added that really does change transactions (it would need its own, separately approved scope).

### 2026-11-14 · Permission check: allowlist, deny by default, tested against a hand-written table (FR-6)
- **Decision:** `is_permitted` refuses unknown roles and tools before any lookup; tests list the 13 allowed pairs by hand, never derived from `ROLE_SCOPES`.
- **Why:** a forgotten rule fails closed; a test built from the code can't catch the code's mistakes. Mutation check: removing the tool check failed exactly the two unknown-tool tests with `KeyError`.

### 2026-11-16 · Account numbers: keep `acct_id` visible; only real account numbers are masked (NFR-3)
- **Context:** NFR-3 says account numbers show only the last 4 outside Compliance. In P1, `acct_id` (e.g. `A-0000000001`) is the only account identifier AND the input to `search_transactions(account_id)`. Masking it to `****0001` would break the tool chain: the agent couldn't pass it to the next call.
- **Options:** (a) mask `acct_id` and add a lookup token; (b) keep `acct_id` visible as an internal reference; (c) mask only for some roles.
- **Decision:** (b). `acct_id` is a surrogate key, an internal reference created by Quillmark's system, not a real bank account number. NFR-3's account-number rule applies to real account and routing numbers, which P1's synthetic data doesn't hold. If one is added, it goes in a separate column, is masked to the last 4 outside Compliance, and is never a tool input.
- **Why:** the real account number is dangerous because, with the routing number, it can set up an ACH debit or a fake cheque. `acct_id` can't do anything outside Quillmark's system, so masking it protects nothing and breaks every multi-step lookup.
- **Residual risk:** sequential IDs are guessable (`A-...01` → `A-...02`). Mitigated by scopes (FR-6) and the audit log (FR-8) on every lookup, not by hiding the ID. PROD: random or opaque IDs would remove the guessing; the core banking system decides that, not us.
- **Revisit if:** real account numbers enter the data, or the core banking interface uses the real account number as its lookup key.

### 2026-11-18 · No audit, no answer (FR-7)
- **Context:** the pipeline fetches data, then writes the audit record. If the audit write fails (database busy, constraint error), the data is already in hand.
- **Options:** (a) return the data anyway and log the audit failure elsewhere; (b) return a retryable `UNAVAILABLE` instead of the data.
- **Decision:** (b). The audit row is written before anything is returned; if it fails, the caller gets `UNAVAILABLE` (retryable) and no data.
- **Why:** Helen's bar is that every call is audited. A lookup Compliance can't see is exactly what the audit log exists to prevent. A retryable error costs the teller seconds; an unaudited lookup costs the bank its evidence.
- **Revisit if:** audit writes move to an asynchronous, durable queue (e.g. a write-ahead file shipped to S3), where "accepted by the queue" can count as audited.

### 2026-11-18 · Audit inputs: masked by pattern, cut to 500 characters; tests roll back (FR-7, NFR-6)
- **Context:** FR-7 stores inputs "with PII masked". Most inputs are IDs and dates, but free text (a flag reason) could contain an SSN. Tests must write to `audit_log`, which can never be cleaned up.
- **Decision:** `mask_inputs` replaces SSN-shaped numbers (with or without dashes, not inside longer numbers) in every string and cuts strings to 500 characters; unknown types are stored as their type name. Database tests run as `mcp_app` inside a transaction that is rolled back.
- **Why:** when unsure, keep less. Rolling back is the only way to test an append-only table without leaving rows, and testing as `mcp_app` proves the real privileges.
- **Revisit if:** other PII types appear in inputs (card numbers, emails): extend the patterns, or use Presidio in P4.

### 2026-11-20 · Every gate uses the same clock, including token expiry (FR-5)
- **Context:** the pipeline passes one `now` to every gate, but PyJWT checked token expiry against the real clock. A test at "2:30 am New York" got `UNAUTHENTICATED` instead of `MAINTENANCE_WINDOW`.
- **Decision:** `authenticate(token, now)` checks `exp` and `iat` itself against the `now` it's given (60-second tolerance for a token issued slightly in the future); PyJWT still checks signature, issuer and audience.
- **Why:** one clock per request makes the gates consistent and every time-based rule testable (the same principle as the 90-day window).
- **Revisit if:** we move to Okta tokens with `nbf` (not before); add it to the same check.

### 2026-11-20 · Not found is a normal answer; the 100-row cap is tested by lowering it (FR-1–3)
- **Context:** a permitted teller asking for an unknown ID; and no baseline v2 account has more than 48 transactions, so the cap of 100 never triggers on real data.
- **Decision:** unknown IDs return `{"found": false, ...}` (allowed, audited), not a refusal: tellers may look up any customer, so existence isn't out-of-role (NFR-1 covers *forbidden* calls, which are refused before inputs are read). The cap test lowers it to 10 to prove the mechanism.
- **Why:** refusing "not found" as `NOT_PERMITTED` would confuse staff without protecting anything; and a test that can't fail on this data would prove nothing.
- **Revisit if:** a role is ever limited to specific customers (then not-found and forbidden must look identical), or P3's data adds high-volume accounts (test the real cap).

### 2026-11-20 · No search by name in P1; the acceptance query uses the customer ID (FR-1)
- **Context:** the acceptance query named "Jane Doe", but every P1 tool takes an ID; nothing searches customers by name.
- **Options:** (a) the teller gives the ID; (b) add a `find_customer(name)` tool with a new scope.
- **Decision:** (a). The query was reworded to "I'm serving customer C-0000000038 ..." and passed on Nov 20.
- **Why:** at the counter or on the phone the teller has already identified the customer in their own systems. A name search is a browsing tool: it widens what any teller can enumerate, needs its own scope, fuzzy-matching rules and abuse limits.
- **Revisit if:** Dana's pilot shows tellers want the agent to find customers (then: exact-match only, scoped, rate-limited and audited).

### 2026-11-20 · Local identity: dev mode mints a short-lived token per call (FR-5)
- **Context:** over stdio, Claude Desktop starts the server for one person and has no way to send an Okta token per request; a fixed token would expire after 15 minutes.
- **Decision:** with `QUILLMARK_DEV_MODE=1`, the server mints a fresh 15-minute token for the configured user (and agent) on each call, and every call still goes through `authenticate()`. Without the flag it refuses to start a call.
- **Why:** keeps the full gate pipeline honest in local demos without pretending to have an identity provider (out of scope, requirements §5).
- **Revisit if:** deployed (P1 Terraform): switch to streamable HTTP with per-request bearer tokens and leave dev mode off.

### 2026-11-20 · AWS shape for P1: one small EC2 instance, no open ports (NFR-7)
- **Context:** NFR-7 needs one-command deploy and teardown with no secrets in code. Budget ~$50–150 for all five projects; P1 ships Sat Nov 21.
- **Options:** (a) one EC2 instance running Postgres + the server in Docker, reached through SSM; (b) ECS Fargate + RDS + an HTTPS load balancer, with per-request bearer tokens over HTTP.
- **Decision:** (a). Terraform creates the instance, an IAM role for SSM, the JWT secret in Secrets Manager (generated by Terraform, never in a file), and a security group with NO inbound rules. Boot script installs Docker, loads baseline v2 and `001_p1_tables.sql`, and runs the tests, the p95 script and the server.
- **Why:** about one Terraform file, ~$0.02/hour, up and down in minutes, and nothing listening on the internet. (b) costs ~$1–2/day, takes 15–20 minutes per apply, and needs HTTP auth work that would push shipping to Sunday.
- **Revisit if:** P2/P4 need a shared always-on endpoint: move to (b), described as the production shape in the README (RDS for durability and backups, Fargate for restarts, Okta bearer tokens over HTTPS).

### 2026-11-20 · The interface is the bank's own chat agent; the gate module is a pipeline, not an orchestrator
- **Context:** in agentic systems "orchestrator" means the agent loop: the first point of entry, which calls the LLM, knows the tools and drives the flow. The P1 module of that name only ran one tool call through the gates, so the name pointed reviewers to the wrong place. Acceptance testing used Claude Desktop as the client, but the target product is a chat agent the bank owns.
- **Decision:** `orchestrator.py` → `pipeline.py` (`RequestPipeline`). The word "orchestrator" is reserved for the chat agent, built next: an MCP client that calls the LLM, carries the staff member's identity, and loops over this server's tools. P3's dispute agent is the platform's second orchestrator.
- **Why:** names should match the industry meaning; the server stays model-agnostic and the agent owns the model, the conversation and cost.
- **Revisit if:** the server ever needs to call a model itself (it shouldn't: that would move data to a provider without the gateway P4 adds).

### 2026-11-22 · Chat agent: its own project, terminal first, staff-list sign-in, confirmation enforced in code
- **Context:** the bank's interface is its own chat agent (decision of 2026-11-20). It needs a home, an interface, a way to know who is chatting, and protection against a model confirming a flag on its own.
- **Decision:** a separate uv project in `01-mcp-server/chat-agent/` (depends on `anthropic` and the MCP client; the server never imports a model SDK). Terminal chat first; a web chat for the portfolio can follow in wrap week. Dev sign-in picks from a small staff list; every tool call carries that person's identity, with the agent as `acting_for`. A flag **confirmation** is only sent after the staff member types yes in the terminal: enforced by the agent's code, not by the prompt. At most 6 tool rounds per staff message.
- **Why:** keeps the model on the client side (the server stays model-agnostic and cheaper to secure); a terminal is the fastest honest demo; code-level confirmation holds even if prompt injection fools the model; the round limit stops runaway loops (Tom's $2,400 weekend).
- **Revisit if:** the agent moves to a web UI (then confirmation becomes a button bound to the specific flag_id) or real SSO arrives.

### 2026-11-23 · Keep both confirmations for flags in P1: the chat read-back is a courtesy, the guard prompt is the control (CA-3)
- **Context:** the live run showed two "yes" prompts per flag: Claude's read-back in the chat, then `guard.py`'s ⚠ prompt. Declining at the ⚠ prompt blocked the flag even though Claude believed the teller had confirmed.
- **Options:** (a) keep both; (b) tell the model not to ask, leaving only the guard prompt; (c) drop the guard prompt and trust the model's read-back.
- **Decision:** (a) for P1. (c) is ruled out: the model's question can be skipped if prompt injection convinces it the teller already confirmed; the guard prompt is code, reads the keyboard directly, and runs on every flag call.
- **Revisit if:** tellers find the double prompt annoying, or the agent moves to a web UI (one button bound to the specific flag_id).

### 2026-11-24 · AWS region is us-east-2: the project account may only use its home region (NFR-7)
- **Context:** the first plan targeted us-east-1. Every read (`ssm:GetParameter`, `ec2:DescribeImages`) was refused with an explicit deny from a service control policy. The account is an AWS "project" account inside the author's own free-plan organization, whose home region is us-east-2 (Ohio).
- **Options:** (a) move to us-east-2; (b) change the organization's policy to allow us-east-1.
- **Decision:** (a). The guardrail is sensible (it keeps resources in one place), and the region is defined once in `locals` so it can't drift between the provider, the boot script and the outputs.
- **Lesson:** `terraform plan` only reads; 13 of 14 resources "planned" fine in a region where `apply` would have failed. Diagnose access errors by reading who denied the call (an SCP explicit deny beats any allow).

### 2026-11-24 · Code reaches the instance as a zip in a private S3 bucket; code changes rebuild the instance (NFR-7)
- **Context:** the repo isn't on GitHub yet, so the instance can't clone it.
- **Options:** (a) Terraform zips the needed folders (excluding `.env`, state, local caches, notes and other projects) and uploads them to a private bucket the instance alone may read; (b) publish first and `git clone` at boot; (c) bake a custom machine image.
- **Decision:** (a), with `apply -replace=aws_instance.mcp` after code changes, because the boot script runs only once. Every deploy is therefore a fresh machine that reruns the full test suite.
- **Revisit if:** the repo is public (then b), or boot time matters (then c, or containers on ECS).

### 2026-11-24 · pytest looks only in `tests/` (testpaths)
- **Context:** the first AWS boot reported 3 collection errors. Since the chat agent was added inside `01-mcp-server/` (Nov 22), pytest from that folder also tried to import the chat agent's tests, whose package isn't installed in the server's environment. It failed the same way on the laptop; nobody had rerun the server suite since.
- **Decision:** `testpaths = ["tests"]` in `pyproject.toml`; each project runs its own suite in its own environment.
- **Lesson:** a clean deploy that runs the tests catches what a long-lived laptop setup hides. CI on every push (stretch) would have caught it on Nov 22.

### 2026-11-24 · Anthropic key passed as a sensitive Terraform variable (NFR-7)
- **Context:** the key must reach Secrets Manager without being written into code.
- **Options:** (a) `TF_VAR_anthropic_api_key` from the environment, marked `sensitive`; (b) create the secret empty and set its value by hand with the CLI.
- **Decision:** (a): one command, never shown in plan output. Trade-off: the value is stored in the local Terraform state, which is git-ignored.
- **Revisit if:** state moves to a shared backend (use encrypted S3 state with locking) or the provider's write-only secret attributes are adopted, which keep the value out of state.
