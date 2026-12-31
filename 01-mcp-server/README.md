# MCP server for core banking data

This is the only way AI assistants at the bank get to customer data. The server checks who is asking, limits what comes back by role, and writes an audit row for every call, including the refused ones. It can't move money. The one thing it can write is a review flag on a transaction, and a person has to confirm that at the keyboard.

`chat-agent/` is the client: a terminal chat with its own tool loop, capped at 6 rounds per question.

## Tools

| Tool | Who | Notes |
|---|---|---|
| `get_customer_profile(customer_id)` | everyone | SSN is last 4 only, except for Compliance |
| `get_account_summary(account_id)` | everyone | Balance is computed from transactions; pending is returned separately |
| `search_transactions(account_id, start_date, end_date, min_amount?, merchant?)` | everyone | 100 rows max. Tellers get the last 90 days, with a notice if the range was cut |
| `flag_transaction_for_review(transaction_id, reason, confirm_flag_id?)` | everyone | First call creates a pending flag, second confirms it within 5 minutes |
| `search_policies(question)` | everyone | Calls the [policy RAG](../02-policy-rag/), which filters documents by role |
| `get_audit_log(start_date, end_date, user?)` | Compliance | Includes calls an agent made for someone |

## How a call is handled

```
auth → maintenance window → rate limit → scope → validate → role rules → query
                  audit row written on every exit
```

The order matters. An unauthenticated caller should never learn that core banking is in its batch window, for example, so auth comes first. There are tests for the cases where swapping two gates would change the answer.

The audit row is written before the data is returned. If that insert fails, the caller gets a retryable error and no data.

[process-flow.md](docs/process-flow.md) follows one real request all the way through. There's also the [architecture](docs/architecture.md), [requirements](docs/requirements.md), [design](docs/design.md) and [decision log](docs/decisions.md).

## Results

| | |
|---|---|
| p95 latency, laptop | 2.6 ms (300 calls through every gate, audit included) |
| p95 latency, t3.small | 6.3 ms, no errors (target 300 ms) |
| Tests | 189 for the server, 18 for the chat agent |
| Audit tampering | 7 of 7 attempts blocked, as the app role and as the table owner |
| Deploy | 14 resources in about 30 seconds, tested and ready about 2 minutes later |

The AWS numbers are from Nov 24, before the policy tool existed. All 160 tests at that time passed on the instance.

## Security notes

Anything unknown (role, tool, field) is refused or gets the most restricted view.

The server connects as `mcp_app`, which can read core data, insert into and read the audit log, and write flags. Withholding UPDATE and DELETE on the audit table stops the app, but not the table's owner, so there are triggers for that too. The TRUNCATE trigger went in after testing showed the owner could still wipe the log that way.

The flag confirmation runs in the chat agent's code and reads the keyboard directly. The model also asks in the chat, but a prompt injection could convince it that the teller already said yes, so that question doesn't count for anything.

The gates are real, but the login isn't. [security-flow.md](docs/security-flow.md) compares this build with one behind Okta or Entra ID.

## Run it locally

You need Docker and [uv](https://docs.astral.sh/uv/).

```bash
# 1. Database with the synthetic data (from the repo root)
cd shared/db && docker compose up -d
docker exec -i quillmark-db psql -U quillmark -d quillmark < schema.sql
docker exec -i quillmark-db psql -U quillmark -d quillmark < ../data/baseline/quillmark_baseline_v2.sql

# 2. This server's tables, its database role and the append-only triggers
cd ../../01-mcp-server
docker exec -i quillmark-db psql -U quillmark -d quillmark -v ON_ERROR_STOP=1 < db/001_p1_tables.sql
docker exec -i quillmark-db psql -U quillmark -d quillmark -X < db/check_append_only.sql   # expect 8 errors

# 3. Tests and latency
uv run pytest
QUILLMARK_JWT_SECRET='<at least 32 random characters>' uv run python scripts/p95.py
```

`search_policies` also needs the [policy RAG](../02-policy-rag/) loaded and a Claude key for the server. Put `QUILLMARK_POLICY_API_KEY=<key>` in `01-mcp-server/.env` and run `chmod 600 .env`, because the server won't read a key file that other users can open. Don't reuse the chat agent's key. The other tools work without any of this.

To connect Claude Desktop or another MCP client, run `uv run --directory <path-to>/01-mcp-server quillmark-mcp` with these set:

- `QUILLMARK_DEV_MODE=1`
- `QUILLMARK_DEV_USER`, e.g. `u-teller-01`
- `QUILLMARK_DEV_ROLE`: `teller`, `advisor` or `compliance`
- `QUILLMARK_DEV_AGENT`, e.g. `agent-desktop`
- `QUILLMARK_JWT_SECRET`

In dev mode the server mints a short-lived token for that person on each call, and the call then goes through the normal auth check.

## Deploy to AWS

You need [Terraform](https://developer.hashicorp.com/terraform/install), AWS CLI 2.32 or later (signed in with `aws login`) and the Session Manager plugin.

```bash
cd 01-mcp-server/infra
export TF_VAR_anthropic_api_key="..."   # the chat agent's key
export TF_VAR_policy_api_key="..."      # a different key, for policy questions
terraform init
terraform apply                         # 16 resources
aws ssm start-session --target <instance_id> --region us-east-2   # printed as the `connect` output
sudo grep -E "TESTS:|P95:|READY" /var/log/quillmark-boot.log    # on the instance
quillmark-chat
terraform destroy
```

I haven't run this since adding the policy tool, which took it from 14 resources to 16.

It builds one EC2 instance with no inbound rules. You reach it through Session Manager. The instance role can read three secrets and download one file from S3. Keys are read from Secrets Manager at run time, but they also end up in the Terraform state, so that's git-ignored here and would belong in an encrypted remote backend. The boot script loads the data and runs the tests and the latency check before installing the chat agent.

## What I'd change for production

- **Identity:** OIDC from Okta or Entra, RS256 tokens per request over HTTPS, and token exchange so the agent acts on behalf of a named person.
- **Rate limiting:** it's in memory, so it only works for one process. More than one needs Redis or a gateway.
- **Database calls:** they block, and `search_policies` holds a pooled connection while it waits for Claude. That's fine for a small pilot and not much beyond it.
- **Hosting:** Fargate and RDS behind a load balancer. I used one EC2 instance because it's up in minutes and costs about 2 cents an hour.
- **Observability:** the audit log is all there is. It needs request IDs, metrics and tracing.
- **Chat agent:** retries with backoff, a hard spend cap and conversation trimming.
- **CI:** there isn't any yet. The first AWS deploy caught a test collection error that had been sitting there for two days, and CI would have caught it the same day.

There's no search by customer name, on purpose. Tellers have already identified the customer by the time they ask, and a name search would let anyone browse.
