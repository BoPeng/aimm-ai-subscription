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

## What it provides

- [AI service](ai.md): rate listings with an AI command-line tool signed in with your subscription: setup, what the tool is and is not allowed to do, and its options
