"""The connection to the Quillmark MCP server, as one signed-in staff member.

Starts the server as a child process (stdio transport) with the staff member's
identity in its environment, lists its tools, and calls them. The server then
authenticates and audits every call as "agent-chat acting for <user>".

Key concept: the agent never touches the database. It only sends tool calls;
the server decides what this person may see.
# PROD: connect to the deployed server over streamable HTTP and send the staff
# member's own bearer token on every request, instead of starting a local process.
"""

import json
import os
from contextlib import AsyncExitStack
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from quillmark_chat.staff import AGENT_ID, StaffMember

# chat-agent/src/quillmark_chat/mcp_link.py -> parents[3] is 01-mcp-server
SERVER_DIR = Path(os.environ.get("QUILLMARK_SERVER_DIR", Path(__file__).resolve().parents[3]))


def server_env(staff: StaffMember) -> dict[str, str]:
    """The server's environment: this staff member's identity, and no Claude key.

    The server finds its own key for policy questions (quillmark_mcp/policy_key.py).
    Neither program ever hands the other one a key.
    """
    env = {
        **os.environ,                       # PATH, QUILLMARK_JWT_SECRET, QUILLMARK_DB_URL ...
        "QUILLMARK_DEV_MODE": "1",
        "QUILLMARK_DEV_USER": staff.user_id,
        "QUILLMARK_DEV_ROLE": staff.role,
        "QUILLMARK_DEV_AGENT": AGENT_ID,
    }
    env.pop("ANTHROPIC_API_KEY", None)
    return env


class McpLink:
    """An open MCP session for one staff member. Use with `async with`."""

    def __init__(self, staff: StaffMember):
        self.staff = staff
        self.tools: list = []   # MCP tool definitions, read once at start-up
        self._stack = AsyncExitStack()
        self._session: ClientSession | None = None

    async def __aenter__(self) -> "McpLink":
        env = server_env(self.staff)
        params = StdioServerParameters(
            command="uv", args=["run", "--quiet", "--directory", str(SERVER_DIR), "quillmark-mcp"], env=env
        )
        read, write = await self._stack.enter_async_context(stdio_client(params))
        self._session = await self._stack.enter_async_context(ClientSession(read, write))
        init = await self._session.initialize()
        self.instructions = getattr(init, "instructions", None) or ""
        self.tools = (await self._session.list_tools()).tools
        return self

    async def __aexit__(self, *exc) -> None:
        await self._stack.aclose()

    async def call(self, name: str, arguments: dict) -> dict:
        """Call one tool and return its JSON result as a dict."""
        result = await self._session.call_tool(name, arguments)
        if result.structured_content:
            return dict(result.structured_content)
        text = "".join(getattr(c, "text", "") for c in result.content)
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            # The server always returns JSON; anything else is reported, not guessed at.
            return {"error": "BAD_TOOL_RESULT", "message": "The server returned an unexpected result."}
