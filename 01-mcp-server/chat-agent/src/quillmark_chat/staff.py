"""The staff members who can sign in to the chat agent (development sign-in).

Each entry becomes the identity on every MCP call: the server sees the agent
(`agent-chat`) acting for this person, with this person's role. Real single
sign-on (Okta) is out of scope for P1, as it is for the server.
"""

from dataclasses import dataclass

AGENT_ID = "agent-chat"  # the agent's own identity; tokens say "agent-chat acting for <user>"


@dataclass(frozen=True)
class StaffMember:
    user_id: str
    role: str
    description: str


STAFF: list[StaffMember] = [
    StaffMember("u-teller-01", "teller", "Teller, Main Street branch"),
    StaffMember("u-advisor-01", "advisor", "Relationship manager, Wealth"),
    StaffMember("u-compliance-01", "compliance", "Compliance analyst"),
]
