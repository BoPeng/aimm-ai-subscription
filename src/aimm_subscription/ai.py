"""An AI command-line tool signed in with a subscription, such as ``claude -p``, instead of a key.

``[ai.subscription]`` works by name; a section of another name sets
``provider = "subscription"``. The section's ``command`` is the tool to run, e.g.
``command = "claude -p --model sonnet"``. Ratings then count toward the subscription's usage
limits instead of being billed per token.

Listings are written by strangers, and an AI that can use tools (run commands, read or change
files) could be told to by a listing. So, whatever the command:

- The prompt goes to the command's standard input, never into its arguments, and the command
  runs without a shell: listing text cannot add options or shell syntax.
- It runs in an empty temporary directory, removed afterwards, and its whole process group is
  killed at the timeout.
- The variables of ``BILLING_ENV`` are removed from its environment (unless the section keeps
  some with ``keep_env``), so that it bills the subscription and not an API key that happens to
  be set, e.g. for another ``[ai.*]`` section.
- Options that let an agent act without asking are refused (``UNSAFE_OPTIONS``).
- Its answer is only text: aimm reads the rating from it (or, in the configure chat, one JSON
  object that aimm checks before it does anything).

``claude`` has a profile: aimm adds the options that remove its tools, MCP servers, settings
(and so hooks), skills and saved session (``CLAUDE_PROFILE``), accepts from the command only
the options of ``CLAUDE_OPTIONS``, and sends the listing photo as an image block over
``--input-format stream-json``. Any other command runs only with ``allow_any_command = true``,
which says that it cannot act on its own in this mode (aimm cannot check that). Its standard
output is the answer, and ``{image}`` in its arguments is replaced by the path of the listing
photo; when a listing has no photo, the option in front of ``{image}`` (``-i {image}``) is
dropped too. Without ``{image}``, the listing is sent as text only.
"""

import base64
import contextlib
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import tempfile
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Tuple, Type

from ai_marketplace_monitor.ai import AIBackend, AIConfig, ListingImage
from ai_marketplace_monitor.listing import Listing
from ai_marketplace_monitor.utils import hilight

# the command of the starter config
EXAMPLE_COMMAND = "claude -p --model sonnet"
# seconds one request may take when the section sets no timeout: a CLI takes a few seconds
# to start, and a subscription's model may think for a while
DEFAULT_TIMEOUT = 180
# characters of a failed command's output kept in its error
ERROR_TAIL = 300
# the placeholder of the listing photo in the arguments of a command other than claude
IMAGE_PLACEHOLDER = "{image}"

# credentials and providers that would bill an API account instead of the subscription
BILLING_ENV = (
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "ANTHROPIC_BASE_URL",
    "CLAUDE_CODE_USE_BEDROCK",
    "CLAUDE_CODE_USE_VERTEX",
    "CLAUDE_CODE_USE_FOUNDRY",
    "OPENAI_API_KEY",
    "OPENAI_BASE_URL",
    "CODEX_API_KEY",
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "GOOGLE_GENAI_USE_VERTEXAI",
)
# variables whose values are hidden in error messages: the billing ones, and the token of a
# subscription login (``claude setup-token``), which the command keeps
SECRET_ENV = (*BILLING_ENV, "CLAUDE_CODE_OAUTH_TOKEN")
# what an API key or token looks like, hidden in error messages too
SECRET_TOKEN = re.compile(
    r"(sk-ant-|sk-proj-|sk-|svcpass_|sess-|ya29\.|AIza)[A-Za-z0-9_\-]{8,}|"
    r"\b(Bearer|bearer)\s+[A-Za-z0-9_\-.=]{8,}"
)
HIDDEN = "<hidden>"

# options of agent CLIs that let the model act without asking (run commands, edit files)
UNSAFE_OPTIONS = (
    "--dangerously-skip-permissions",  # claude
    "--allow-dangerously-skip-permissions",
    "--dangerously-bypass-approvals-and-sandbox",  # codex
    "--full-auto",
    "--yolo",  # gemini (and codex)
    "-y",
)
# the one value of --approval-mode (gemini) that asks before acting
SAFE_APPROVAL_MODE = "default"
# a sandbox mode (codex) that gives the model the whole machine
UNSAFE_SANDBOX = "danger-full-access"

# what aimm adds to claude: no tools, MCP servers, settings (hooks), skills or saved session
CLAUDE_PROFILE = (
    "--tools",
    "",
    "--strict-mcp-config",
    "--setting-sources",
    "",
    "--disable-slash-commands",
    "--no-session-persistence",
)
# the only options a claude command may set itself: whether it prints, and its model. Every
# other option either is aimm's (the profile, the input and output formats, the system
# prompt) or could give the model tools, servers, settings, files or a session.
CLAUDE_FLAGS = ("-p", "--print")
CLAUDE_OPTIONS = ("--model", "--effort", "--fallback-model")


class SubscriptionError(RuntimeError):
    """A failed request to a subscription CLI; ``status_code`` is the API's HTTP status, if any.

    Its message never includes a key or token (see ``scrub``). A ``status_code`` of 429 makes
    aimm wait before it tries again.
    """

    def __init__(self: "SubscriptionError", message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


def scrub(text: str) -> str:
    """``text`` without keys and tokens: those of SECRET_ENV, and anything that looks like one."""
    for name in SECRET_ENV:
        value = os.environ.get(name)
        if value and len(value) >= 4:
            text = text.replace(value, HIDDEN)
    return SECRET_TOKEN.sub(HIDDEN, text)


def command_argv(command: Any) -> List[str]:
    """The arguments of a command given as a string (split like a shell) or a list."""
    if isinstance(command, str):
        try:
            return shlex.split(command)
        except ValueError:
            return []
    if isinstance(command, list) and all(isinstance(a, str) for a in command):
        return list(command)
    return []


def is_claude(argv: List[str]) -> bool:
    """Whether a command is Claude Code (``claude``, or a path to it)."""
    return bool(argv) and os.path.basename(argv[0]) == "claude"


def _value(args: List[str], i: int) -> str:
    """The value of the option ``args[i]``: after its "=", or the next argument."""
    if "=" in args[i]:
        return args[i].split("=", 1)[1]
    return args[i + 1] if i + 1 < len(args) else ""


def unsafe_options(argv: List[str]) -> List[str]:
    """The options of a command that let an agent act without asking."""
    args = argv[1:]
    found = []
    for i, arg in enumerate(args):
        name = arg.split("=", 1)[0]
        if name in UNSAFE_OPTIONS:
            found.append(arg)
        elif name == "--approval-mode" and _value(args, i) != SAFE_APPROVAL_MODE:
            found.append(f"--approval-mode {_value(args, i)}".strip())
        elif arg == UNSAFE_SANDBOX or arg.endswith(f"={UNSAFE_SANDBOX}"):
            found.append(arg)
    return found


def claude_refused(argv: List[str]) -> List[str]:
    """The arguments of a claude command other than CLAUDE_FLAGS and CLAUDE_OPTIONS."""
    args = argv[1:]
    refused = []
    i = 0
    while i < len(args):
        arg = args[i]
        name = arg.split("=", 1)[0]
        if arg in CLAUDE_FLAGS:
            i += 1
        elif name in CLAUDE_OPTIONS:
            i += 1 if "=" in arg else 2
        else:
            refused.append(arg)
            i += 1
    # name the options; a value of one is not worth repeating
    return [a for a in refused if a.startswith("-")] or refused


@dataclass
class SubscriptionConfig(AIConfig):
    """An ``[ai.*]`` section of a subscription CLI: the command, and how far to trust it."""

    # the command of a CLI signed in with a subscription, e.g. "claude -p --model sonnet"
    command: str | List[str] | None = None
    # run a command aimm has no safety profile for (anything but claude)
    allow_any_command: bool = False
    # variables of BILLING_ENV to pass to the command anyway
    keep_env: List[str] = field(default_factory=list)

    def handle_api_key(self: "SubscriptionConfig") -> None:
        if self.api_key is not None:
            raise ValueError(
                f"AI service {hilight(self.name)} uses the login of its command, not an "
                "api_key: remove api_key from the section."
            )

    def handle_model(self: "SubscriptionConfig") -> None:
        if self.model is not None:
            raise ValueError(
                f"AI service {hilight(self.name)} takes its model from its command, e.g. "
                f'command = "{EXAMPLE_COMMAND}": remove model from the section.'
            )

    def handle_base_url(self: "SubscriptionConfig") -> None:
        if self.base_url is not None:
            raise ValueError(
                f"AI service {hilight(self.name)} runs a command, not a server: remove "
                "base_url from the section."
            )

    def handle_command(self: "SubscriptionConfig") -> None:
        if self.enabled is False and self.command is None:
            return
        argv = command_argv(self.command)
        if not argv:
            raise ValueError(
                f"AI service {hilight(self.name)} needs a command, e.g. "
                f'command = "{EXAMPLE_COMMAND}".'
            )
        unsafe = unsafe_options(argv)
        if unsafe:
            raise ValueError(
                f"The command of [ai.{self.name}] has {', '.join(unsafe)}, which lets the AI act "
                "without asking. Listings are written by strangers: remove it."
            )
        if is_claude(argv):
            refused = claude_refused(argv)
            if refused:
                raise ValueError(
                    f"The command of [ai.{self.name}] sets {', '.join(refused)}; aimm runs claude "
                    "without tools, servers or settings, and chooses its other options itself. "
                    f"Set only {', '.join((*CLAUDE_FLAGS, *CLAUDE_OPTIONS))}."
                )
        elif self.allow_any_command is not True:
            raise ValueError(
                f"aimm knows how to run claude safely, but not {argv[0]}. Listings are written by "
                "strangers, and an AI that can use tools could be told to by one. If "
                f"{argv[0]} cannot run commands or change files in this mode, set "
                "allow_any_command = true."
            )

    def handle_allow_any_command(self: "SubscriptionConfig") -> None:
        if not isinstance(self.allow_any_command, bool):
            raise ValueError(
                f"AI service {hilight(self.name)} allow_any_command must be true or false."
            )

    def handle_keep_env(self: "SubscriptionConfig") -> None:
        if not isinstance(self.keep_env, list) or not all(
            isinstance(v, str) for v in self.keep_env
        ):
            raise ValueError(
                f"AI service {hilight(self.name)} keep_env must be a list of environment "
                "variable names."
            )
        unknown = [v for v in self.keep_env if v not in BILLING_ENV]
        if unknown:
            raise ValueError(
                f"AI service {hilight(self.name)} keep_env names {', '.join(unknown)}, which "
                f"aimm does not remove anyway; it removes {', '.join(BILLING_ENV)}."
            )


def _image_suffix(media_type: str) -> str:
    return {"image/png": ".png", "image/webp": ".webp", "image/gif": ".gif"}.get(
        media_type, ".jpg"
    )


class SubscriptionBackend(AIBackend):
    """An AI CLI signed in with a subscription; see the module's documentation."""

    display_name = "AI subscription (command line)"
    type_description = "an AI command-line tool signed in with a subscription, such as Claude Code"
    config_class = SubscriptionConfig
    # a smaller photo is enough, and uses less of the usage limit
    image_max_side = 400
    config: SubscriptionConfig
    # the path of the command, once found
    client: str | None

    @classmethod
    def starter_config(cls: Type["SubscriptionBackend"], provider: str = "") -> str:
        return (
            f"[ai.{provider or 'subscription'}]\n"
            "# an AI command-line tool you have installed and signed in to\n"
            f'command = "{EXAMPLE_COMMAND}"\n'
        )

    @classmethod
    def option_help(cls: Type["SubscriptionBackend"]) -> Mapping[str, Any]:
        return {
            "command": (
                f'The AI command-line tool to run, e.g. "{EXAMPLE_COMMAND}" (required), '
                "installed and signed in on the machine aimm runs on. For claude, set only "
                f"{', '.join((*CLAUDE_FLAGS, *CLAUDE_OPTIONS))}; aimm adds the rest. Another "
                "tool needs allow_any_command = true, and may take the listing photo as "
                '{image}, e.g. "codex exec --sandbox read-only -i {image} -".'
            ),
            "allow_any_command": (
                "true to run a command other than claude, which aimm has no safety profile "
                "for: it says that the tool cannot run commands or change files in this mode."
            ),
            "keep_env": (
                "Billing variables to pass to the command anyway (aimm removes "
                f"{', '.join(BILLING_ENV)}), e.g. [\"CLAUDE_CODE_USE_VERTEX\"]."
            ),
            "timeout": f"Seconds one request may take; {DEFAULT_TIMEOUT} by default.",
            "api_key": "Not used: the command uses its own login.",
            "model": f'Not used: set the model in the command, e.g. "{EXAMPLE_COMMAND}".',
        }

    @classmethod
    def playbook(cls: Type["SubscriptionBackend"], kind: str) -> str:
        """How the configure chat sets up a subscription section."""
        from .configure import PLAYBOOK

        return PLAYBOOK if kind == "ai" else ""

    @classmethod
    def configure_tools(cls: Type["SubscriptionBackend"], provider: str) -> List[Dict[str, Any]]:
        """The configure chat's tool that checks the command (see configure.py)."""
        from .configure import configure_tools

        return configure_tools(provider)

    # --- the command --------------------------------------------------------------------------

    @property
    def argv(self: "SubscriptionBackend") -> List[str]:
        """The command as configured."""
        return command_argv(self.config.command)

    @property
    def label(self: "SubscriptionBackend") -> str:
        """The command as shown to the user."""
        return shlex.join(self.argv) or "subscription"

    @property
    def is_claude(self: "SubscriptionBackend") -> bool:
        return is_claude(self.argv)

    @property
    def takes_image(self: "SubscriptionBackend") -> bool:
        """Whether the command is sent the listing photo: claude, or a command with {image}."""
        return self.is_claude or any(IMAGE_PLACEHOLDER in a for a in self.argv)

    def connect(self: "SubscriptionBackend") -> None:
        if self.client is None:
            argv = self.argv
            path = shutil.which(argv[0]) if argv else None
            if path is None:
                raise RuntimeError(
                    f"{self.config.name}: the command {argv[0] if argv else ''!r} was not found. "
                    "Install it and sign in on the machine aimm runs on, or give its full path "
                    "in command."
                )
            self.client = path
            if self.logger:
                self.logger.info(f"""{hilight("[AI]", "name")} {self.config.name} connected.""")

    def listing_image(self: "SubscriptionBackend", listing: Listing) -> ListingImage | None:
        """The photo, only for a command that is sent one (no download otherwise)."""
        if not self.takes_image:
            return None
        return super().listing_image(listing)

    def command_line(
        self: "SubscriptionBackend", system: str, image_path: str | None = None
    ) -> List[str]:
        """The arguments of one request with the ``system`` prompt (the prompt is on stdin)."""
        args = self.argv[1:]
        if self.is_claude:
            if not any(a in CLAUDE_FLAGS for a in args):
                args = ["-p", *args]
            return [
                self.client or self.argv[0],
                *args,
                "--input-format",
                "stream-json",
                "--output-format",
                "stream-json",
                "--verbose",  # required by --output-format stream-json
                *CLAUDE_PROFILE,
                "--system-prompt",
                system,
            ]
        if image_path is not None:
            args = [a.replace(IMAGE_PLACEHOLDER, image_path) for a in args]
        else:
            # no photo: drop "{image}", and the option in front of it ("-i {image}")
            kept: List[str] = []
            for arg in args:
                if IMAGE_PLACEHOLDER in arg:
                    if kept and kept[-1].startswith("-") and kept[-1] != "-":
                        kept.pop()
                    continue
                kept.append(arg)
            args = kept
        return [self.client or self.argv[0], *args]

    def environment(self: "SubscriptionBackend") -> Dict[str, str]:
        """Aimm's environment without the billing variables the section does not keep."""
        keep = set(self.config.keep_env or [])
        return {k: v for k, v in os.environ.items() if k not in BILLING_ENV or k in keep}

    def stdin(
        self: "SubscriptionBackend", system: str, prompt: str, image: ListingImage | None
    ) -> str:
        """What the command reads: a stream-json message for claude, else plain text."""
        if not self.is_claude:
            # other CLIs have no system prompt option in common: it leads the prompt
            return f"{system}\n\n{prompt}"
        content: List[Dict[str, Any]] = [{"type": "text", "text": prompt}]
        if image is not None:
            content.insert(
                0,
                {
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": image.media_type,
                        "data": image.data,
                    },
                },
            )
        message = {"type": "user", "message": {"role": "user", "content": content}}
        return json.dumps(message) + "\n"

    # --- one request --------------------------------------------------------------------------

    def complete(
        self: "SubscriptionBackend",
        system: str,
        prompt: str,
        image: ListingImage | None = None,
        timeout: float | None = None,
    ) -> str:
        """The command's answer to ``prompt``; raises SubscriptionError if it fails."""
        if not self.takes_image:
            image = None
        timeout = timeout or self.config.timeout or DEFAULT_TIMEOUT
        with tempfile.TemporaryDirectory(prefix="aimm-ai-", ignore_cleanup_errors=True) as cwd:
            image_path = None
            if image is not None and not self.is_claude:
                image_path = os.path.join(cwd, f"listing{_image_suffix(image.media_type)}")
                with open(image_path, "wb") as f:
                    f.write(base64.b64decode(image.data))
            stdout, stderr, returncode = self.run(
                self.command_line(system, image_path),
                self.stdin(system, prompt, image),
                cwd,
                timeout,
            )
        if self.is_claude:
            return self.claude_answer(stdout, stderr, returncode)
        if returncode != 0 or not stdout.strip():
            tail = scrub((stderr or stdout).strip()[-ERROR_TAIL:])
            raise SubscriptionError(
                f"{os.path.basename(self.argv[0])} exited with {returncode}: {tail}"
            )
        return stdout.strip()

    def claude_answer(
        self: "SubscriptionBackend", stdout: str, stderr: str, returncode: int
    ) -> str:
        """The answer in claude's stream-json output: its last ``result`` event."""
        result: Dict[str, Any] | None = None
        for line in stdout.splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if isinstance(event, dict) and event.get("type") == "result":
                result = event
        if result is None:
            tail = scrub((stderr or stdout).strip()[-ERROR_TAIL:])
            raise SubscriptionError(f"claude exited with {returncode}: {tail}")
        usage = result.get("usage")
        if isinstance(usage, dict):
            sent, received = usage.get("input_tokens"), usage.get("output_tokens")
            if isinstance(sent, int) and isinstance(received, int):
                self.last_usage = (sent, received)
        if result.get("is_error"):
            status = result.get("api_error_status")
            detail = str(result.get("result") or result.get("subtype") or "claude failed")
            raise SubscriptionError(
                f"claude failed: {scrub(detail[:ERROR_TAIL])}",
                status if isinstance(status, int) else None,
            )
        return str(result.get("result") or "")

    def run(
        self: "SubscriptionBackend", argv: List[str], stdin: str, cwd: str, timeout: float
    ) -> Tuple[str, str, int]:
        """Run without a shell, in its own process group, killed as a whole at the timeout."""
        process = subprocess.Popen(
            argv,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            cwd=cwd,
            env=self.environment(),
            start_new_session=True,
        )
        try:
            stdout, stderr = process.communicate(stdin, timeout=timeout)
        except subprocess.TimeoutExpired:
            self._kill(process)
            raise SubscriptionError(
                f"{os.path.basename(argv[0])} did not answer in {timeout:g} seconds"
            ) from None
        except BaseException:  # e.g. KeyboardInterrupt: leave nothing running
            self._kill(process)
            raise
        return stdout or "", stderr or "", process.returncode

    @staticmethod
    def _kill(process: "subprocess.Popen[str]") -> None:
        """Kill the process and everything it started, and reap it."""
        with contextlib.suppress(ProcessLookupError, PermissionError, OSError):
            if hasattr(os, "killpg"):
                os.killpg(process.pid, signal.SIGKILL)
            else:  # pragma: no cover - Windows has no process groups
                process.kill()
        with contextlib.suppress(Exception):
            process.communicate(timeout=5)
