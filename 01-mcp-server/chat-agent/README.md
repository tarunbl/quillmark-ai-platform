# Quillmark chat agent

The bank's front door for staff: a terminal chat agent (the **orchestrator**) that holds the conversation, calls the LLM, and calls the [Quillmark MCP server](../README.md)'s tools on the signed-in staff member's behalf. The server enforces every rule; the agent decides what to ask for.

```
 you ⇄ cli.py ⇄ loop.py ⇄ llm.py ⇄ LLM
                   ⇅
                guard.py      (a flag is confirmed only after the staff member types yes)
                   ⇅
               mcp_link.py ⇄ MCP server ⇄ database
```

| File | Job |
|---|---|
| `cli.py` | Terminal chat and development sign-in |
| `staff.py` | Staff who can sign in (teller, advisor, compliance) |
| `loop.py` | The agent loop: ask the model, run requested tools, repeat (max 6 tool rounds), answer |
| `llm.py` | Model calls; passes the server's tool descriptions through unchanged |
| `guard.py` | Human confirmation for the one write action, enforced in code |
| `mcp_link.py` | Starts and talks to the MCP server as the signed-in staff member |

## Run
Needs the P1 database running (see the [P1 README](../README.md)) and a `.env` in this folder with `ANTHROPIC_API_KEY` and `QUILLMARK_JWT_SECRET` (see the repo's `.env.example`).

```bash
uv run --group dev pytest   # loop, guard and model-helper tests (no API calls, no database)
uv run quillmark-chat   # sign in, then chat; /usage shows tokens and cost, /quit leaves
```
