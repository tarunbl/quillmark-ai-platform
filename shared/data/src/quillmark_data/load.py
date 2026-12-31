"""Load the synthetic Quillmark Bank dataset into the shared Postgres database.

Runs the full pipeline: generate() builds customers, accounts and transactions
from the fixed seed, check() asserts the cross-row rules, and load() writes the
rows to Postgres. Nothing is written unless every check passes.

Where it fits: populates the shared database (`shared/db`) that P1 (MCP
server) and P3 (dispute agent) query. The loaded data is then exported with
pg_dump as the frozen baseline that P5's evaluations restore from.

Key concepts:
- Parameterized queries: SQL and values are sent separately (`%(col)s`
  placeholders), so names like O'Brien can't break the SQL and untrusted input
  can't inject it. Never build SQL with f-strings.
- Load order follows the foreign keys: customers -> customers_pii -> accounts -> transactions.
- One connection is one database transaction: psycopg commits only if the
  whole block succeeds and rolls everything back otherwise.
- Re-runnable: TRUNCATE ... CASCADE empties the tables first, so a second run
  replaces the data instead of duplicating it.

Usage (from shared/data, with Postgres running):
    uv run python -m quillmark_data.load
"""
import psycopg

from quillmark_data.generate import generate, check, make_customers_pii, check_pii

# PROD: credentials in source code end up in git history and are shared with
# everyone who can read the repo. Local practice database only; from P1 on,
# read the connection string from an environment variable (e.g. DATABASE_URL)
# or a secrets manager, never from the code.
DB_URL = "postgresql://quillmark:quillmark@localhost:5432/quillmark"


def load(customers, customers_pii, accounts, transactions) -> None:
    with psycopg.connect(DB_URL) as conn:
        with conn.cursor() as cur:
            # CASCADE also empties tables that reference these (refunds today, and
            # any added later). Right for rebuilding the baseline; never use it
            # in application code.
            cur.execute("TRUNCATE transactions, accounts, customers CASCADE")
            cur.executemany(
                "INSERT INTO customers (cust_id, name, type, cust_status, ssn_last4, phone, email, start_dt, end_dt)" 
                " VALUES (%(cust_id)s, %(name)s, %(type)s, %(cust_status)s, %(ssn_last4)s, %(phone)s, %(email)s, %(start_dt)s, %(end_dt)s)",
                customers,
            )
            # Baseline v2 adds full (synthetic) SSNs, readable only by Compliance.
            # Loaded right after customers, because customers_pii references them.
            cur.executemany(
                "INSERT INTO customers_pii (id, cust_id, ssn) VALUES (%(id)s, %(cust_id)s, %(ssn)s)",
                customers_pii,
            )
            cur.executemany(
                "INSERT INTO accounts (acct_id, cust_id, acct_name, acct_type, acct_status, start_dt, end_dt)" 
                " VALUES (%(acct_id)s, %(cust_id)s, %(acct_name)s, %(acct_type)s, %(acct_status)s, %(start_dt)s, %(end_dt)s)",
                accounts,
            )
            cur.executemany(
                "INSERT INTO transactions (tran_id, acct_id, type, tran_amt, tran_dt, descr, merchant_name, merchant_cat, tran_status)" 
                " VALUES (%(tran_id)s, %(acct_id)s, %(type)s, %(tran_amt)s, %(tran_dt)s, %(descr)s, %(merchant_name)s, %(merchant_cat)s, %(tran_status)s)",
                transactions,
            )

if __name__ == "__main__":
    c, a, t = generate()
    check(c, a, t)
    p = make_customers_pii(c)
    check_pii(c, p)
    load(c, p, a, t)
    print("loaded", len(c), "customers,", len(p), "PII rows,", len(a), "accounts,", len(t), "transactions")