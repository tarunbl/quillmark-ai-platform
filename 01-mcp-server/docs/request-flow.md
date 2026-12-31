# P1 Request Flow: a teller question, start to finish

*Companion to [process-flow.md](process-flow.md): the same request, told from the teller's side, file by file.*

**Scenario:** April Ramirez (customer C-0000000038) is at the counter and asks: *"What were my credit card purchases over $200 last month?"* The teller, u-teller-01, asks the Quillmark chat agent.

## The big picture

```
 Customer ⇄ Teller ⇄ cli.py ⇄ loop.py ⇄ llm.py ⇄ Claude (Anthropic API)
                         ⇅
                      guard.py          (human confirmation for flags only)
                         ⇅
                     mcp_link.py
                         ⇅              (MCP messages)
                  MCP server: mcp_server.py
                         ⇅
                     pipeline.py  →  auth → gates → permissions → db.py ⇄ Postgres
                         └──────── audit.py writes one record on every exit ────────┘
```

The chat agent (top half, folder `chat-agent/`) decides **what to ask for**. The MCP server (bottom half, folder `src/quillmark_mcp/`) decides **what is allowed** and fetches the data. Claude never touches the database.

## Step 0: before the customer arrives (start-up)

1. **The teller starts the agent:** `uv run quillmark-chat`. This runs `main()` in **cli.py**, which loads secrets from `.env` (on AWS: from Secrets Manager).
2. **Sign-in:** cli.py shows the staff list from **staff.py**. The teller picks 1, which gives `u-teller-01`, role `teller`.
3. **The MCP server starts:** **mcp_link.py** launches the server program (**mcp_server.py**) as a background process, telling it who is signed in: user `u-teller-01`, role `teller`, agent `agent-chat`.
4. **Tool discovery:** mcp_link.py asks the server "what tools do you have?" and gets back 6 tools, each with a name, a description and its inputs. This is the "6 tools available" line.
5. **The model client is set up:** **llm.py** converts the 6 tools into the Anthropic API format and builds the system prompt (bank rules, the teller's role, today's date).
6. **The guard is set up:** **guard.py** wraps every tool call so that flagging a transaction needs a typed "yes".
7. **An empty conversation:** `history = []`, kept in memory only.

## Step 1: the teller asks

8. The teller types the question. **cli.py** passes it to `run_turn()` in **loop.py**.
9. **loop.py** adds it to `history` as a `"user"` message.

## Step 2: Claude decides what it needs

10. **loop.py** calls `llm.ask(history)`. **llm.py** sends the system prompt, the 6 tool descriptions and the whole history to the Anthropic API, and records tokens and cost.
11. Claude replies with `stop_reason = "tool_use"`: *"please run `search_transactions` on account A-0000000069 for October, minimum $200"*. (It may first ask for `get_customer_profile` to find her accounts; each request is one more round of steps 12–22.)
12. **loop.py** adds Claude's reply to `history` as an `"assistant"` message.

## Step 3: the tool request travels to the server

13. **loop.py** sees `"tool_use"`, so for each tool request it calls the guard.
14. **guard.py** checks: is this the flag-confirm step? No, it's a search, so it passes straight through. (For a flag confirm, it would show the ⚠ prompt and wait for the teller's typed "yes".)
15. **mcp_link.py** sends the request to the server as an MCP message.

## Step 4: the server checks everything, in a fixed order

16. **mcp_server.py** receives the call and hands it to **pipeline.py**, which runs the gates in order:
    1. **auth.py:** builds a short-lived signed token for "agent-chat acting for u-teller-01, role teller" and verifies it (signature and expiry).
    2. **gates.py:** maintenance window (closed 1–4 am New York time), rate limit, scope (is this tool allowed for this caller?), input checks.
    3. **permissions.py**: the role rules. A teller sees only the last 90 days and a masked SSN.
17. **db.py** runs a parameterized query on **Postgres** as the limited `mcp_app` database user.
18. The result is masked for the teller's role.
19. **audit.py** writes one append-only audit record: who, which tool, inputs, outcome, time. No audit record, no answer.
20. If any gate refuses, **errors.py** gives the one standard refusal shape, and that refusal is audited too.

## Step 5: the result goes back to Claude

21. The result travels back: server → **mcp_link.py** → **guard.py** → **loop.py**.
22. **loop.py** packs it as a `tool_result` (JSON text) with the matching `tool_use_id`, and adds one `"user"` message holding all the results to `history`.
23. Back to step 10: **loop.py** asks Claude again with the full history. At most 6 tool rounds; on the 7th call any tool request is refused with `ROUND_LIMIT`.

## Step 6: the answer

24. Claude now has what it needs and replies with `stop_reason = "end_turn"` and plain text: *two purchases, $406.19 at Cook-Vargas on Oct 1 and $284.43 at Morris, Fitzgerald and Estrada on Oct 27.*
25. **loop.py** joins the text blocks and returns a `TurnResult` (text, number of tool rounds, `hit_limit = False`).
26. **cli.py** prints `agent › ...`.
27. The teller reads the answer to April.

## Where the safety lives

| Risk | What stops it | File |
| --- | --- | --- |
| Runaway loop or cost | Max 6 tool rounds | loop.py |
| Teller sees too much | Role rules, 90-day window, masking | permissions.py |
| Model tricked by injected text | Rules enforced in the server, not the prompt | pipeline.py, gates.py |
| Unwanted write | Typed "yes" at a prompt the model can't see | guard.py |
| No record of access | One append-only audit record per call | audit.py |

## On AWS

The flow is identical. The difference is where it runs: the teller connects to the EC2 server through SSM Session Manager and runs `quillmark-chat` there. Secrets come from Secrets Manager into memory, and Postgres listens only on the server itself.
