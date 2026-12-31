-- Customers
INSERT INTO customers (cust_id, name, type, cust_status, ssn_last4, phone, email, start_dt)
VALUES ('C-TEST1', 'Test Customer1', 'individual', 'active', '0123', '+15550101234', 'test@example.com', '2026-01-15T09:00:00-08:00');

INSERT INTO customers (cust_id, name, type, cust_status, ssn_last4, phone, email, start_dt)
VALUES ('C-TEST2', 'Test Customer2', 'smb', 'active', '0123', '+15550101234', 'test@example.com', '2026-01-15T09:00:00-08:00');

INSERT INTO customers (cust_id, name, type, cust_status, ssn_last4, phone, email, start_dt)
VALUES ('C-TEST3', 'Test Customer3', 'individual', 'unknown', '0123', '+15550101234', 'test@example.com', '2026-01-15T09:00:00-08:00');

INSERT INTO customers (cust_id, name, type, cust_status, ssn_last4, phone, email, start_dt)
VALUES ('C-TEST4', 'Test Customer4', 'individual', 'active', '0123', '5550101234', 'test@example.com', '2026-01-15T09:00:00-08:00');

INSERT INTO customers (cust_id, name, type, cust_status, ssn_last4, phone, email, start_dt)
VALUES ('C-TEST4', 'Test Customer4', 'individual', 'active', '0123', '+15550101234', 'example.com', '2026-01-15T09:00:00-08:00');


-- customers_pii
INSERT INTO customers_pii (id, cust_id, ssn)
VALUES ('I1', 'C-TEST1', '123456789');

INSERT INTO customers_pii (id, cust_id, ssn)
VALUES ('I2', 'C-TEST1', NULL);

INSERT INTO customers_pii (id, cust_id, ssn)
VALUES ('I3', 'C-TEST2', '123456789');

INSERT INTO customers_pii (id, cust_id, ssn)
VALUES ('I3', 'C-TEST1', '456456789');


-- accounts
INSERT INTO accounts (acct_id, cust_id, acct_name, acct_type, acct_status, start_dt)
VALUES ('A-TEST1', 'C-TEST1', 'Test Account11', 'checking', 'active', '2026-01-15T09:00:00-08:00');

INSERT INTO accounts (acct_id, cust_id, acct_name, acct_type, acct_status, start_dt)
VALUES ('A-TEST1', 'C-TEST1', 'Test Account11', 'checking', 'active', '2026-01-15T09:00:00-08:00');  -- expect: duplicate key

INSERT INTO accounts (acct_id, cust_id, acct_name, acct_type, acct_status, start_dt)
VALUES ('A-TEST2', 'C-TEST2', 'Test Account12', 'checking', 'active', '2026-01-15T09:00:00-08:00');

INSERT INTO accounts (acct_id, cust_id, acct_name, acct_type, acct_status, start_dt)
VALUES ('A-TEST3', 'C-TEST1', 'Test Account13', 'dummy', 'active', '2026-01-15T09:00:00-08:00');

INSERT INTO accounts (acct_id, cust_id, acct_name, acct_type, acct_status, start_dt)
VALUES ('A-TEST4', 'C-TEST1', 'Test Account14', 'checking', 'test', '2026-01-15T09:00:00-08:00');

INSERT INTO accounts (acct_id, cust_id, acct_name, acct_type, acct_status, start_dt)
VALUES ('A-TEST5', 'C-TEST1', 'Test Account15', 'checking', 'active', '2026-01-15');

-- baseline v2: debit card is no longer an account type (purchases post on checking)
INSERT INTO accounts (acct_id, cust_id, acct_name, acct_type, acct_status, start_dt)
VALUES ('A-TEST6', 'C-TEST1', 'Test Account16', 'debit card', 'active', '2026-01-15T09:00:00-08:00');  -- expect: accounts_acct_type_check


-- transactions
INSERT INTO transactions (tran_id, acct_id, type, tran_amt, tran_dt, descr, merchant_name, merchant_cat, tran_status)
VALUES ('T-TEST1', 'A-TEST1', 'fee', 101.10, '2026-01-15T09:00:00-08:00', 'test transaction', 'merch1', 'merchcat1', 'pending');

INSERT INTO transactions (tran_id, acct_id, type, tran_amt, tran_dt, descr, merchant_name, merchant_cat, tran_status)
VALUES ('T-TEST1', 'A-TEST1', 'fee', 101.10, '2026-01-15T09:00:00-08:00', 'test transaction', 'merch1', 'merchcat1', 'pending');  -- expect: duplicate key

INSERT INTO transactions (tran_id, acct_id, type, tran_amt, tran_dt, descr, merchant_name, merchant_cat, tran_status)
VALUES ('T-TEST2', 'A-TEST2', 'fee', 101.10, '2026-01-15T09:00:00-08:00', 'test transaction', 'merch1', 'merchcat1', 'pending');

INSERT INTO transactions (tran_id, acct_id, type, tran_amt, tran_dt, descr, merchant_name, merchant_cat, tran_status)
VALUES ('T-TEST3', 'A-TEST1', 'what', 101.10, '2026-01-15T09:00:00-08:00', 'test transaction', 'merch1', 'merchcat1', 'pending');

INSERT INTO transactions (tran_id, acct_id, type, tran_amt, tran_dt, descr, merchant_name, merchant_cat, tran_status)
VALUES ('T-TEST4', 'A-TEST1', 'fee', 0, '2026-01-15T09:00:00-08:00', 'test transaction', 'merch1', 'merchcat1', 'pending');

INSERT INTO transactions (tran_id, acct_id, type, tran_amt, tran_dt, descr, merchant_name, merchant_cat, tran_status)
VALUES ('T-TEST5', 'A-TEST1', 'fee', 101.10, NULL, 'test transaction', 'merch1', 'merchcat1', 'pending');

INSERT INTO transactions (tran_id, acct_id, type, tran_amt, tran_dt, descr, merchant_name, merchant_cat, tran_status)
VALUES ('T-TEST6', 'A-TEST1', 'fee', 101.10, '2026-01-15T09:00:00-08:00', 1, 'merch1', 'merchcat1', 'pending');

INSERT INTO transactions (tran_id, acct_id, type, tran_amt, tran_dt, descr, merchant_name, merchant_cat, tran_status)
VALUES ('T-TEST7', 'A-TEST1', 'fee', 101.10, '2026-01-15T09:00:00-08:00', 'test transaction', 'merch1', 'merchcat1', 'test');

-- baseline v2: deposits are a valid transaction type (no merchant)
INSERT INTO transactions (tran_id, acct_id, type, tran_amt, tran_dt, descr, merchant_name, merchant_cat, tran_status)
VALUES ('T-TEST8', 'A-TEST1', 'deposit', 1500.00, '2026-01-15T09:00:00-08:00', 'Payroll deposit', NULL, NULL, 'completed');  -- expect: INSERT 0 1


-- refunds
INSERT INTO refunds (refund_id, tran_id, amt, refund_dt, status)
VALUES ('R-TEST1', 'T-TEST1', 50.00, '2026-01-15T09:00:00-08:00', 'pending');

INSERT INTO refunds (refund_id, tran_id, amt, refund_dt, status)
VALUES ('R-TEST2', 'T-TEST2', 50.00, '2026-01-15T09:00:00-08:00', 'pending');

INSERT INTO refunds (refund_id, tran_id, amt, refund_dt, status)
VALUES ('R-TEST3', 'T-TEST1', 0, '2026-01-15T09:00:00-08:00', 'pending');

INSERT INTO refunds (refund_id, tran_id, amt, refund_dt, status)
VALUES ('R-TEST4', 'T-TEST1', 50.00, '2026-01-15', 'pending');

INSERT INTO refunds (refund_id, tran_id, amt, refund_dt, status)
VALUES ('R-TEST1', 'T-TEST1', 50.00, '2026-01-15T09:00:00-08:00', 'test');

DELETE FROM refunds;
DELETE FROM transactions;
DELETE FROM accounts;
DELETE FROM customers_pii;
DELETE FROM customers;
