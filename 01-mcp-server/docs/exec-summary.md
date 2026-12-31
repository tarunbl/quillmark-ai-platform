# MCP server: summary

Bank staff answer customer questions by switching between core banking and the CRM. They wanted AI to help, but there was no safe way to give it access to customer data.

This server is that access point. A staff chat assistant can look up customers, balances and card transactions through it, and it returns only what the person's role allows. Tellers, for example, see the last 90 days and the last four digits of an SSN. Every request is logged, including the refused ones, and the log can't be edited. The assistant can't move money. It can flag a transaction for review, but only after a staff member types yes.

It answered the bank's test question correctly, both locally and on AWS. 95% of calls on AWS finished within 6.3 milliseconds, against a target of 300. It takes a few minutes to deploy or remove and costs a few cents an hour to run.

Before real use it needs the bank's own sign-in. In this build, that part is simulated.
