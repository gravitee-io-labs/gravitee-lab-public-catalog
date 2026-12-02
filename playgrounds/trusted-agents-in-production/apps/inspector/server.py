"""The Gateway inspector: the stage screen of the demo, the gateway's point of view, read from its own record.

- `GET /` the page; `GET /static/...` its scripts, styles and fonts; `GET /health`.
- `GET /api/screen/{name}` what a screen draws (view_<name>.py), for the window `?from=` and `?to=` (ISO 8601 or
  epoch ms, each optional: by default from the start mark to now), with the record's freshness and, live only, the
  state of the screen's protections.
- `POST /admin/reset`, for `reset-demo`, with the `X-Admin-Token` header (ADMIN_TOKEN): from then on, the screens
  show only what happens after it.

It reads only: Elasticsearch, the Management API and the protections service, with GET. It sends nothing to the
gateway. Every answer refuses a Host that ALLOWED_HOSTS does not name (the DNS rebinding trick sends its own) and
carries a Content Security Policy that runs the page's own files only and lets only the Lab UI frame it.
Configuration: ES_URL, MANAGEMENT_URL, MANAGEMENT_USER, MANAGEMENT_PASSWORD, PROTECTIONS_URL, ADMIN_TOKEN, GAMMA_URL,
ALLOWED_HOSTS, HTTP_PORT (8000).
"""
from __future__ import annotations

import asyncio
import hmac
import logging
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

import context
import view_data
import view_identity
import view_live
import view_models
import view_stop
import view_tools
from record import METRICS, RecordError

log = logging.getLogger("inspector")

HERE = Path(__file__).parent
DEFAULT_HOSTS = ("localhost", "127.0.0.1", "[::1]")
# the Lab UI shows the page in a frame next to the guide
LAB_UIS = "http://localhost:9000 http://127.0.0.1:9000"
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; connect-src 'self'; "
       f"img-src 'self' data:; base-uri 'none'; form-action 'none'; frame-ancestors {LAB_UIS}")
HEADERS = {"Content-Security-Policy": CSP, "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
           "Referrer-Policy": "no-referrer"}
# The screens, by the name of their API and of the page's hash (#live): each module's data(ctx, window)
SCREENS = {"live": view_live, "identity": view_identity, "models": view_models, "data": view_data,
           "tools": view_tools, "stop": view_stop}
# How often the record's newest document is read: every screen asks for it at each poll
FRESHNESS_FOR = 2.0


def allowed_names(allowed_hosts: str = "") -> set[str]:
    return {name.strip().lower() for name in allowed_hosts.split(",") if name.strip()} or set(DEFAULT_HOSTS)


def host_name(netloc: str) -> str:
    """The name of a Host header, without its port; an IPv6 address keeps its brackets."""
    netloc = netloc.strip().lower()
    if netloc.startswith("["):
        return netloc[:netloc.find("]") + 1] if "]" in netloc else netloc
    return netloc.rsplit(":", 1)[0] if ":" in netloc else netloc


async def freshness(ctx: context.Context) -> dict[str, Any]:
    """The newest call in the record, and how old it is: the stage's LIVE dot says it ("record 8 s ago")."""
    async def read():
        found = await ctx.record.aggregate(METRICS, {"range": {"@timestamp": {"gte": "now-1d"}}},
                                           {"newest": {"max": {"field": "@timestamp"}}})
        return (found.get("newest") or {}).get("value_as_string")
    newest = await context.remembered(ctx, "freshness", FRESHNESS_FOR, read)
    moment = context.when(newest) if newest else None
    age = (datetime.now(timezone.utc) - moment).total_seconds() if moment else None
    return {"newest": newest, "age": round(age) if age is not None else None}


async def protections(ctx: context.Context, names: tuple[str, ...], win: context.Window) -> list[dict] | None:
    """The screen's protections and whether each is on now; None for a replay, which the state of now does not
    describe, and when the protections service never answered."""
    if win.replay or ctx.protections is None or not names:
        return None if win.replay or ctx.protections is None else []
    state = await ctx.protections.state()
    if not state:
        return None
    return [{"name": n, "label": context.PROTECTIONS.get(n, n), "state": state.get(n, "off")} for n in names]


def create_app(ctx: context.Context, allowed_hosts: str = ""):
    names = allowed_names(allowed_hosts)

    def refusal(message: str, status: int) -> JSONResponse:
        return JSONResponse({"message": message}, status_code=status, headers={"Cache-Control": "no-store"})

    async def page(request: Request) -> Response:
        # read at each request: the page is small, and a dev copy shows an edit at the next reload
        return HTMLResponse((HERE / "page.html").read_text(encoding="utf-8"), headers=HEADERS)

    async def health(request: Request) -> Response:
        return JSONResponse({"status": "ok"})

    async def screen(request: Request) -> Response:
        name = request.path_params["name"]
        module = SCREENS.get(name)
        if module is None:
            return refusal("No such screen.", 404)
        win = context.window(ctx, dict(request.query_params))
        began = time.monotonic()
        try:
            data, fresh, prot = await asyncio.gather(module.data(ctx, win), freshness(ctx),
                                                     protections(ctx, getattr(module, "PROTECTIONS", ()), win))
        except RecordError as exc:
            return refusal(f"{exc}: the page tries again", 503)
        took = time.monotonic() - began
        if took > 1:
            log.warning("screen %s took %.2f s", name, took)
        return JSONResponse({"screen": name, "window": win.json(), "record": fresh, "protections": prot,
                             "data": data}, headers={"Cache-Control": "no-store"})

    async def admin_reset(request: Request) -> Response:
        expected = os.environ.get("ADMIN_TOKEN", "")
        sent = request.headers.get("X-Admin-Token", "").encode()
        if not expected or not hmac.compare_digest(sent, expected.encode()):
            log.warning("admin/reset -> refused: the admin token is missing or wrong")
            return refusal("The admin token is missing or wrong.", 403)
        ctx.started = datetime.now(timezone.utc)
        log.info("reset: the screens show what happens from %s", ctx.started.isoformat(timespec="seconds"))
        return JSONResponse({"started": ctx.started.isoformat(timespec="seconds")},
                            headers={"Cache-Control": "no-store"})

    app = Starlette(routes=[
        Route("/", page, methods=["GET"]),
        Route("/health", health, methods=["GET"]),
        Route("/api/screen/{name}", screen, methods=["GET"]),
        Route("/admin/reset", admin_reset, methods=["POST"]),
        Mount("/static", StaticFiles(directory=HERE / "static"), name="static"),
    ])

    async def checked(scope, receive, send):
        """A name that is not in ALLOWED_HOSTS is refused; /health is not: the health check calls it by any name.
        Every answer carries the page's security headers."""
        if scope["type"] == "http" and scope["path"] != "/health":
            host = next((value.decode("latin-1") for key, value in scope["headers"] if key == b"host"), "")
            if host_name(host) not in names:
                await refusal("Unknown host name.", 421)(scope, receive, send)
                return

        async def sending(message):
            if message["type"] == "http.response.start":
                present = {k.lower() for k, _ in message.get("headers", [])}
                message["headers"] = list(message.get("headers", [])) + [
                    (k.lower().encode(), v.encode()) for k, v in HEADERS.items() if k.lower().encode() not in present]
            await send(message)
        await app(scope, receive, sending)

    return checked


def build():
    """The app as the environment configures it (uvicorn's factory, which a dev copy runs with --reload)."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s", force=True)
    logging.getLogger("httpx2").setLevel(logging.WARNING)
    return create_app(context.from_env(), os.environ.get("ALLOWED_HOSTS", ""))


def main() -> None:
    import uvicorn  # imported here: the tests use the app without a server
    # the page polls every 3 s: an access log line each time would drown the lines that matter
    uvicorn.run(build(), host="0.0.0.0", port=int(os.environ.get("HTTP_PORT", "8000")), access_log=False,
                log_config=None)


if __name__ == "__main__":
    main()
