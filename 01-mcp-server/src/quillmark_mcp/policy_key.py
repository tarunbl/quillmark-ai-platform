"""The policy assistant's own Claude key: found by the server, never handed to it by a caller.

Where it fits: `search_policies` (P2) is the only tool that calls Claude. The pipeline
asks this module for the key on the first policy question.

Decision (decisions.md 2026-12-30, made by the author): the server and the chat agent
never share a key. The chat agent talks to people and reads untrusted text, so its key
is the likelier one to leak. Separate keys can also be limited, tracked and cancelled
separately.

Key concept: a secret should live with the one thing that uses it. The key is read from
  - AWS: Secrets Manager, by name (QUILLMARK_POLICY_SECRET_ID holds the NAME, not the key)
  - local: the file 01-mcp-server/.env, which only its owner may read
There is deliberately no fallback to ANTHROPIC_API_KEY: a silent fallback would share
the key again, and nobody would notice.

# PROD: on one machine, one user and one AWS role run both programs, so a determined
# attacker who takes over the chat agent could still reach this key. Production runs them
# as separate services with separate roles; P4's gateway then holds the provider keys.
"""

import os
import stat
import subprocess
from pathlib import Path

KEY_NAME = "QUILLMARK_POLICY_API_KEY"
SECRET_ID_ENV = "QUILLMARK_POLICY_SECRET_ID"
KEY_FILE = Path(__file__).resolve().parents[2] / ".env"  # 01-mcp-server/.env (git-ignored)


class PolicyKeyError(Exception):
    """No usable key. The message says what to fix and never contains a key."""


def load_policy_key(key_file: Path = KEY_FILE, run=subprocess.run) -> str:
    secret_id = os.environ.get(SECRET_ID_ENV)
    return _from_secrets_manager(secret_id, run) if secret_id else _from_file(key_file)


def _from_secrets_manager(secret_id: str, run) -> str:
    try:
        done = run(["aws", "secretsmanager", "get-secret-value", "--secret-id", secret_id,
                    "--query", "SecretString", "--output", "text"],
                   capture_output=True, text=True, timeout=10, check=True)
    except (OSError, subprocess.SubprocessError) as exc:
        raise PolicyKeyError(f"couldn't read secret {secret_id!r} ({exc.__class__.__name__})") from None
    return _checked(done.stdout, f"secret {secret_id!r}")


def _from_file(key_file: Path) -> str:
    if not key_file.exists():
        raise PolicyKeyError(f"{key_file} not found; create it with a {KEY_NAME}=... line")
    # NOTE: same rule ssh applies to private keys: a secret other accounts can read is
    # refused, not just warned about. Warnings get ignored; a refusal gets fixed.
    if key_file.stat().st_mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise PolicyKeyError(f"other users on this computer can open {key_file}; run: chmod 600 '{key_file}'")
    for line in key_file.read_text(encoding="utf-8").splitlines():
        name, _, value = line.partition("=")
        if name.strip() == KEY_NAME:
            return _checked(value.strip().strip("'\""), str(key_file))
    raise PolicyKeyError(f"no {KEY_NAME}=... line in {key_file}")


def _checked(value: str, where: str) -> str:
    value = value.strip()
    if not value:
        raise PolicyKeyError(f"the key in {where} is empty")
    return value
