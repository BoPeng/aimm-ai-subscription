"""What a subscription section adds to the configure chat, and the chat run on one (fake CLI)."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any, List, Tuple

import pytest

from aimm_ai_subscription import SubscriptionBackend
from aimm_ai_subscription.configure import CHECK_TIMEOUT, CONFIRM, check_command
from tests.conftest import CLAUDE, TOKEN, FakeCLI, answer, failure


class UI:
    """A ChatUI that replies from lists, and records what it was told and asked."""

    def __init__(self, replies: List[str] | None = None, confirms: List[bool] | None = None):
        self.replies = list(replies or [])
        self.confirms = list(confirms or [])
        self.said: List[Tuple[str, str]] = []
        self.asked: List[str] = []

    async def say(self, text: str, kind: str = "info") -> None:
        self.said.append((kind, text))

    async def ask(self, prompt: str) -> str:
        self.asked.append(prompt)
        if not self.replies:
            raise EOFError
        return self.replies.pop(0)

    async def confirm(self, prompt: str) -> bool:
        self.asked.append(prompt)
        if not self.confirms:
            raise EOFError
        return self.confirms.pop(0)

    def text(self) -> str:
        return "\n".join(text for _, text in self.said)


# ------------------------------------------------------------------------------ the tool


def test_the_tool_is_offered_and_asks_first() -> None:
    (tool,) = SubscriptionBackend.configure_tools("subscription")
    assert tool["name"] == "check_command" and tool["args"] == {}
    assert tool["confirm"] == CONFIRM and "subscription" in CONFIRM


def test_check_command(cli: FakeCLI) -> None:
    cli.results = [answer("OK")]
    result = check_command({"command": CLAUDE, "provider": "subscription"})
    assert result == {"ok": True, "command": CLAUDE, "answer": "OK"}
    (call,) = cli.calls
    assert call.timeout == CHECK_TIMEOUT and "--strict-mcp-config" in call.argv
    # a longer timeout of the section wins
    check_command({"command": CLAUDE, "timeout": 120})
    assert cli.calls[1].timeout == 120


def test_check_command_failures_hide_secrets(cli: FakeCLI) -> None:
    cli.results = [failure(f"Invalid token {TOKEN}", 401)]
    with pytest.raises(RuntimeError, match="claude -p --model sonnet failed: claude failed") as e:
        check_command({"command": CLAUDE})
    assert TOKEN not in str(e.value) and "<hidden>" in str(e.value)
    with pytest.raises(ValueError, match="allow_any_command = true"):
        check_command({"command": "codex exec -"})


def test_the_playbook() -> None:
    text = SubscriptionBackend.playbook("ai")
    for words in (
        f'command = "{CLAUDE}"',
        "subscription.check_command",
        (
            '--tools "" --strict-mcp-config --setting-sources "" --disable-slash-commands '
            "--no-session-persistence"
        ),
        "stdin",
        "allow_any_command = true",
        "Docker",
        "signed in",
        "ANTHROPIC_API_KEY",
        "keep_env",
    ):
        assert words in text, words
    assert SubscriptionBackend.playbook("item") == ""


# ------------------------------------------------------------- through aimm-configure


SECTION = '[ai.claude]\nprovider = "subscription"\ncommand = "claude -p --model haiku"\n'


async def test_the_tool_through_aimm_configure(tmp_path: Path, cli: FakeCLI) -> None:
    configure = pytest.importorskip("aimm_configure")
    path = tmp_path / "config.toml"
    path.write_text(SECTION)
    ui = UI(confirms=[False, True, True])
    tools = configure.ConfigTools(path, None, ui)
    assert "subscription.check_command" in tools.plugin_tools

    # the user declines: nothing runs
    declined = await tools.call("subscription.check_command", {})
    assert declined == {"tool": "subscription.check_command", "declined": True}
    assert cli.calls == [] and ui.asked == [CONFIRM]

    cli.results = [answer("OK"), failure(f"bad token {TOKEN}", 401)]
    checked = await tools.call("subscription.check_command", {"section": "ai.claude"})
    assert checked["ok"] is True and checked["command"] == "claude -p --model haiku"
    failed = await tools.call("subscription.check_command", {})
    assert "failed" in failed["error"] and TOKEN not in failed["error"]

    guide = tools.guide("ai")
    assert "subscription.check_command" in guide["tools"]
    assert "allow_any_command" in guide["playbook"]


def chat_reply(script: List[str]) -> Any:
    """claude answering the configure chat from ``script``, one JSON object per turn."""

    def reply(call: SimpleNamespace) -> Any:
        return answer(script.pop(0))

    return reply


async def test_the_chat_runs_on_a_subscription(tmp_path: Path, cli: FakeCLI) -> None:
    configure = pytest.importorskip("aimm_configure")
    path = tmp_path / "config.toml"
    path.write_text(SECTION)
    cli.reply = chat_reply(
        [
            json.dumps({"say": "You have an AI section. What would you like to watch for?"}),
            json.dumps({"tool": "guide", "args": {"kind": "ai"}}),
            json.dumps({"tool": "subscription.check_command", "args": {}}),
            "OK",  # the check itself
            json.dumps({"tool": "finish", "args": {"message": "Your subscription works."}}),
        ]
    )
    ui = UI(replies=["check my AI"], confirms=[True])
    await configure.chat(path, ui)

    said = ui.text()
    assert "What would you like to watch for?" in said and "Your subscription works." in said
    assert "The AI service failed" not in said
    # every turn ran claude locked down, with the chat's instructions as the system prompt
    assert len(cli.calls) == 5
    for call in cli.calls:
        argv = call.argv
        assert argv[argv.index("--tools") + 1] == "" and "--strict-mcp-config" in argv
    system = cli.calls[0].argv[cli.calls[0].argv.index("--system-prompt") + 1]
    assert "## How to answer" in system and "subscription.check_command" in system
    # the conversation goes on stdin, with the tools' results
    second = json.loads(cli.calls[1].input)["message"]["content"][0]["text"]
    assert "USER: check my AI" in second
    last = json.loads(cli.calls[4].input)["message"]["content"][0]["text"]
    assert "TOOL RESULT (subscription.check_command)" in last and '"ok": true' in last
    assert path.read_text() == SECTION


async def test_a_failing_subscription_falls_back_to_the_guided_flow(
    tmp_path: Path, cli: FakeCLI, monkeypatch: pytest.MonkeyPatch
) -> None:
    configure = pytest.importorskip("aimm_configure")
    monkeypatch.setattr(configure.agent, "RETRY_DELAY", 0)
    path = tmp_path / "config.toml"
    path.write_text(SECTION)
    cli.reply = lambda call: failure("Failed to authenticate: OAuth session expired")
    ui = UI()
    await configure.chat(path, ui)
    said = ui.text()
    assert "The AI service failed" in said and "OAuth session expired" in said
    assert "guided setup" in said
