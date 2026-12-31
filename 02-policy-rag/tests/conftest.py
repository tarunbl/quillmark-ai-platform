"""Shared pytest fixtures for P2.

`db` connects as the table OWNER (the ingester's role) inside a transaction that
is ROLLED BACK afterwards, so tests never leave rows behind. The ingester's own
conn.transaction() then becomes a savepoint inside it.

Needs the Docker database with db/001_policy_chunks.sql applied. If it isn't
reachable, database tests are SKIPPED and the pure tests still run.
"""

import os

import psycopg
import pytest

DSN = os.environ.get(
    "QUILLMARK_RAG_TEST_DB_URL",
    "postgresql://quillmark:quillmark@localhost:5432/quillmark",  # local Docker only
)


@pytest.fixture
def db():
    try:
        conn = psycopg.connect(DSN, connect_timeout=2)
    except psycopg.OperationalError as exc:
        pytest.skip(f"database not reachable ({exc.__class__.__name__}); start quillmark-db")
    try:
        conn.execute("SELECT 1")  # open the outer transaction now (see module docstring)
        yield conn
    finally:
        conn.rollback()
        conn.close()


def fake_embed(texts: list[str], kind: str) -> list[list[float]]:
    """Deterministic stand-in for the real model: no download, same input → same vector."""
    return [[float(len(t) % 97)] + [0.0] * 382 + [1.0] for t in texts]
