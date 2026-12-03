# console

## What it is

The demo terminal, and Ethan's developer shell. It serves nothing: the guide's terminal opens `sh` in it, which reads the
playground's `console/profile` (mounted at `/console`, named by `ENV`). That file gives the commands the guide's Run
blocks call (`console/commands`) and prints their help.

It also holds Claude Code (`@anthropic-ai/claude-code` 2.1.332, installed with npm), set up for Ethan: it sends every
model call to the Company LLM proxy with his own key, and its other traffic (updates, telemetry, error reports) is off.
The image has Node, `sh`, `bash` (which Claude Code needs on Alpine), `curl` and `jq`, and runs as the user `ethan`
(uid 10001) in `/home/ethan/work`.

| File | What it sets |
|---|---|
| `files/claude.json`, copied to `~/.claude.json` | `/home/ethan/work` is a trusted folder (`projects[...].hasTrustDialogAccepted`): no trust prompt |
| `files/settings.json`, copied to `~/.claude/settings.json` | Empty: Claude Code asks for Claude models by their own names, which only Anthropic serves, so its calls never go to the on-prem model |
| `IS_DEMO=1`, in the image | Claude Code skips its onboarding (the theme picker and the security notes) |

## Environment

The compose file sets these. The Claude Code variables are the documented ones
([LLM gateway](https://code.claude.com/docs/en/llm-gateway-connect.md), [model configuration](https://code.claude.com/docs/en/model-config.md)).

| Variable | Meaning | Default |
|---|---|---|
| `ENV` | The file `sh` reads at its start: `/console/profile` | none |
| `ADMIN_TOKEN` | What the demo's admin routes ask for in `X-Admin-Token` | none |
| `STORE_URL` | The store: help desk, catalog and Store API, and their admin routes | none |
| `RELAY_URL` | The relay in front of the model providers, where an outage is simulated | none |
| `ASSISTANT_URL` | The store assistant, for its release, its rollback and its reset | none |
| `PROTECTIONS_URL` | The service that switches a protection of the chapters | none |
| `ASSISTANT_RESET_URL` | LibreChat's reset, which empties its conversations | none |
| `INSPECTOR_URL` | The Gateway inspector, which `reset-demo` tells where a demo starts | none |
| `LLM_URL` | The Company LLM proxy, which `product-pages` calls | none |
| `MARKETING_KEY` | The Marketing catalog app's API key, which `product-pages` sends | none |
| `ANTHROPIC_BASE_URL` | Where Claude Code sends its calls: the Company LLM proxy, `http://apim-gateway:8082/llm` | none |
| `ANTHROPIC_AUTH_TOKEN` | Ethan's key on the proxy, sent as `Authorization: Bearer` | none |
| `ANTHROPIC_MODEL` | The model Claude Code works with: `claude-sonnet-5-5`. Opus stays available with `/model opus`, to Engineering only | none |
| `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC` | `1`: no auto-update, telemetry, error report or release notes, which would go to Anthropic past the gateway | none |

## Commands

| Command | What it does |
|---|---|
| `outage anthropic\|onprem`, `restore ...` | The relay stops passing calls to that provider (Anthropic answers 529, the on-prem model 503), or passes them again |
| `warm-onprem` | Loads the on-prem model in Ollama's memory |
| `new-messages` | Customers write to the help desk (`POST $STORE_URL/admin/messages/new`); prints their conversation ids |
| `assistant-release` | Release 1.5.0 of the store assistant goes live, with its regression, and three customers write in (`POST $ASSISTANT_URL/admin/release` `{"version": "1.5.0"}`, then `POST $STORE_URL/admin/messages/new`) |
| `assistant-rollback` | The store assistant goes back to release 1.4.0 (`POST $ASSISTANT_URL/admin/release` `{"version": "1.4.0"}`) |
| `product-pages [N]` | The Marketing catalog batch, simulated: N product pages (24 by default), one `chat/completions` call each with the Marketing app's key and the model `auto`, for each product of the catalog (`list_products` of `$STORE_URL/catalog/mcp`) in four markets. Each line names the model that answered (`x-llm-proxy-model`) and the budget left (`x-cost-rate-limit-remaining`, in millionths of a dollar); the first refusal ends it, with its status and message |
| `protection [NAME on\|off]` | Which protections are on, or one switched and deployed (`all` for every one); `upgrade` moves the tier `standard` from Claude Haiku 4.5 to Claude Haiku 5.5 |
| `reset-demo` | The store, both providers, every protection, the store assistant, LibreChat's conversations and the gateway's counters back to the start |
| `claude` | Claude Code, as Ethan |

## Run

```bash
docker build -q -t tap-console:dev . && docker run --rm -it --entrypoint sh tap-console:dev
```

## Tests

The image has no tests of its own. This checks that Claude Code is installed and runs, with no network:

```bash
docker build -q -t tap-console:dev . && docker run --rm --network none --entrypoint claude tap-console:dev --version
```
