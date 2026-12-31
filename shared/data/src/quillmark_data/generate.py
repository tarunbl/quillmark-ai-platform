"""Generate synthetic Quillmark Bank customers, accounts and transactions.

Part of shared/data: the seeded generator behind the shared Postgres database.
P1 (MCP server) and P3 (dispute agent) query this data, and P5 uses it as the
frozen eval baseline. Fully synthetic; no real customer data.

Pipeline: generate() builds the rows, check() asserts the cross-row rules that
the database can't enforce (README "Consistency rules"), and load.py writes
them to Postgres.

Key concept: reproducible test data. A fixed seed plus a fixed anchor date
means every run produces identical rows, as long as the code doesn't change
the number or order of random draws.

"""
from collections import OrderedDict
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from faker import Faker

# The seed is set inside generate(), not here, so every call starts the
# random stream from the beginning and returns the same data.
fake = Faker()

# A fixed anchor instead of "now". Relative dates like "-10y" are
# measured from the moment the script runs, so they drift on every run.
ANCHOR = datetime(2026, 11, 1, tzinfo=timezone.utc)


def make_customer(n: int) -> dict:
    """Return one customer row; n is the 0-based position, used only for the ID.

    The customer's data comes from the next numbers in the random stream, not
    from n: calling make_customer(1) first gives customer 1's data, not 2's.
    """
    # OrderedDict, not dict. Faker requires a guaranteed order so
    # that the same seed always picks the same option.
    status = fake.random_element(
        elements=OrderedDict([("active", 0.9), ("closed", 0.1)])
    )
    start_dt = fake.date_time_between(
        start_date=ANCHOR - timedelta(days=365 * 10),
        end_date=ANCHOR - timedelta(days=365),
        tzinfo=timezone.utc,
    )

    return {
        "cust_id": f"C-{n + 1:010d}",
        "name": fake.name(),
        "type": fake.random_element(
            elements=OrderedDict([("individual", 0.9), ("business", 0.1)])
        ),
        "cust_status": status,
        "ssn_last4": fake.numerify("####"),
        # US area codes never start with 0 or 1, so the first digit
        # is drawn from 2-9 and the other 9 digits from 0-9.
        "phone": "+1" + str(fake.random_int(min=2, max=9)) + fake.numerify("#########"),
        "email": fake.email(),
        "start_dt": start_dt,
        # A closed customer left at some point between joining and the anchor
        # date; an active customer has no end date (None becomes SQL NULL).
        "end_dt": (
            fake.date_time_between(start_date=start_dt, end_date=ANCHOR, tzinfo=timezone.utc)
            if status == "closed"
            else None
        ),
    }

# Display name for each account type. Keys must match the CHECK constraint
# on accounts.acct_type in shared/db/schema.sql.
ACCT_NAMES = {
    "checking": "Everyday Checking",
    "savings": "Long-term savings",
    "credit card": "Credit card account"
    }

def make_account(customer: dict, k: int) -> dict:
    """Return one account row for this customer; k is the bank-wide account count.

    Date chain: customer start <= account start <= account end <= customer
    end (or ANCHOR if the customer is still active).
    """
    # Latest possible date for anything on this account.
    latest = customer["end_dt"] if customer["end_dt"] is not None else ANCHOR
    start_dt = fake.date_time_between(
        start_date=customer["start_dt"],
        end_date=latest,
        tzinfo=timezone.utc,
    )

    # A closed customer can't have open accounts.
    acct_status = "closed" if customer["cust_status"] == "closed" else fake.random_element(
        elements=OrderedDict([("active", 0.9), ("closed", 0.1)]) )
    acct_type = fake.random_element(
        elements=OrderedDict([("checking", 0.4), ("savings", 0.3), ("credit card", 0.3)])
        )
    
    return {
        "acct_id": f"A-{k + 1:010d}",
        "cust_id": customer["cust_id"],
        "acct_type": acct_type ,
        "acct_status": acct_status ,
        
        # ACCT_NAMES[acct_type], not .get(): if a new account type is added
        # without a name, .get() would quietly return None and the bad row would
        # flow downstream. A KeyError stops generation at the source instead.
        "acct_name": ACCT_NAMES[acct_type],
        "start_dt": start_dt ,
        "end_dt": (
                    fake.date_time_between(start_date=start_dt, end_date=latest, tzinfo=timezone.utc)
                    if acct_status == "closed"
                    else None
                ) 
    }

# Which transaction types each account type can have, and how often.
# Payments sit on the credit card being paid off; savings/checking only see
# fees (no deposits/withdrawals in the schema yet; parked client question).
TRAN_WEIGHTS = {
    "checking":    OrderedDict([("purchase", 0.8), ("fee", 0.2)]),
    "savings":     OrderedDict([("fee", 1.0)]),
    "credit card": OrderedDict([("purchase", 0.6), ("fee", 0.2), ("payment", 0.2)]),
}

# (min, max) amount in dollars per transaction type.
# PROD: uniform amounts are a simplification; real card spend is skewed small.
# $1-600 keeps ~17% of purchases over $500, P3's human-approval threshold.
TRAN_AMOUNTS = {
    "purchase": (1, 600),
    "fee":      (1, 50),
    "payment":  (1, 2500),
    "deposit":  (1000, 3000),  # opening deposits and paychecks (agreed with Dana, P1 Q1)
}

# Statement description for a purchase, by merchant category.
TRAN_DESC = {
    "Automotive": "Car repair and servicing",
    "Retail":     "Clothes and Jewelry",
    "Food":  "Restaurants and food vendors",
    "Grocery":  "Grocery stores",
    "Misc":  "Other misc purchases"
}

# Statement description for non-purchases. descr is NOT NULL in the schema.
TYPE_DESC = {
    "fee": "Maintenance fee",
    "payment": "Payment - Thank you"
}


def make_transaction(account: dict, k: int) -> dict:
    """Return one transaction row for this account; k is the bank-wide count.

    Dates fall between the account's open date and its close date (or ANCHOR
    if still open). Only purchases have a merchant (README rule 4).
    """
    # Account end date, not the customer's: an active customer can still have
    # a closed account (README rule 3).
    latest = account["end_dt"] if account["end_dt"] is not None else ANCHOR
    tran_dt = fake.date_time_between(
            start_date=account["start_dt"],
            end_date=latest,
            tzinfo=timezone.utc,
        )
    
    tran_type = fake.random_element(elements=TRAN_WEIGHTS[account["acct_type"]])
    
    # Amounts are drawn as whole cents, then converted to Decimal, so
    # they're exact to the cent (no float rounding).
    low, high = TRAN_AMOUNTS[tran_type]
    tran_amt = Decimal(fake.random_int(min=low * 100, max=high * 100)) / 100
    merchant_cat = fake.random_element(
                        elements=OrderedDict([("Automotive", 0.2), ("Retail", 0.2), ("Food", 0.2), ("Grocery", 0.2), ("Misc", 0.2)])
                        ) if tran_type == "purchase" else None

    return {
        "tran_id": f"T-{k + 1:010d}",
        "acct_id": account["acct_id"],
        "type": tran_type,  
        "tran_amt": tran_amt,
        "tran_dt": tran_dt,
        "merchant_name": fake.company() if tran_type == "purchase" else None,
        "merchant_cat": merchant_cat,
        "descr": TRAN_DESC[merchant_cat] if tran_type == "purchase" else TYPE_DESC[tran_type],
        # Card transactions settle within 1-3 days, so only recent ones are pending.
        "tran_status": "pending" if tran_dt >= ANCHOR - timedelta(days=3) else "completed"
    }

def make_deposits(account: dict, k: int) -> list[dict]:
    """Return the deposit rows for one account; k is the next bank-wide transaction number.

    Baseline v2 (agreed with Dana, P1 Q1): every checking and savings account
    gets an opening deposit on the day it opens. Credit cards get none.
    Checking accounts also get paychecks every 14 days in their last 3 months.
    """
    # Returning [] for credit cards keeps the caller simple: it always
    # extends by whatever comes back, and len([]) == 0 leaves the counter alone.
    if account["acct_type"] not in ("checking", "savings"):
        return []

    rows = []
    tran_dt = account["start_dt"]  # an account is funded the day it opens
    low, high = TRAN_AMOUNTS["deposit"]
    # Whole cents, then Decimal, so amounts are exact to the cent.
    tran_amt = Decimal(fake.random_int(min=low * 100, max=high * 100)) / 100
    rows.append({
        "tran_id": f"T-{k + len(rows) + 1:010d}",
        "acct_id": account["acct_id"],
        "type": "deposit",
        "tran_amt": tran_amt,
        "tran_dt": tran_dt,
        "merchant_name": None,
        "merchant_cat": None,
        "descr": "Opening deposit",
        "tran_status": "pending" if tran_dt >= ANCHOR - timedelta(days=3) else "completed",
    })

    # Paychecks: checking only, every 14 days, in the 3 months before the
    # account's last date, never before it opened.
    # Paychecks are scheduled, not random events, so they get their own
    # loop stepping 14 days at a time instead of a TRAN_WEIGHTS entry.
    # PROD: a 3-month window keeps volume bounded and balances realistic;
    # lifetime paychecks would add ~60k rows and huge balances.
    if account["acct_type"] == "checking":
        latest = account["end_dt"] if account["end_dt"] is not None else ANCHOR
        window_start = max(account["start_dt"], latest - timedelta(days=90))
        # One pay amount per account, varied by up to 3% each time: a real
        # paycheck is "about the same", not a fresh random number.
        base = Decimal(fake.random_int(min=low * 100, max=high * 100)) / 100
        # First payday falls 1-14 days into the window, so customers aren't all paid on the same day.
        pay_dt = window_start + timedelta(days=fake.random_int(min=1, max=14))
        while pay_dt <= latest:
            factor = Decimal(fake.random_int(min=97, max=103)) / 100
            rows.append({
                "tran_id": f"T-{k + len(rows) + 1:010d}",
                "acct_id": account["acct_id"],
                "type": "deposit",
                "tran_amt": (base * factor).quantize(Decimal("0.01")),
                "tran_dt": pay_dt,
                "merchant_name": None,
                "merchant_cat": None,
                "descr": "Payroll deposit",
                "tran_status": "pending" if pay_dt >= ANCHOR - timedelta(days=3) else "completed",
            })
            pay_dt += timedelta(days=14)

    return rows


def generate() -> tuple[list, list, list]:
    """Build customers, accounts and transactions from the fixed seed.

    Same code + same seed + same ANCHOR = identical output on every call.
    Volume (README): 500 customers, 1-3 accounts each, 1-40 transactions per
    account (~1,000 accounts and ~20,000 transactions).
    """
    fake.seed_instance(5)
    customers = []
    accounts = []
    transactions = []

    # Bank-wide counters live outside all the loops, so IDs never
    # restart per customer or per account (duplicates would break the PK).
    acct_n = 0
    tran_n = 0

    for n in range(500):
        c = make_customer(n)
        customers.append(c)
        for _ in range(fake.random_int(min=1, max=3)):
            a = make_account(c, acct_n)
            accounts.append(a)
            acct_n += 1
            for _ in range(fake.random_int(min=1, max=40)):
                transactions.append(make_transaction(a, tran_n))
                tran_n += 1
            # Deposits are transactions: same list, same bank-wide counter.
            new_rows = make_deposits(a, tran_n)
            transactions.extend(new_rows)  # extend adds each row; append would add one list
            tran_n += len(new_rows)

    return customers, accounts, transactions

def make_customers_pii(customers: list[dict]) -> list[dict]:
    """Return one customers_pii row (full SSN) per customer, matching ssn_last4.

    Baseline v2: P1's Compliance role sees full SSNs (FR-1, NFR-3), and the
    masking tests need real values to protect.
    """
    # A separate Faker with its own seed, so adding PII doesn't shift the
    # main random stream: customers, accounts and transactions stay identical.
    pii_fake = Faker()
    pii_fake.seed_instance(6)
    rows = []
    for n, c in enumerate(customers):
        # PROD: area 900-999 with group 01-49 is never issued as a real SSN or
        # ITIN, so synthetic data can't match a real person. P4's PII detector
        # must still treat any SSN-shaped number as PII.
        area = pii_fake.random_int(min=900, max=999)
        group = pii_fake.random_int(min=1, max=49)
        rows.append({
            "id": f"P-{n + 1:010d}",
            "cust_id": c["cust_id"],
            "ssn": f"{area:03d}{group:02d}{c['ssn_last4']}",
        })
    return rows


def check_pii(customers: list[dict], customers_pii: list[dict]) -> None:
    """Assert one full SSN per customer, 9 digits, ending in that customer's ssn_last4."""
    assert len(customers_pii) == len(customers), "every customer needs exactly one PII row"
    last4 = {c["cust_id"]: c["ssn_last4"] for c in customers}
    assert len({p["cust_id"] for p in customers_pii}) == len(customers_pii), "duplicate cust_id in customers_pii"
    for p in customers_pii:
        assert len(p["ssn"]) == 9 and p["ssn"].isdigit(), f"{p['id']} SSN is not 9 digits"
        assert p["ssn"][-4:] == last4[p["cust_id"]], f"{p['id']} SSN doesn't end in the customer's ssn_last4"
    print("all PII rules pass")


def check(customers, accounts, transactions) -> None:
    """Assert every cross-row rule; raises AssertionError on the first violation.

    These are the rules the database can't enforce (they span rows and tables).
    PROD: asserts are skipped under `python -O`; they're for checking test
    data, never for validating input in a running service.
    """
    
    # --- Volume ---
    # Row checks can't see missing rows, so check the counts first.
    assert len(customers) == 500, f"unexpected customer count: {len(customers)}"
    assert 900 <= len(accounts) <= 1100, f"unexpected account count: {len(accounts)}"
    # Baseline v2: ~20.6k random transactions + ~800 opening deposits + paychecks.
    assert 18000 <= len(transactions) <= 30000, f"unexpected transaction count: {len(transactions)}"

    # --- Accounts ---
    # # Look up each customer by ID, so each account can find its owner.
    by_id = {c["cust_id"]: c for c in customers}
    
    for a in accounts:
        c = by_id[a["cust_id"]]
        latest = c["end_dt"] if c["end_dt"] is not None else ANCHOR
        assert a["start_dt"] >= c["start_dt"], f"{a['acct_id']} opens before its customer"
        if c["cust_status"] == "closed": assert a["acct_status"] == "closed", f"{a['acct_id']} acct status not closed when customer is"
        if a["acct_status"] == "closed": 
            assert a["end_dt"] >= a["start_dt"], f"{a['acct_id']} end dt exists for accounts not closed or before start dt"
        else:  
            assert a["end_dt"] is None, f"{a['acct_id']} end dt exists for accounts not closed"
        assert a["start_dt"] <= latest, f"{a['acct_id']} start dt greater than customer end dt or anchor"
        if a["acct_status"] == "closed": assert a["end_dt"] <= latest, f"{a['acct_id']} end dt greater than customer end dt or anchor"
    print("all account rules pass")

    # --- Transactions ---
    acct_by_id = {a["acct_id"]: a for a in accounts}
    
    for t in transactions:
        a = acct_by_id[t["acct_id"]]
        latest = a["end_dt"] if a["end_dt"] is not None else ANCHOR
        
        assert t["tran_dt"] >= a["start_dt"], f"{t['tran_id']} transaction before account opened"
        assert t["tran_dt"] <= latest, f"{t['tran_id']} transaction after account closed"
    
        if t["type"] == "purchase":
            assert t["merchant_name"] is not None, f"{t['tran_id']} purchase missing merchant name"
            assert t["merchant_cat"] is not None, f"{t['tran_id']} purchase missing merchant category"
        else:
            assert t["merchant_name"] is None, f"{t['tran_id']} {t['type']} has a merchant name"
            assert t["merchant_cat"] is None, f"{t['tran_id']} {t['type']} has a merchant category"
    
        if t["tran_dt"] >= ANCHOR - timedelta(days=3):
            assert t["tran_status"] == "pending", f"{t['tran_id']} {t['type']} is not marked pending" 
        else:
            assert t["tran_status"] == "completed", f"{t['tran_id']} {t['type']} is not marked complete"
    
        assert t["tran_amt"] > 0, f"{t['tran_id']} amount not positive"
        assert t["tran_amt"] == t["tran_amt"].quantize(Decimal("0.01")), f"{t['tran_id']} amount has more than 2 decimals"

    print("all transaction rules pass")

    # --- Baseline v2 rules (shared/data/decisions.md, 2026-11-11) ---
    assert all(a["acct_type"] in ("checking", "savings", "credit card") for a in accounts), "unexpected account type (debit cards were removed in v2)"
    for t in transactions:
        if t["type"] == "deposit":
            assert acct_by_id[t["acct_id"]]["acct_type"] in ("checking", "savings"), f"{t['tran_id']} deposit on a {acct_by_id[t['acct_id']]['acct_type']}"

    # Most checking and savings balances must be positive, or tellers will
    # distrust the pilot (Dana). Balance = completed deposits - fees - purchases.
    balances = {a["acct_id"]: Decimal("0") for a in accounts if a["acct_type"] in ("checking", "savings")}
    for t in transactions:
        if t["acct_id"] in balances and t["tran_status"] == "completed":
            sign = 1 if t["type"] == "deposit" else -1
            balances[t["acct_id"]] += sign * t["tran_amt"]
    positive = sum(1 for b in balances.values() if b > 0) / len(balances)
    assert positive >= 0.90, f"only {positive:.0%} of checking/savings balances are positive"
    print(f"all baseline v2 rules pass ({positive:.0%} of checking/savings balances positive)")

if __name__ == "__main__":
    # Generate and check only; loading into Postgres lives in load.py.
    c, a, t = generate()
    check(c, a, t)
    check_pii(c, make_customers_pii(c))
    print(len(c), "customers", len(a), "accounts", len(t), "transactions",
          sum(1 for x in t if x["type"] == "deposit"), "deposits")