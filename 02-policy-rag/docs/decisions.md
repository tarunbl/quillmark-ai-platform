# P2 Decisions Log

One entry per important choice: the options, the decision and the trade-off behind it.

### 2026-11-26 · Re-ranking and the query-rewrite loop move to a later phase (FR-3, FR-6)
- **Context:** the Nov 16 and Nov 22 replans gave P2 one week (Nov 25 – Dec 2, Thanksgiving week). The requirements still promised re-ranking and a one-time query rewrite.
- **Options:** (a) keep both and risk the Dec 2 date or the quality of the core; (b) move both to a later phase and say so to the client now.
- **Decision:** (b), agreed with Marcus Okafor (CCO). The "I don't know" refusal stays in scope (his goal #3, NFR-4). The hit rate is reported in the Dec 2 handover whatever it is; under 85%, we tell him directly and decide together. Later phase = after the platform ships Dec 31.
- **Why:** role filtering, citations and honest refusals are what protect the bank; re-ranking and the rewrite only improve accuracy, and the eval set will show whether that's needed.
- **Revisit if:** the hit rate on the eval set is under 85%.
- **Lesson (from the conversation):** the first draft promised "before P3", a zero-day window. Only promise dates the plan supports, and be precise about which half of a requirement moves.

### 2026-11-27 · Embeddings run on our own server (open-source model), plus a question guard
- **Context:** both chunks (at ingest) and every staff question (at search time) must be embedded with the same model. Grace's rule: customer data only goes to a self-hosted model. Staff may type customer details into a question.
- **Options:** (A) Voyage AI API ($0.02–0.06 per million tokens, 200M free); (B) OpenAI `text-embedding-3-small` ($0.02 per million); (C) an open-source model on our own server. On a 13-document pilot, cost is pennies or free for all three, so cost didn't decide it.
- **Decision:** (C), with a candidate of `bge-small-en-v1.5` (384 dimensions), confirmed when we build. Plus a **question guard** that refuses or masks customer identifiers before any step uses the question.
- **Why:** questions never leave our server for embedding, and the corpus will grow (~400 docs plus old versions), so switching later gets costlier (a new model means re-embedding everything). In review, we found the Answerer still sends the question to Claude, so C alone doesn't meet Grace's rule. The guard closes that door for both steps, and local embeddings remain a second layer. Cost accepted: we host and update the model ourselves.
- **Revisit if:** Grace confirms Claude inside Quillmark's AWS account counts as self-hosted (requirements Q8), or the eval hit rate is under 85% and a hosted model scores clearly better.
- **Lesson (from the review):** check a security decision against *every* component that touches the same data. Protecting one door while the next is open isn't protection.

### 2026-11-27 · Question guard refuses (not masks); Bedrock before go-live (requirements Q8)
- **Context:** the Answerer sends the staff question to Claude; questions may contain customer data; Grace's rule says customer data only goes to a self-hosted model.
- **Options:** (a) mask identifiers and send the rest; (b) refuse any question containing an identifier.
- **Decision:** (b), per Grace. Pilot uses the public API on synthetic data; production moves to Claude via Bedrock in Quillmark's AWS account (approved for internal docs + staff questions, still not for customer data). Guard refusals logged without the text.
- **Why:** masking needs a perfect detector, and a miss leaks; a refusal is simpler, and tellers adapt. Near-miss tests (money, day counts, regulation citations) stop the guard from refusing ordinary policy questions, which would kill trust (Dana's kill risk).
- **Revisit if:** refusal logs show tellers often need customer context → a customer-aware tool (separate project).

### 2026-11-27 · Ingester: a file with sensitive data is refused whole; Python pinned to 3.13
- **Context:** requirements Q6 says SSN-like or full account numbers must never be shown and mean a misfiled document. `uv sync` picked Python 3.15, which `onnxruntime` (used by the local embedder) doesn't support yet.
- **Decision:** (1) the ingester refuses the **whole file** (nothing stored, existing chunks kept) and names only the *kind* of match, never the value; (2) `.python-version` = 3.13 and `requires-python = ">=3.13,<3.15"`, same as P1.
- **Why:** (1) a misfiled document should go back to Compliance, not be half-loaded with gaps; echoing the value would copy it into logs. (2) An open-ended version range let an untested Python in; pinning makes the laptop and AWS builds match.
- **Revisit if:** Compliance wants clean sections of a flagged file loaded anyway; onnxruntime ships 3.15 wheels.

### 2026-11-27 · Regulations: chunk per top-level paragraph; rule text only; metadata in a sidecar
- **Context:** Reg E/Z come as eCFR HTML (no front matter); eval answers cite paragraphs like 1005.11(c).
- **Decision:** one section per top-level paragraph ("§ 1005.11(c) Time limits and extent of investigation"); long ones split at sub-paragraphs; amendment citations dropped; metadata in `<name>.meta.yaml`; appendices + Supplement I skipped. Result: Reg E 203 chunks, Reg Z 11.
- **Why:** citations point to the exact paragraph (FR-5) and the eval can check them; Supplement I is ~4× the rule text and no eval question needs it yet.
- **Revisit if:** staff ask interpretation questions the rule text can't answer.

### 2026-11-27 · Exact vector search for the pilot (HNSW filtering can silently drop results)
- **Context:** while validating Search, a filtered vector query returned **zero** rows: the HNSW index examines its nearest few dozen vectors and only then applies the access filter; if those are restricted (or dead rows awaiting cleanup), allowed rows are never seen. No error, just missing results, worst for tellers.
- **Options:** (a) widen the index search (`hnsw.ef_search`): still failed once dead rows built up; (b) pgvector 0.8+ `hnsw.iterative_scan`: version-dependent; (c) exact scan for the vector query.
- **Decision:** (c) for the pilot: `enable_indexscan = off` for that one query, inside a transaction. The HNSW index stays for later scale. Test `test_fr4_restricted_near_matches_dont_starve_teller_results` guards it.
- **Why:** correctness first; at hundreds to a few thousand chunks an exact scan takes milliseconds.
- **Revisit if:** the corpus passes ~100k chunks or p95 suffers → index + iterative scan, keep the test.

### 2026-11-27 · Hybrid merge = reciprocal rank fusion; Answerer cites [S1]..[S5]
- **Decision:** merge keyword and vector lists by rank (1/(60 + rank), summed), top 5. The Answerer gives the model short source ids [S1]..[S5]; code rejects answers with no citation or an unknown id, then swaps ids for title, section and effective date.
- **Why:** ranks are comparable across the two searches (scores aren't); short ids are easy for code to check, so an invented citation can't reach staff (FR-5 guaranteed part).

### 2026-11-30 · Schedule check: JSON trace log instead of Langfuse; eval on 21 questions (risk 7)
- **Context:** Sunday's session didn't happen; on Monday evening the plan was about a day behind with handover Wednesday.
- **Decision:** activate the pre-agreed fallback: traces go to `traces/YYYY-MM-DD.jsonl` (same fields as Langfuse, guard-refused questions withheld); the eval runs on the 21-question set. Marcus told Monday.
- **Why:** decided in advance (design §6 risk 7), so no new trade-off under pressure; nothing guaranteed was cut.
- **Revisit if:** time after handover → load the JSONL traces into Langfuse.

### 2026-11-30 · search_policies on the P1 server
- **Decision:** new scope `policies:read` for all three roles (permissions.py; document-level access stays in P2's search filter); question validated 3–1000 chars; the tool skips the core-banking maintenance gate (policy search doesn't touch core banking); a guard-refused question is stored in the audit log as "[withheld]", never its text (Grace, Q8). P1 now depends on P2 as a local path package.
- **Why:** one pipeline for every tool: token, rate limit, scope, validation and audit come for free and can't be skipped.
- **Known limits (PROD):** the Claude call happens inside the pipeline's DB transaction (holds a pool connection up to 10 s); fine for a ~30-person pilot.

### 2026-12-02 · Handover moves from Wed Dec 2 to Fri Dec 4; first results sent to Marcus
- **Context:** the Tuesday build day was lost (personal reasons). The first eval (Nov 30) met every safety target but missed the hit-rate target (69% vs 85%). We had agreed Marcus would hear the hit rate directly, whatever it is.
- **Options:** (a) hand over on Dec 2 with no diagnosis; (b) send the results now and move the handover to Fri Dec 4.
- **Decision:** (b). Note sent to Marcus (role-play): 0 leaks, 100% correct refusals, 100% faithful, under 4 s, hit rate 69% with regulation questions the weak spot, logging to a secure file instead of Langfuse, handover Friday. **Marcus agreed**, with one request: the handover must show a couple of missed questions and what the assistant said instead, to prove the failures are safe.
- **Why:** honest early news keeps the client's trust; a diagnosis day is cheap compared with handing over an unexplained number.
- **Revisit if:** the diagnosis needs more than one fix; then report the number Friday as is.

### 2026-12-26 · Search: title in the keyword index, 8 passages, 2 reserved places per search (FR-3, NFR-2)
- **Context:** hit rate 69% (11/16). Causes B (pieces of one section crowd the top 5) and C (the merge favours passages both searches found) from the Dec 2 diagnosis. Measured with `scripts/compare_rankings.py`, which also checks that the passage holding the *answer* arrives, not just its section.
- **Options (answers found / words sent, 16 questions):** today 11, 761 · cap of 2 pieces per section 12, 731 · cap of 1 11, 712 · whole sections 12, 3,341 · top 10 13, 1,596 · title in the keyword index 12, 616 · title + word fix + top 8 13, 1,098 · same + top 10 13, 1,452.
- **Decision:** title in the keyword index (`db/002`) + word fix + top 8, and **reserve 2 places for each search's best results** (option B); the merge fills the rest. 2 rather than 3: enough for p2-005 (meaning rank 2) while displacing the least.
- **Why:** staff often don't use a regulation's words, so only search by meaning finds the answer, and the plain merge let a passage ranked 20th by both (2/80) beat one search's 1st (1/61). The cap was dropped: a cap of 1 lost p2-002's answer (a risk raised before testing), and a cap of 2 added nothing once titles were indexed.
- **Bug fixed on the way:** the keyword query shortened words twice ("financial" → "financi" → "financ"), so some words never matched. No error, just missing results.
- **Eval change:** NFR-2 is still scored on the top 5, as agreed with Marcus; the report now also shows the hit rate over all passages sent and whether the answer itself was sent (`fact_pattern`, dataset v0.2-draft).
- **Risk:** the rule was chosen on the same 16 questions it is scored on. Plan: check it on about 10 new questions and report both scores.
- **Revisit if:** the new questions score clearly lower, or cost or latency matters more than recall.

### 2026-12-27 · The AI judge sees each passage's title, section and date, and is checked first (NFR-3)
- **Context:** faithfulness fell to 75% (12/16) on Dec 26. In all four flagged answers the judge objected to titles, sections or dates in the citations. Our own code adds those, but the judge was given only passage text. Read by hand, none of the four contained an unsupported fact.
- **Decision:** give the judge the title, section and date with each passage. To show the judge isn't just easier to please, every eval run first scores six answers with known verdicts: one honest, five bad (made-up date, made-up section, wrong amount, extra fact, wrong passage cited).
- **Why:** a judge can only check what it's shown; and a change that raises our own score needs evidence that bad answers still fail.
- **Known limit:** faithful means "the cited passage says this", not "this is the right rule for the question". p2-003 cites the unauthorized-transfer rule (§ 1005.6(b)) instead of the error-notice rule (§ 1005.11(b)), and may pass both judge scores. The passage check (`answer sent`) does flag it.
- **Revisit if:** any control is scored wrong, or human labels disagree with the judge (P5 calibration).

### 2026-12-27 · Re-ranker stays a documented next step
- **Decision:** not built before Jan 15. Reserved places are a cheap stopgap; a re-ranker (a second model that rescores each question + passage pair) is the production answer. Named as the next step in the README and handover.
- **Why:** the schedule is full, and the gap is known and measured. If a day is free after P5, a local model keeps questions in-house (Grace's rule).

### 2026-12-27 · Marcus accepts the Dispute Procedure as a source for p2-004, not p2-005 (cause D)
- **Context:** the assistant answered 004 correctly from Quillmark's Card Dispute Procedure §3, but the answer key accepted only Regulation Z.
- **Rule:** a source counts only if it gives the complete answer. For 004 it does (60 days, in writing). For 005 it leaves out the 90-day limit and the 30-day written acknowledgment.
- **Decision:** Marcus (role-play) agreed for 004, on condition that the report also shows the score without the change. In the data: `also_accepted` on p2-004 (dataset v0.3-draft); in the report: a separate "without sources Compliance accepted later" line. 005 needs no exception: since Dec 26 it is a top-5 hit from Regulation Z itself.
- **Findings for Marcus:** (1) the Dispute Procedure omits the 90-day limit and the 30-day acknowledgment; (2) to check: Everyday Checking Terms §4 say customers can "opt out" of overdraft coverage for debit card purchases, while Regulation E § 1005.17(b) requires them to opt in before a fee on ATM and one-time debit card transactions.

### 2026-12-27 · Ten new questions to check we didn't tune to the first set
- **Decision:** `p2-holdout.jsonl`, written from the documents (8 answerable, 1 restricted, 1 unanswerable), with no search run on them. The search rule stays frozen. Both scores go to Marcus.
- **Rule:** once we change search because of these questions, they stop being a fair check and new ones are needed.

### 2026-12-30 · Search ships as measured; re-ranker is the next improvement
- **Decision:** no more search tuning before handover. Reported: 83% (20/24) right source in the top 5, 79% without the later-accepted source, target 85%.
- **Why:** more tuning on the same questions would mostly teach search the test. The handover shows the misses, including the wrong-rule answer (p2-003).

### 2026-12-30 · The policy assistant has its own Claude key
- **Context:** the chat agent removes its Claude key before starting the P1 server ("the server never needs the model key"). True in P1, false since `search_policies` calls Claude, so policy questions through the chat agent would have failed. Tests missed it (they use a fake Claude) and the evals skip the P1 server.
- **Options:** (a) share the chat agent's key; (b) a separate key for the policy assistant.
- **Decision:** (b).
- **Why:** the chat agent's key has more potential to leak, so the server's key should be separate, tightly restricted, and tracked on its own.
- **How:** the server finds the key itself (local: `01-mcp-server/.env`, refused if other users can read it; AWS: Secrets Manager, fetched by name). The chat agent never holds or passes it. No fallback to `ANTHROPIC_API_KEY`: no key means "unavailable".
- **Limit (PROD):** locally one user account, and on AWS one instance role, runs both programs. Someone who took over the chat agent could still reach the key. Production needs separate services with separate roles; P4's gateway then holds the provider keys.
- **Fixed on the way:** a policy question refused before P2's guard (wrong role, rate limit) was stored in the audit log with any customer details in it. Now withheld whatever the outcome (Grace, Q8).
