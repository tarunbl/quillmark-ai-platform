# Client Discovery Brief: Quillmark Bank (fictional)

*Written by the FDE after the first discovery meeting (Nov 1, 2026). Fictional client, synthetic data only. Figures are stakeholder estimates.*

## The client
- **Who they are:** US regional bank, ~180,000 customers, 42 branches, a contact center and digital banking. Products include deposit accounts, cards and wealth advice.
- **Who we met:** Dana Reyes (Head of Digital Operations), Marcus Okafor (Chief Compliance Officer), Priya Natarajan (VP of Card Operations), Tom Lindqvist (CIO), Grace Huang (CISO), Helen Park (Head of Model Risk Management).

## Problems they described
1. **Simple questions take too long to answer.** Staff switch between core banking and the CRM for balance and transaction questions; ~2.5 minutes of a 6.5-minute call is lookup. At month-end, calls answered within 60 seconds drop to ~68% against an 80% SLA. *(Dana)*
2. **Staff give customers outdated policy answers.** Shared drives hold current documents next to old versions and personal copies, so staff quote outdated fees and deadlines, a pattern examiners look for. The Compliance mailbox gets ~60 questions a week (~2 business days to answer); about a third are already answered in current documents staff couldn't find. *(Marcus)*
3. **Disputes are manual, and mistakes are regulatory or financial.** Analysts spend ~30 of ~45 minutes per case gathering evidence. ~3% of ~600 disputes a month miss a regulatory deadline, and two customers were credited twice this year after a system retry. *(Priya)*
4. **AI spend is growing with no visibility or limits.** ~$18,000/month, up ~15% a month, with no cost per application. A looping agent spent ~$2,400 over one weekend; a provider outage took an assistant down for ~3 hours with no fallback. *(Tom)*
5. **Staff already use public chatbots with customer data, and there is no approved alternative.** Compliance stopped it, but nothing yet enforces role-based access, keeps customer data in-house and logs every use. Model Risk won't approve any AI system without known-answer testing and monitoring. *(Dana, Grace, Helen)*

## Constraints
- **Regulatory:** card disputes must be investigated within 10 business days (or a provisional credit given) and resolved within 45; logs kept at least 5 years and unchangeable; no investment advice; the same situation gets the same answer; Model Risk validates every system before go-live and after material changes.
- **Data:** three stacking access levels: tellers (last ~90 days, all-staff documents), advisors (full history, advisor playbooks), Compliance (everything). Outside Compliance, only the last 4 digits of SSNs and account numbers. An agent never sees more than the person it acts for. Customer data goes only to a self-hosted model, never an outside provider, even when over budget. Personal data masked in logs; data stays in US regions.
- **Technical:** core banking is an on-premises vendor platform, read only through approved interfaces: ~50 requests/second bank-wide, offline 1–4 am ET. CRM is SaaS (~10,000 API calls/day). New work on AWS, infrastructure as code only. Okta SSO and MFA; agents use short-lived OAuth tokens scoped per tool and fail closed. Every model call goes through one gateway (overhead in tens of milliseconds); answers needed within ~5–6 seconds while a customer is on the phone.

## What success looks like
| Metric | Today | Target | Owner |
|---|---|---|---|
| Lookup time per call | ~2.5 min | under 1 min | Dana |
| Compliance mailbox questions per week | ~60 | ~40 | Marcus |
| Restricted documents shown to the wrong role | unknown | zero | Marcus, Grace |
| Analyst time per dispute | ~45 min | under 15 min | Priya |
| Disputes missing a regulatory deadline | ~3% (~18/month) | zero | Priya |
| Duplicate credits | 2 this year | zero | Priya |
| Cost per AI task | unknown (no per-app view) | ≥30% lower; quality drop ≤1–2 points | Tom |
| Changes released below an agreed threshold | no process | zero (blocked automatically) | Helen |

## How each project addresses this
| Project | Problem it solves | Success metric |
|---|---|---|
| P1 MCP server | One audited, role-masked way for staff and AI assistants to read account and transaction data, instead of two screens | Lookup under 1 min; zero out-of-role data in tests |
| P2 Policy RAG | Answers policy questions only from current documents the asker may see, citing the section, or says "I don't know" | Mailbox ~60 → ~40/week; zero restricted leakage; ≥90% faithful answers and correct refusals |
| P3 Dispute agent | Prepares each case (evidence, policy, recommendation, draft letter), tracks deadlines, sends significant cases to a human, never credits twice | Under 15 min/case; zero missed deadlines; zero duplicate credits; 100% of significant cases approved by a human |
| P4 LLM gateway | One front door for model calls: per-app keys and daily budgets, PII redaction, customer data routed to a self-hosted model, cheaper models for simple tasks | ≥30% lower cost per task; zero customer data sent to outside providers |
| P5 Eval harness | Known-answer, attack and fairness tests on every change, an automatic release gate, and a one-page model card per system | Regressions blocked automatically; Model Risk can rerun and sign off |

## Open questions and risks
- **Resolved:** transfers, deposits and withdrawals are phase two (Dana); phase one covers balances, card transactions and the customer profile.
- **Missing baselines:** how often staff give wrong answers today (complaints or QA reviews; ask Marcus); cost per task per application (doesn't exist yet; P4 creates it).
- **Risks:** staff abandon the tool within a week if answers are untrusted or slower than switching screens (Dana). A system built on clean test data fails in month one: messy merchant names, unlinked refunds, injected instructions in customer text, time zones (Priya).
- **Dependencies:** Marcus (test questions) and Priya's senior analysts (test cases) promised to help. If their input doesn't arrive, we write our own and label results as not client-validated. Model Risk revalidation takes 5–10 business days per material change.
