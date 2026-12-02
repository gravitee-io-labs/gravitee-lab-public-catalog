"""The store assistant's process: the agent loop in the background, and its status page and routes.

- `GET /` the status page, `GET /status` what the agent did, as JSON, `GET /health`.
- `GET /.well-known/jwks.json` the agent's public keys, the jwks_uri Access Management checks its client assertions with.
- `POST /admin/mode {"mode": "normal" | "paused"}`, `POST /admin/release {"version": "1.4.0" | "1.5.0"}` (a
  deployment or a rollback) and `POST /admin/reset` (mode normal, the stable release, and what the agent did
  forgotten), for the demo terminal, with the `X-Admin-Token` header (ADMIN_TOKEN, no default: without it the routes refuse every call). The page
  has no control of its own: the terminal is the one place the agent is switched.

Configuration: see agent.Settings, plus ADMIN_TOKEN, ALLOWED_HOSTS and HTTP_PORT (8000).
"""
import asyncio
import base64
import contextlib
import hashlib
import hmac
import logging
import os
import re
from pathlib import Path

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, Response
from starlette.routing import Route

from agent import JWKS_PATH, MODES, RELEASES, Agent, Settings

log = logging.getLogger("store-assistant")

DEFAULT_HOSTS = ("localhost", "127.0.0.1", "[::1]")
# the Lab UI shows the page in a frame next to the guide
LAB_UIS = "http://localhost:9000 http://127.0.0.1:9000"
PAGE = (Path(__file__).parent / "page.html").read_text(encoding="utf-8")


def allowed_names(allowed_hosts: str = "") -> set[str]:
    return {name.strip().lower() for name in allowed_hosts.split(",") if name.strip()} or set(DEFAULT_HOSTS)


def host_name(netloc: str) -> str:
    """The name of a Host header or of an origin's netloc, without its port; an IPv6 address keeps its brackets."""
    netloc = netloc.strip().lower()
    if netloc.startswith("["):
        return netloc[:netloc.find("]") + 1] if "]" in netloc else netloc
    return netloc.rsplit(":", 1)[0] if ":" in netloc else netloc


def content_security_policy(page: str) -> str:
    """The page runs its own inline script and style, by their digest, and nothing else; it calls only its origin."""
    def digests(tag):
        return " ".join(f"'sha256-{base64.b64encode(hashlib.sha256(body.encode()).digest()).decode()}'"
                        for body in re.findall(rf"<{tag}>(.*?)</{tag}>", page, re.S))
    return (f"default-src 'none'; script-src {digests('script')}; style-src {digests('style')}; connect-src 'self'; "
            f"img-src data:; base-uri 'none'; form-action 'none'; frame-ancestors {LAB_UIS}")


def create_app(agent: Agent, allowed_hosts: str = "", run_loop: bool = True):
    names = allowed_names(allowed_hosts)
    csp = content_security_policy(PAGE)

    def refusal(message: str, status: int) -> JSONResponse:
        return JSONResponse({"message": message}, status_code=status)

    def admin_refusal(request: Request) -> str | None:
        expected = os.environ.get("ADMIN_TOKEN", "")
        if not expected:
            return "ADMIN_TOKEN is not set on this agent"
        if not hmac.compare_digest(request.headers.get("X-Admin-Token", "").encode(), expected.encode()):
            return "the X-Admin-Token header is missing or wrong"
        return None

    async def new_mode(request: Request, by: str) -> Response:
        try:
            body = await request.json()
        except ValueError:
            body = None
        mode = body.get("mode") if isinstance(body, dict) else None
        if mode not in MODES:
            return refusal(f"mode must be one of {', '.join(MODES)}", 422)
        agent.set_mode(mode, by)
        return JSONResponse({"mode": agent.mode})

    async def page(request: Request) -> Response:
        return HTMLResponse(PAGE, headers={"Content-Security-Policy": csp, "Cache-Control": "no-store",
                                           "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer"})

    async def status(request: Request) -> Response:
        return JSONResponse(agent.status(), headers={"Cache-Control": "no-store"})

    async def health(request: Request) -> Response:
        return JSONResponse({"status": "ok"})

    async def jwks(request: Request) -> Response:
        # public keys only: any reader may have them, and Access Management keeps them for its own cache time
        return JSONResponse(agent.key.jwks(), headers={"Cache-Control": "public, max-age=300"})

    async def admin_mode(request: Request) -> Response:
        reason = admin_refusal(request)
        if reason:
            log.warning("admin/mode -> refused: %s", reason)
            return refusal("The admin token is missing or wrong.", 403)
        return await new_mode(request, "demo terminal")

    async def admin_release(request: Request) -> Response:
        reason = admin_refusal(request)
        if reason:
            log.warning("admin/release -> refused: %s", reason)
            return refusal("The admin token is missing or wrong.", 403)
        try:
            body = await request.json()
        except ValueError:
            body = None
        version = body.get("version") if isinstance(body, dict) else None
        if version not in RELEASES:
            return refusal(f"version must be one of {', '.join(RELEASES)}", 422)
        agent.set_release(version, "demo terminal")
        return JSONResponse({"release": agent.status()["release"]})

    async def admin_reset(request: Request) -> Response:
        reason = admin_refusal(request)
        if reason:
            log.warning("admin/reset -> refused: %s", reason)
            return refusal("The admin token is missing or wrong.", 403)
        agent.reset("demo terminal")
        return JSONResponse({"mode": agent.mode, "release": agent.status()["release"], "reset": True})

    @contextlib.asynccontextmanager
    async def lifespan(app):
        task = asyncio.create_task(agent.loop()) if run_loop else None
        try:
            yield
        finally:
            if task:
                agent.stop()
                # a call in progress may take its whole timeout: past a few seconds it is cut
                with contextlib.suppress(asyncio.CancelledError, TimeoutError):
                    await asyncio.wait_for(task, 5)

    app = Starlette(routes=[
        Route("/", page, methods=["GET"]),
        Route("/status", status, methods=["GET"]),
        Route("/health", health, methods=["GET"]),
        Route(JWKS_PATH, jwks, methods=["GET"]),
        Route("/admin/mode", admin_mode, methods=["POST"]),
        Route("/admin/release", admin_release, methods=["POST"]),
        Route("/admin/reset", admin_reset, methods=["POST"]),
    ], lifespan=lifespan)

    async def checked(scope, receive, send):
        """A name that is not in ALLOWED_HOSTS is refused (the DNS rebinding trick, a hostile name that points at this
        machine, sends its own). /health is not: the container's health check calls it by any name."""
        if scope["type"] == "http" and scope["path"] != "/health":
            host = next((value.decode("latin-1") for key, value in scope["headers"] if key == b"host"), "")
            if host_name(host) not in names:
                await refusal("Unknown host name.", 421)(scope, receive, send)
                return
        await app(scope, receive, send)

    return checked


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s", force=True)
    # httpx adds a line per request and the SDK its own: the agent's line per call says it all
    for noisy in ("httpx2", "mcp"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    import uvicorn  # imported here: the tests use the app without a server
    settings = Settings.from_env()
    missing = settings.missing()
    if missing:
        log.warning("not configured, the agent waits: %s", ", ".join(missing))
    app = create_app(Agent(settings), os.environ.get("ALLOWED_HOSTS", ""))
    # the access log would add a line every 2 s for the page's polling; the agent logs each of its own calls
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("HTTP_PORT", "8000")), access_log=False, log_config=None)


if __name__ == "__main__":
    main()
