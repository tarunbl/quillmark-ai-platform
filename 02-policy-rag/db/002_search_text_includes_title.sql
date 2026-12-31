-- 002_search_text_includes_title.sql: keyword search can see the document's title
--
-- What: rebuilds the generated column search_text from title + chunk_text (it was
-- chunk_text only) and its index. No re-ingest: Postgres refills the column itself.
-- Where it fits: runs once, after 001, as the owner (quillmark).
-- Key concept: a passage often relies on its title for meaning. "Each withdrawal
-- after the 6th costs $10" never says it's about High-Yield Savings, so a question
-- naming the product ranked it 102nd by keyword; with the title it ranks 3rd.
-- (The embedding already included the title: see store_document in ingest.py.)
-- Run (Mac terminal, from 02-policy-rag):
--   docker exec -i quillmark-db psql -U quillmark -d quillmark -v ON_ERROR_STOP=1 < db/002_search_text_includes_title.sql

BEGIN;  -- all or nothing: a failure halfway must not leave search without its column

ALTER TABLE policy_chunks DROP COLUMN search_text;  -- also drops policy_chunks_search_idx
ALTER TABLE policy_chunks ADD COLUMN search_text tsvector
    GENERATED ALWAYS AS (to_tsvector('english', title || ' ' || chunk_text)) STORED;
CREATE INDEX policy_chunks_search_idx ON policy_chunks USING gin (search_text);

COMMIT;
