# Where to put the access filter

Tellers, advisors and compliance all use the same policy assistant, but some of the documents (the fraud investigation procedure, for example) are compliance-only. The Chief Compliance Officer told us one leak would pause the project.

## Filter in the query

I didn't want this to depend on the prompt. Once restricted text is in the context window, the right question might get the model to repeat it.

Filtering in Python after the search is better, but the text has already left the database by then, and it only takes one new code path that forgets the check. So the filter is in the SQL, in both the keyword and the vector query:

```sql
access_level = ANY(%(levels)s) AND status = 'Current'
```

The levels come from the role in the caller's signed token. An unknown role gets an empty list and no rows. The same line keeps superseded documents out, so the old $35 overdraft fee from March can't end up in an answer.

The catch is that it has to be right in two places, so the tests check a teller against each search path separately.

When a teller asks about something restricted, they get the same "I don't know. Please ask Compliance." as for any question we can't answer. "You don't have access to that" would tell them the document exists.

## The HNSW problem

While testing this, a filtered vector query came back with zero rows when there were rows it should have found.

pgvector's HNSW index collects its nearest few dozen candidates first and applies the `WHERE` clause afterwards. If all of those candidates are restricted, a teller gets nothing, even when a permitted chunk is just a bit further away. It doesn't leak anything, and it doesn't raise an error either. The teller would just see "I don't know".

Raising `hnsw.ef_search` helped until dead rows built up in the index, and then it failed again. pgvector 0.8 has iterative scans for this, but I didn't want correctness to depend on the installed version. With 266 chunks an exact scan takes milliseconds, so I turned the index off for that query and added a regression test. Somewhere around 100k chunks I'd go back to the index with iterative scan and keep the test.

## Results

No restricted or superseded chunks were retrieved in any of the 31 eval questions. There's also a test that runs the original 21 as both a teller and an advisor and fails if anything above their level comes back. One of the documents has a prompt injection planted in it, and the assistant ignored it.

None of this helps if the role is wrong, and in this build login is simulated. A real deployment needs the bank's SSO in front of it first. [security-flow.md](../../01-mcp-server/docs/security-flow.md) has the details.

[search.py](../../02-policy-rag/src/quillmark_rag/search.py) · [test_search.py](../../02-policy-rag/tests/test_search.py)
