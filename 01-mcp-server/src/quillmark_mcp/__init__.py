"""Quillmark MCP server (P1): the only way any Quillmark AI agent may reach customer data.

Modules (docs/design.md, section 3): mcp_server (tools) -> pipeline (gates in
order + audit) -> auth, gates, permissions, db, audit, errors.
"""


def main() -> None:
    """Entry point for the `quillmark-mcp` command (pyproject.toml): start the stdio server."""
    from quillmark_mcp.mcp_server import main as run

    run()
