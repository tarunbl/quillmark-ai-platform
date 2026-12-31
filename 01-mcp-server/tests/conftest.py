"""Shared pytest fixtures.

`db` gives a test a connection AS mcp_app (the server's real, limited role) inside
a transaction that is ROLLED BACK afterwards. audit_log can never be cleaned up
(append-only), so this is the only way tests can write to it without leaving rows.

Needs the Docker database with db/001_p1_tables.sql applied. If it isn't
reachable, database tests are SKIPPED with the reason shown, and the pure tests
(permissions, errors, auth, gates) still run.
"""

import os

import psycopg
import pytest

DSN = os.environ.get(
    "QUILLMARK_TEST_DB_URL",
    "postgresql://mcp_app:mcp_app_local@localhost:5432/quillmark",  # local Docker only
)


@pytest.fixture
def db():
    try:
        conn = psycopg.connect(DSN, connect_timeout=2)
    except psycopg.OperationalError as exc:
        pytest.skip(f"database not reachable ({exc.__class__.__name__}); start quillmark-db")
    try:
        # Open the outer transaction NOW. Code under test that uses
        # conn.transaction() (the pipeline) then gets a SAVEPOINT inside it
        # instead of a real transaction that would COMMIT audit rows for good.
        conn.execute("SELECT 1")
        yield conn
    finally:
        conn.rollback()  # nothing a test wrote survives
        conn.close()
