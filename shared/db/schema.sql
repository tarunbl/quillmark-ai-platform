-- docker exec -it quillmark-db psql -U quillmark -c "DROP TABLE IF EXISTS refunds, transactions, accounts, customers_pii, customers;"
-- docker exec -i quillmark-db psql -U quillmark < schema.sql
-- docker exec -it quillmark-db psql -U quillmark -c "\dt"

CREATE TABLE customers (
    cust_id   TEXT PRIMARY KEY,
    name      TEXT NOT NULL,
    type   TEXT NOT NULL CHECK (type IN ('individual', 'business')),
    cust_status TEXT NOT NULL CHECK (cust_status IN ('active', 'closed')),
    ssn_last4  TEXT NOT NULL CHECK (ssn_last4 ~ '^[0-9]{4}$'),
    phone TEXT NOT NULL CHECK (phone ~ '^\+1[0-9]{10}$'),
    email TEXT NOT NULL CHECK (email ~ '^[^@\s]+@[^@\s]+\.[^@\s]+$'),
    start_dt TIMESTAMPTZ NOT NULL,
    end_dt TIMESTAMPTZ     -- no NOT NULL: empty while the customer is still active
);

CREATE TABLE customers_pii (
    id TEXT PRIMARY KEY,
    cust_id TEXT NOT NULL UNIQUE REFERENCES customers(cust_id),
    ssn TEXT NOT NULL
);


CREATE TABLE accounts (
    acct_id TEXT PRIMARY KEY,
    cust_id TEXT NOT NULL REFERENCES customers(cust_id),
    acct_name TEXT NOT NULL ,
    acct_type TEXT NOT NULL CHECK (acct_type IN ('checking', 'savings', 'credit card')),
    acct_status TEXT NOT NULL CHECK (acct_status IN ('active', 'closed')),
    start_dt TIMESTAMPTZ NOT NULL,
    end_dt TIMESTAMPTZ     -- no NOT NULL: empty while the account is still active
);

CREATE TABLE transactions (
    tran_id TEXT PRIMARY KEY,
    acct_id TEXT NOT NULL REFERENCES accounts(acct_id),
    type TEXT NOT NULL CHECK (type IN ('purchase', 'fee', 'payment', 'deposit')),
    tran_amt NUMERIC(12,2) NOT NULL CHECK (tran_amt > 0),
    tran_dt TIMESTAMPTZ NOT NULL,
    descr TEXT NOT NULL,
    merchant_name TEXT,
    merchant_cat TEXT,
    tran_status TEXT NOT NULL CHECK (tran_status IN ('pending', 'completed'))
);


CREATE TABLE refunds (
    refund_id TEXT PRIMARY KEY,
    tran_id TEXT NOT NULL REFERENCES transactions(tran_id),
    amt NUMERIC(12,2) NOT NULL CHECK (amt > 0),
    refund_dt TIMESTAMPTZ NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('pending', 'completed')),
    issued_by TEXT -- no NOT NULL: empty while the refund is still being processed
);