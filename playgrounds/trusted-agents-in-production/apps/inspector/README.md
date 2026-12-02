# inspector

## What it is

The Gateway inspector, on http://localhost:3077: the stage screen of the demo, the gateway's point of view, live. Six
screens, one statement each, with the proof read from the gateway's own record: the documents the API Management
gateway reports to Elasticsearch for each call (its metrics, its log, its trace, its authorization decision), and, for
what the record does not hold, the Management API with GET. It computes no claim of its own and sends nothing to the
gateway.

## Screens

| Screen | Key | Statement | The proof |
|---|---|---|---|
| `#live` | 0 | Every agent call crosses one gateway. | The callers (dashed until they call), the gateway's three entrypoints with the protections that act there, the systems behind them; each call a dot from caller to system, green when it went on, red when the gateway stopped it; the last three decisions, one line each |
| `#identity` | 1 | Every call names who answers for it. | The store assistant as itself, with Rachel Adams who answers for it, and its newest call, allowed by Authorization Management, reaching the system its endpoint names; the AI assistant for Sarah Mitchell, Customer Service: `get_tracking` allowed, reaching the Store API, `update_product_description` denied, the Store API not reached |
| `#models` | 2 | One endpoint. The right model, its own budget. | `standard` moved from Claude Haiku 4.5 to Claude Haiku 5.5 with no app changed; `premium` denied to Sarah by AI Model Policies, Anthropic not reached, and Claude Opus 5.5 answering Ethan on Engineering's plan; the Marketing batch stopped by the Cost Rate Limit at its own budget, read from the record, while Sarah is answered on hers |
| `#data` | 3 | Checked before a model sees it. | Before AI - Prompt Guard Rails the on-prem model replied to Ryan with another customer's name and address, after it the call is blocked and an advisor takes over; before PII Filtering Anthropic got the card number Sarah pasted, after it [REDACTED] in its place; each side decided by the call's own trace |
| `#tools` | 4 | The tools of its job, a person for big refunds. | 10 tools offered, 4 kept by MCP ACL, export and delete struck; Sarah's export refused by MCP ACL; three refunds: 599 USD before the rule, 599 USD refused by the new rule, 250 USD that waited for a manager and ran once |
| `#stop` | 5 | See every call. Stop only that agent. | The store assistant's duplicate replies and their curve, its model calls slowed by its own token quota (429); its pause at the gateway, by whom and when from the audit, and its next call refused with 401, the help desk not reached; Sarah answered meanwhile |

Light, as the deck and the Lab UI are. Each proof is a lane, left to right: who called (as itself, or for a person,
and the person who matters), the request in plain words with the tool or model under it, the gateway's decision in one
plain word (Allowed, Denied, Refused, Moved, Masked, Ran once...) with the product that decided and why, then the
system behind it, lit when the call reached it, dashed when the gateway stopped it. The calls of one caller share one
caller card. Before its proof happens, a lane shows the guide's next gesture and a dotted "Not yet". Each proof has one
quiet "Open in Gamma", to its log, its decision or its approval. Keys 0 to 5 and the arrows switch screens, and the
URL's hash keeps the screen. Top right: Live, or the window of a replay. The page polls its screen every 3 s and
changes only what changed. It is drawn for the Lab UI's frame beside the guide (960x620 at 125%) and scales to
1390x845, 1450x680 and 1536x864; it honors reduced motion.

## Routes

- `GET /` the page; `GET /static/...` its scripts, styles and fonts (Manrope and Roboto Mono, self-hosted, with their
  OFL licenses); `GET /health`.
- `GET /api/screen/{name}` what a screen draws (`view_<name>.py`), with its window, the record's freshness and, live
  only, the state of its protections. A screen whose record does not answer gets a 503, and the page keeps its last
  drawing.
- `POST /admin/reset`, which `reset-demo` calls with the header `X-Admin-Token` (`ADMIN_TOKEN`): from then on, every
  screen shows only what happens after it. Without a mark since the inspector started, a screen reads the last 180
  minutes.

`?from=` and `?to=` (ISO 8601 or epoch milliseconds) on the page or a screen's API replay a past window, for a
rehearsal or a screenshot: `http://localhost:3077/?from=2026-11-29T00:12:00Z&to=2026-11-29T00:32:00Z#live`.

Every answer refuses a Host that `ALLOWED_HOSTS` does not name, and carries a Content Security Policy that runs the
page's own files only and lets only the Lab UI frame it.

## What it reads, and what it never reads

- Elasticsearch, each search with the fields it reads named: `gravitee-v4-metrics-*`, `gravitee-v4-log-*`,
  `.ds-traces-apim.otel-default-*` and `gravitee-decisions*`. Never `security-token`, `headers`, `client-identifier`,
  `remote-address` or `user-agent`, whatever a screen asks. Never `.ds-logs-*`, the gateway's own logs, which hold
  tokens.
- The Management API, with GET only, cached 10 to 60 s: the people behind an Access Management subject, the APIs,
  their plans and the LLM proxy's model aliases, the audits, the Human In the Lead approvals, the AI catalog's agents
  and models.
- The protections service (`GET /protections`), at most every 6 s.
- The record shows a call 5 to 10 s after it, its trace a few seconds later: the gateway's reporter and
  Elasticsearch each write every 5 s.

## The code

| File | What it is |
|---|---|
| `server.py` | The routes, the Host allow-list and the security headers |
| `record.py` | Elasticsearch: searches with their fields, aggregations, a call's log, decisions and spans |
| `context.py` | The Management API, the protections, the window (start mark, `from`, `to`), the people and the APIs by name |
| `facts.py` | What one document says, in the stage's words: the decision word, the verdict, whose 401, the amount streamed, before or after by the trace, the budget |
| `gamma.py` | The console's pages for a call, a decision, an approval, a policy, an API, an agent |
| `page.html` | The page: its stylesheets and its script, nothing else |
| `view_<screen>.py`, `static/screens/<screen>.js` and `.css` | One screen: its data, its drawing |
| `static/app.js`, `static/ui.js`, `static/style.css` | The frame and the router, the components, the design system |

## Configuration

| Variable | What it is |
|---|---|
| `ES_URL` | Elasticsearch, where the gateway reports (http://elasticsearch:9200) |
| `MANAGEMENT_URL`, `MANAGEMENT_USER`, `MANAGEMENT_PASSWORD` | The Management API, read with GET |
| `PROTECTIONS_URL` | The playground's protections service, read with GET (http://tap-protections:8000) |
| `ADMIN_TOKEN` | The token `reset-demo` sends to mark where a demo starts, which the protections service asks for too |
| `GAMMA_URL` | The console as the browser reaches it, for the pills (http://localhost:8086) |
| `ALLOWED_HOSTS`, `HTTP_PORT` | The names it answers to (localhost, 127.0.0.1, [::1] when unset), its port (8000) |

## Tests

They ship in the image and run there, against a fake Elasticsearch, Management API and protections service: one
module per screen, `test_facts.py` for what one document says, `test_server.py` for the routes, their guards and the
window. Run them with `docker exec gio-tap-inspector python -m unittest discover -s tests`.
