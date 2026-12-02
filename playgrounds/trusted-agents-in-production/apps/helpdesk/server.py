"""The help desk's screen: a person writes to the store as a customer, then reads each conversation with the store's
replies, as the help desk holds them.

- `GET /` the page, `GET /fonts/manrope-latin.woff2` its font, `GET /health`.
- `GET /conversations` every conversation, newest first, with its messages, status and hand-over reason.
- `POST /conversations {"text": "..."}` a new conversation from the sender with no account (CUS-111).

Both are the store's admin routes (STORE_URL), called with ADMIN_TOKEN, which never reaches the browser. A customer
writes to the help desk directly, as an email does: nothing here goes through the gateway. Every route but /health
refuses a Host that ALLOWED_HOSTS does not name (the DNS rebinding trick sends its own); the POST takes JSON from the
page's own origin only, which a form or a script of another site cannot send. The page runs its own inline script and
style only, calls only its origin, and lets only the Lab UI frame it.
Configuration: STORE_URL, ADMIN_TOKEN (no default: without it the store refuses every call), ALLOWED_HOSTS, HTTP_PORT
(8000).
"""
import base64
import contextlib
import hashlib
import logging
import os
import re
from pathlib import Path
from urllib.parse import urlsplit

import httpx2
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse, HTMLResponse, JSONResponse, Response
from starlette.routing import Route

log = logging.getLogger("helpdesk")

HERE = Path(__file__).parent
DEFAULT_HOSTS = ("localhost", "127.0.0.1", "[::1]")
# the Lab UI shows the page in a frame next to the guide
LAB_UIS = "http://localhost:9000 http://127.0.0.1:9000"
PAGE = (HERE / "page.html").read_text(encoding="utf-8")
FONT = HERE / "fonts" / "manrope-latin.woff2"
CONVERSATIONS = "/admin/conversations"
# the store answers in milliseconds: past this, it is down, and the page says so at its next poll
TIMEOUT_SECONDS = 5
NO_STORE = {"Cache-Control": "no-store"}


def allowed_names(allowed_hosts: str = "") -> set[str]:
    return {name.strip().lower() for name in allowed_hosts.split(",") if name.strip()} or set(DEFAULT_HOSTS)


def host_name(netloc: str) -> str:
    """The name of a Host header, without its port; an IPv6 address keeps its brackets."""
    netloc = netloc.strip().lower()
    if netloc.startswith("["):
        return netloc[:netloc.find("]") + 1] if "]" in netloc else netloc
    return netloc.rsplit(":", 1)[0] if ":" in netloc else netloc


def content_security_policy(page: str) -> str:
    """The page runs its own inline script and style, by their digest, and nothing else; it loads its font and calls
    only its origin. It sends the message with fetch, so no form is ever submitted."""
    def digests(tag):
        return " ".join(f"'sha256-{base64.b64encode(hashlib.sha256(body.encode()).digest()).decode()}'"
                        for body in re.findall(rf"<{tag}>(.*?)</{tag}>", page, re.S))
    return (f"default-src 'none'; script-src {digests('script')}; style-src {digests('style')}; font-src 'self'; "
            f"connect-src 'self'; img-src data:; base-uri 'none'; form-action 'none'; frame-ancestors {LAB_UIS}")


def create_app(store_url: str, admin_token: str, allowed_hosts: str = "", transport=None):
    names = allowed_names(allowed_hosts)
    page_headers = {"Content-Security-Policy": content_security_policy(PAGE), "X-Content-Type-Options": "nosniff",
                    "Referrer-Policy": "no-referrer", **NO_STORE}
    store = httpx2.AsyncClient(base_url=store_url, timeout=TIMEOUT_SECONDS, transport=transport,
                               headers={"X-Admin-Token": admin_token})

    def refusal(message: str, status: int) -> JSONResponse:
        return JSONResponse({"message": message}, status_code=status, headers=NO_STORE)

    async def ask_store(method: str, body=None) -> Response:
        """The store's answer as it is, or 502 when it does not answer or refuses the token."""
        try:
            answer = await store.request(method, CONVERSATIONS, json=body)
        except httpx2.HTTPError as exc:
            log.warning("store %s %s -> %s", method, CONVERSATIONS, type(exc).__name__)
            return refusal("The help desk does not answer.", 502)
        if answer.status_code == 403:
            log.warning("store %s %s -> 403: ADMIN_TOKEN is missing or not the store's", method, CONVERSATIONS)
            return refusal("The help desk refused this screen's token.", 502)
        return Response(answer.content, status_code=answer.status_code, media_type="application/json",
                        headers=NO_STORE)

    async def page(request: Request) -> Response:
        return HTMLResponse(PAGE, headers=page_headers)

    async def font(request: Request) -> Response:
        return FileResponse(FONT, media_type="font/woff2", headers={"Cache-Control": "public, max-age=86400"})

    async def health(request: Request) -> Response:
        return JSONResponse({"status": "ok"})

    async def conversations(request: Request) -> Response:
        return await ask_store("GET")

    async def write(request: Request) -> Response:
        if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
            return refusal("Send the message as JSON.", 415)
        origin = request.headers.get("origin")
        if origin is not None and urlsplit(origin).netloc.lower() != request.headers.get("host", "").lower():
            return refusal("Only the help desk's page sends a message.", 403)
        try:
            body = await request.json()
        except ValueError:
            body = None
        return await ask_store("POST", {"text": body.get("text") if isinstance(body, dict) else None})

    @contextlib.asynccontextmanager
    async def lifespan(app):
        try:
            yield
        finally:
            await store.aclose()

    app = Starlette(routes=[
        Route("/", page, methods=["GET"]),
        Route("/fonts/manrope-latin.woff2", font, methods=["GET"]),
        Route("/health", health, methods=["GET"]),
        Route("/conversations", conversations, methods=["GET"]),
        Route("/conversations", write, methods=["POST"]),
    ], lifespan=lifespan)

    async def checked(scope, receive, send):
        """A name that is not in ALLOWED_HOSTS is refused. /health is not: the container's health check calls it by
        any name."""
        if scope["type"] == "http" and scope["path"] != "/health":
            host = next((value.decode("latin-1") for key, value in scope["headers"] if key == b"host"), "")
            if host_name(host) not in names:
                await refusal("Unknown host name.", 421)(scope, receive, send)
                return
        await app(scope, receive, send)

    return checked


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s", force=True)
    logging.getLogger("httpx2").setLevel(logging.WARNING)
    import uvicorn  # imported here: the tests use the app without a server
    app = create_app(os.environ.get("STORE_URL", "http://tap-store:8000"), os.environ.get("ADMIN_TOKEN", ""),
                     os.environ.get("ALLOWED_HOSTS", ""))
    # the page polls every 2 s: an access log line each time would drown the lines that matter
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("HTTP_PORT", "8000")), access_log=False, log_config=None)


if __name__ == "__main__":
    main()
