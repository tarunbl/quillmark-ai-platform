# Decisions · synthetic data generator (`shared/data`)

*Choice, alternative, why.*

| Date | Choice | Alternative | Why |
|---|---|---|---|
| 2026-10-27 | Fixed `ANCHOR` date (2026-11-01 UTC) for every generated date | Relative dates ("-10y", "now") | Relative dates drift on every run, so the eval answer key would stop matching the data |
| 2026-10-27 | Freeze the generated output + answer key as the baseline | Regenerate on demand | Any code change that alters the number or order of random draws reshuffles every row after it; the seed alone doesn't guarantee the same data |
| 2026-10-27 | `OrderedDict` for weighted picks | Plain `dict` | Faker requires a guaranteed order so the same seed always picks the same option |
| 2026-10-27 | US phones: +1, first digit 2–9, then 9 random digits | `numerify` with a regex-like pattern | Real area codes never start with 0/1; `numerify` only understands `#`, not regex |
| 2026-10-27 | Date chain: customer start ≤ account start ≤ account end ≤ customer end (or ANCHOR) | No cross-table ordering | An account can't exist outside its customer's relationship with the bank |
| 2026-10-27 | Cross-table rules enforced by the generator + `assert` checks now; DB trigger later | CHECK constraints | CHECK sees one row of one table; triggers add defense in depth once P1/P3 also write to these tables |
| 2026-10-27 | Global account IDs (`A-…`) | Customer-based IDs (`A-0001-1`) | The FK already stores ownership; IDs that reveal the customer leak information to anyone who sees an account number |
| 2026-10-28 | IDs zero-padded to 10 digits (customers and accounts) | 4 digits | 4 digits cap at 9,999, and wider IDs then sort wrongly as text ("A-10000" before "A-2000") |
| 2026-10-28 | `ACCT_NAMES[acct_type]` | `ACCT_NAMES.get(acct_type)` | Fail fast: a missing type raises KeyError at the cause instead of a NOT NULL error much later |
| 2026-10-28 | Customer data depends on generation order, not ID | Regenerate single customers | Customer 2 is built from the second batch of random numbers; another reason to freeze the baseline |
| 2026-10-28 | Known simplification: an account's open date is random between customer start and `latest` | Account 1 opens on the customer's start date | Real customers join by opening an account; fine for P1–P3, fix later if a reviewer would notice |
| 2026-10-28 | Known simplification: account `closed` weight 10% regardless of age | Older accounts more likely closed | Simple and defensible for now |
| 2026-10-28 | Transactions: purchases on credit + debit cards; payments on credit cards (posted on the card paid off); fees on any account | Purchases on checking too | Debit cards spend from checking in real life; modelled as separate accounts, so purchases stay on the cards. P3 disputes are card disputes |
| 2026-10-28 | Purchase amounts uniform $1–600 (~17% over $500) | Skewed real-world distribution | Simple and gives P3 enough >$500 approvals; real spend is skewed small (known simplification) |
| 2026-10-28 | `pending` only in the last few days before ANCHOR | Random status | Real transactions settle within days |
| 2026-10-29 | Lookup dicts (`TRAN_WEIGHTS`, `TRAN_AMOUNTS`, `TRAN_DESC`, `TYPE_DESC`) | Nested if/else | Readable, one line per rule, and a missing key fails loudly |
| 2026-10-29 | Amounts generated as integer cents, then `Decimal(cents) / 100` | Random floats | Exact to the cent; no base-2 rounding errors |
| 2026-10-29 | IDs `:010d` (zero-padded) | `:10d` | `:10d` pads with spaces ("T-         1"), a bug caught on review |
| 2026-10-29 | 1–40 transactions per account (avg ~20.5, ~20k total) | 1–20 | Matches the README volume target |
| 2026-10-29 | Pending window = 3 days before ANCHOR | 15 days | Card transactions settle in 1–3 days |
| 2026-10-29 | `descr`: category text for purchases, `TYPE_DESC` for fees/payments | Merchant name as purchase descr; "Not applicable" for non-purchases | Never empty (NOT NULL) and meaningful to a teller; trade-off: descr is generic, P3 matches merchants on `merchant_name` |
| 2026-10-29 | Rule checks written as if/else blocks with an assert in each branch | `assert X if cond else Y` | The conditional form asserts the chosen value, so it passes or fails by accident |
| 2026-10-29 | Separate `load.py`; generator split into `generate()` + `check()` | Everything in one `__main__` | Generation can run without a database (P5, tests); code under `__main__` can't be imported |
| 2026-10-29 | `fake.seed_instance(5)` inside `generate()` | Seed at module level | Every call restarts the stream, so two calls return identical data |
| 2026-10-29 | Parameterized `executemany` with named `%(col)s` placeholders | f-string SQL | Prevents SQL injection and quoting bugs (names like O'Brien); psycopg converts Decimal/datetime/None |
| 2026-10-29 | Load only after `check()` passes, in one connection/transaction | Load row by row with autocommit | Bad data never reaches the tables; a failure rolls everything back |
| 2026-10-29 | `TRUNCATE ... CASCADE` before loading | Delete rows / drop tables | Makes the baseline load re-runnable; CASCADE also empties refunds and any future referencing table, so never use it in P1/P3 app code |
| 2026-10-29 | Add volume asserts to `check()` | Row-level checks only | Row checks can't see missing rows (a dedented loop gave 3 transactions and still passed) |
| 2026-10-30 | Freeze the baseline as a data-only `pg_dump` (`shared/data/baseline/quillmark_baseline_v1.sql`); P5 restores from it | Re-generate from a git tag + seed | A Faker upgrade or any code change can alter generated rows even with the same seed; a dump can't change. Never overwrite v1; a new baseline is a new versioned file |
| 2026-11-11 | **Baseline v2:** drop `debit card` accounts; debit purchases post on checking (a purchase on checking = debit card spend) | Keep debit card accounts linked to checking via a new column | Matches real banking (a debit card spends from checking); removes an account type instead of adding a link; fixes debit spend never reducing checking |
| 2026-11-11 | **Deposits (agreed with Dana, P1 Q1):** opening deposit $1,000–3,000 on every checking and savings account; paychecks every 14 days to checking only, in the 3 months before the account's last date (`end_dt` or ANCHOR), never before it opened; amount picked once per account ($1,000–3,000), varied by a few percent | Paychecks over the account's whole life; deposits as a `TRAN_WEIGHTS` entry; starting-balance column | Lifetime paychecks ≈ 60k extra rows and balances in the hundreds of thousands; random picking can't give a 14-day schedule; a column is throwaway in phase two. Typical checking ≈ $14k in vs $5k out → mostly positive, some overdrawn |
| 2026-11-11 | `check()` asserts ≥ 90% of checking and savings balances positive; no debit card accounts; deposits only on checking/savings | No balance check | Catches the realism bugs found this week before the baseline is frozen |
| 2026-11-12 | **Baseline v2: full SSNs in `customers_pii`** (one per customer, last 4 = `ssn_last4`; area 900–999, group 01–49), drawn from a separate Faker seeded 6; added to `load.py` and the dump | Freeze v2 without PII; test fixtures in P1 | P1 needs real values for Compliance (FR-1) and for the masking tests to protect (NFR-3). A separate seed leaves every other row identical. 9xx areas are never issued, so no synthetic SSN can match a real person |
