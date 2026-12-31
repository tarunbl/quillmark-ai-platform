# Policy assistant: handover

**To:** Marcus Okafor, Chief Compliance Officer
**From:** Tarun Bahl
**Date:** Dec 31, 2026

Marcus,

The assistant works end to end on test data. No restricted or outdated document was retrieved in any test. It missed one of your targets: it finds the right source 83% of the time, and you asked for 85%.

It isn't ready for real staff yet. That needs your bank's sign-in, Claude running in your own AWS account, and a few decisions from you.

## What I need from you

**1. Are you OK with a pilot at 83%?** I'd say yes, once sign-in and AWS are sorted, as long as staff check the cited source before quoting a deadline to a customer. On 24 questions, the gap to 85% is a single question. Real questions from your staff will also show us where search struggles much better than more test questions would. The access controls don't depend on this number.

**2. The Card Dispute Procedure has gaps.** Section 3 gives two billing cycles to resolve a credit card dispute. It leaves out Regulation Z's 90-day outer limit and the 30-day written acknowledgment, so someone following it could miss a legal deadline.

**3. Please check section 4 of the Everyday Checking Terms.** It says customers can *opt out* of overdraft coverage on debit card purchases. Regulation E (§ 1005.17(b)) requires them to *opt in* before you charge a fee on ATM and one-time debit card transactions.

**4. Your team still needs to confirm the expected answers** in both sets of test questions.

## Results, Dec 27

| | Target | Result |
|---|---|---|
| Restricted or outdated documents retrieved | 0 | 0 in 31 questions |
| Right source in the top 5 | 85% | 83% (20 of 24) |
| Answers backed by the source they cite | 90% | 23 of 23 |
| Correct refusals | 90% | 7 of 7 |
| Answer time (95% of answers) | under 6 s | 2.9 to 3.4 s |

Some context on those numbers:

- The 83% counts your ruling that the Dispute Procedure is a valid source for question 004. Without it, it's 79% (19 of 24).
- Search was tuned on the original questions, where it scored 14 of 16. On the ten new ones it got 6 of the 8 that have an answer. The new ones are the fairer test, but with only 8, one question moves the score by 12 points.
- An earlier run that day scored 94% on the original questions for answers backed by their source, so expect some movement.
- An AI does the grading. It passed our six check cases, but nobody has compared it with human graders yet.

## Where it went wrong

You asked to see the misses.

**"How long do we have to keep records that show we followed the electronic transfer rules?"** It said "I don't know. Please ask Compliance." The answer is two years, in § 1005.13(b), and search never found it. That's unhelpful, but safe.

**"How long does a customer have to report an error on their bank statement for an electronic transfer?"** It said 60 days, which is right, but cited the rule on unauthorized transfers (§ 1005.6(b)) when it should have cited the one on errors (§ 1005.11(b)).

In earlier runs, the same question also got an extra line saying an "institution" may investigate errors reported within 120 days. That comes from a rule for government benefit agencies (§ 1005.15(e)) and could mislead a customer. This is the one I'd watch in a pilot, and it's why I want staff checking the source.

## What you can rely on

These are enforced in code and tested:

- The role comes from a signed token, never from what someone types.
- Restricted and superseded documents are filtered out inside the database query.
- Questions containing customer IDs, SSNs, card or account numbers, or emails are refused, and the text isn't logged. **Names are not caught.**
- An answer without a valid citation is replaced with "I don't know".

Whether search finds the best source, and whether the answer reads it correctly, can vary from run to run.

## Before real staff use it

- [ ] Sign-in through Okta. Right now whoever starts the chat picks their own role, so a teller could choose Compliance.
- [ ] Claude through your AWS account, as agreed with Grace Huang.
- [ ] Tell staff not to type customer names into questions until we can detect them.

## Can wait

- [ ] Name detection.
- [ ] Slow first question: 6.2 seconds after a restart, then under a second.
- [ ] Langfuse for tracing. It writes a JSON log for now.
- [ ] A re-ranker, which is what I'd try next to get past 85%. It can run on your own server.

I also ran two end-to-end checks on Dec 30. A teller asking through the chat agent got the current $32 overdraft fee with its source, and "I don't know" for a Compliance-only question. After I loaded a test fee schedule, the answer changed from $32 to $27 right away, and the old version was no longer used.

Tarun
