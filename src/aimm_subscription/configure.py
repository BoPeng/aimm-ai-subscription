"""What a subscription section adds to aimm's configure chat: a check of its command, a playbook.

The tool is plain data (see ``SubscriptionBackend.configure_tools``): aimm-configure is not
imported. ``subscription.check_command`` sends a one-word request through the section's
command, so it uses a little of the subscription: aimm-configure asks the user first
(``confirm``). It changes neither the configuration nor the command's login.
"""

from __future__ import annotations

from typing import Any, Dict, List, Mapping

from ai_marketplace_monitor.ai import ai_section

from .ai import (
    BILLING_ENV,
    CLAUDE_FLAGS,
    CLAUDE_OPTIONS,
    CLAUDE_PROFILE,
    EXAMPLE_COMMAND,
    UNSAFE_OPTIONS,
    SubscriptionBackend,
    scrub,
)

# seconds the check may take: a CLI takes a few seconds to start
CHECK_TIMEOUT = 60
CHECK_SYSTEM = "Reply with the single word OK."
CHECK_PROMPT = "Reply with OK."
CONFIRM = (
    "Check the command with a one-word request? It runs the AI tool once, which uses a "
    "little of your subscription."
)


def _profile() -> str:
    return " ".join(a or '""' for a in CLAUDE_PROFILE)


PLAYBOOK = f"""\
A subscription section rates listings with an AI command-line tool that the user has installed
and signed in to with a subscription, such as Claude Code, instead of an API key: ratings count
toward the subscription's usage limits rather than being billed per token. The section is

    [ai.subscription]
    command = "{EXAMPLE_COMMAND}"

(a section of another name sets provider = "subscription"). It has no api_key, model or
base_url: the model goes in the command (claude: --model sonnet, opus or haiku).

- The tool must be installed and signed in on the machine aimm runs on, as the user that runs
  aimm (for claude: run `claude` once and log in, or set CLAUDE_CODE_OAUTH_TOKEN from
  `claude setup-token`). When aimm runs in Docker, the tool must be installed and signed in
  inside the container; the aimm image has none.
- Listings are written by strangers, so aimm protects the machine whatever the command: the
  prompt goes on stdin only, with no shell; the command runs in an empty temporary directory
  that is removed afterwards, and its process group is killed at the timeout; billing
  credentials ({", ".join(BILLING_ENV)}) are removed from its environment unless keep_env
  lists them; options that let an agent act without asking ({", ".join(UNSAFE_OPTIONS)},
  --approval-mode other than default, danger-full-access) are refused.
- claude has a locked-down profile: aimm adds {_profile()}, and sends the listing photo over
  --input-format stream-json. The command may set only {", ".join((*CLAUDE_FLAGS, *CLAUDE_OPTIONS))};
  aimm refuses any other option (--allowedTools, --permission-mode, --mcp-config, --settings,
  --add-dir, ...). Never suggest such options, nor ways around these rules.
- Any other tool needs allow_any_command = true, which the user sets only if the tool cannot
  run commands or change files in that mode (aimm cannot check it): explain this and let the
  user decide. Its standard output is the answer. {{image}} in its arguments is replaced by
  the path of the listing photo, and the option in front of it is dropped when a listing has
  no photo; without {{image}} the listing is sent as text only. Example (untested):
  command = "codex exec --sandbox read-only --skip-git-repo-check -i {{image}} -".
- timeout is 180 seconds by default. subscription.check_command sends a one-word request
  through the command to check that it is installed and signed in (it uses a little of the
  subscription, so aimm asks the user first).
"""


def check_command(section: Mapping[str, Any], provider: str = "subscription") -> Dict[str, Any]:
    """A one-word request through the section's command: is it installed and signed in?"""
    values = {k: v for k, v in section.items() if k not in ("provider", "name")}
    config = ai_section(provider, {**values, "provider": provider})
    backend = SubscriptionBackend(config)
    try:
        backend.connect()
        answer = backend.complete(
            CHECK_SYSTEM, CHECK_PROMPT, timeout=max(config.timeout or 0, CHECK_TIMEOUT)
        )
    except Exception as e:
        # the CLI's output may quote a key or token
        raise RuntimeError(f"{backend.label} failed: {scrub(str(e))[:300]}") from None
    return {
        "ok": True,
        "command": backend.label,
        "answer": scrub(answer.strip())[:100],
    }


def configure_tools(provider: str = "subscription") -> List[Dict[str, Any]]:
    """The tools of ``[ai.*]`` sections of subscription CLIs, as aimm-configure takes them."""

    def run(section: Mapping[str, Any]) -> Dict[str, Any]:
        return check_command(section, provider)

    return [
        {
            "name": "check_command",
            "help": (
                "Send a one-word request through the section's command, to check that the AI "
                "tool is installed and signed in on this machine. It uses a little of the "
                "subscription."
            ),
            "args": {},
            "run": run,
            "confirm": CONFIRM,
        }
    ]
