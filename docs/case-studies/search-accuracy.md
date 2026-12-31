# Getting retrieval from 69% to 83%

The first eval of the policy assistant came back with no leaks and a 69% hit rate: the right source was in the top 5 for 11 of 16 questions. Compliance had asked for 85%.

## What was going wrong

For every miss, I went through the keyword list, the vector list and the merged list. There were several causes.

**Truncated replies.** Two questions had been logged as "no answer". The model's thinking counts toward the token limit, and at 600 tokens it was running out before it wrote anything. I raised the limit to 1,500 and made truncation its own error. This didn't change the hit rate, but it had been hiding what was happening.

**One section taking up the top 5.** Long regulation paragraphs get split into chunks. For one question, § 1005.18(b) took four of the five slots.

**Rank fusion favoring agreement.** With RRF at k=60, a chunk ranked 20th by both searches scores 2/80. A chunk ranked 1st by one search and missing from the other scores 1/61, so it loses. That hurts here, because staff don't use the regulation's wording and often only the vector search finds the right passage.

**Double stemming.** This turned up while comparing ranking options. The keyword query was stemming terms twice, so "financial" became "financi" and then "financ", which isn't in the index. There was no error, just fewer results.

## What I changed

- Fixed the stemming.
- Added document titles to the full-text index. They hadn't been searchable.
- Sent 8 chunks to the model instead of 5. The hit rate is still scored on the top 5.
- Reserved two slots for each search's top results and let RRF fill the rest.

I also tried capping the number of chunks per section, which looked like the obvious fix. A cap of one dropped a chunk that held an answer. A cap of two made no difference once titles were indexed, so I left it out.

## Did it really improve?

I'd picked the ranking rule using the same 16 questions I was scoring it on. So I froze it and ran ten new questions, written from the documents before any search was run on them.

| | Tuned on (16) | New (8 answerable) | Total |
|---|---|---|---|
| Hit rate, top 5 | 88% | 75% | 83% (20/24) |
| Without the extra source | 81% | 75% | 79% (19/24) |

The "extra source" is a question where the bank's own dispute procedure answered correctly but the answer key only accepted Reg Z. Compliance agreed to count it, on condition that I report the score both ways.

The 69% came from the original 16 only, so it isn't a like-for-like comparison with 83%. On the same questions it went from 69% to 88%, or 81% without that extra source. I quote 83% because it includes questions I didn't tune on.

## Where I left it

Two points short. I recommended a supervised pilot, with staff checking the cited source before they quote a deadline to a customer. Real questions from tellers will be more useful than more made-up ones.

The most worrying miss is p2-003. The assistant gives the right deadline, 60 days, but cites the rule for unauthorized transfers when it should cite the one for errors. The judge passed it. A re-ranker is the next thing to try.

[Decision log](../../02-policy-rag/docs/decisions.md) · [Eval runs](../../02-policy-rag/evals/results/) · [Handover note](../../02-policy-rag/docs/handover.md)
