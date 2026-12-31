"""The chat agent starts the server with the staff member's identity and no Claude key."""

from quillmark_chat.mcp_link import server_env
from quillmark_chat.staff import StaffMember


def test_chat_agents_key_never_reaches_the_server(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "chat-agent-key")
    env = server_env(StaffMember("u-teller-01", "teller", "Test"))
    assert "chat-agent-key" not in env.values()
    assert env["QUILLMARK_DEV_ROLE"] == "teller"
