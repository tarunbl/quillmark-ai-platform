-- 001_p1_tables.sql: P1 database objects (MCP server)
--
-- What: the two new tables (transaction_flags FR-4, audit_log FR-7/NFR-6), the
-- least-privilege login role the server uses (mcp_app), and the append-only
-- protection for audit_log.
-- Where it fits: runs once on top of shared/db/schema.sql (core tables), as the
-- table owner (quillmark). The MCP server then connects as mcp_app, never as owner.
-- Key concept: defence in depth for append-only. Privileges stop the app; the
-- triggers stop everyone else, including the owner and superusers.
-- Run (Mac terminal, from 01-mcp-server):
--   docker exec -i quillmark-db psql -U quillmark -d quillmark -v ON_ERROR_STOP=1 < db/001_p1_tables.sql
-- Verified with db/check_append_only.sql: all 7 attempts to alter the log are blocked.

CREATE TABLE transaction_flags (
    flag_id TEXT PRIMARY KEY,
    tran_id TEXT NOT NULL REFERENCES transactions(tran_id),
    reason  TEXT NOT NULL,
    status  TEXT NOT NULL CHECK (status in ('pending_confirmation', 'confirmed', 'cancelled', 'expired')),
    requested_by TEXT NOT NULL, 
    requested_role TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL, 
    expires_at TIMESTAMPTZ NOT NULL,
    confirmed_at TIMESTAMPTZ
);


CREATE TABLE audit_log (
    audit_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    ts TIMESTAMPTZ NOT NULL,
    caller_id TEXT NOT NULL, 
    role TEXT NOT NULL,
    acting_for TEXT,
    tool TEXT NOT NULL,
    inputs JSONB,
    outcome TEXT NOT NULL CHECK (outcome in ('allowed', 'refused', 'error')),
    reason_code TEXT,
    duration_ms  INTEGER
);

-- 1. The login role the MCP server uses. Never the owner.
CREATE ROLE mcp_app LOGIN PASSWORD 'mcp_app_local';  -- PROD: from Secrets Manager, never in a file

-- 2. Least privilege: start from nothing, then grant only what the server needs.
REVOKE ALL ON audit_log, transaction_flags FROM PUBLIC;
GRANT SELECT ON customers, accounts, transactions, refunds TO mcp_app;
GRANT SELECT ON customers_pii TO mcp_app;
-- customers_pii: Compliance sees the full SSN, so the server has to be able to read it, and mask_customer decides who actually gets it
-- PROD: a separate DB role for Compliance requests, so a bug in a teller path can't reach full SSNs.
GRANT SELECT, INSERT ON audit_log TO mcp_app;   -- no UPDATE or DELETE: append-only (NFR-6)
GRANT SELECT, INSERT, UPDATE ON transaction_flags TO mcp_app;   -- flags get created, read, AND confirmed later
-- No sequence grant needed: an IDENTITY column's sequence is used through the
-- table's INSERT privilege (SERIAL columns would need GRANT USAGE ON SEQUENCE).

-- 3. The trigger: refuse UPDATE and DELETE on audit_log for everyone, owner included.
CREATE FUNCTION audit_log_block_changes() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'audit_log is append-only: % is not allowed', TG_OP;  -- TG_OP holds the operation name: 'UPDATE' or 'DELETE'
END;
$$;

CREATE TRIGGER audit_log_append_only
    BEFORE UPDATE OR DELETE ON audit_log   -- BEFORE: refuse before any row is touched
    FOR EACH ROW EXECUTE FUNCTION audit_log_block_changes();

-- TRUNCATE skips row triggers and superusers skip privileges, so the owner could
-- still wipe the log in one command (shown by check_append_only.sql). A statement-level
-- trigger closes that.
CREATE TRIGGER audit_log_no_truncate
    BEFORE TRUNCATE ON audit_log
    FOR EACH STATEMENT EXECUTE FUNCTION audit_log_block_changes();   -- TRUNCATE triggers can only be statement-level
-- PROD: a superuser can still DISABLE or DROP these triggers. In production nobody
-- uses the superuser day to day, and the log is also shipped to storage the
-- database can't edit (e.g. S3 with Object Lock), so the copy outside is the evidence.

-- 4. Privileges: mcp_app can't TRUNCATE either (the trigger above covers the owner).
REVOKE TRUNCATE ON audit_log FROM PUBLIC, mcp_app;