"""The only module that talks to Postgres (design §3).

Where it fits: pipeline.py calls these functions at gate 7, after every other
gate has passed, using a connection from the pool below. The server connects as
`mcp_app` (SELECT on the core tables, INSERT/SELECT/UPDATE on flags, INSERT/
SELECT on audit_log), so even a bug here can't edit history.

Key concepts:
- Parameterized SQL only (NFR-2). Values travel separately from the SQL text.
- Every database error becomes a retryable Refusal(UNAVAILABLE) with no detail
  (NFR-5): a stack trace or SQL error can reveal table names and data.
- Balances are computed from transactions, never stored (data model decision, FR-2).
"""

import os
import uuid
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal

import psycopg
from psycopg_pool import ConnectionPool

from quillmark_mcp.errors import ReasonCode, Refusal

DSN_ENV = "QUILLMARK_DB_URL"
DEFAULT_DSN = "postgresql://mcp_app:mcp_app_local@localhost:5432/quillmark"  # local Docker only
STATEMENT_TIMEOUT_MS = 2000  # a stuck query fails in 2 s instead of hanging the teller's call
MAX_TRANSACTIONS = 100       # FR-3
POOL_WAIT_SECONDS = 3        # longest wait for a free (or new) connection
FLAG_LIFETIME = timedelta(minutes=5)  # FR-4, decisions.md 2026-11-10

_pool: ConnectionPool | None = None


def pool() -> ConnectionPool:
    """A shared pool of connections, opened on first use.

    Why a pool: opening a Postgres connection costs several milliseconds locally and
    far more over TLS to AWS. A pool keeps a few open and lends them out, which
    matters for the p95 target (NFR-4).
    """
    global _pool
    if _pool is None:
        _pool = ConnectionPool(
            os.environ.get(DSN_ENV, DEFAULT_DSN),  # PROD: from Secrets Manager
            min_size=1,
            max_size=5,
            # Fail fast when the database is down (NFR-5): the library's default
            # wait is 30 s, which a teller experiences as a frozen screen.
            timeout=POOL_WAIT_SECONDS,
            kwargs={"options": f"-c statement_timeout={STATEMENT_TIMEOUT_MS}", "connect_timeout": 2},
            open=True,
        )
    return _pool


def _unavailable() -> Refusal:
    return Refusal(ReasonCode.UNAVAILABLE, "Core banking data is temporarily unavailable. Try again shortly.")


def _day_bounds(start: date, end: date) -> tuple[datetime, datetime]:
    """[start 00:00 UTC, the day after end 00:00 UTC): both dates inclusive.

    Why "before the next day": `tran_dt <= end` would miss everything after midnight on the end date,
    because a bare date compares as 00:00. "Before the next day" includes it all.
    """
    return (
        datetime.combine(start, time.min, tzinfo=timezone.utc),
        datetime.combine(end + timedelta(days=1), time.min, tzinfo=timezone.utc),
    )


def _rows(cur) -> list[dict]:
    cols = [c.name for c in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def _money(x) -> str:
    """Money leaves as a string with 2 decimals, so no JSON float ever touches it."""
    return f"{Decimal(x):.2f}"


# --- FR-1: customer profile --------------------------------------------------

def get_customer(conn: psycopg.Connection, customer_id: str, include_full_ssn: bool) -> dict | None:
    """Customer details plus their accounts ("products"), or None if not found.

    Least privilege at the source: the full SSN is read from customers_pii ONLY
    when include_full_ssn is True (Compliance). Everyone else gets a stand-in built
    from ssn_last4, so the full number never leaves the database for them, even
    if masking later had a bug.
    """
    try:
        cur = conn.execute(
            """
            SELECT c.cust_id, c.name, c.type AS customer_type, c.cust_status, c.phone, c.email,
                   c.start_dt, c.ssn_last4,
                   CASE WHEN %(full)s THEN p.ssn END AS full_ssn
              FROM customers c
              LEFT JOIN customers_pii p ON p.cust_id = c.cust_id AND %(full)s
             WHERE c.cust_id = %(cid)s
            """,
            {"cid": customer_id, "full": include_full_ssn},
        )
        found = _rows(cur)
        if not found:
            return None
        accounts = _rows(conn.execute(
            """
            SELECT acct_id, acct_type, acct_name, acct_status
              FROM accounts WHERE cust_id = %s ORDER BY acct_id
            """,
            (customer_id,),
        ))
    except psycopg.Error:
        raise _unavailable() from None

    c = found[0]
    # mask_customer (permissions.py) expects a 9-digit "ssn". For non-Compliance
    # callers we only have the last 4, so pad with zeros: mask_ssn then shows
    # "***-**-1234", and the padded value is never a real SSN.
    ssn = c.pop("full_ssn") if include_full_ssn else "00000" + c["ssn_last4"]
    c.pop("full_ssn", None)
    c.pop("ssn_last4")
    c["ssn"] = ssn or "***-**-****"
    c["start_dt"] = c["start_dt"].date().isoformat()
    c["accounts"] = accounts
    return c


# --- FR-2: account summary and computed balance ------------------------------

# decisions.md 2026-11-10, corrected 2026-11-20 to match baseline v2 (checking
# holds purchases directly since debit-card accounts were removed):
#   credit card       balance = amount OWED  = purchases + fees - payments - completed refunds
#   checking, savings balance = money HELD   = deposits - fees - purchases
_SIGNED_AMOUNT = """
    CASE
      WHEN a.acct_type = 'credit card' THEN
        CASE t.type WHEN 'payment' THEN -t.tran_amt ELSE t.tran_amt END
      ELSE
        CASE t.type WHEN 'deposit' THEN t.tran_amt ELSE -t.tran_amt END
    END
"""


def get_account_summary(conn: psycopg.Connection, account_id: str) -> dict | None:
    """Balance, pending total, status and type for one account, or None if not found."""
    try:
        cur = conn.execute(
            f"""
            SELECT a.acct_id, a.cust_id, a.acct_type, a.acct_name, a.acct_status,
                   COALESCE(SUM({_SIGNED_AMOUNT}) FILTER (WHERE t.tran_status = 'completed'), 0) AS completed,
                   COALESCE(SUM({_SIGNED_AMOUNT}) FILTER (WHERE t.tran_status = 'pending'), 0)   AS pending,
                   COALESCE((SELECT SUM(r.amt) FROM refunds r JOIN transactions rt ON rt.tran_id = r.tran_id
                              WHERE rt.acct_id = a.acct_id AND r.status = 'completed'), 0)        AS refunds
              FROM accounts a
              LEFT JOIN transactions t ON t.acct_id = a.acct_id
             WHERE a.acct_id = %(aid)s
             GROUP BY a.acct_id
            """,
            # The f-string only inserts _SIGNED_AMOUNT, a constant written
            # in this file. The caller's value (account_id) is still a placeholder.
            {"aid": account_id},
        )
        found = _rows(cur)
    except psycopg.Error:
        raise _unavailable() from None
    if not found:
        return None
    r = found[0]
    owed = r["acct_type"] == "credit card"
    balance = r["completed"] - (r["refunds"] if owed else 0)
    return {
        "acct_id": r["acct_id"],
        "cust_id": r["cust_id"],
        "acct_type": r["acct_type"],
        "acct_name": r["acct_name"],
        "acct_status": r["acct_status"],
        "balance": _money(balance),
        "balance_meaning": "amount owed on the card" if owed else "money held in the account",
        # Pending isn't in the balance; it's shown beside it so nothing is hidden.
        "pending_total": _money(r["pending"]),
        "as_of": "completed transactions only; pending shown separately",
    }


# --- FR-3: transaction search ------------------------------------------------

def search_transactions(
    conn: psycopg.Connection,
    account_id: str,
    start: date,
    end: date,
    min_amount: Decimal | None = None,
    merchant: str | None = None,
) -> dict:
    """Matching transactions, newest first, capped at 100 (FR-3).

    `start`/`end` arrive already trimmed by the 90-day window for tellers (FR-10);
    if start > end (entirely too old) the date condition matches nothing.
    """
    lo, hi = _day_bounds(start, end)
    # Escape LIKE wildcards so "_" in a merchant name means a literal underscore.
    pattern = None
    if merchant:
        pattern = "%" + merchant.replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_") + "%"
    try:
        cur = conn.execute(
            """
            SELECT tran_id, tran_dt, type, tran_amt, descr, merchant_name, merchant_cat, tran_status
              FROM transactions
             WHERE acct_id = %(aid)s
               AND tran_dt >= %(lo)s AND tran_dt < %(hi)s
               AND (%(min)s::numeric IS NULL OR tran_amt >= %(min)s)
               AND (%(pat)s::text IS NULL OR merchant_name ILIKE %(pat)s)
             ORDER BY tran_dt DESC, tran_id DESC
             LIMIT %(lim)s
            """,
            {"aid": account_id, "lo": lo, "hi": hi, "min": min_amount, "pat": pattern,
             "lim": MAX_TRANSACTIONS + 1},  # one extra row tells us whether there were more
        )
        rows = _rows(cur)
    except psycopg.Error:
        raise _unavailable() from None
    truncated = len(rows) > MAX_TRANSACTIONS
    rows = rows[:MAX_TRANSACTIONS]
    for r in rows:
        r["tran_dt"] = r["tran_dt"].astimezone(timezone.utc).isoformat()
        r["tran_amt"] = _money(r["tran_amt"])
    return {"transactions": rows, "count": len(rows), "truncated": truncated}


# --- FR-4: flag for review, two steps ----------------------------------------

def create_flag(conn: psycopg.Connection, transaction_id: str, reason: str,
                requested_by: str, requested_role: str, now: datetime) -> dict | None:
    """Step 1: a pending flag that must be confirmed within 5 minutes. None if no such transaction."""
    flag_id = "F-" + uuid.uuid4().hex  # random: flag IDs can't be guessed or enumerated
    try:
        cur = conn.execute(
            """
            INSERT INTO transaction_flags
                (flag_id, tran_id, reason, status, requested_by, requested_role, created_at, expires_at)
            SELECT %(fid)s, t.tran_id, %(reason)s, 'pending_confirmation', %(by)s, %(role)s, %(now)s, %(exp)s
              FROM transactions t WHERE t.tran_id = %(tid)s
            RETURNING flag_id, tran_id, expires_at
            """,
            {"fid": flag_id, "tid": transaction_id, "reason": reason, "by": requested_by,
             "role": requested_role, "now": now, "exp": now + FLAG_LIFETIME},
        )
        made = _rows(cur)
    except psycopg.Error:
        raise _unavailable() from None
    if not made:
        return None
    return {
        "flag_id": made[0]["flag_id"],
        "transaction_id": made[0]["tran_id"],
        "status": "pending_confirmation",
        "expires_at": made[0]["expires_at"].astimezone(timezone.utc).isoformat(),
    }


def confirm_flag(conn: psycopg.Connection, flag_id: str, transaction_id: str,
                 requested_by: str, now: datetime) -> dict:
    """Step 2: confirm a pending flag. Only the same caller, same transaction, before it expires."""
    try:
        done = _rows(conn.execute(
            """
            UPDATE transaction_flags
               SET status = 'confirmed', confirmed_at = %(now)s
             WHERE flag_id = %(fid)s AND tran_id = %(tid)s AND requested_by = %(by)s
               AND status = 'pending_confirmation' AND expires_at > %(now)s
            RETURNING flag_id
            """,
            {"fid": flag_id, "tid": transaction_id, "by": requested_by, "now": now},
        ))
        if done:
            return {"flag_id": flag_id, "transaction_id": transaction_id, "status": "confirmed"}
        # Mark it expired if that's why it failed, so the record shows what happened.
        conn.execute(
            """
            UPDATE transaction_flags SET status = 'expired'
             WHERE flag_id = %(fid)s AND requested_by = %(by)s
               AND status = 'pending_confirmation' AND expires_at <= %(now)s
            """,
            {"fid": flag_id, "by": requested_by, "now": now},
        )
    except psycopg.Error:
        raise _unavailable() from None
    # One answer for "expired", "not yours", "wrong transaction" and "no such flag":
    # a caller can't probe other people's flags (NFR-1).
    return {
        "flag_id": flag_id,
        "transaction_id": transaction_id,
        "status": "not_confirmed",
        "message": "This flag can't be confirmed. It may have expired (5 minutes). Create a new flag to try again.",
    }
