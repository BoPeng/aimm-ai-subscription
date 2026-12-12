# aimm-ai-subscription

AI command-line tools signed in with a subscription, such as
[Claude Code](https://claude.com/claude-code), for
[AI Marketplace Monitor](https://github.com/BoPeng/aimm-core) (aimm).

aimm searches marketplaces for the items you describe and has an AI rate each listing it
finds. With this plugin, the AI is a command-line tool you are signed in to with a
subscription, instead of an API key. Ratings and digest summaries then count toward the
subscription's usage limits instead of being billed per token.

## Install

```bash
pip install aimm-ai-subscription
```

Install the AI tool and sign in, as the user that runs aimm, on the machine aimm runs on. For
Claude Code, run `claude` once and log in (or set `CLAUDE_CODE_OAUTH_TOKEN` from
`claude setup-token`). In Docker, the tool has to be installed and signed in inside the
container: the aimm image has none.

## Documentation

Setup and options: **[aimm-ai-subscription on the AI Marketplace Monitor documentation](https://ai-marketplace-monitor.readthedocs.io/en/latest/modular/aimm-ai-subscription/index.html)**.

## Development

```bash
uv venv .venv
uv pip install -p .venv/bin/python --no-sources -e ../aimm-core -e ../aimm-configure -e . pytest pytest-asyncio mypy
.venv/bin/python -m pytest
```

The tests run no AI tool: they fake `subprocess.Popen`. `AIMM_SUBSCRIPTION_LIVE=1` adds one
rating by the real `claude` on your PATH, which uses a little of your subscription.

## License

AGPL-3.0-or-later.
