"""Audit: one append-only record for every tool call, and the get_audit_log reader.

Where it fits: pipeline.py builds an AuditRecord for EVERY exit (allowed,
refused at any gate, or error) and calls write() before anything is returned
to the caller (FR-7). get_audit_log (FR-8, Compliance only) reads it back.

Key concept: no audit, no answer. If write() fails, the pipeline returns a
retryable UNAVAILABLE instead of the data (decisions.md, 2026-11-18). A lookup
that Compliance can't see must not happen.

Append-only is enforced by the database, not here: mcp_app can only INSERT and
SELECT on audit_log, and triggers refuse UPDATE/DELETE/TRUNCATE for everyone
(db/001_p1_tables.sql, NFR-6). This module simply never tries.
"""

import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal

import psycopg
from psycopg.types.json import Jsonb

from quillmark_mcp.errors import ReasonCode, Refusal

# Matches an SSN with or without separators: 123-45-6789, 123 45 6789, 123456789.
# The lookarounds (?<!\d) and (?!\d) stop it matching 9 digits INSIDE a
# longer number, e.g. the digits of "T-0000000001" or a 16-digit card number.
SSN_PATTERN = re.compile(r"(?<!\d)\d{3}[- ]?\d{2}[- ]?\d{4}(?!\d)")
SSN_MASK = "***-**-****"
MAX_TEXT = 500           # longer strings are cut, so one call can't bloat the log
AUDIT_READ_LIMIT = 200   # get_audit_log returns at most this many rows (newest first)


@dataclass(frozen=True)
class AuditRecord:
    """One row of audit_log (design §4). Built by the pipeline."""

    ts: datetime              # when the call arrived, timezone-aware
    caller_id: str            # who called; "anonymous" if the token was missing or bad
    role: str                 # the caller's role; "unknown" before auth succeeds
    acting_for: str | None    # the person an agent acts for
    tool: str
    inputs: dict              # the RAW arguments; masked by write(), never stored raw
    outcome: str              # "allowed" | "refused" | "error"
    reason_code: str | None   # e.g. "RATE_LIMITED", "OUTSIDE_ROLE_WINDOW"; None when plainly allowed
    duration_ms: int          # feeds the p95 measurement (NFR-4)


def mask_inputs(value):
    """Return a copy of `value` with SSN-like text masked and long text cut (FR-7).

    Walks dicts and lists, so nested arguments are covered too. Never modifies the
    original: the pipeline still needs the real arguments for the query.
    """
    if isinstance(value, dict):
        return {str(k): mask_inputs(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [mask_inputs(v) for v in value]
    if isinstance(value, str):
        return SSN_PATTERN.sub(SSN_MASK, value)[:MAX_TEXT]
    if isinstance(value, (date, datetime, Decimal)):
        return str(value)  # JSON has no date or Decimal type; store the exact text
    if value is None or isinstance(value, (bool, int, float)):
        return value
    # Anything unexpected is stored as its type name, never its contents: when
    # unsure, keep less (the same rule as permissions.py).
    return f"<{type(value).__name__}>"


def write(conn: psycopg.Connection, record: AuditRecord) -> None:
    """Insert one audit row. Raises Refusal(UNAVAILABLE) if the database refuses."""
    if record.ts.tzinfo is None:
        raise ValueError("audit ts must be timezone-aware")  # programming bug
    try:
        conn.execute(
            # %(name)s placeholders. psycopg sends the values separately
            # from the SQL text, so nothing in them can change the statement.
            """
            INSERT INTO audit_log
                (ts, caller_id, role, acting_for, tool, inputs, outcome, reason_code, duration_ms)
            VALUES
                (%(ts)s, %(caller_id)s, %(role)s, %(acting_for)s, %(tool)s, %(inputs)s,
                 %(outcome)s, %(reason_code)s, %(duration_ms)s)
            """,
            {
                "ts": record.ts.astimezone(timezone.utc),
                "caller_id": record.caller_id,
                "role": record.role,
                "acting_for": record.acting_for,
                "tool": record.tool,
                "inputs": Jsonb(mask_inputs(record.inputs)),
                "outcome": record.outcome,
                "reason_code": record.reason_code,
                "duration_ms": record.duration_ms,
            },
        )
    except psycopg.Error:
        # PROD: alert on this. A failing audit log means the service is effectively down.
        raise Refusal(
            ReasonCode.UNAVAILABLE,
            "The service couldn't record this request, so it wasn't completed. Try again shortly.",
        ) from None


def read(conn: psycopg.Connection, start_date: date, end_date: date, user: str | None = None) -> list[dict]:
    """Rows for get_audit_log (FR-8): newest first, at most AUDIT_READ_LIMIT.

    Dates are whole UTC days, both inclusive. `user` matches either the caller or
    the person an agent acted for, so "what did u-teller-01 look up?" includes
    lookups their AI assistant made on their behalf.
    """
    start = datetime.combine(start_date, time.min, tzinfo=timezone.utc)
    end = datetime.combine(end_date + timedelta(days=1), time.min, tzinfo=timezone.utc)  # exclusive
    try:
        cur = conn.execute(
            """
            SELECT audit_id, ts, caller_id, role, acting_for, tool, inputs,
                   outcome, reason_code, duration_ms
              FROM audit_log
             WHERE ts >= %(start)s AND ts < %(end)s
               AND (%(user)s::text IS NULL OR caller_id = %(user)s OR acting_for = %(user)s)
             ORDER BY ts DESC, audit_id DESC
             LIMIT %(limit)s
            """,
            {"start": start, "end": end, "user": user, "limit": AUDIT_READ_LIMIT},
        )
        cols = [c.name for c in cur.description]
        rows = [dict(zip(cols, r)) for r in cur.fetchall()]
    except psycopg.Error:
        raise Refusal(ReasonCode.UNAVAILABLE, "The audit log is temporarily unavailable. Try again shortly.") from None
    for r in rows:
        r["ts"] = r["ts"].astimezone(timezone.utc).isoformat()
    return rows
