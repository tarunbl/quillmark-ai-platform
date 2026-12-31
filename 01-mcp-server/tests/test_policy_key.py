"""The policy assistant's own key (decisions.md 2026-12-30): separate, private, no fallback."""

import subprocess
from types import SimpleNamespace

import pytest

from quillmark_mcp.policy_key import KEY_NAME, SECRET_ID_ENV, PolicyKeyError, load_policy_key

KEY = "test-policy-key"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.delenv(SECRET_ID_ENV, raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "chat-agent-key")  # must never be picked up


@pytest.fixture
def key_file(tmp_path):
    path = tmp_path / ".env"
    path.write_text(f"# comment\nOTHER=x\n{KEY_NAME}='{KEY}'\n")
    path.chmod(0o600)
    return path


def test_key_read_from_private_file(key_file):
    assert load_policy_key(key_file) == KEY


@pytest.mark.parametrize("mode", [0o644, 0o640, 0o604], ids=["everyone", "group", "others"])
def test_key_file_others_can_read_is_refused_without_showing_the_key(key_file, mode):
    key_file.chmod(mode)
    with pytest.raises(PolicyKeyError) as e:
        load_policy_key(key_file)
    assert "chmod 600" in str(e.value) and KEY not in str(e.value)


@pytest.mark.parametrize("content", ["", f"{KEY_NAME}=\n", "ANTHROPIC_API_KEY=chat-agent-key\n"],
                         ids=["empty-file", "empty-value", "only-the-chat-agents-key"])
def test_no_fallback_to_the_chat_agents_key(key_file, content):
    key_file.write_text(content)
    with pytest.raises(PolicyKeyError):
        load_policy_key(key_file)


def test_missing_file_says_what_to_create(tmp_path):
    with pytest.raises(PolicyKeyError, match=KEY_NAME):
        load_policy_key(tmp_path / ".env")


def test_on_aws_read_from_secrets_manager_by_name(monkeypatch, tmp_path):
    monkeypatch.setenv(SECRET_ID_ENV, "quillmark/policy-api-key")
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        return SimpleNamespace(stdout=KEY + "\n")

    assert load_policy_key(tmp_path / ".env", run=fake_run) == KEY
    assert "quillmark/policy-api-key" in calls[0]


def test_aws_failure_is_refused_without_command_output(monkeypatch):
    monkeypatch.setenv(SECRET_ID_ENV, "quillmark/policy-api-key")

    def fake_run(cmd, **kw):
        raise subprocess.CalledProcessError(1, cmd, output=KEY)

    with pytest.raises(PolicyKeyError) as e:
        load_policy_key(run=fake_run)
    assert KEY not in str(e.value)
