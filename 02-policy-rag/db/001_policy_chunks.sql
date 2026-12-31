-- 001_policy_chunks.sql: P2 policy store (design §4)
--
-- What: one table, policy_chunks, holding every chunk of every approved policy
-- document with its citation fields and access metadata, plus the indexes for
-- hybrid search. mcp_app (the P1 server's login role) gets SELECT only.
-- Where it fits: runs once on the same database as P1, as the owner (quillmark).
-- The ingester writes as the owner; the MCP tool reads as mcp_app, so a bug in
-- the search path can't change the corpus.
-- Key concept: the access metadata lives on every row, so the search filter is
-- one WHERE line inside the query (FR-4), and CHECK makes a bad label fail at
-- load time instead of silently hiding a document.
-- Run (Mac terminal, from 02-policy-rag):
--   docker exec -i quillmark-db psql -U quillmark -d quillmark -v ON_ERROR_STOP=1 < db/001_policy_chunks.sql

CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE policy_chunks (
    chunk_id       BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    doc_id         TEXT NOT NULL,
    source         TEXT NOT NULL,
    title          TEXT NOT NULL,
    version        TEXT NOT NULL,
    effective_date DATE NOT NULL,
    section        TEXT NOT NULL,
    chunk_index    INT  NOT NULL DEFAULT 0 CHECK (chunk_index >= 0),
    chunk_text     TEXT NOT NULL,
    -- 384 = BAAI/bge-small-en-v1.5 (decisions.md 2026-11-27). A different model
    -- means a new column size AND re-embedding every chunk.
    embedding      vector(384) NOT NULL,
    -- Filled in by Postgres from chunk_text; the ingester never writes it.
    search_text    tsvector GENERATED ALWAYS AS (to_tsvector('english', chunk_text)) STORED,
    access_level   TEXT NOT NULL CHECK (access_level IN ('all_staff', 'advisor', 'compliance')),
    status         TEXT NOT NULL CHECK (status IN ('Current', 'Superseded')),
    -- Values from the document itself, so a re-run produces the same key and a
    -- duplicate is rejected. chunk_id can't be used: it's new on every insert.
    UNIQUE (doc_id, version, section, chunk_index)
);

-- Vector search (meaning). Cosine distance, the usual choice for bge models.
CREATE INDEX policy_chunks_embedding_idx ON policy_chunks USING hnsw (embedding vector_cosine_ops);
-- Keyword search: the "index at the back of the book".
CREATE INDEX policy_chunks_search_idx ON policy_chunks USING gin (search_text);

-- Least privilege: the MCP server only ever reads.
GRANT SELECT ON policy_chunks TO mcp_app;
