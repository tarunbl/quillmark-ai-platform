"""The request pipeline: runs ONE tool call through the gates in order, and audits every exit (design §5.1).

Not an orchestrator. In this platform the orchestrator is the chat agent: it talks
to the user, calls the LLM, and decides which tools to call next. This module never
sees the conversation or a model; it enforces the rules for each call it receives.

Where it fits: mcp_server.py calls handle() for each tool. This is the only place
that knows the ORDER of the gates; each gate lives in its own module:

    1 authenticate    auth.py         who are you?                 UNAUTHENTICATED
    2 maintenance     gates.py        is core banking open?        MAINTENANCE_WINDOW
    3 rate limit      gates.py        too many calls?              RATE_LIMITED
    4 scope           permissions.py  may your role use this tool? NOT_PERMITTED
    5 validate        gates.py        are the inputs well formed?  INVALID_INPUT
    6 role rules      permissions.py  90-day window, masking       (notice, not an error)
    7 query           db.py           read or flag                 UNAVAILABLE
                      (search_policies: P2 quillmark_rag.service.ask, 2026-11-30)
    ∞ audit           audit.py        one record for EVERY exit

Key concepts:
- Refusals are exceptions (errors.py): the first gate that fails raises, every
  later gate is skipped, and this file turns it into the one refusal shape.
- No audit, no answer (decisions.md 2026-11-18): the audit row is written inside
  the same database transaction as any flag, BEFORE the response is returned.
  If the audit write fails, the caller gets UNAVAILABLE and no data.
- Nothing unexpected escapes: any other exception becomes UNAVAILABLE with no
  stack trace (NFR-5).
"""

import contextlib
import logging
import time as _time
from collections.abc import Callable
from datetime import datetime, timezone
from typing import ContextManager

import psycopg

from quillmark_mcp import audit, db
from quillmark_mcp.auth import Identity, authenticate
from quillmark_mcp.errors import ReasonCode, Refusal
from quillmark_mcp.gates import BANK_TZ, RateLimiter, check_maintenance, validate
from quillmark_mcp.policy_key import PolicyKeyError, load_policy_key
from quillmark_mcp.permissions import apply_role_window, is_permitted, mask_customer

log = logging.getLogger("quillmark_mcp")

NOT_PERMITTED_MESSAGE = "Your role doesn't have access to this tool."
OUTSIDE_ROLE_WINDOW = "OUTSIDE_ROLE_WINDOW"  # audit reason code for FR-10 (a notice, not a refusal)
GUARD_REFUSED = "GUARD_REFUSED"              # audit reason code: P2 question guard refused (requirements Q8)
# Tools that don't touch core banking keep working during its 1–4 am maintenance window.
NO_CORE_BANKING = {"search_policies"}

ConnectionProvider = Callable[[], ContextManager[psycopg.Connection]]


def _pool_connection() -> ContextManager[psycopg.Connection]:
    return db.pool().connection()


POLICY_UNAVAILABLE_MESSAGE = "The policy assistant is unavailable right now. Please check the policy library."


class RequestPipeline:
    def __init__(self, connection: ConnectionProvider = _pool_connection,
                 limiter: RateLimiter | None = None,
                 clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
                 policy_embed=None, policy_llm=None):
        # The connection, rate limiter and clock are passed in, not created
        # inside. Tests hand in a rolled-back test connection, a fresh limiter and
        # a fixed clock; production uses the defaults.
        self.connection = connection
        self.limiter = limiter or RateLimiter()
        self.clock = clock
        # P2 search_policies: tests pass fakes; production creates the real ones on
        # first use (the embedding model takes a few seconds to load).
        self._embed = policy_embed
        self._llm = policy_llm

    def handle(self, tool: str, token: str | None, args: dict) -> dict:
        """Run one tool call end to end. Always returns a dict; never raises."""
        started = _time.perf_counter()
        now = self.clock()
        identity: Identity | None = None

        try:
            with self.connection() as conn:
                with conn.transaction():  # commits the flag (if any) and the audit row together
                    # A SAVEPOINT around the tool's own work. If a query
                    # fails, Postgres marks the transaction broken; rolling back to
                    # the savepoint repairs it, so the audit INSERT below still works.
                    try:
                        with conn.transaction():
                            identity = authenticate(token, now)                   # gate 1
                            response, reason_code = self._run(conn, tool, identity, args, now)
                        outcome = "allowed"
                    except Refusal as r:
                        response, reason_code = r.to_dict(), r.code.value
                        outcome = "error" if r.code is ReasonCode.UNAVAILABLE else "refused"
                    except Exception:
                        log.exception("unexpected error in %s", tool)  # server log only, never the caller
                        r = Refusal(ReasonCode.UNAVAILABLE, "Something went wrong. Try again shortly.")
                        response, reason_code, outcome = r.to_dict(), r.code.value, "error"

                    audit.write(conn, audit.AuditRecord(                          # ∞ audit
                        ts=now,
                        caller_id=identity.caller_id if identity else "anonymous",
                        role=identity.role if identity else "unknown",
                        acting_for=identity.acting_for if identity else None,
                        tool=tool,
                        inputs=_audit_inputs(tool, args, reason_code),
                        outcome=outcome,
                        reason_code=reason_code,
                        duration_ms=round((_time.perf_counter() - started) * 1000),
                    ))
            return response
        except Refusal as r:          # the audit write itself failed: no audit, no answer
            return r.to_dict()
        except Exception:             # couldn't even get a connection
            log.exception("database unavailable for %s", tool)
            return db._unavailable().to_dict()

    # --- gates 2 to 7 -------------------------------------------------------

    def _run(self, conn, tool: str, who: Identity, args: dict, now: datetime) -> tuple[dict, str | None]:
        if tool not in NO_CORE_BANKING:                        # gate 2
            check_maintenance(now)
        self.limiter.check(who.caller_id, now)                 # gate 3
        if not is_permitted(who.role, tool):                   # gate 4
            # The same answer whatever the inputs: we haven't looked at them yet,
            # so this can't reveal whether a record exists (NFR-1).
            raise Refusal(ReasonCode.NOT_PERMITTED, NOT_PERMITTED_MESSAGE)
        a = validate(tool, args)                               # gate 5
        handler = getattr(self, "_" + tool)                    # safe: tool is in TOOL_SCOPES (gate 4)
        return handler(conn, who, a, now)                      # gates 6 and 7

    def _get_customer_profile(self, conn, who, a, now):
        found = db.get_customer(conn, a.customer_id, include_full_ssn=(who.role == "compliance"))
        if found is None:
            return {"found": False, "message": "No customer with that ID."}, None
        return {"found": True, "customer": mask_customer(who.role, found)}, None   # gate 6: masking

    def _get_account_summary(self, conn, who, a, now):
        found = db.get_account_summary(conn, a.account_id)
        if found is None:
            return {"found": False, "message": "No account with that ID."}, None
        return {"found": True, "account": found}, None

    def _search_transactions(self, conn, who, a, now):
        today = now.astimezone(BANK_TZ).date()  # "today" is the bank's day (New York)
        start, end, notice = apply_role_window(who.role, a.start_date, a.end_date, today)   # gate 6
        result = db.search_transactions(conn, a.account_id, start, end, a.min_amount, a.merchant)
        if result["truncated"]:
            result["notice_truncated"] = "Showing the newest 100 matches; narrow the dates or add a minimum amount to see the rest."
        if notice:
            result["notice"] = notice
            return result, OUTSIDE_ROLE_WINDOW
        return result, None

    def _flag_transaction_for_review(self, conn, who, a, now):
        requester = who.acting_for or who.caller_id  # the PERSON responsible, even if an agent called
        if a.confirm_flag_id is None:
            made = db.create_flag(conn, a.transaction_id, a.reason, requester, who.role, now)
            if made is None:
                return {"found": False, "message": "No transaction with that ID."}, None
            made["next_step"] = ("Not flagged yet. Read the transaction and reason back to the staff member; "
                                 "if they agree, call this tool again with confirm_flag_id within 5 minutes.")
            return made, None
        return db.confirm_flag(conn, a.confirm_flag_id, a.transaction_id, requester, now), None

    def _get_audit_log(self, conn, who, a, now):
        rows = audit.read(conn, a.start_date, a.end_date, a.user)
        return {"entries": rows, "count": len(rows), "limit": audit.AUDIT_READ_LIMIT}, None


    def _search_policies(self, conn, who, a, now):
        # P2: guard → search (role filter inside the query) → answer → trace, all in
        # quillmark_rag.service. The role comes from the verified token (gate 1),
        # never from the question: typing "I'm compliance" changes nothing.
        from quillmark_rag.service import ask

        if self._embed is None:
            from quillmark_rag.embed import local_embedder
            self._embed = local_embedder()
        if self._llm is None:
            from quillmark_rag.llm import AnthropicLLM
            try:
                key = load_policy_key()
            except PolicyKeyError as exc:
                log.error("policy assistant has no key: %s", exc)  # server log: what to fix
                raise Refusal(ReasonCode.UNAVAILABLE, POLICY_UNAVAILABLE_MESSAGE) from None
            self._llm = AnthropicLLM(api_key=key)
        result = ask(conn, a.question, who.role, self._embed, self._llm)
        return result, (GUARD_REFUSED if result["reason"] == "guard_refused" else None)


def _audit_inputs(tool: str, args, reason_code: str | None) -> dict:
    """What the audit log stores as the call's inputs.

    A policy question containing customer identifiers is NOT copied into the audit log
    (Grace, P2 requirements Q8). The question is checked HERE, not by looking at the
    outcome: a call refused earlier (wrong role, rate limit, no key) never reached P2's
    guard, but its text would still be written.
    """
    if not isinstance(args, dict):
        return {"raw": args}
    if tool == "search_policies":
        from quillmark_rag.guard import check_question

        # str(args): an unexpected extra field could carry the details just as well.
        if reason_code == GUARD_REFUSED or not check_question(str(args)).allowed:
            return {"question": "[withheld: contained customer identifiers]"}
    return args


def fixed_connection(conn: psycopg.Connection) -> ConnectionProvider:
    """For tests: always hand out the same connection (the rolled-back test one)."""
    return lambda: contextlib.nullcontext(conn)
