"""Operational gates 2, 3 and 5: maintenance window, rate limit, input validation.

Where it fits: the pipeline runs these in design §5.1 order, after auth (gate 1)
and around the scope check (gate 4, permissions.py):
    2. check_maintenance(now)          NFR-10: core banking is offline 1-4 am New York
    3. RateLimiter.check(caller, now)  NFR-9:  10/s per caller, 20/s for the server
    5. validate(tool, args)            NFR-2:  types, ranges and formats, before any SQL
Each one raises a Refusal (errors.py) or returns quietly.

Key concept: the clock is passed in (`now`), never read inside. Tests can then ask
"what happens at 2:30 am New York in July?" without waiting for July.
"""

import threading
from collections import deque
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Annotated
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from quillmark_mcp.errors import ReasonCode, Refusal

# --- Gate 2: maintenance window (NFR-10) -------------------------------------

BANK_TZ = ZoneInfo("America/New_York")  # a named zone, not "EST": handles daylight saving
WINDOW_START = time(1, 0)  # inclusive: 1:00:00 am is closed
WINDOW_END = time(4, 0)    # exclusive: 4:00:00 am is open again (acceptance test)


def check_maintenance(now: datetime) -> None:
    """Refuse every call between 1:00 and 4:00 am New York time (NFR-10)."""
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")  # programming bug: fail fast
    local = now.astimezone(BANK_TZ)
    if WINDOW_START <= local.time() < WINDOW_END:
        # Build 4:00 am as a NEW YORK time on the same New York date, then
        # convert. Adding "3 hours" to 1:00 am would be wrong on the night the
        # clocks change.
        back_at = datetime.combine(local.date(), WINDOW_END, tzinfo=BANK_TZ)
        raise Refusal(
            ReasonCode.MAINTENANCE_WINDOW,
            "Core banking is offline for nightly processing. Service resumes at 4:00 am Eastern.",
            retry_after=back_at,
        )


# --- Gate 3: rate limits (NFR-9) ---------------------------------------------

PER_CALLER_LIMIT = 10  # requests per second, per caller (Grace)
TOTAL_LIMIT = 20       # requests per second, whole server: our share of ~50/s bank-wide
WINDOW = timedelta(seconds=1)


class RateLimiter:
    """Sliding one-second window, per caller and in total.

    Why "sliding": it means "the last 1 second up to now", not "this calendar
    second". With calendar seconds, a caller could send 10 at 12:00:00.999 and 10
    more at 12:00:01.000: 20 requests in 1 ms, all allowed.

    PROD: counts live in this process's memory. Two server instances would each
    allow 20/s (40 in total), and a restart forgets everything. Production keeps
    the counts in a shared store (e.g. Redis) or at the API gateway (P4).
    """

    def __init__(self, per_caller: int = PER_CALLER_LIMIT, total: int = TOTAL_LIMIT):
        self.per_caller = per_caller
        self.total = total
        self._calls: dict[str, deque[datetime]] = {}  # caller_id -> times of accepted calls
        self._all: deque[datetime] = deque()          # times of every accepted call
        # PROD: a lock so two requests handled at the same moment can't both
        # read "9 calls" and both be allowed as the 10th.
        self._lock = threading.Lock()

    def check(self, caller_id: str, now: datetime) -> None:
        """Record the call, or raise Refusal(RATE_LIMITED) with the exact reset time."""
        with self._lock:
            cutoff = now - WINDOW
            mine = self._calls.setdefault(caller_id, deque())
            for times in (mine, self._all):
                while times and times[0] <= cutoff:  # forget calls older than 1 second
                    times.popleft()

            # Per caller first: one runaway agent should hear "you", not "everyone".
            if len(mine) >= self.per_caller:
                raise Refusal(
                    ReasonCode.RATE_LIMITED,
                    "Too many requests from your session. Wait until the time given before trying again.",
                    retry_after=mine[0] + WINDOW,  # when your oldest call leaves the window
                )
            if len(self._all) >= self.total:
                raise Refusal(
                    ReasonCode.RATE_LIMITED,
                    "The service is busy. Wait until the time given before trying again.",
                    retry_after=self._all[0] + WINDOW,
                )
            # Only ACCEPTED calls are counted. Refused calls don't extend the lockout,
            # so retry_after stays true: wait until then and the next call goes through.
            mine.append(now)
            self._all.append(now)

            # Housekeeping: drop callers with no recent calls, so memory doesn't grow
            # with every caller ever seen.
            for cid in [c for c, t in self._calls.items() if not t and c != caller_id]:
                del self._calls[cid]


# --- Gate 5: input validation (NFR-2) ----------------------------------------
# One Pydantic model per tool. extra="forbid": an unexpected argument is an error,
# not silently ignored (an agent sending {"role": "compliance"} must not be shrugged off).
# Patterns match the synthetic data's ID formats (shared/data generate.py).

CustomerId = Annotated[str, Field(pattern=r"^C-\d{10}$")]
AccountId = Annotated[str, Field(pattern=r"^A-\d{10}$")]
TransactionId = Annotated[str, Field(pattern=r"^T-\d{10}$")]
FlagId = Annotated[str, Field(pattern=r"^F-[0-9a-f]{32}$")]
# Merchant names: letters, digits, spaces and & . ' - (e.g. "McDonald's", "H&M").
# SQL is parameterized anyway (db.py), so a fragment like "'; DROP TABLE"
# couldn't run. Rejecting it here too is defence in depth, and keeps junk out of logs.
MerchantName = Annotated[str, Field(min_length=1, max_length=100, pattern=r"^[\w &.'\-]+$")]
CallerRef = Annotated[str, Field(min_length=1, max_length=64, pattern=r"^[\w.@\-]+$")]

MAX_RANGE_DAYS = 3 * 366  # no query spans more than ~3 years (protects the database)
OLDEST_DATE = date(2000, 1, 1)


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class _DateRange(_Strict):
    @model_validator(mode="after")
    def _check_range(self):
        start, end = self._range()
        if start > end:
            raise ValueError("start date must be on or before end date")
        if start < OLDEST_DATE:
            raise ValueError("start date is too far in the past")
        if (end - start).days > MAX_RANGE_DAYS:
            raise ValueError("date range is longer than 3 years")
        return self


class GetCustomerProfileArgs(_Strict):
    customer_id: CustomerId


class GetAccountSummaryArgs(_Strict):
    account_id: AccountId


class SearchTransactionsArgs(_DateRange):
    account_id: AccountId
    start_date: date
    end_date: date
    # Decimal, never float, for money. Up to $1,000,000.00 with at most 2 decimals.
    min_amount: Annotated[Decimal, Field(ge=0, le=1_000_000, max_digits=9, decimal_places=2)] | None = None
    merchant: MerchantName | None = None

    def _range(self):
        return self.start_date, self.end_date


class FlagTransactionArgs(_Strict):
    transaction_id: TransactionId
    # The reason is free text from a person or an agent: stored and shown as DATA,
    # never followed as instructions (design §6, risk 2).
    reason: Annotated[str, Field(min_length=3, max_length=500)]
    # FR-4 two-step: first call without this creates a pending flag and returns
    # its flag_id; the second call with confirm_flag_id confirms it.
    confirm_flag_id: FlagId | None = None


class GetAuditLogArgs(_DateRange):
    start_date: date
    end_date: date
    user: CallerRef | None = None

    def _range(self):
        return self.start_date, self.end_date


class SearchPoliciesArgs(_Strict):
    # Free text from staff: length-limited here; the P2 question guard then refuses
    # customer identifiers, and the text is only ever DATA to the search and model.
    question: Annotated[str, Field(min_length=3, max_length=1000)]


ARG_MODELS: dict[str, type[_Strict]] = {
    "get_customer_profile": GetCustomerProfileArgs,
    "get_account_summary": GetAccountSummaryArgs,
    "search_transactions": SearchTransactionsArgs,
    "flag_transaction_for_review": FlagTransactionArgs,
    "get_audit_log": GetAuditLogArgs,
    "search_policies": SearchPoliciesArgs,
}


def validate(tool: str, args: dict) -> _Strict:
    """Return the validated arguments, or raise Refusal(INVALID_INPUT) (NFR-2).

    The message names the fields that failed, never the values: a value could be
    an SSN pasted by mistake, or an injection attempt we shouldn't echo back.
    """
    model = ARG_MODELS.get(tool)
    if model is None:
        # Unreachable after the scope check (unknown tools are NOT_PERMITTED), but a
        # gate shouldn't rely on its neighbours: refuse rather than crash.
        raise Refusal(ReasonCode.INVALID_INPUT, "Unknown tool.")
    try:
        return model.model_validate(args)
    except ValidationError as exc:
        fields = sorted({".".join(str(p) for p in e["loc"]) or "arguments" for e in exc.errors()})
        raise Refusal(
            ReasonCode.INVALID_INPUT,
            "Invalid input for: " + ", ".join(fields) + ". Check the tool description for the expected format.",
        ) from None
