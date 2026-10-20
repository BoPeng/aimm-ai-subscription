# aimm-subscription

AI command-line tools signed in with a subscription, such as
[Claude Code](https://claude.com/claude-code), for
[AI Marketplace Monitor](https://github.com/BoPeng/ai-marketplace-monitor) (aimm).

aimm searches marketplaces for the items you describe and has an AI rate each listing it
finds. With this plugin, the AI is a command-line tool you are signed in to with a
subscription, instead of an API key. Ratings and digest summaries then count toward the
subscription's usage limits instead of being billed per token.

## Install

```bash
pip install aimm-subscription
```

Install the AI tool and sign in, as the user that runs aimm, on the machine aimm runs on. For
Claude Code, run `claude` once and log in (or set `CLAUDE_CODE_OAUTH_TOKEN` from
`claude setup-token`). In Docker, the tool has to be installed and signed in inside the
container: the aimm image has none.

## Set up

```toml
[ai.subscription]
command = "claude -p --model sonnet"
```

A section of another name chooses this plugin with `provider = "subscription"`. The model goes
in the command; the section has no `api_key`, `model` or `base_url`.

## Safety

Listings are written by strangers, and an AI that can use tools (run commands, read or change
files) could be told to by one. aimm can't fully control an arbitrary CLI, so it applies these
rules to every command:

- The prompt goes to the command's standard input, never into its arguments, and there's no
  shell, so listing text can't add command-line options or shell syntax.
- The command runs in an empty temporary directory, which is removed afterwards. Its whole
  process group is killed at the `timeout`.
- Billing credentials are removed from its environment: `ANTHROPIC_API_KEY`,
  `ANTHROPIC_AUTH_TOKEN`, `ANTHROPIC_BASE_URL`, `CLAUDE_CODE_USE_BEDROCK`,
  `CLAUDE_CODE_USE_VERTEX`, `CLAUDE_CODE_USE_FOUNDRY`, `OPENAI_API_KEY`, `OPENAI_BASE_URL`,
  `CODEX_API_KEY`, `GEMINI_API_KEY`, `GOOGLE_API_KEY` and `GOOGLE_GENAI_USE_VERTEXAI`. A key
  set for another `[ai.*]` section therefore can't silently take over billing. List any you
  want to pass anyway in `keep_env`.
- Options that let an agent act without asking are refused: `--dangerously-skip-permissions`,
  `--allow-dangerously-skip-permissions`, `--dangerously-bypass-approvals-and-sandbox`,
  `--full-auto`, `--yolo`, `-y`, any `--approval-mode` other than `default`, and the
  `danger-full-access` sandbox.
- The answer is only text: aimm reads the rating from it.

**`claude` has a profile.** aimm runs it with
`--tools "" --strict-mcp-config --setting-sources "" --disable-slash-commands --no-session-persistence`,
which removes its tools, MCP servers, settings (and so hooks), skills and the saved session,
and sends the listing photo as an image block over `--input-format stream-json`. The command
may set only `-p`, `--model`, `--effort` and `--fallback-model`; aimm refuses any other option
(`--allowedTools`, `--permission-mode`, `--mcp-config`, `--settings`, `--add-dir`, ...), since
it could undo the profile.

**Any other command needs `allow_any_command = true`.** That's your statement that the tool
can't run commands or change files in that mode, since aimm can't check it. Its standard
output is the answer. `{image}` in its arguments is replaced by the path of the listing photo
(in the temporary directory); when a listing has no photo, the option in front of it (e.g.
`-i {image}`) is dropped too. Without `{image}`, the listing is sent as text only. For example
(not tested):

```toml
[ai.subscription]
command = "codex exec --sandbox read-only --skip-git-repo-check -i {image} -"
allow_any_command = true
```

## Options

Besides the options of every `[ai.*]` section (`timeout`, `max_retries`, `rate_limit`,
`use_images`):

- `command` (required): the tool to run, as a string (split like a shell) or a list.
- `allow_any_command`: `true` to run a command other than `claude` (see above).
- `keep_env`: billing variables to pass to the command anyway, e.g. `["CLAUDE_CODE_USE_VERTEX"]`.
- `timeout`: seconds a request may take; 180 by default.

aimm sends the listing's photo, shrunk to at most 400 pixels a side, to `claude` and to
commands with `{image}`.

## With `aimm configure`

With [aimm-configure](https://github.com/unitysvc-labs/aimm-configure) installed, the configure
chat knows how to set up a subscription section, and can check it with
`subscription.check_command`: a one-word request through the section's command, which tells
whether the tool is installed and signed in. It uses a little of the subscription, so the chat
asks you first. Keys or tokens in the tool's error messages are hidden.

The chat can also run on a subscription section: it talks to the AI in plain text, one JSON
object per turn, which `claude` (without tools) or another tool answers like any prompt. Each
turn starts the tool again with the whole conversation, so it is slower than an API, and uses
a little of the subscription per turn.

## Development

```bash
uv venv .venv
uv pip install -p .venv/bin/python --no-sources -e ../aimm -e ../aimm-configure -e . pytest pytest-asyncio mypy
.venv/bin/python -m pytest
```

The tests run no AI tool: they fake `subprocess.Popen`. `AIMM_SUBSCRIPTION_LIVE=1` adds one
rating by the real `claude` on your PATH, which uses a little of your subscription.

## License

AGPL-3.0-or-later.
