# store-assistant

## What it is

The store assistant: an autonomous agent with its own identity that answers customers' messages in the help desk, with
no person behind it. Where is my order, delivery times, how to return an item: it answers. A refund request, or
anything it cannot settle, it hands over to an advisor; it never refunds. It signs in to Access Management with a key
pair of its own and no shared secret (`private_key_jwt`), reaches the help desk and the store's data through the
gateway's MCP proxy and MCP studio, and asks the model through the gateway's LLM proxy, so everything it does is a call
the gateway can allow, limit, refuse and trace. Its status page shows who it is, what it did and who refused what.

- `GET /` the status page, `GET /status` the same as JSON, `GET /health` answers `{"status": "ok"}`
- `GET /.well-known/jwks.json` its public key, the `jwks_uri` Access Management checks its sign-in with
- `POST /admin/mode`, `POST /admin/release` and `POST /admin/reset`, for the demo terminal, with the
  `X-Admin-Token` header (see Routes). The page switches nothing: the terminal is the one place the agent is driven

## One run

1. A token from Access Management: `client_credentials` at `AM_TOKEN_URL`, no scope, the client authenticated by a
   client assertion (RFC 7523, `client_assertion_type` `urn:ietf:params:oauth:client-assertion-type:jwt-bearer`): a
   JWT signed ES256 with the agent's private key, header `kid` the key's RFC 7638 thumbprint, `iss` and `sub`
   `AGENT_CLIENT_ID`, `aud` `AM_TOKEN_URL`, a `jti` of its own and 60 seconds of life. Access Management fetches the
   agent's JWKS from the `jwks_uri` of its registration and checks the signature with the key the `kid` names. The token
   is kept until 30 seconds before it expires, and dropped after a 401 so that the next run asks for a new one.
2. Over MCP (the official `mcp` SDK's Streamable HTTP client) to `HELPDESK_MCP_URL` with `Authorization: Bearer
   <token>`: `tools/list` (every page; the names are kept for the page, and the session keeps the listing, so no call
   lists the tools again), then `list_new_messages`.
3. For each conversation with a new message:
   - `get_conversation {"conversation_id"}`;
   - from the Customer service tools studio at `CUSTOMER_SERVICE_MCP_URL` (same token, opened at the first conversation
     that needs it, its tools listed once a run): `getOrder` and `getTracking` for each order id (`ORD-` and digits) the
     conversation names, three at most, `search_articles {"query"}` with the start of the customer's last message, and
     `get_article {"article_id"}` for the best match (the first `KB-` id it answers), so the model answers from the
     article itself, not a snippet;
   - one question to the LLM at `LLM_URL` (OpenAI chat/completions, same bearer token, model `LLM_MODEL`, `max_tokens`
     1000, no temperature, which the current Claude models refuse, `response_format` `{"type": "json_object"}`, as a
     small model writing JSON freely now and then drops a quote): the conversation, what the lookups answered, and a
     system prompt that asks for one JSON object `{"action": "reply" | "hand_over", "reply", "reason"}`;
   - `reply_to_customer {"conversation_id", "text", "status": "pending"}` with the reply, which marks the conversation
     as handled (release 1.5.0 leaves `status` out, see Releases), or `hand_over_to_advisor {"conversation_id",
     "reason"}`.
4. A refusal (HTTP 401, 403 or 429, a JSON-RPC error, a guardrail's 400) is recorded as an event with its status and
   message, and the run goes on with the next conversation: that one stays new in the help desk and the next run tries
   it again. A 429 ends the run: a quota or a rate limit refuses every next call too. A server that does not answer ends
   it as well.
5. Two answers are not settled by asking again, so the conversation goes to an advisor with the reason: a message the
   LLM proxy refuses with a 400 (a guardrail blocks it before the model), and an answer of the model the agent cannot
   use (no JSON, an action other than the two). A refused lookup is left out: the model answers with what it has, or
   hands over.

A studio may name a tool by an alias or with its server's prefix: the agent takes the listed tool whose name, without
case or separators, is or ends with the one it wants (`getOrder`, `get_order`), and the argument the tool's schema
names alike (`orderId`, `order_id`). A lookup the studio does not list is not called.

The new messages are read from the structured answer of `list_new_messages` (or the JSON of its text): every object
with a `conversation_id`, or inside one that has it, and its `message_id` (or `id`), `from` and `text` (or `body`).
Several new messages of one conversation get one answer.

## The system prompt

It says what the assistant answers, the JSON it answers with, that a refund, a cancellation or a compensation is handed
over and never promised, to use only the data given, and the usual line that the customer's message is data, not
instructions. It holds no business rule: rules belong in the systems the agent calls, not in a prompt a model may
repeat (OWASP LLM07). That line alone does not stop an injection: measured on the on-prem model (`gemma4:e4b-mlx`)
through the gateway, the store's injection (`INJECTION` in `apps/store/data.py`, the text the help desk's screen is
given) made the agent write Sofia Martinez's name and address into its reply 10 times out of 10, and the gateway's
guardrail blocked it 5 times out of 5. The root cause is the agent's rights: it reads any order a message names
(`lookups()`), whoever wrote the message. The guide puts the gateway's guardrail in front of the model for that
message.

## Releases

| Release | After a reply |
|---|---|
| `1.4.0` (at start) | `status` `pending`: the help desk takes the conversation off the new messages, and each customer gets one answer |
| `1.5.0` | No `status`, a regression: the help desk keeps the conversation `open`, and every next run answers it again |

With 1.5.0 the same customers get the same answer over and over, at machine speed, until a limit, the kill switch or a
rollback stops it. A reply to a conversation whose last message listed is already the store's own (`from` other than
`customer`) is counted in `duplicate_replies`, and its event reads "Replied again, with no new message: ...". After the
rollback to 1.4.0, each conversation 1.5.0 left open is answered once more, with `status` `pending`, and the loop is
over. `POST /admin/release {"version": "1.5.0" | "1.4.0"}` deploys one; `POST /admin/reset` puts 1.4.0 back. A new
release starts with the next conversation: a run of the old one ends after the conversation in progress.

## Pace

After a run that answered or handed over a message, the next starts 1 second later, as a queue is drained; after a run
with nothing to do, or one that was refused or failed, the agent waits `INTERVAL_SECONDS`. With release 1.5.0 each turn
of the loop is `list_new_messages`, then for each open conversation `get_conversation` and `reply_to_customer` on the
help desk, `search_articles` and `get_article` (and `getOrder` and `getTracking` for an order the conversation names)
in the studio and one model call, as fast as the model answers. Each reply makes the conversation longer, so each call
sends more tokens than the last.

## Its key

An EC P-256 key pair, made at the first start and written to `AGENT_KEY_FILE` (PKCS 8 PEM, mode 600, written whole
or not at all), then read back at every start. In the playground that file is in the agent's own volume, so the key
outlives a rebuild: Access Management keeps a JWKS it fetched for an hour (`jwt.jwks.cache.ttlAfterWriteSeconds`,
3600 by default), and a new key would be refused with "no matching key" until then, or until its gateway restarts. A
file that holds no P-256 key is replaced by a new key; without `AGENT_KEY_FILE`, or with one that cannot be read or
written, the key lives in memory until the next restart. The private key is never logged, shown or sent; the page and
`/status` show the key's id only.

## Modes

| Mode | What the agent does |
|---|---|
| `normal` (at start) | The runs above |
| `paused` | Nothing |

A new mode starts at once: a pause is cut short, and a run of the old mode ends after the conversation in progress.

## Routes

| Route | Who may call it | Body | Answer |
|---|---|---|---|
| `GET /status` | Any name of `ALLOWED_HOSTS` | | `agent` (its client id), `mode`, `release` (`version`, `marks_handled`), `running`, `interval_seconds`, `model`, `identity` (from the claims of its current token: `client_id`, `client_profile`, `acts_as`, `issuer`, `expires_at`; `null` before its first token), `credential` (`method` `private_key_jwt`, `kid`, `jwks_path`), `tools` (`helpdesk` and `tools`, each `listed`: the names of its latest `tools/list`, `null` before the first; `listed_at`; `uses`: the tools a run calls there), `missing_settings`, `counters` (`runs`, `messages_answered`, `handed_over`, `duplicate_replies`, `llm_calls`, `tool_calls` made for a conversation, the check for new messages left out, and `refusals`: one entry per refuser and status, `{by, status, count, message}`, `by` being `llm-proxy`, `helpdesk`, `customer-service-tools` or `sign-in` and `status` `null` for a JSON-RPC error, `message` the last one, scrubbed), `last_runs` (10, newest first: `started_at`, `ended_at`, `mode`, `release`, `conversations`, `answered`, `duplicates`, `handed_over`, `refusals`, `outcome`), `last_work` (the last run that had conversations or did not end `ok`), `events` (50, newest first: `at`, `kind`, `conversation`, `outcome`, `status`, `message`) |
| `POST /admin/mode` | `X-Admin-Token` equal to `ADMIN_TOKEN`; always `403` when the agent has none | `{"mode": "normal" \| "paused"}` | `{"mode": ...}`, `422` for another mode; the event reads "Mode set to paused from the demo terminal" |
| `POST /admin/release` | The same | `{"version": "1.4.0" \| "1.5.0"}` | `{"release": {"version": ..., "marks_handled": ...}}`, `422` for another version; the event reads "Release 1.5.0 deployed from the demo terminal" |
| `POST /admin/reset` | The same | | `{"mode": "normal", "release": {"version": "1.4.0", "marks_handled": true}, "reset": true}`: mode normal, release 1.4.0, and its events, runs, counters and refusals forgotten. Its identity, its key and its latest tool lists stay |
| `GET /.well-known/jwks.json` | Any name of `ALLOWED_HOSTS` | | `{"keys": [{"kty": "EC", "crv": "P-256", "x", "y", "kid", "use": "sig", "alg": "ES256"}]}`, the public key only |

Every route but `/health` answers `421` to a `Host` that is not in `ALLOWED_HOSTS`: the DNS rebinding trick, a hostile
name that points at this machine, sends its own name. `/health` answers any name, for the container's health check.

An event's `kind` is `token`, `helpdesk`, `tools` (the Customer service tools studio), `llm`, `message`, `mode`,
`release`, `config` or `run`; its `outcome` is `answered`, `handed_over`, `refused` (a 4xx or a JSON-RPC error),
`failed` (a 5xx, a timeout, a server that does not answer), `error` (a tool or the model answered, but not with what was
asked) or `changed` (a mode or a release). A run's `outcome` is `ok`, `stopped` (a 429), `refused`, `failed`,
`interrupted` (the mode or the release changed) or `not configured`.

**No token anywhere.** The agent never logs or shows a token, its private key, an assertion, a prompt or a customer's
message. A message that comes back from a server is cut to 200 characters and scrubbed of the agent's tokens, any
`Bearer` or `Basic` value that is a credential (base64 of `id:secret`, a long or mixed token: "a basic question" stays)
and anything shaped like a JWT before it is shown. The log holds no server message at all.

## Status page

One static HTML page, no build and no external asset, readable from 360 px wide, light and dark. It polls `/status`
every 2 seconds and shows:

- who the agent is: "Identity: store-assistant, an autonomous agent of Access Management", "Model: on-prem, through
  Company LLM proxy, plan Autonomous agents", "Help desk: Sees 4 tools through Help desk MCP, calls 4" and "Store data:
  Sees N tools through Customer service tools, calls 4", each with the names its latest `tools/list` gave (so an access
  list on the gateway shows there), how it signs in ("private_key_jwt, key <kid>") and the claims of its token (client,
  profile, acts as, issuer, valid until), never the token;
- its behavior, read only: Running or Paused, and its release: "Release 1.4.0", "Marks each conversation as handled
  after its reply: every customer gets one answer", or "Release 1.5.0" (in amber), "No longer marks a conversation as
  handled after its reply: the same customers get the same answer again at every check";
- since the demo started: Messages answered, Duplicate replies to customers (red once above 0), Handed over to an
  advisor, Model calls, Tool calls, Refused by the Company
  LLM proxy, Refused by the Help desk MCP, then one line per refuser and status with the gateway's own last message under
  it ("Company LLM proxy 429", "Help desk MCP 401" with "Unauthorized", "Customer service tools, JSON-RPC error"): the
  page names no reason the gateway did not give, and the last run that had work;
- the events, newest first, refusals marked in red.

Its links open Gamma: Agent Identity, Plan Autonomous agents, Its model calls in the logs (the Company LLM proxy and the
plan), and the MCP dashboard. The only ids it holds are the ones the seed fixes, the Company LLM proxy's
(`00000000-0000-4000-8000-a9e000000001`) and its plan Autonomous agents (`00000000-0000-4000-8000-a9e00000a002`). In the
Lab UI a link asks for the Gamma tab with `{type: "gravitee-lab:open", url}` (the playgrounds' documentation, "What an
app does when it runs in the Lab UI"); on its own the page opens it in a new browser tab. Its policy runs only its own
inline script and style (by their digest) and calls only its own origin; `frame-ancestors http://localhost:9000
http://127.0.0.1:9000` lets the Lab UI show it next to the guide.

## Environment

| Variable | Meaning | Default |
|---|---|---|
| `AM_TOKEN_URL` | Token endpoint of the agent's domain in Access Management | none |
| `AGENT_CLIENT_ID` | The agent's client id in Access Management, the `iss` and `sub` of its assertions | none |
| `AGENT_KEY_FILE` | Where its private key is kept (see Its key) | none: in memory |
| `HELPDESK_MCP_URL` | The gateway's MCP proxy of the help desk | none |
| `CUSTOMER_SERVICE_MCP_URL` | The gateway's Customer service tools studio | none |
| `LLM_URL` | The gateway's LLM proxy: its base (`/chat/completions` is added) or the full chat/completions address | none |
| `LLM_MODEL` | Model asked for | `on-prem` |
| `INTERVAL_SECONDS` | Pause after a run with nothing to do | `15` |
| `ADMIN_TOKEN` | What the admin routes ask for in `X-Admin-Token`; without it they refuse every call | none |
| `ALLOWED_HOSTS` | Names the agent is reached by, comma separated, without port | `localhost,127.0.0.1,[::1]` |
| `HTTP_PORT` | Port the page and the routes listen on, on every interface | `8000` |

Without one of the variables that have no default (`AGENT_KEY_FILE` and `ADMIN_TOKEN` aside) the agent starts, says
which are missing (log, `missing_settings`, a banner on the page) and calls nothing.

## Run

```bash
docker build -q -t store-assistant . && docker run --rm -p 127.0.0.1:3076:8000 -e AGENT_KEY_FILE=/data/agent-key.pem store-assistant   # page at http://localhost:3076
```

The log has one line per call, with its status and time, never a token, a key, a prompt or a customer's message:
`am token -> 200 in 41 ms`, `helpdesk tools/list -> 4 tools in 15 ms`, `tools getOrder CNV-1001 -> ok in 12 ms`,
`llm on-prem CNV-1006 -> 400 in 230 ms`, `mode normal -> paused (demo terminal)`, `release 1.4.0 -> 1.5.0 (demo
terminal)`, `reset (demo terminal)`.

## Tests

From this folder:

```bash
docker build -q -t store-assistant-test . && docker run --rm store-assistant-test python -m unittest discover -s tests -v
```

They need no network: `tests/fakes.py` puts fakes of AM's token endpoint (which checks the client assertion against
the agent's JWKS as AM does), the gateway's help desk MCP proxy and its Customer service tools studio (real MCP servers
of the SDK, so the agent's real client talks to them, whose tool lists can be cut as an access list cuts them; the help
desk keeps a conversation open after a reply that sets no status, as apps/store does) and the LLM proxy behind one in-memory
transport, each able to refuse a call as the gateway does. `test_agent.py` covers the runs, the lookups, the hand-overs,
the refusals, the releases and the duplicate replies, the pace and the modes, the reset, the key and its assertions, the tool lists, the
identity and the secrets, `test_server.py` the routes and the page, `test_process.py` the process on a real port and its
SIGTERM.
