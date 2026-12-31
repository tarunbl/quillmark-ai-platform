"""Quillmark chat agent: the orchestrator staff talk to.

It holds the conversation, calls the LLM, and calls the Quillmark MCP server's
tools on the signed-in staff member's behalf. The server enforces every rule;
this agent decides what to ask for.

Modules: cli (terminal + sign-in) -> loop (the agent loop) -> llm (model calls)
and guard (human confirmation) -> mcp_link (the MCP server connection).
"""
