# relay

## What it is

A pass-through in front of the model providers, so that the guide can simulate a provider outage. The gateway's provider
endpoints point at it instead of at the providers. It is not a provider: it adds nothing to a call, changes nothing in an
answer, holds no key and stores nothing.

| Route | Goes on to |
|---|---|
| `/anthropic/<path>` | `https://api.anthropic.com/<path>` |
| `/ollama/<path>` | `${OLLAMA_URL}/<path>`, such as Ollama's OpenAI-compatible API at `/ollama/v1/chat/completions` |

A call goes on with its method, its query, its body and its headers, all but the hop-by-hop ones (`Connection` and the
headers it names, `Keep-Alive`, `Proxy-Authenticate`, `Proxy-Authorization`, `Proxy-Connection`, `TE`, `Trailer`,
`Transfer-Encoding`, `Upgrade`), `Host`, and the `Origin` and `Referer` a web page adds: the guide's API client is a web
page, the gateway passes them on, and Anthropic refuses a call that carries an `Origin` as one from a browser holding its
key. An app that calls the gateway from a server sends neither. The provider's key is one of those headers: Gravitee sends it (`x-api-key`
for Anthropic), and the relay passes it on. It adds no header of its own (no `User-Agent`, no `Accept-Encoding`). The
answer comes back with the provider's status and headers (the same hop-by-hop ones stop) and its body as the provider
sends it, byte for byte and chunk by chunk, so a streamed answer (SSE) streams.

The path goes on as it was written, a `%2F` included. A call whose first segment is not the provider's name as written
(`/anthropic%2F...`, `/%61nthropic/...`) is a `404`: no path can take a call, and its key, to another host.

- `GET /health` answers `{"status": "ok"}`
- A provider that cannot be reached is a `502`, one that does not answer in time a `504`, both with a JSON
  `{"error": {"type": ..., "message": ...}}`. Timeouts: 5 s to connect, 120 s between two chunks of an answer.

## Up and down

Each provider is `up` at start. While one is `down`, its routes answer at once, with nothing sent to the provider, the
error that provider gives when it cannot serve. Anthropic answers as its [errors page](https://platform.claude.com/docs/en/api/errors)
documents an overloaded API:

```
HTTP/1.1 529
{"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded (simulated outage)"}}
```

The on-prem model answers as a server that is down in the data center, in the shape of Ollama's OpenAI-compatible API:

```
HTTP/1.1 503 Service Unavailable
{"error": {"type": "server_error", "message": "Service unavailable (simulated outage)"}}
```

Both are `5xx`, the failures the gateway's failover counts.

## Admin routes

Both need the `X-Admin-Token` header equal to `ADMIN_TOKEN` (`403` otherwise, and always when the relay has no token).
The providers are `anthropic` and `ollama` (`404` for another).

| Route | Answer |
|---|---|
| `GET /admin/<provider>/state` | `{"state": "up", "since": "2026-11-20T09:30:00Z", "calls": 12}` |
| `POST /admin/<provider>/state` with `{"state": "up"}` or `{"state": "down"}` | The new state, the same shape; `422` for another body |
| `POST /admin/ollama/warm` | `{"model": "gemma4:e4b-mlx", "seconds": 7.0, "kept_for": "2h"}` once Ollama has the model in memory; `409` without `OLLAMA_MODEL`, `502` when Ollama cannot be reached or refuses |

`since` is when the provider entered its state (UTC) and `calls` the calls it received since, forwarded or refused.
Setting the state it is already in changes neither.

```bash
curl -s -X POST -H "X-Admin-Token: $ADMIN_TOKEN" -H "Content-Type: application/json" \
  -d '{"state": "down"}' http://tap-relay:8000/admin/anthropic/state
```

## Warm

Ollama unloads a model it has not used for a while (5 minutes by default), and loading one of several GB again takes seconds: the first
answer of the on-prem model would be the slow one, in the middle of a lesson. `POST /admin/ollama/warm` (the demo
terminal's `warm-onprem`) asks Ollama to load `OLLAMA_MODEL` and keep it in memory for 2 hours: Ollama's own way, a
`POST /api/generate` with the model, no prompt and `keep_alive` `2h`, sent to Ollama directly, whatever the state of the
`ollama` routes. The answer comes once the model is loaded, within 300 seconds. Ollama reads `keep_alive` on each call,
and a call without it brings the model back to its 5 minutes: so every JSON call the relay passes to Ollama asks for
`2h` too, unless it names its own. The model then stays loaded as long as the session uses it. The relay warms nothing
at start: a model loaded then would be unloaded long before a session needs it.

## Logs

One line per call, once its answer has ended: the provider, the status and the time, never a path, a header, a key or a
prompt.

```
relay anthropic 200 1.4s
relay anthropic 200 3.2s (client left)
relay anthropic down 529
relay ollama down 503
relay admin anthropic -> down
relay warm gemma4:e4b-mlx -> ready in 7.0s
```

## Environment

| Variable | Meaning | Default |
|---|---|---|
| `HTTP_PORT` | Port the relay listens on, on every interface | `8000` |
| `OLLAMA_URL` | The Ollama the `/ollama` routes reach | `http://host.docker.internal:11434` |
| `OLLAMA_MODEL` | The model `POST /admin/ollama/warm` loads | none: that route answers `409` |
| `ADMIN_TOKEN` | What the admin routes ask for in `X-Admin-Token`; without it they refuse every call | none |

## Run

```bash
docker build -q -t tap-relay:dev . && docker run --rm -p 127.0.0.1:8000:8000 tap-relay:dev
```

## Tests

From this folder:

```bash
docker build -q -t tap-relay:dev . && docker run --rm tap-relay:dev python -m unittest discover -s tests -v
```

They need no network: a fake provider runs on a local port. They check that a call goes on as it came and comes back as
it was, that no path reaches another host, that a stream arrives chunk by chunk and ends when its client leaves, the down
state, the admin token, the warm route, and that no key, prompt or token reaches the log.
