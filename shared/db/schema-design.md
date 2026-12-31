# Quillmark Core Banking Schema · Design

Data model for Quillmark Bank's (fictional) core banking data: customers, their accounts, card transactions and refunds. It backs the P1 MCP server and the P3 dispute agent. All data is synthetic.

## Entity relationships

```mermaid
erDiagram
    CUSTOMERS ||--o| CUSTOMERS_PII : "has restricted PII"
    CUSTOMERS ||--o{ ACCOUNTS : owns
    ACCOUNTS ||--o{ TRANSACTIONS : records
    TRANSACTIONS ||--o{ REFUNDS : "refunded by"
```

- One customer owns many accounts.
- One account records many transactions.
- One transaction can have many (partial) refunds.
- Each customer has at most one restricted PII record.

## Tables

### `customers`
| Column | Type | Key / constraint | Description |
|---|---|---|---|
| `cust_id` | `TEXT` | PK | Customer identifier |
| `name` | `TEXT` | | Customer's full name |
| `type` | `TEXT` | | Customer type (e.g. individual, business) |
| `cust_status` | `TEXT` | | Relationship status (e.g. active, closed) |
| `ssn_last4` | `TEXT` | | Last 4 digits of the SSN, for display to non-Compliance roles |
| `phone` | `TEXT` | | Contact phone number |
| `email` | `TEXT` | | Contact email |
| `start_dt` | `TIMESTAMPTZ` | | When the relationship began |
| `end_dt` | `TIMESTAMPTZ` | nullable | When the relationship ended; empty while active |

### `customers_pii` (restricted)
| Column | Type | Key / constraint | Description |
|---|---|---|---|
| `id` | `TEXT` | PK | Record identifier |
| `cust_id` | `TEXT` | FK → `customers.cust_id`, UNIQUE | One PII record per customer |
| `ssn` | `TEXT` | | Full SSN. Readable by the Compliance role only |

### `accounts`
| Column | Type | Key / constraint | Description |
|---|---|---|---|
| `acct_id` | `TEXT` | PK | Account identifier |
| `cust_id` | `TEXT` | FK → `customers.cust_id` | Owning customer |
| `acct_name` | `TEXT` | | Display name |
| `acct_type` | `TEXT` | | Account type (e.g. checking, credit card) |
| `acct_status` | `TEXT` | | Account status (e.g. open, closed) |
| `start_dt` | `TIMESTAMPTZ` | | Date opened |
| `end_dt` | `TIMESTAMPTZ` | nullable | Date closed; empty while open |

### `transactions`
| Column | Type | Key / constraint | Description |
|---|---|---|---|
| `tran_id` | `TEXT` | PK | Transaction identifier |
| `acct_id` | `TEXT` | FK → `accounts.acct_id` | Account the transaction posted to |
| `type` | `TEXT` | one of: `purchase`, `fee`, `payment` | Kind of transaction |
| `tran_amt` | `NUMERIC(12,2)` | | Amount in USD, exact to the cent |
| `tran_dt` | `TIMESTAMPTZ` | | When the transaction occurred, time-zone aware |
| `descr` | `TEXT` | | Description as shown on the statement |
| `merchant_name` | `TEXT` | | Merchant name |
| `merchant_cat` | `TEXT` | | Merchant category, used by P3 to select the applicable policy |
| `tran_status` | `TEXT` | | Posting status (e.g. pending, posted) |

### `refunds`
| Column | Type | Key / constraint | Description |
|---|---|---|---|
| `refund_id` | `TEXT` | PK | Refund identifier |
| `tran_id` | `TEXT` | FK → `transactions.tran_id` | Original transaction being refunded |
| `amt` | `NUMERIC(12,2)` | | Refund amount in USD |
| `refund_dt` | `TIMESTAMPTZ` | | When the refund was issued |
| `status` | `TEXT` | | Refund status (e.g. pending, completed) |
| `issued_by` | `TEXT` | | Who issued or approved the refund |

## Design decisions

| # | Decision | Rationale |
|---|---|---|
| 1 | **Balances are computed, not stored.** An account's balance is derived at query time from its transactions net of refunds. | A single source of truth: a stored balance could drift from the underlying records and create reconciliation breaks. |
| 2 | **Refunds live in their own table**, linked to the original transaction. | Supports multiple partial refunds per transaction and keeps the original purchase record unchanged. |
| 3 | **Full SSNs are isolated in `customers_pii`;** `customers` holds only the last 4 digits. | Least privilege enforced by the data model: tellers and advisors query `customers` and can never reach full SSNs, even by mistake; only Compliance is granted access to `customers_pii`. Reduces the impact of any leak. |
| 4 | **Transactions link only to accounts, not directly to customers.** | Avoids redundant data that could disagree; the customer is always reached through the account. |
| 5 | **Money uses `NUMERIC(12,2)`.** | Exact base-10 arithmetic with cent precision; floats introduce rounding errors, and `MONEY` depends on locale settings. Mirrors the Pydantic `Decimal` / `decimal_places=2` rule. |
| 6 | **Timestamps use `TIMESTAMPTZ`.** | Customers span time zones; disputes depend on deadlines, so every instant must be unambiguous. Mirrors Pydantic's `AwareDatetime`. |
| 7 | **Digit-based identifiers (SSN, phone) are `TEXT`.** | They are never used in arithmetic, and numeric types would drop leading zeros. |
| 8 | **Records are closed, not deleted** (`end_dt`, status columns). | Banking requires a full history for audits and disputes. |

## Open items
- Audit columns (`created_at`, `updated_at`, `updated_by`) to be added in P1 alongside the audit log.
- A `disputes` table will be designed in P3 and owned by the dispute agent.
- Allowed values for status and type columns to be enforced with `CHECK` constraints when the SQL is written.
