"""Relay: a pass-through in front of the model providers, so that the guide can take one down and bring it back.

The gateway's provider endpoints point here, and each call goes on to the provider as it came: method, path, query,
headers (all but the hop-by-hop ones and Host) and body, with the answer streamed back chunk by chunk as the provider
sends it. The relay holds no key (the gateway sends the provider's in the call) and stores nothing. While a provider is
down, its calls are answered at once with the error that provider gives when it cannot serve: Anthropic's documented
`529 overloaded_error`, and for the on-prem model the `503` of a server that is down.

`POST /admin/ollama/warm` loads OLLAMA_MODEL in Ollama's memory and keeps it there for WARM_KEEP, so that the first
answer of the on-prem model through the gateway is quick: Ollama unloads a model it has not used for a while (5
minutes by default), and loading it again takes seconds. Every call relayed to Ollama asks for the same WARM_KEEP, as
Ollama reads it per call: a call without it would bring the model back to Ollama's 5 minutes.

Configuration: HTTP_PORT (8000), OLLAMA_URL (the Ollama the /ollama routes reach), OLLAMA_MODEL (the model the warm
route loads) and ADMIN_TOKEN (no default: without it the admin routes refuse every call).
"""
import asyncio
import contextlib
import hmac
import json
import logging
import os
import time
from datetime import datetime, timezone

import httpx
import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Route

log = logging.getLogger("relay")

ANTHROPIC_URL = "https://api.anthropic.com"
DEFAULT_OLLAMA_URL = "http://host.docker.internal:11434"
STATES = ("up", "down")
METHODS = ["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]
# a model answer can take a while to start, a provider that cannot be reached should say so quickly
TIMEOUT = httpx.Timeout(120.0, connect=5.0)
# a model of several GB loads from disk in seconds, or minutes on a slow disk
WARM_TIMEOUT = httpx.Timeout(300.0, connect=5.0)
# how long Ollama keeps the model in memory after the warm call or any call relayed to it: a talk's length
WARM_KEEP = "2h"
# What a web page adds to the call it makes, which the gateway passes on: the guide's API client is a web page, and a
# provider that sees an Origin (Anthropic) takes the call for one from a browser holding its key and refuses it. An app
# that calls the gateway from a server sends neither
BROWSER = frozenset({"origin", "referer"})

# RFC 9110: these describe one connection, not the message, so they stop here on either side
HOP_BY_HOP = frozenset({"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "proxy-connection",
                        "te", "trailer", "transfer-encoding", "upgrade"})
# What a provider that is down answers, by provider: (status, body). Anthropic documents 529 overloaded_error, in its
# error shape (https://platform.claude.com/docs/en/api/errors); the on-prem model's server, down in the data center,
# answers 503 in the OpenAI-style shape of Ollama's /v1 API. Both are 5xx, which the gateway's failover counts
OUTAGES = {
    "anthropic": (529, {"type": "error", "error": {"type": "overloaded_error",
                                                   "message": "Overloaded (simulated outage)"}}),
    "ollama": (503, {"error": {"type": "server_error", "message": "Service unavailable (simulated outage)"}}),
}


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def error(status: int, kind: str, message: str) -> JSONResponse:
    return JSONResponse({"error": {"type": kind, "message": message}}, status_code=status)


class Provider:
    """One provider the relay forwards to, and whether the guide has it up or down. `calls` counts the calls received
    since the state was set, forwarded or refused."""

    def __init__(self, name: str, url: str) -> None:
        self.name, self.url = name, url.rstrip("/")
        self.base = httpx.URL(self.url)
        self.set("up")

    def set(self, state: str) -> None:
        self.state, self.since, self.calls = state, now(), 0

    def view(self) -> dict:
        return {"state": self.state, "since": self.since, "calls": self.calls}


def kept(pairs, also: frozenset = frozenset()) -> list[tuple[str, str]]:
    """The headers that go on, in their order and with repeats (two Set-Cookie stay two). A Connection header may name
    more headers that describe the connection: they stop too."""
    pairs = list(pairs)
    named = {token.strip().lower() for key, value in pairs if key.lower() == "connection" for token in value.split(",")}
    drop = HOP_BY_HOP | named | also
    return [(key, value) for key, value in pairs if key.lower() not in drop]


def kept_warm(body: bytes) -> bytes:
    """A JSON object sent to Ollama with keep_alive WARM_KEEP when it names none, so that each call keeps the model
    loaded as long as the warm call did; any other body goes on as it came."""
    try:
        sent = json.loads(body) if body else None
    except ValueError:
        return body
    if not isinstance(sent, dict) or "keep_alive" in sent:
        return body
    return json.dumps({**sent, "keep_alive": WARM_KEEP}).encode()


def request_headers(request: Request) -> list[tuple[str, str]]:
    # Host names the relay, not the provider; the length is counted again for the body sent
    return kept(request.headers.items(), frozenset({"host", "content-length", *BROWSER}))


def response_headers(response: httpx.Response) -> list[tuple[bytes, bytes]]:
    # Content-Length stays: the body goes back raw, byte for byte, so the provider's count is still right
    return [(key.encode("latin-1"), value.encode("latin-1")) for key, value in kept(response.headers.multi_items())]


def upstream_url(base: httpx.URL, name: str, scope) -> httpx.URL | None:
    """The provider's URL for this call, or None when the call's raw path does not start with the provider's name
    as a whole segment (an encoded letter or an encoded slash in it). The rest of the path is set as a path, never
    joined to the base as text, so that nothing in it (`%2F@other.host`) can change the host the key goes to."""
    raw = scope.get("raw_path") or scope["path"].encode()
    prefix = f"/{name}".encode()
    rest = raw[len(prefix):]
    if not raw.startswith(prefix) or rest[:1] not in (b"", b"/"):
        return None
    query = scope.get("query_string", b"")
    return base.copy_with(raw_path=base.raw_path.rstrip(b"/") + rest + (b"?" + query if query else b""))


class Relayed(StreamingResponse):
    """An answer streamed from the provider. Its chunks are closed whatever ends the answer, a client that leaves
    included, so that the provider's connection goes back and the call's log line is written at once."""

    async def __call__(self, scope, receive, send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            await self.body_iterator.aclose()


def admin_refusal(request: Request) -> str | None:
    """Why this request may not use the admin routes, or None when it may. The relay has no published port: the token
    is for whoever else shares its network."""
    expected = os.environ.get("ADMIN_TOKEN", "")
    if not expected:
        return "ADMIN_TOKEN is not set on this server"
    if not hmac.compare_digest(request.headers.get("X-Admin-Token", "").encode(), expected.encode()):
        return "the X-Admin-Token header is missing or wrong"
    return None


async def warm(client: httpx.AsyncClient, url: str, model: str) -> JSONResponse:
    """The model loaded in Ollama's memory, kept WARM_KEEP: Ollama's own way, a generate call with no prompt. The
    answer says how long the load took, or why it failed."""
    if not model:
        return JSONResponse({"error": "not_configured", "message": "OLLAMA_MODEL is not set on the relay."},
                            status_code=409)
    started = time.monotonic()
    try:
        answer = await client.post(f"{url}/api/generate", json={"model": model, "keep_alive": WARM_KEEP},
                                   timeout=WARM_TIMEOUT)
    except httpx.HTTPError as problem:
        log.info("warm %s -> unreachable (%s)", model, type(problem).__name__)
        return JSONResponse({"error": "unreachable", "message": f"Ollama cannot be reached at {url}."},
                            status_code=502)
    seconds = round(time.monotonic() - started, 1)
    if not answer.is_success:
        try:
            why = answer.json().get("error") or ""
        except (ValueError, AttributeError):
            why = ""
        log.info("warm %s -> %d in %.1fs", model, answer.status_code, seconds)
        return JSONResponse({"error": "refused", "message": f"Ollama answered {answer.status_code} for {model}"
                             + (f": {why}" if why else ".")}, status_code=502)
    log.info("warm %s -> ready in %.1fs", model, seconds)
    return JSONResponse({"model": model, "seconds": seconds, "kept_for": WARM_KEEP})


def create_app(urls: dict[str, str] | None = None, ollama_model: str | None = None) -> Starlette:
    """The relay, forwarding to the providers' real addresses unless `urls` names others (the tests' fake ones)."""
    urls = {"anthropic": ANTHROPIC_URL,
            "ollama": os.environ.get("OLLAMA_URL", "") or DEFAULT_OLLAMA_URL, **(urls or {})}
    model = os.environ.get("OLLAMA_MODEL", "") if ollama_model is None else ollama_model
    providers = {name: Provider(name, url) for name, url in urls.items()}
    clients: list[httpx.AsyncClient] = []

    async def forward(request: Request) -> Response:
        provider = providers[request.url.path.split("/")[1]]
        provider.calls += 1
        if provider.state == "down":
            status, body = OUTAGES.get(provider.name, OUTAGES["ollama"])  # a provider of its own: a server down
            log.info("%s down %d", provider.name, status)
            return JSONResponse(body, status_code=status)
        started = time.monotonic()
        # the raw path keeps what the caller encoded (a %2F stays one); the query goes on as it came
        url = upstream_url(provider.base, provider.name, request.scope)
        if url is None:
            log.info("%s 404 (path not relayed)", provider.name)
            return error(404, "not_found_error", "Not found")
        body = kept_warm(await request.body()) if provider.name == "ollama" else await request.body()
        outgoing = clients[0].build_request(request.method, url, headers=request_headers(request),
                                            content=body or None)
        try:
            answer = await clients[0].send(outgoing, stream=True)
        except httpx.TimeoutException as problem:
            log.info("%s 504 %.1fs (%s)", provider.name, time.monotonic() - started, type(problem).__name__)
            return error(504, "timeout_error", f"The {provider.name} provider did not answer in time")
        except httpx.HTTPError as problem:
            log.info("%s 502 %.1fs (%s)", provider.name, time.monotonic() - started, type(problem).__name__)
            return error(502, "api_error", f"The {provider.name} provider cannot be reached")

        async def chunks():
            outcome = ""
            try:
                # raw: what the provider sent, compressed or not, with the Content-Encoding that says so
                async for chunk in answer.aiter_raw():
                    yield chunk
            except httpx.HTTPError as problem:
                outcome = f" (cut: {type(problem).__name__})"
            except (GeneratorExit, asyncio.CancelledError):
                outcome = " (client left)"
                raise
            finally:
                await answer.aclose()
                log.info("%s %d %.1fs%s", provider.name, answer.status_code, time.monotonic() - started, outcome)

        relayed = Relayed(chunks(), status_code=answer.status_code)
        relayed.raw_headers = response_headers(answer)
        return relayed

    async def state(request: Request) -> JSONResponse:
        name = request.path_params["provider"]
        refusal = admin_refusal(request)
        if refusal:
            log.warning("admin %s state -> refused: %s", request.method, refusal)
            return JSONResponse({"error": "forbidden", "message": "The admin token is missing or wrong."},
                                status_code=403)
        provider = providers.get(name)
        if provider is None:
            return JSONResponse({"error": "not_found", "message": f"Providers: {', '.join(providers)}."},
                                status_code=404)
        if request.method == "POST":
            try:
                wanted = (await request.json()).get("state")
            except (ValueError, AttributeError):
                wanted = None
            if wanted not in STATES:
                return JSONResponse({"error": "invalid", "message": 'Send {"state": "up"} or {"state": "down"}.'},
                                    status_code=422)
            # the same state again changes nothing: its start and its count of calls stay
            if wanted != provider.state:
                provider.set(wanted)
            log.info("admin %s -> %s", provider.name, wanted)
        return JSONResponse(provider.view())

    async def warm_route(request: Request) -> JSONResponse:
        refusal = admin_refusal(request)
        if refusal:
            log.warning("admin warm -> refused: %s", refusal)
            return JSONResponse({"error": "forbidden", "message": "The admin token is missing or wrong."},
                                status_code=403)
        return await warm(clients[0], providers["ollama"].url, model)

    async def health(request: Request) -> JSONResponse:
        return JSONResponse({"status": "ok"})

    @contextlib.asynccontextmanager
    async def lifespan(app: Starlette):
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            # httpx adds these to every call the caller did not set them on; a pass-through adds nothing (an
            # Accept-Encoding the caller did not send could get it a compressed stream it never asked for)
            for added in ("accept", "accept-encoding", "user-agent"):
                del client.headers[added]
            clients.append(client)
            try:
                yield
            finally:
                clients.clear()

    routes = [Route("/health", health, methods=["GET"]),
              Route("/admin/{provider}/state", state, methods=["GET", "POST"])]
    if "ollama" in providers:
        routes.append(Route("/admin/ollama/warm", warm_route, methods=["POST"]))
    for name in providers:
        routes += [Route(f"/{name}", forward, methods=METHODS),
                   Route(f"/{name}/{{path:path}}", forward, methods=METHODS)]
    app = Starlette(routes=routes, lifespan=lifespan)
    app.state.providers = providers
    return app


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    # httpx's INFO line names every URL it calls; the relay's own line says what happened
    logging.getLogger("httpx").setLevel(logging.WARNING)
    # no access log (the relay's line replaces it), and no Server or Date header of its own: the provider's go back.
    # An idle connection stays open longer than the gateway keeps one (the endpoints of the catalogs' API exports set
    # keepAliveTimeout to 30 s), so that the relay never closes a connection the gateway is about to reuse.
    uvicorn.run(create_app(), host="0.0.0.0", port=int(os.environ.get("HTTP_PORT", "8000")), access_log=False,
                server_header=False, date_header=False, timeout_keep_alive=60)
