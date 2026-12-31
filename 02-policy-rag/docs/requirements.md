# P2 Requirements · Permission-Aware Policy RAG

**Client:** Quillmark Bank (fictional) · **Requested by:** Chief Compliance Officer · **Status:** Agreed for build

## 1. Background
Staff answer customer questions about fees, disputes and regulations by searching shared drives, and they often quote outdated or wrong policy. The bank wants an assistant that answers from approved documents only, cites its source, and admits when it doesn't know. Some documents are restricted to Compliance and must never reach other staff, even partially.

## 2. Users
Tellers, advisors and compliance analysts (same roles as P1), plus the P3 dispute agent as a programmatic caller.

## 3. Corpus
| Source | Access level |
|---|---|
| Public regulation text (e.g., CFPB rules on electronic transfers and card disputes) | All staff |
| A public bank's annual report (10-K from SEC EDGAR) | All staff |
| Synthetic Quillmark fee schedule, dispute procedure, product terms | All staff |
| Synthetic advisor playbooks | Advisor and above |
| Synthetic compliance memos and investigation procedures | Compliance only |

## 4. Functional requirements
| ID   | Requirement                                                                                                                                                                                      |
| ---- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| FR-1 | Ingest PDF, HTML and Markdown documents; record source, title, section, effective date and access level for every chunk.                                                                         |
| FR-2 | Re-ingesting a changed document replaces its old chunks (no stale duplicates).                                                                                                                   |
| FR-3 | Retrieve with hybrid search (keyword + vector). *Re-ranking moved to a later phase (after Dec 31), agreed 2026-11-26.*                                                                           |
| FR-4 | Filter by the caller's access level **inside the retrieval query**, before anything reaches the LLM.                                                                                             |
| FR-5 | Every answer cites document title and section for each claim.                                                                                                                                    |
| FR-6 | If retrieved chunks don't support an answer, say so ("I don't know, ask Compliance") instead of guessing. *The one-time query rewrite moved to a later phase (after Dec 31), agreed 2026-11-26.* |
| FR-7 | Expose retrieval as an MCP tool `search_policies(question)` on the P1 server, inheriting P1's authentication.                                                                                    |
| FR-8 | Trace every step (query, retrieved chunks, scores, prompt, answer) in Langfuse.                                                                                                                  |

## 5. Non-functional requirements
| ID | Category | Requirement |
|---|---|---|
| NFR-1 | Security | Zero restricted chunks ever retrieved for an unauthorized role across the full permission test suite. |
| NFR-2 | Quality | Retrieval hit rate (correct source in top 5) of at least 85% on the 50-question eval set. |
| NFR-3 | Quality | At least 90% of answers judged faithful to their cited sources. |
| NFR-4 | Quality | At least 90% correct refusals on questions the corpus can't answer. |
| NFR-5 | Performance | p95 end-to-end answer time under 6 seconds. |
| NFR-6 | Cost | Average cost per answer reported in the README. |
| NFR-7 | Security | Content inside documents is treated as data, never as instructions (resists prompt injection hidden in a document). |

## 6. Out of scope
A chat UI, documents in other languages, live sync with a document management system, OCR of scanned documents (agreed 2026-11-26).

## 7. Acceptance criteria
- [x] Eval results for NFR-2, NFR-3 and NFR-4 are in the README and in the handover (first due Dec 2), including the hit rate even if it is below 85%. *(Before/after re-ranking numbers move with re-ranking to the later phase.)*
- [x] A teller asking about a compliance-only investigation procedure gets no content from it, and the answer reveals nothing about it. *(p2-015 to 017 and p2-h09, Dec 27: plain "I don't know".)*
- [x] Updating the fee schedule and re-ingesting changes the answer, with no stale chunks left. *(`scripts/check_fee_update.py`, Dec 30.)*
- [x] The P1 MCP server exposes `search_policies`. *(Checked Dec 30 through the chat agent as a teller.)*

## 8. Dependencies
P1 (authentication, roles, MCP server). The eval set lives in `eval-datasets/p2.jsonl`.

## 9. Open questions for the client
*Asked 2026-11-26; answers from Marcus Okafor (Chief Compliance Officer), recorded as agreed.*

| # | Question | Answer |
|---|---|---|
| Q1 | How often do the source documents get updated? | Fee schedule 2–4 times a year (outdated answers hurt most here); dispute procedure yearly, plus when regulation or card network rules change; product terms several times a year; regulations rarely; annual report yearly. |
| Q2 | How many total documents exist? | Thousands on the shared drive, mostly copies and drafts. The pilot uses an approved **starter library of ~15 documents**: 2 CFPB regulations (electronic transfers; card billing errors), 1 public 10-K, the fee schedule, the dispute procedure and 3 product terms (all staff); 2 advisor playbooks (advisor and above); 2 compliance memos and the fraud investigation procedure (compliance only). It grows if the pilot works. |
| Q3 | What is the largest document size? | The 10-K (a couple of hundred pages). Internal documents are 2–10 pages. |
| Q4 | Are the documents text only, or is any information stored in images that would need to be OCR'd? | Pilot documents are all text-based (PDF with real text, HTML, Word/Markdown). The **fee schedule is mostly a table**, so tables must be read correctly. Older scanned memos exist but are excluded; **OCR is out of scope** for the pilot. |
| Q5 | Do multiple versions of documents exist, or only the latest? If older versions are kept for record keeping, how does the agent always reference the latest? | Superseded versions are kept 7 years for examiners but must **never** be used for answers. Every document carries an **effective date** and a status, **Current** or **Superseded**; only Current documents are answerable. A new fee schedule supersedes the old one the same day. |
| Q6 | Is there a need to mask any data before presenting the output to the user? | Policy documents shouldn't contain customer data. Investigation memos may mention case numbers and customer IDs (compliance-only). Anything that looks like an SSN or full account number in any document must **not be shown**; flag it to Compliance (it means a misfiled document). |

| Q7 | Scope change: re-ranking (FR-3) and the one-time query rewrite (FR-6) can't be ready by Dec 2. Can they move to a later phase? | **Agreed**, on three points: the "I don't know" refusal in FR-6 stays in scope; the hit rate (NFR-2) is reported in the Dec 2 handover whatever it is, and if it's under 85% the team says so directly; the later phase is after the full platform ships on Dec 31. Marcus's team will check the correct answers in the draft eval questions. |
| Q8 | *(for Grace Huang, CISO; raised 2026-11-27 in design review)* Staff may type customer details into a question. Embeddings will run on our own server, but the answer step sends the question to Claude. Does Claude running inside Quillmark's own AWS account (e.g. Bedrock, US region) count as "self-hosted" under the customer-data rule? Meanwhile we plan to refuse or mask customer identifiers in questions before any step uses them. | **Answered by Grace, 2026-11-27.** The vendor's public API is *outside* the boundary. Claude via **AWS Bedrock in Quillmark's landing zone** (US region, private endpoint, no retention/training) is approved for internal documents and staff questions, but is **not** self-hosted, so customer data still never goes to it. Therefore: (1) the question guard **refuses** (no masking) any question containing an SSN, account number or customer ID, with "ask without customer details"; (2) the public API is fine for the pilot on synthetic data; **move to Bedrock before go-live** (go-live checklist); (3) log every guard refusal (that it fired, not the text). She wants tests with each identifier format plus near-misses that must pass. |
