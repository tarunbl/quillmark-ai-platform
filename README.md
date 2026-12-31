# Quillmark AI Platform

[![tests](https://github.com/tarunbl/quillmark-ai-platform/actions/workflows/tests.yml/badge.svg)](https://github.com/tarunbl/quillmark-ai-platform/actions/workflows/tests.yml)
![Python](https://img.shields.io/badge/Python-3.13-3776AB?style=flat&logo=python&logoColor=white)
![Postgres](https://img.shields.io/badge/Postgres_17-pgvector-4169E1?style=flat&logo=postgresql&logoColor=white)
![Anthropic](https://img.shields.io/badge/Anthropic-Claude_API-D97757?style=flat)
![Terraform](https://img.shields.io/badge/Terraform-AWS-844FBA?style=flat&logo=terraform&logoColor=white)
[![License: MIT](https://img.shields.io/badge/License-MIT-green?style=flat)](LICENSE)

> An MCP server and a RAG assistant for a regional bank, built around one constraint: staff can use AI to look things up, but nobody sees data their role doesn't already allow.

[Demo (2 min)](02-policy-rag/docs/p2-demo.mp4) · [Tarun Bahl on LinkedIn](https://www.linkedin.com/in/tarunbahl/)

Quillmark isn't a real bank. The customers, accounts and internal policies are synthetic. Regulation E and the Regulation Z section in the corpus are the real text.

## Background

I ran this like a client engagement, starting with a (role-played) discovery session with the bank's ops, compliance, card, IT, security and model risk leads. Tellers were spending around 2.5 minutes of a 6.5-minute call flipping between core banking and the CRM. They were also quoting old fees off the shared drive, and some had started pasting customer details into public chatbots. The [client brief](docs/client-brief.md) has the details.

There are two pieces so far.

**[01-mcp-server](01-mcp-server/)** sits between the chat agent and customer data. Each call goes through token auth, rate limits, scope checks and field masking, and gets written to an append-only audit table before anything is returned. If the audit write fails, the caller gets an error and no data. p95 was 6.3 ms on a t3.small.

**[02-policy-rag](02-policy-rag/)** answers policy questions. It runs hybrid search on Postgres (full-text plus pgvector) with the role filter in the SQL, and Claude Haiku writes the answer with citations. If a citation doesn't match a passage we sent, the answer is thrown out and the user gets "I don't know".

```mermaid
flowchart LR
    Staff[Bank staff] --> Agent[Chat agent]
    Agent <--> LLM[Claude]
    Agent --> MCP["MCP server<br/>auth, scopes, masking, audit"]
    MCP --> DB[("Core banking<br/>Postgres")]
    MCP --> RAG["Policy RAG<br/>guard, search, cite"]
    RAG --> Docs[("policy_chunks<br/>pgvector")]
    RAG <--> LLM2["Claude<br/>(separate key)"]
```

## Sample output

From the chat agent, signed in as a teller:

```
you › What is the overdraft fee?

agent › The overdraft fee is $32 per item, with at most 3 fees per day. No overdraft
        fee is charged if the account is overdrawn by $10 or less at the end of the
        business day.

        Source: Quillmark Fee Schedule, Table 4: Overdraft and returned items
                (effective 2026-10-01)

you › How many days do we have to file a suspicious activity report?

agent › I don't know. Please ask Compliance.
```

The second answer is in a document only Compliance can read. The teller isn't told that it exists.

## Numbers

Policy assistant, 31 questions, last run Dec 27:

| | Result | Target |
|---|---|---|
| Restricted or superseded passages retrieved | 0 | 0 |
| Right source in top 5 | 83% (20/24) | 85% |
| Correct refusals | 7/7 | 90% |
| Answers graded correct (LLM judge) | 23/23 | not set |
| p95 latency | 2.9 s and 3.4 s (two sets) | 6 s |

Retrieval missed the target. It scored 88% on the questions search was tuned against and 75% on ten new ones written afterwards, so I wouldn't read much into the 88. The [handover note](02-policy-rag/docs/handover.md) recommends a supervised pilot anyway and explains why.

## Write-ups

- [Getting retrieval from 69% to 83%](docs/case-studies/search-accuracy.md)
- [Where to put the access filter, and an HNSW problem](docs/case-studies/restricted-documents.md)

The decision logs are more detailed: [MCP server](01-mcp-server/docs/decisions.md), [policy RAG](02-policy-rag/docs/decisions.md).

## What's missing

- Login is faked. Whoever starts the chat agent picks the role. [security-flow.md](01-mcp-server/docs/security-flow.md) covers what changes with Okta or Entra.
- 24 answerable questions is a small set, and I haven't checked the LLM judge against human graders.
- The guard catches account numbers, SSNs and emails, but not names.
- I last deployed to AWS before adding the RAG piece. The Terraform includes it now, but I haven't run that version.

Next up are a card dispute agent with human approval (P3), a gateway that keeps customer data on a local model (P4), and an eval and red-team harness (P5). You'll see those labels in the docs. P1 and P2 are the two pieces above.

## Running it

You need Docker and [uv](https://docs.astral.sh/uv/). Set up the [MCP server](01-mcp-server/README.md#run-it-locally) first, since it creates the database, then the [policy RAG](02-policy-rag/README.md#run-it). The tests don't need an API key. GitHub Actions runs them on every push against a fresh database, and fails if any are skipped.

## Project structure

```
quillmark-ai-platform/
├── 01-mcp-server/          MCP server, tests, latency script
│   ├── chat-agent/         terminal chat client with its own tool loop
│   ├── db/                 audit and flag tables, roles, triggers
│   └── infra/              Terraform for AWS
├── 02-policy-rag/          ingestion, search, answers, eval runner
│   ├── corpus/             synthetic policies plus Reg E and Reg Z
│   └── evals/results/      saved eval runs, starting with the first
├── eval-datasets/          31 test questions with expected sources
├── shared/                 synthetic data generator, schema, Postgres setup
├── docs/                   client brief and case studies
└── tools/                  pre-publish check for secrets
```

## How it was built

I wrote the [core banking schema](shared/db/schema.sql), the [tool permissions](01-mcp-server/src/quillmark_mcp/permissions.py), the access rules in the RAG [search](02-policy-rag/src/quillmark_rag/search.py), and most of the [Terraform](01-mcp-server/infra/main.tf). I pair-programmed the rest with Claude, working from my requirements and design. Tests are named after the requirement they cover.

MIT licensed.
