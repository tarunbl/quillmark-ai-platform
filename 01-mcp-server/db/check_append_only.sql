-- check_append_only.sql: tries to break audit_log, as the app and as the owner.
-- Every statement below except the first INSERT must FAIL. Run after 001_p1_tables.sql:
--   docker exec -i quillmark-db psql -U quillmark -d quillmark -X < db/check_append_only.sql
-- Expect: 1 INSERT OK, then 8 ERROR lines, then rows_left >= 1.
-- A protection you've never seen fail may not work. This script is how we
-- found that the owner could TRUNCATE before the statement trigger was added.
-- PROD: this becomes a pytest test against the database once db.py exists (NFR-6).
\set ON_ERROR_STOP 0
SET ROLE mcp_app;
\echo '--- mcp_app INSERT (expect OK)'
INSERT INTO audit_log (ts, caller_id, role, tool, outcome) VALUES (now(), 'check', 'teller', 'search_transactions', 'allowed');
\echo '--- mcp_app UPDATE (expect permission denied)'
UPDATE audit_log SET outcome = 'refused';
\echo '--- mcp_app DELETE (expect permission denied)'
DELETE FROM audit_log;
\echo '--- mcp_app TRUNCATE (expect permission denied)'
TRUNCATE audit_log;
\echo '--- mcp_app supplies audit_id (expect GENERATED ALWAYS error)'
INSERT INTO audit_log (audit_id, ts, caller_id, role, tool, outcome) VALUES (999, now(), 'check', 'teller', 'x', 'allowed');
\echo '--- mcp_app NULL outcome (expect not-null error)'
INSERT INTO audit_log (ts, caller_id, role, tool) VALUES (now(), 'check', 'teller', 'x');
RESET ROLE;
\echo '--- OWNER UPDATE (expect trigger error)'
UPDATE audit_log SET outcome = 'refused';
\echo '--- OWNER DELETE (expect trigger error)'
DELETE FROM audit_log;
\echo '--- OWNER TRUNCATE (expect trigger error)'
TRUNCATE audit_log;
SELECT count(*) AS rows_left FROM audit_log;
