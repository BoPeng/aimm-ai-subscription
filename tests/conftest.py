"""Fixtures for all tests: no billing variables or aimm home of the user, and a fake CLI.

aimm keeps nothing global: answers are cached only in a store the test gives. A test marked
``live`` runs the real ``claude`` instead (see test_live.py).
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Dict, List

import pytest

from aimm_ai_subscription import ai as plugin_ai
from aimm_ai_subscription.ai import BILLING_ENV

# the user's home, for the live test's claude login; read before the fixtures replace it
REAL_HOME = os.environ.get("HOME", "")
# aimm reads where it keeps its files when it is imported: never the user's
os.environ["AIMM_HOME"] = tempfile.mkdtemp(prefix="aimm-ai-subscription-tests-")

CLAUDE = "claude -p --model sonnet"
TOKEN = "sk-ant-oat01-" + "a1" * 24


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "live: runs the real claude on the PATH")


def answer(text: str, **usage: int) -> Dict[str, Any]:
    """claude's result event for an answer."""
    event: Dict[str, Any] = {"subtype": "success", "is_error": False, "result": text}
    if usage:
        event["usage"] = usage
    return event


def failure(text: str, status: int | None = None) -> Dict[str, Any]:
    """claude's result event for a failed request (e.g. a used-up limit: 429)."""
    return {"subtype": "success", "is_error": True, "result": text, "api_error_status": status}


class FakeProcess:
    """A ``subprocess.Popen`` of the fake CLI: answers ``communicate`` from its script."""

    def __init__(self, fake: "FakeCLI", argv: List[str], **kwargs: Any) -> None:
        self.fake, self.argv, self.kwargs = fake, list(argv), kwargs
        self.pid = 4242
        self.returncode: int | None = None

    def communicate(self, stdin: str | None = None, timeout: float | None = None) -> Any:
        if stdin is None:  # the reap after a kill
            self.fake.reaped += 1
            return "", ""
        options = {k: v for k, v in self.kwargs.items() if k not in ("stdin", "stdout", "stderr")}
        cwd = Path(self.kwargs["cwd"])
        call = SimpleNamespace(
            argv=self.argv,
            input=stdin,
            timeout=timeout,
            cwd_existed=cwd.is_dir(),
            cwd_files=sorted(p.name for p in cwd.iterdir()) if cwd.is_dir() else [],
            image=None,
            **options,
        )
        for arg in self.argv:  # read a photo passed as {image} while it exists
            if "/listing." in arg and Path(arg).is_file():
                call.image = Path(arg).read_bytes()
        self.fake.calls.append(call)
        result = self.fake.results.pop(0) if self.fake.results else self.fake.reply(call)
        if isinstance(result, BaseException):
            raise result
        if isinstance(result, tuple):  # (stdout, stderr, returncode) of a plain CLI
            self.returncode = result[2]
            return result[0], result[1]
        if isinstance(result, str):  # a plain CLI's answer
            self.returncode = 0
            return result, ""
        events = [{"type": "system", "subtype": "init"}, {"type": "result", **result}]
        self.returncode = 1 if result.get("is_error") else 0
        return "\n".join(json.dumps(e) for e in events) + "\n", ""


class FakeCLI:
    """``subprocess.Popen`` of the plugin: records each call, answers from ``results``.

    A result is a claude result event (a dict), a plain CLI's stdout (a str), its
    ``(stdout, stderr, returncode)``, or an exception that ``communicate`` raises; once they
    are used up, ``reply(call)`` answers.
    """

    def __init__(self) -> None:
        self.results: List[Any] = []
        self.calls: List[SimpleNamespace] = []
        self.killed: List[int] = []
        self.reaped = 0
        self.reply: Callable[[SimpleNamespace], Any] = lambda call: answer("Rating 4: Good match.")

    def popen(self, argv: List[str], **kwargs: Any) -> FakeProcess:
        return FakeProcess(self, argv, **kwargs)

    @property
    def message(self) -> Any:
        """The stream-json message claude was sent last."""
        return json.loads(self.calls[-1].input)["message"]


@pytest.fixture(autouse=True)
def environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    """No billing variable of the user's, and never the user's aimm or home."""
    for name in (*BILLING_ENV, "CLAUDE_CODE_OAUTH_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("AIMM_HOME", str(tmp_path / "aimm"))


@pytest.fixture(autouse=True)
def cli(monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> FakeCLI:
    """The fake CLI every command runs as (unless live): found on the PATH as /usr/bin/<name>."""
    fake = FakeCLI()
    if request.node.get_closest_marker("live"):
        return fake
    monkeypatch.setattr(plugin_ai.shutil, "which", lambda command: f"/usr/bin/{command}")
    # the plugin's subprocess module only: the tests' own subprocesses are real
    fake_subprocess = SimpleNamespace(
        Popen=fake.popen,
        PIPE=subprocess.PIPE,
        TimeoutExpired=subprocess.TimeoutExpired,
    )
    monkeypatch.setattr(plugin_ai, "subprocess", fake_subprocess)
    monkeypatch.setattr(plugin_ai.os, "killpg", lambda pid, sig: fake.killed.append(pid))
    return fake


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> None:
    """A photo download a test did not fake fails (unless live)."""
    if request.node.get_closest_marker("live"):
        return
    import requests  # type: ignore

    def refuse(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("tests must not use the network")

    monkeypatch.setattr(requests, "get", refuse)
