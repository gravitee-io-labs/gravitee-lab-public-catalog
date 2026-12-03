# Trusted Agents in Production

The demo of the session *Trusted agents in production*: an online store whose people, apps and agents use AI, and the
five questions to answer before an agent goes to production. The store is fictional, and so are its customers, orders
and conversations. It runs on API Management 4.14 and Access Management 4.13.8.

Everything is configured from the start: every protection is on. The guide (`guide.md`) answers each question in one
section: the need, what is in place, and the moments that show it working, live. Its last pages hold a one-page runbook.

| # | Question | What it shows |
|---|---|---|
| 1 | Who is this agent, and who answers for it? | The store assistant in the agent catalog with its sponsor, its Workload Agent identity signing with its own key, and the AI assistant for Sarah: an order she may read, a product page she may not change |
| 2 | Which models, at what cost? | `premium` kept for Engineering, Claude Code on its developer key, a batch stopped by its own budget, an Anthropic outage absorbed by the failover to the on-prem model, the spend of each app |
| 3 | What goes in, what comes out? | A prompt injection typed in the Help desk, blocked before the LLM, and card numbers and contact details masked before they leave, with only the masked prompt in Gravitee's log |
| 4 | What may it do? | Each agent with only the tools of its job, the store's REST API as tools, a refund refused by policy on its amount, a refund approved by a manager |
| 5 | What did it do, and can we stop it? | A runaway release of the store assistant, seen in the logs and traces, stopped with one click in the agent catalog while everyone keeps working |

Who the guide follows:

- **Sarah Mitchell**, a customer service advisor, uses the *AI assistant* in LibreChat, with the *Customer service tools*.
- **David Kim**, in Marketing: the demo terminal's `product-pages` plays his team's catalog app writing product pages.
  The *Marketing tools* of the AI assistant are his team's: in section 1 the company's policy refuses Sarah a change of
  a product page through them.
- **Ethan Brooks**, a developer, runs Claude Code in the demo terminal with his own key on the Company LLM proxy.
- **Rachel Adams**, the customer service manager, approves the refunds above 100 USD and up to 500 USD in the Gamma
  Console, and sponsors the store assistant. The admin account is an approver of the same rule, so that the guide
  approves from the console's own sign-in.
- **The store assistant**, an autonomous agent with its own identity, on the on-prem model, answers customers' messages
  in the help desk and hands any refund request over to an advisor.

## Before you start

- **An Anthropic API key with credit**, from console.anthropic.com (a Claude subscription is not one), in the setting
  `ANTHROPIC_API_KEY` of this playground. Only the gateway holds it. A full run costs little, and every consumer has its
  limits.
- **Ollama** with the on-prem model, `gemma4:e4b-mlx` by default (`ollama pull gemma4:e4b-mlx`, about 9.5 GB to
  download, held in memory while it answers). That build runs on Apple Silicon: on Linux or Windows, put `gemma4:e4b`
  in `TRUSTED_AGENTS_IN_PRODUCTION_OLLAMA_MODEL`. Any other model goes there too, and apps ask for it as `on-prem` whatever it is. The store
  assistant runs on it, and it decides the model of each `auto` call that no rule routed first.
- **A Gravitee license with the AI features**: Agent Management, the LLM and MCP proxies, Authorization Management and
  human approval (`requires.license` in `compose.yml` names each feature and the section that shows it).
- Internet access to `api.anthropic.com` and, at the first start, to `huggingface.co`: the gateway downloads its
  guardrail and PII models, kept in a volume.
- **Gamma's link to Access Management** is one per environment. The seed sets it to this playground's domain when Gamma
  has none or one that is gone; when another playground's domain holds it, choose `tap` in Gamma, **Platform > Access
  Management**, so that Agent Identity lists the store assistant.

## What runs

| Service | What it is |
|---|---|
| `tap-store` | The store's systems, simulated with sample data: the Help desk MCP server, the Catalog MCP server and the Store API in REST ([README](apps/store/README.md)) |
| `tap-relay` | Passes the gateway's calls to Anthropic and Ollama as they are, and plays an outage of either: Anthropic answers `529 overloaded_error`, the on-prem model `503` ([README](apps/relay/README.md)) |
| `tap-helpdesk` | The help desk's screen on http://localhost:3078: you write to the store as Ryan Cole, the visitor with no account, and read each conversation with the store assistant's replies, the ones it sent again, and the reason of each hand-over ([README](apps/helpdesk/README.md)) |
| `tap-store-assistant` | The autonomous agent, with its status page on http://localhost:3076 ([README](apps/store-assistant/README.md)) |
| `tap-inspector` | The Gateway inspector on http://localhost:3077, the gateway's point of view read from its own record. It follows the guide's earlier chapters and is not among the playground's consoles ([README](apps/inspector/README.md)) |
| `tap-console` | The guide's terminal: Claude Code as Ethan (`claude`), and the commands that play the world outside the gateway: `outage`, `restore`, `warm-onprem`, `new-messages`, `assistant-release`, `assistant-rollback`, `product-pages`, `reset-demo`, and `protection`, which shows or switches the protections ([commands](console/commands)) |
| `tap-protections` | Switches one protection of `seed/controls.yaml`, the authorization check of the Marketing tools (`user-rights`, in `protections/studios.yaml`) or the stop of the store assistant (`kill-switch`, in `protections/pauses.yaml`, as its Stop agent button) in Gravitee and deploys it, for `protection NAME on\|off` and `reset-demo`, which also empties the budgets, quotas and cache ([server](protections/server.py)) |
| `tap-assistant-reset` | Empties LibreChat's accounts before it starts, and its conversations on `reset-demo` ([script](librechat/reset.js)) |
| LibreChat | The AI assistant, which employees sign in to |
| `tap-seed` | Sets everything up in Gravitee through its management APIs |
| Gamma Tracing | The trace of each call through the gateway, which section 5 and the inspector's **Trace** links open |

On the platform's services, the playground adds Rachel to the management API's users, gives admin no empty Default
application at its first sign-in, shows the end user in the API logs, lets the gateway wait up to 120 seconds for an
answer (30 by default) so that a long on-prem answer is not cut, and keeps the gateway's AI models in a volume.

What the seed makes, as the consoles would:

- **Access Management**: domain `tap`; Sarah, David and Ethan (`<first name>@store.test`) in the groups Employees, and
  Customer Service, Marketing or Engineering; LibreChat's application; the store assistant's identity (an autonomous
  agent that signs in with its own key, `private_key_jwt`); the Help desk MCP server's resource.
- **AI catalog**: the model sources Anthropic and On-prem, with their models and prices per million tokens (Claude Haiku
  4.5 1 in, 5 out; Claude Haiku 5.5 0.10 in, 0.50 out; Claude Sonnet 5.5 2 in, 10 out; Claude Opus 5.5 4 in, 20 out;
  the on-prem model free); the Help desk and Catalog MCP servers, the Store API's tools, the `refund_order` workflow
  tool; three agents: the store assistant, with Rachel as sponsor, its risk, its identity linked from Access
  Management and its subscriptions; the AI assistant, with Grace as sponsor and its identity from the company's
  sign-in; Claude Code, the developers' coding agent, with Grace as sponsor and no identity of the catalog (each
  developer calls with a key of their own).
- **LLM proxy** `Company LLM proxy` on `/llm`, which takes its models from the catalog: `standard` (Claude Haiku 5.5), `advanced` (Claude Sonnet 5.5), `premium` (Claude Opus 5.5) and
  `on-prem`, the on-prem model, also the failover of `standard` alone. Its common flows: Protections (the guardrails and
  PII masking), Model routing (the rules of `auto`: batch apps, Marketing,
  then the decision model) and Model access (the check of the model an employee may use). Four plans, each with its
  flow Usage limits:
  - Employees: a person's token from Access Management, 200,000 tokens an hour and 2 USD a day per person;
  - Autonomous agents: the store assistant, 20,000 tokens a minute per agent;
  - Developer tools: Ethan's Claude Code key, 2,000,000 tokens an hour and 30 USD a day per developer key;
  - Team apps: the Marketing catalog app, 0.002 USD per 30 days for all the team's batch apps together.
- **MCP proxy** `Help desk MCP` on `/mcp/helpdesk`, with a rate limit per caller and tools by caller (MCP ACL); **MCP
  Studios** `Customer service tools` on `/mcp/customer-service`, with its authorization check and human approval, and
  `Marketing tools` on `/mcp/marketing`, with its authorization check; the Store API on `/store-api`, which the Studios call.
- **Human In the Lead**: a refund above 100 USD and up to 500 USD waits for the group Customer service managers, 4 hours
  to decide.
- **Authorization Management**: the principals synced from Access Management, the models and MCP servers imported from
  the AI catalog, the tools of the Studios, and the policies: four AI Model Policies (Claude Haiku, Claude Sonnet 5.5
  and the on-prem model for every employee, Claude Opus 5.5 for Engineering) and those of the tool calls, among them the
  cap that forbids a refund above 500 USD.
- **Dashboard** *AI spend and safety* in Gamma's Observability.

## Settings

| Setting | Default | What it is |
|---|---|---|
| `ANTHROPIC_API_KEY` | none | Your Anthropic key, required |
| `TRUSTED_AGENTS_IN_PRODUCTION_OLLAMA_MODEL` | `gemma4:e4b-mlx` | The on-prem model, which apps ask for as `on-prem` |
| `OLLAMA_URL` | `http://host.docker.internal:11434` | Where Ollama runs, as the containers reach it |
| `TRUSTED_AGENTS_IN_PRODUCTION_PROTECTIONS` | `on` | `on`: every protection of `seed/controls.yaml` on from the start; `off`: all switched off. Re-seed applies a change; `reset-demo` switches every protection on whatever this says, the authorization check of the Marketing tools too, and resumes the store assistant's access |
| `TRUSTED_AGENTS_IN_PRODUCTION_PASSWORD` | `HelloWorld@123` | The password of Sarah, David and Ethan |
| `TRUSTED_AGENTS_IN_PRODUCTION_MANAGER_PASSWORD`, `TRUSTED_AGENTS_IN_PRODUCTION_MANAGER_PASSWORD_HASH` | `HelloWorld@123` and its bcrypt | Rachel's password in the Gamma Console; change both together |
| `TRUSTED_AGENTS_IN_PRODUCTION_APIM_PASSWORD`, `TRUSTED_AGENTS_IN_PRODUCTION_AM_PASSWORD` | `admin`, `adminadmin` | The admin passwords of API Management (and Gamma) and of Access Management |
| `TRUSTED_AGENTS_IN_PRODUCTION_ETHAN_KEY` | `ethan-claude-code-key` | Ethan's Claude Code key on the Company LLM proxy, which the demo terminal's claude sends |
| `TRUSTED_AGENTS_IN_PRODUCTION_MARKETING_KEY` | `marketing-catalog-key` | The Marketing catalog app's key on the Company LLM proxy, which `product-pages` sends |
| `TRUSTED_AGENTS_IN_PRODUCTION_ADMIN_TOKEN` | `tap-admin` | The token the demo terminal calls the simulated systems, the store assistant and the protections with, and the help desk's screen the store |
| `TRUSTED_AGENTS_IN_PRODUCTION_ASSISTANT_SECRET`, `TRUSTED_AGENTS_IN_PRODUCTION_HELPDESK_RESOURCE_SECRET`, `TRUSTED_AGENTS_IN_PRODUCTION_STORE_TOOL_KEY`, `TRUSTED_AGENTS_IN_PRODUCTION_ONPREM_TOKEN` | demo values | The other secrets of the apps and the gateway, in `compose.yml` |
| `TRUSTED_AGENTS_IN_PRODUCTION_PULL_POLICY` | `build` | `build`: the playground's images are built here at each start; `always`: pulled, built here if they cannot be |

## What is simulated, and what is not

- The help desk, the product catalog and the Store API are simulated, with sample data, so that the demo runs anywhere.
  They speak real MCP and REST: a real help desk's MCP server, or the store's own API, goes behind the gateway the same
  way.
- The customers' messages are written in by the demo terminal (`new-messages`, `assistant-release`), or by you on the
  help desk's screen, and the Marketing team's catalog app is played by `product-pages`.
- The incident of section 5 is a release regression: the terminal ships release 1.5.0 of the store assistant
  (`assistant-release`), which no longer marks a conversation as handled after its reply, and rolls it back
  (`assistant-rollback`). The agent, its calls and its replies are real.
- Claude, the on-prem model, Claude Code and LibreChat are real. An outage of a provider is simulated by the relay; the
  failover is the gateway's.
- The Marketing batch's budget is 0.002 USD per 30 days, so that a short batch reaches it; a real one is sized on the
  batch's measured spend.
- Every number in the dashboard *AI spend and safety*, and every call in the Gateway inspector, is read
  from the gateway's own record.

## Known limits on 4.14.0

- Gamma's logs have an **End user** filter, but the calls of this playground record no end user: the guide filters an
  agent's calls by its application.
- A paused subscription is refused before the gateway resolves a plan: those 401s carry no application, so a dashboard
  split by application counts them as *Unknown*.
- In the log of a call that failed over, the **Gateway (Endpoint)** request still names the model of the first attempt:
  the log's metrics **LLM Model** and **Failover count** say which model answered.

## Files

| Path | What it holds |
|---|---|
| `compose.yml` | The services, the settings, what the playground needs |
| `guide.md` | The five sections, the runbook, how to start again and what to do when something does not work |
| `seed/am/` | The domain, its users, groups and applications |
| `seed/apim/` | The Company LLM proxy, the Store API, the applications and their subscriptions; Rachel and the group Customer service managers |
| `seed/aim/` | The model sources, the models and the providers of the Company LLM proxy; the MCP servers, the Store API's tools, the workflow, the MCP proxy and the Studios; the three agents; the approval rule; the dashboard |
| `seed/authz/` | The entities, the schema and the policies |
| `seed/controls.yaml` | The protections the demo starts with |
| `librechat/librechat.yaml` | The AI assistant's two model specs, with the Customer service tools and with the Marketing tools, which ask for `auto`, and the plain chat Company AI with its tiers: the Company LLM proxy, the three MCP servers, the person's token, their instructions |
| `librechat/reset.js` | Empties LibreChat's accounts before it starts, and its conversations on `reset-demo` |
| `protections/` | The service behind `protection` and `reset-demo`, `studios.yaml`, the authorization check of the Marketing tools, and `pauses.yaml`, the stop of the store assistant |
| `apps/`, `console/` | The simulated store systems and the help desk's screen, the relay, the store assistant, the Gateway inspector, the guide's terminal |
