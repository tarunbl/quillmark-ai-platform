# Policy assistant: summary

Staff look up policy on shared drives, and sometimes quote old or wrong information to customers. Some of the documents there are meant only for Compliance.

The policy assistant answers from approved, current documents, shows where each answer came from, and says "I don't know" when the documents don't cover the question. I tested it on 31 questions. It never retrieved a restricted or outdated document. All 23 answers it gave were graded correct by an AI judge, and it refused all 7 questions it should have. It also said "I don't know" to one it should have answered. Most answers took one to two seconds and cost well under a tenth of a cent.

It found the right source 83% of the time, just under the 85% target. In one case it gave the right deadline but cited the wrong rule.

I recommend a supervised pilot, once staff sign in through the bank's own login and Claude runs in the bank's AWS account. The next improvement is a second model that re-ranks the search results.
