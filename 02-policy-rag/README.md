# Policy RAG

Staff ask a policy question and get an answer from the bank's approved documents, with the section it came from. If the documents don't cover it, they get "I don't know. Please ask Compliance."

[Demo](docs/p2-demo.mp4) (2 minutes, replayed from a real run on Dec 30)

## How it works

1. A guard refuses questions containing customer IDs, SSNs, card or account numbers, or emails.
2. Postgres runs a full-text search and a pgvector search. The role filter is in both queries, along with a check that the document is current.
3. Reciprocal rank fusion merges the two lists into 8 passages. Each search's top 2 always get in.
4. Claude Haiku answers from those passages and cites them as [S1] to [S8]. If nothing came back from the search, the model isn't called.
5. Code checks the citations. An answer with none, or one that points to a passage we didn't send, becomes "I don't know".

Every question is logged with its passages, prompt version, tokens and timings. If the guard refused it, the text is left out of the log.

Embeddings run locally (`bge-small-en-v1.5`), so questions aren't sent to an embedding API.

More detail: [architecture](docs/architecture.md), [requirements](docs/requirements.md), [design](docs/design.md), [decision log](docs/decisions.md), [client handover](docs/handover.md).

## Results

Run on Dec 27 with `claude-haiku-5-5`. I chose the search settings using the original 21 questions. The other 10 were written later and first run after those settings were frozen.

| | Target | Original 21 | New 10 |
|---|---|---|---|
| Restricted or superseded passages retrieved | 0 | 0 | 0 |
| Right source in top 5 | 85% | 88% (14/16) | 75% (6/8) |
| Same, without a source Compliance accepted later | | 81% (13/16) | 75% (6/8) |
| Answer was somewhere in the passages sent | | 94% (15/16) | 88% (7/8) |
| Faithful to the cited passages (LLM judge) | 90% | 16/16 | 7/7 |
| Correct (LLM judge) | | 16/16 | 7/7 |
| Correct refusals | 90% | 5/5 | 2/2 |
| p95 latency | 6 s | 2.9 s | 3.4 s |
| Model cost per answer | | $0.0004 | $0.0005 |

That's 83% overall for retrieval, so it missed the target. Scores also move between runs: faithfulness on the original set was 94% earlier the same day.

The judge gets tested before each run on six answers with known verdicts, five of them bad.

There are 110 automated tests.

## Known problems

- **Retrieval** is the weak part. Staff don't phrase things the way regulations do. A re-ranker is next.
- **p2-003 can cite the wrong rule.** It gets the 60-day deadline right but points to the section on unauthorized transfers when the question is about errors. In some runs it also applied a rule for government benefit agencies to banks in general.
- **Cold start:** the first question took 6.2 s because the embedding model loads on first use. The next took 0.7 s. Loading it at startup should fix that.
- **The guard misses names.** It works on patterns, and names need an entity detector.
- **Small eval set:** 24 answerable questions, and I haven't compared the judge with human graders.
- **Login is simulated.** See [security-flow.md](../01-mcp-server/docs/security-flow.md).
- **It calls the public Claude API,** which is only OK because the data is synthetic. The bank's CISO wants it running through the bank's own AWS account first.

## Run it

You need Docker, [uv](https://docs.astral.sh/uv/) and the database from the [MCP server setup](../01-mcp-server/README.md#run-it-locally).

```bash
cd 02-policy-rag
docker exec -i quillmark-db psql -U quillmark -d quillmark -v ON_ERROR_STOP=1 < db/001_policy_chunks.sql
docker exec -i quillmark-db psql -U quillmark -d quillmark -v ON_ERROR_STOP=1 < db/002_search_text_includes_title.sql
uv run quillmark-ingest corpus/internal corpus/public   # 266 passages from 13 documents
uv run pytest -q

# These call Claude; the .env file holds ANTHROPIC_API_KEY
uv run --env-file <path to .env> quillmark-eval
uv run --env-file <path to .env> quillmark-eval ../eval-datasets/p2-holdout.jsonl
uv run --env-file <path to .env> python scripts/check_fee_update.py   # a new fee schedule changes the answer
```

## Choices I'd defend

**Refusing questions with customer details, not masking them.** Masking only works if you catch everything. Refusing is blunter, but staff learn to leave the details out.

**Eight passages.** Five missed an answer that eight found. Ten cost more and found nothing new.

**Exact vector search, no HNSW.** The index was silently dropping results once the role filter was applied. [Write-up here](../docs/case-studies/restricted-documents.md).

**No cap on chunks per section.** It looked like the obvious fix for crowded results. I tested it, and it either lost an answer or did nothing. [Write-up here](../docs/case-studies/search-accuracy.md).
