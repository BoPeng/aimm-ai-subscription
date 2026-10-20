"""Subscription CLIs: [ai.*] sections, and requests through the command (a fake Popen)."""

from __future__ import annotations

import base64
import io
import signal
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List

import pytest
from ai_marketplace_monitor import ai as core_ai
from ai_marketplace_monitor.ai import (
    EVALUATE_SYSTEM,
    IMAGE_NOTE,
    SUMMARY_SYSTEM,
    SUMMARY_TIMEOUT,
    ListingImage,
    ai_backend_class,
    ai_section,
    retry_after,
    supported_ai_backends,
)
from ai_marketplace_monitor.marketplaces.base import ItemConfig, MarketplaceConfig
from ai_marketplace_monitor.testing import demo_listing
from PIL import Image

from aimm_subscription import SubscriptionBackend, SubscriptionConfig, SubscriptionError
from aimm_subscription import ai as plugin_ai
from aimm_subscription.ai import BILLING_ENV, DEFAULT_TIMEOUT, scrub
from tests.conftest import CLAUDE, TOKEN, FakeCLI, answer, failure


def jpeg() -> ListingImage:
    buffer = io.BytesIO()
    Image.new("RGB", (40, 20)).save(buffer, format="JPEG")
    return ListingImage("image/jpeg", base64.b64encode(buffer.getvalue()).decode())


PHOTO = jpeg()
ITEM = ItemConfig(name="console", search_phrases=["switch"])
MARKET = MarketplaceConfig(name="home")


def section(name: str, values: Dict[str, Any]) -> SubscriptionConfig:
    config = ai_section(name, values)
    assert isinstance(config, SubscriptionConfig)
    return config


def backend(command: Any = CLAUDE, name: str = "subscription", **values: Any) -> Any:
    config = ai_section(name, {"command": command, **values})
    ai = ai_backend_class(config)(config)
    assert isinstance(ai, SubscriptionBackend)
    return ai


@pytest.fixture
def photos(monkeypatch: pytest.MonkeyPatch) -> List[int]:
    """The listing photo every download returns; the sizes asked for."""
    sizes: List[int] = []

    def fetch(url: str, max_side: int) -> ListingImage:
        sizes.append(max_side)
        return PHOTO

    monkeypatch.setattr(core_ai, "fetch_listing_image", fetch)
    return sizes


@pytest.fixture
def sleeps(monkeypatch: pytest.MonkeyPatch) -> List[float]:
    waited: List[float] = []
    monkeypatch.setattr(core_ai.time, "sleep", waited.append)
    return waited


# ------------------------------------------------------------------------------ sections


def test_the_provider_is_registered() -> None:
    assert supported_ai_backends["subscription"] is SubscriptionBackend
    config = ai_section("subscription", {"command": CLAUDE})
    assert isinstance(config, SubscriptionConfig)
    assert (config.provider, config.command, config.api_key) == ("subscription", CLAUDE, None)
    other = ai_section("claude", {"provider": "Subscription", "command": ["claude", "-p"]})
    assert ai_backend_class(other) is SubscriptionBackend


def test_hooks() -> None:
    assert SubscriptionBackend.starter_config().endswith(f'command = "{CLAUDE}"\n')
    assert SubscriptionBackend.starter_config("claude").startswith("[ai.claude]\n")
    help_text = SubscriptionBackend.option_help()
    assert "allow_any_command" in help_text and "{image}" in help_text["command"]
    assert SubscriptionBackend.display_name and SubscriptionBackend.image_max_side == 400


@pytest.mark.parametrize(
    ("values", "match"),
    [
        ({"command": CLAUDE, "api_key": "sk"}, "not an api_key"),
        ({"command": CLAUDE, "model": "sonnet"}, "takes its model from its command"),
        ({"command": CLAUDE, "base_url": "http://x"}, "remove base_url"),
        ({}, "needs a command"),
        ({"command": "  "}, "needs a command"),
        ({"command": 'claude -p "unterminated'}, "needs a command"),
        ({"command": "claude -p --dangerously-skip-permissions"}, "act without asking"),
        ({"command": "claude -p --allow-dangerously-skip-permissions"}, "act without asking"),
        ({"command": "codex exec --full-auto -", "allow_any_command": True}, "act without"),
        (
            {"command": "codex exec --dangerously-bypass-approvals-and-sandbox -"},
            "act without asking",
        ),
        ({"command": "codex exec -s danger-full-access -", "allow_any_command": True}, "act"),
        ({"command": "gemini --yolo", "allow_any_command": True}, "act without asking"),
        ({"command": "gemini -y", "allow_any_command": True}, "act without asking"),
        ({"command": "gemini --approval-mode=yolo", "allow_any_command": True}, "act without"),
        ({"command": "gemini --approval-mode auto_edit", "allow_any_command": True}, "auto_edit"),
        ({"command": "claude -p --allowedTools Bash"}, "sets --allowedTools;"),
        ({"command": "claude -p --mcp-config x.json"}, "sets --mcp-config;"),
        ({"command": "claude -p --permission-mode=acceptEdits"}, "sets --permission-mode"),
        ({"command": "claude -p --settings s.json --add-dir /"}, "sets --settings, --add-dir;"),
        ({"command": "claude -p --agents a.json"}, "sets --agents;"),
        ({"command": "claude -p --plugin-dir p"}, "sets --plugin-dir;"),
        ({"command": "claude -p --system-prompt hi"}, "sets --system-prompt;"),
        ({"command": "claude -p --resume"}, "sets --resume;"),
        ({"command": "claude -p --tools Bash"}, "sets --tools;"),
        ({"command": "claude -p 'rate this'"}, "sets rate this;"),
        ({"command": "codex exec -"}, "allow_any_command = true"),
        ({"command": "codex exec -", "allow_any_command": "yes"}, "allow_any_command"),
        ({"command": CLAUDE, "keep_env": "ANTHROPIC_API_KEY"}, "keep_env must be a list"),
        ({"command": CLAUDE, "keep_env": ["HOME"]}, "keep_env names HOME"),
    ],
)
def test_unsafe_or_incomplete_sections_are_refused(values: Dict[str, Any], match: str) -> None:
    with pytest.raises(ValueError, match=match):
        ai_section("sub", values)


def test_sections_that_are_accepted() -> None:
    # a path to claude, and the options it may set
    config = section("s", {"command": "/opt/bin/claude --print --model=opus --effort low"})
    assert config.command == "/opt/bin/claude --print --model=opus --effort low"
    ai_section("s", {"command": "claude -p --fallback-model haiku --model sonnet"})
    # any other command, with consent; as a list
    other = section("s", {"command": ["gemini", "-p"], "allow_any_command": True})
    assert other.command == ["gemini", "-p"]
    ai_section("s", {"command": "gemini --approval-mode default", "allow_any_command": True})
    ai_section("s", {"command": "codex exec --sandbox read-only -", "allow_any_command": True})
    # a billing variable kept on purpose
    kept = section("s", {"command": CLAUDE, "keep_env": ["CLAUDE_CODE_USE_VERTEX"]})
    assert kept.keep_env == ["CLAUDE_CODE_USE_VERTEX"]
    # a disabled section needs no command
    assert section("s", {"enabled": False}).command is None


def test_a_missing_command_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(plugin_ai.shutil, "which", lambda command: None)
    with pytest.raises(RuntimeError, match=r"'claude' was not found\. Install it and sign in"):
        backend().connect()


def test_importing_the_plugin_runs_nothing() -> None:
    code = (
        "import sys, subprocess, aimm_subscription\n"
        "from ai_marketplace_monitor.ai import supported_ai_backends\n"
        "assert 'subscription' in supported_ai_backends\n"
        "print('aimm_subscription.configure' in sys.modules)"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "False"


# ------------------------------------------------------------------------------ claude


def test_claude_runs_locked_down_without_billing_credentials(
    monkeypatch: pytest.MonkeyPatch, cli: FakeCLI
) -> None:
    for var in BILLING_ENV:
        monkeypatch.setenv(var, "1")
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", TOKEN)  # the subscription's own login
    monkeypatch.setenv("KEEP_ME", "yes")
    cli.results = [answer("OK")]
    ai = backend()
    ai.connect()

    assert ai.complete("Be brief.", "Hello") == "OK"
    (call,) = cli.calls
    argv = call.argv
    assert argv[:4] == ["/usr/bin/claude", "-p", "--model", "sonnet"]
    assert argv[argv.index("--input-format") + 1] == "stream-json"
    assert argv[argv.index("--output-format") + 1] == "stream-json"
    assert argv[argv.index("--tools") + 1] == ""
    assert argv[argv.index("--setting-sources") + 1] == ""
    assert {"--strict-mcp-config", "--disable-slash-commands", "--no-session-persistence"} <= set(
        argv
    )
    assert argv[-2:] == ["--system-prompt", "Be brief."]
    # the prompt is on stdin only
    assert "Hello" not in " ".join(argv)
    assert cli.message == {"role": "user", "content": [{"type": "text", "text": "Hello"}]}
    # no billing variable; the rest of the environment, the login token included
    assert not set(BILLING_ENV) & set(call.env)
    assert call.env["KEEP_ME"] == "yes" and call.env["CLAUDE_CODE_OAUTH_TOKEN"] == TOKEN
    # no shell, its own process group, an empty directory that is gone afterwards
    assert "shell" not in call.__dict__ and call.start_new_session is True
    assert call.cwd_existed and call.cwd_files == [] and not Path(call.cwd).exists()
    assert call.timeout == DEFAULT_TIMEOUT and call.text is True


def test_claude_gets_p_if_the_command_has_none(cli: FakeCLI) -> None:
    ai = backend("claude --model haiku")
    ai.connect()
    ai.complete("system", "prompt")
    assert cli.calls[0].argv[:4] == ["/usr/bin/claude", "-p", "--model", "haiku"]


def test_keep_env_passes_a_billing_variable(monkeypatch: pytest.MonkeyPatch, cli: FakeCLI) -> None:
    monkeypatch.setenv("CLAUDE_CODE_USE_VERTEX", "1")
    monkeypatch.setenv("ANTHROPIC_API_KEY", TOKEN)
    ai = backend(keep_env=["CLAUDE_CODE_USE_VERTEX"])
    ai.connect()
    ai.complete("system", "prompt")
    env = cli.calls[0].env
    assert env["CLAUDE_CODE_USE_VERTEX"] == "1" and "ANTHROPIC_API_KEY" not in env


def test_claude_is_sent_the_photo(cli: FakeCLI) -> None:
    ai = backend()
    ai.connect()
    ai.complete("system", "prompt", PHOTO, timeout=30)
    image, text = cli.message["content"]
    assert image == {
        "type": "image",
        "source": {"type": "base64", "media_type": "image/jpeg", "data": PHOTO.data},
    }
    assert text == {"type": "text", "text": "prompt"}
    # over stdin, not as a file
    assert cli.calls[0].cwd_files == [] and cli.calls[0].timeout == 30


def test_token_usage_is_reported(cli: FakeCLI) -> None:
    cli.results = [answer("OK", input_tokens=120, output_tokens=3)]
    ai = backend()
    ai.connect()
    ai.complete("system", "prompt")
    assert ai.last_usage == (120, 3)


def test_claude_errors_carry_the_api_status(cli: FakeCLI) -> None:
    cli.results = [failure("You've hit your limit", 429)]
    ai = backend()
    ai.connect()
    with pytest.raises(SubscriptionError, match="claude failed: You've hit your limit") as error:
        ai.complete("system", "prompt")
    assert error.value.status_code == 429 and retry_after(error.value) == 5


def test_claude_without_a_result_reports_its_output_without_secrets(cli: FakeCLI) -> None:
    cli.results = [("", f"Not logged in (token {TOKEN}). Run claude.", 1)]
    ai = backend()
    ai.connect()
    with pytest.raises(SubscriptionError, match="exited with 1: Not logged in") as error:
        ai.complete("system", "prompt")
    assert TOKEN not in str(error.value) and "<hidden>" in str(error.value)


def test_an_expired_login(cli: FakeCLI) -> None:
    # what claude answers when its OAuth login has expired
    cli.results = [failure("Failed to authenticate: OAuth session expired")]
    ai = backend()
    ai.connect()
    with pytest.raises(SubscriptionError, match="OAuth session expired") as error:
        ai.complete("system", "prompt")
    assert error.value.status_code is None


def test_the_timeout_kills_the_process_group(cli: FakeCLI) -> None:
    cli.results = [subprocess.TimeoutExpired(["claude"], 5)]
    ai = backend(timeout=5)
    ai.connect()
    with pytest.raises(SubscriptionError, match="claude did not answer in 5 seconds"):
        ai.complete("system", "prompt")
    assert cli.killed == [4242] and cli.reaped == 1
    assert cli.calls[0].timeout == 5 and not Path(cli.calls[0].cwd).exists()


def test_an_interrupt_kills_the_process_group(cli: FakeCLI) -> None:
    cli.results = [KeyboardInterrupt()]
    ai = backend()
    ai.connect()
    with pytest.raises(KeyboardInterrupt):
        ai.complete("system", "prompt")
    assert cli.killed == [4242]


def test_the_kill_is_a_sigkill_of_the_group(monkeypatch: pytest.MonkeyPatch, cli: FakeCLI) -> None:
    signals: List[Any] = []
    monkeypatch.setattr(plugin_ai.os, "killpg", lambda pid, sig: signals.append((pid, sig)))
    cli.results = [subprocess.TimeoutExpired(["claude"], 1)]
    ai = backend()
    ai.connect()
    with pytest.raises(SubscriptionError):
        ai.complete("system", "prompt", timeout=1)
    assert signals == [(4242, signal.SIGKILL)]


# ------------------------------------------------------------------------------ other commands


def test_another_command_reads_stdout_with_the_photo_path(cli: FakeCLI) -> None:
    cli.results = [("Rating 5: Great deal.\n", "", 0)]
    ai = backend("codex exec --sandbox read-only -i {image} -", allow_any_command=True)
    ai.connect()
    assert ai.complete("system", "prompt", PHOTO) == "Rating 5: Great deal."
    (call,) = cli.calls
    path = call.argv[call.argv.index("-i") + 1]
    assert call.argv[0] == "/usr/bin/codex" and call.argv[-1] == "-"
    assert Path(path).parent == Path(call.cwd) and path.endswith("listing.jpg")
    # the photo was there during the call, and is gone with the directory
    assert call.image == base64.b64decode(PHOTO.data) and not Path(path).exists()
    # the system prompt leads the prompt on stdin; claude's options are claude's only
    assert call.input == "system\n\nprompt"
    assert "--tools" not in call.argv and call.start_new_session is True


@pytest.mark.parametrize(
    ("command", "argv"),
    [
        (["codex", "exec", "-i", "{image}", "-"], ["/usr/bin/codex", "exec", "-"]),
        ("tool --image={image} -", ["/usr/bin/tool", "-"]),
        ("tool - {image}", ["/usr/bin/tool", "-"]),
    ],
)
def test_without_a_photo_the_image_option_is_dropped(
    cli: FakeCLI, command: Any, argv: List[str]
) -> None:
    cli.results = ["OK"]
    ai = backend(command, allow_any_command=True)
    ai.connect()
    assert ai.complete("system", "prompt") == "OK"
    assert cli.calls[0].argv == argv


def test_another_commands_failure_without_secrets(
    monkeypatch: pytest.MonkeyPatch, cli: FakeCLI
) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "gem-secret-value")
    cli.results = [("", "auth required for gem-secret-value", 2), ("  ", "", 0)]
    ai = backend("gemini -p", allow_any_command=True)
    ai.connect()
    with pytest.raises(SubscriptionError, match="gemini exited with 2: auth required") as error:
        ai.complete("system", "prompt")
    assert "gem-secret-value" not in str(error.value)
    # no answer is a failure too
    with pytest.raises(SubscriptionError, match="gemini exited with 0"):
        ai.complete("system", "prompt")


def test_a_text_only_command_gets_no_photo(cli: FakeCLI, photos: List[int]) -> None:
    cli.results = [("Rating 2: Unclear.", "", 0)]
    ai = backend("gemini -p", allow_any_command=True)
    listing = demo_listing("1", "Switch", image="https://demo.example/1.jpg")
    assert ai.evaluate(listing, ITEM, MARKET).score == 2
    # nothing downloaded, and the prompt does not mention a photo
    assert photos == [] and IMAGE_NOTE not in cli.calls[0].input
    # an image given anyway is not sent
    ai.complete("system", "prompt", PHOTO)
    assert cli.calls[1].cwd_files == [] and cli.calls[1].image is None


def test_scrub() -> None:
    assert scrub(f"bad key {TOKEN}.") == "bad key <hidden>."
    assert scrub("Authorization: Bearer abcdefghijkl") == "Authorization: <hidden>"
    assert scrub("sk-short") == "sk-short"


# ----------------------------------------------------------- through aimm's AI layer


def test_evaluate_with_the_photo(cli: FakeCLI, photos: List[int]) -> None:
    cli.results = [answer("The console, not a case.\nRating 4: Good match, fair price.")]
    ai = backend()
    listing = demo_listing("1", "Nintendo Switch", image="https://demo.example/1.jpg")
    res = ai.evaluate(listing, ITEM, MARKET)
    assert (res.score, res.comment, res.name) == (4, "Good match, fair price.", "subscription")
    argv = cli.calls[0].argv
    assert argv[argv.index("--system-prompt") + 1] == EVALUATE_SYSTEM
    image, text = cli.message["content"]
    assert image["type"] == "image" and text["text"].endswith(IMAGE_NOTE)
    assert "Nintendo Switch" in text["text"]
    # a small photo
    assert photos == [400]


def test_a_failed_request_is_retried_then_given_up(cli: FakeCLI, sleeps: List[float]) -> None:
    cli.results = [failure("Overloaded", 529), answer("Rating 3: Poor match.")]
    assert backend().evaluate(demo_listing("1", "Switch"), ITEM, MARKET).score == 3
    assert sleeps == [5]

    cli.results = [failure("Overloaded", 529), failure("Overloaded", 529)]
    with pytest.raises(RuntimeError, match="failed to evaluate Switch after 2 retries"):
        backend(max_retries=2).evaluate(demo_listing("1", "Switch"), ITEM, MARKET)


def test_a_photo_that_fails_is_dropped(
    cli: FakeCLI, photos: List[int], sleeps: List[float]
) -> None:
    cli.results = [failure("Could not process image", 400), answer("Rating 4: Fine.")]
    listing = demo_listing("1", "Switch", image="https://demo.example/1.jpg")
    assert backend().evaluate(listing, ITEM, MARKET).score == 4
    first, second = cli.calls
    assert '"image"' in first.input and '"image"' not in second.input and sleeps == []


def test_an_answer_without_a_rating_is_invalid(cli: FakeCLI) -> None:
    cli.results = [answer("I cannot tell.")]
    with pytest.raises(ValueError, match="invalid response"):
        backend().evaluate(demo_listing("1", "Switch"), ITEM, MARKET)


def test_summarize(cli: FakeCLI) -> None:
    cli.results = [answer("  Two good deals today.  ")]
    assert backend().summarize("Summarize this") == "Two good deals today."
    (call,) = cli.calls
    assert call.timeout == SUMMARY_TIMEOUT
    assert call.argv[call.argv.index("--system-prompt") + 1] == SUMMARY_SYSTEM
