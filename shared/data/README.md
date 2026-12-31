# Quillmark Synthetic Data Generator

Generates realistic, fully synthetic customers, accounts, card transactions and refunds for Quillmark Bank (fictional), and loads them into the shared Postgres database (`shared/db`). This data backs P1 (MCP server) and P3 (dispute agent), and is the baseline for P5's evaluations. No real customer data is used.

## Reproducibility
- The generator uses a **fixed random seed**, so every run produces exactly the same dataset.
- The baseline dataset is **never changed**, even once the code is final. P5 compares eval scores across weeks, and those comparisons are only meaningful if the data underneath stays identical.
- Additional test data is generated with a **different seed** as a separate dataset; the baseline stays untouched.

## Consistency rules
The generator guarantees that the data is internally consistent:

| # | Rule |
|---|---|
| 1 | An account is never opened before its customer joined the bank. |
| 2 | A transaction never occurs before its account was opened. |
| 3 | No new transactions after an account's `end_dt` (closed accounts). |
| 4 | Fees and payments have no merchant and no merchant category; only purchases do. |
| 5 | Refunds apply only to purchases, never to fees or payments. |
| 6 | The **total** of all refunds on a purchase never exceeds the original amount. |
| 7 | A refund is never issued before the purchase it refunds. |
| 8 | No refunds are issued after the account is closed. |

These rules complement the database constraints in `shared/db/schema.sql`: the database enforces single-row rules, the generator enforces rules that span rows and tables.

## Planted dispute cases
To give P3 and P5 real cases to find, the generator deliberately plants known problems:

| Case | How it is planted | Maps to P3 dispute type |
|---|---|---|
| Duplicate charge | Same account, merchant and amount, a few minutes apart | Duplicate charge |
| Incorrect amount | A purchase whose amount differs from what the customer expected | Incorrect amount |

**Planted transactions look exactly like normal ones.** They carry no special ID pattern, type or flag, so the agent can't read the answer from the data (that would be *data leakage* and would make evals meaningless).

Instead, the generator writes a separate **answer key** to `eval-datasets/`, listing each planted transaction ID and its case type. Only the eval harness reads it; the agent never sees it.

## Volume
| Entity | Target |
|---|---|
| Customers | ~500 |
| Accounts | ~1,000 (1–3 per customer, about 2 on average) |
| Transactions | ~20,000 (about 20 per account on average) |

Transaction counts **vary by account**, from quiet accounts with a handful of transactions to busy ones with many, to simulate real-world behaviour.

## Usage

### Prerequisites
- Postgres running from `shared/db` (`docker compose up -d`, or `docker compose start` if the container already exists), with `schema.sql` applied.
- Python dependencies installed: `uv sync` from `shared/data`.

### Generate and check (no database)
```bash
cd shared/data
uv run python -m quillmark_data.generate
```
Builds the dataset in memory, runs every consistency check and prints the counts. Nothing is written anywhere.

### Load into Postgres
```bash
cd shared/data
uv run python -m quillmark_data.load
```
Generates, checks and loads in one step. The load runs in a single database transaction: if any check or insert fails, nothing is written. It empties the tables first, so it is safe to re-run.

### Expected result
Baseline v2 (Nov 12): no debit card accounts; deposits on checking and savings; full SSNs in `customers_pii`.

| Table | Rows |
|---|---|
| customers | 500 |
| customers_pii | 500 |
| accounts | 982 |
| transactions | 24,052 (incl. 3,216 deposits) |

*(v1, Oct 30: 500 customers, 996 accounts, 20,812 transactions, no PII rows.)*

Verify in psql:
```sql
SELECT count(*) FROM customers;
SELECT count(*) FROM customers_pii;
SELECT count(*) FROM accounts;
SELECT count(*) FROM transactions;
```
Different counts mean the generator code (or the Faker version) has changed, and the data no longer matches the baseline.

### Baseline snapshot
The eval baseline is a data-only `pg_dump` of the loaded tables, not a re-run of the generator. A Faker upgrade or any code change can alter the generated rows; the dump can't change.

Create the snapshot (once, after the first verified load):
```bash
mkdir -p shared/data/baseline
docker exec quillmark-db pg_dump -U quillmark -d quillmark --data-only \
  -t customers -t customers_pii -t accounts -t transactions > shared/data/baseline/quillmark_baseline_v2.sql
```

Restore it (P5, or to reset the database to the baseline):
```bash
docker exec -i quillmark-db psql -U quillmark -d quillmark \
  -c "TRUNCATE transactions, accounts, customers CASCADE"
docker exec -i quillmark-db psql -U quillmark -d quillmark \
  < shared/data/baseline/quillmark_baseline_v2.sql
```

Current baseline: **v2**. Never overwrite `quillmark_baseline_v2.sql`. A new baseline is a new file (`_v3`) with a decision-log entry explaining why.
