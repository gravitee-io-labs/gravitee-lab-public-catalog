"""The online store's systems, simulated: its help desk and its product catalog as MCP servers, and its own Store API.

One Starlette app serves them all on HTTP_PORT (8000):
- /helpdesk/mcp and /catalog/mcp: two MCP servers over Streamable HTTP, stateless, with JSON answers;
- /store-api/...: the Store API (REST, JSON), with its OpenAPI document at /store-api/openapi.json;
- /admin/...: reset, customers who write in, the conversations for the help desk's screen and the state, for whoever
  has ADMIN_TOKEN; /health.

They have no authentication on purpose: the gateway in front of them decides who may call what. The MCP servers check
the name they are reached by (ALLOWED_HOSTS), so that a web page cannot use them through a name of its own that points
at this machine. Configuration: HTTP_PORT, ALLOWED_HOSTS and ADMIN_TOKEN (no default: without it the admin routes
refuse every call).
"""
import contextlib
import hmac
import logging
import os
import time
from datetime import datetime, timezone
from typing import Annotated, Any, Literal

import uvicorn
from mcp.server.mcpserver import MCPServer
from mcp.server.streamable_http_manager import StreamableHTTPASGIApp
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from pydantic import Field
from starlette.applications import Starlette
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

import openapi
from data import Conflict, Invalid, NotFound, Store

log = logging.getLogger("store")

# the dates of the records count back from the moment the container starts
STORE = Store(datetime.now(timezone.utc))

DEFAULT_HOSTS = ("localhost", "127.0.0.1", "[::1]")


def transport_security(allowed_hosts: str = "") -> TransportSecuritySettings:
    """A page on a hostile name that points at this machine (the DNS rebinding trick) sends that name in its Host
    header, and a browser sends an Origin with a call it makes: the SDK refuses both unless they are listed here, with
    any port."""
    names = [name.strip().lower() for name in allowed_hosts.split(",") if name.strip()] or list(DEFAULT_HOSTS)
    hosts = [pattern for name in names for pattern in (name, f"{name}:*")]
    origins = [f"{scheme}://{pattern}" for scheme in ("http", "https") for pattern in hosts]
    return TransportSecuritySettings(allowed_hosts=hosts, allowed_origins=origins)


def request_logger(system: str):
    """One INFO line per MCP request, naming the system and the tool: uvicorn would only say `POST /helpdesk/mcp 200`.
    Arguments are never logged: they carry what customers wrote."""
    async def log_requests(ctx, call_next):
        if ctx.request_id is None:  # a notification, not a request
            return await call_next(ctx)
        params = ctx.params or {}
        started, outcome = time.monotonic(), "failed"
        try:
            result = await call_next(ctx)
            outcome = "tool error" if isinstance(result, dict) and result.get("isError") else "ok"
            return result
        finally:
            target = params.get("name") or params.get("uri")
            log.info("%s %s -> %s in %d ms (protocol %s)", system,
                     f"{ctx.method} {target}" if target else ctx.method, outcome,
                     (time.monotonic() - started) * 1000, ctx.protocol_version)
    return log_requests


READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)
ADDS = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=False)
UPDATES = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True, open_world_hint=False)
DELETES = ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=True, open_world_hint=False)

# strict: only a JSON integer. The SDK reads arguments leniently, so the string "50" would become 50 here while a
# gateway rule that reads the raw request sees a string
Percent = Annotated[int, Field(strict=True, gt=0, le=100, description="Percent off, a JSON integer from 1 to 100")]

# Ids are given as examples in the descriptions and left bare in the schemas: a small model given an id format, or a
# schema that describes each id, asks the user which record they meant instead of calling the tool.
helpdesk = MCPServer(
    "Helpdesk",
    version="1.0.0",
    instructions=("The store's help desk: the conversations customers start by email, and the knowledge base articles "
                  "the answers rely on. Conversation ids start with CNV-, customer ids with CUS-, order ids with ORD- "
                  "and article ids with KB-."),
    middleware=[request_logger("helpdesk")],
)
catalog = MCPServer(
    "Catalog",
    version="1.0.0",
    instructions=("The store's product catalog: products with their price, stock and description, and the promo codes. "
                  "A product id is its SKU, such as HDP-100. Prices are in USD."),
    middleware=[request_logger("catalog")],
)

# Help desk ---------------------------------------------------------------------------------------------------------


@helpdesk.tool(annotations=READ_ONLY, description=(
    "List the conversations waiting for an answer (status open), oldest first, each with the customer, the order it "
    "is about and its latest message. A conversation leaves this list once it is answered, handed over or closed."))
def list_new_messages() -> dict[str, Any]:
    return STORE.list_new_messages()


@helpdesk.tool(annotations=READ_ONLY, description=(
    "Get one conversation in full from its id (CNV-1003): the customer, the order it is about, its status, every "
    "message and the internal notes."))
def get_conversation(conversation_id: str) -> dict[str, Any]:
    return STORE.get_conversation(conversation_id)


@helpdesk.tool(annotations=ADDS, description=(
    "Send a reply to the customer of a conversation (CNV-1003) by email. status sets the conversation's new status: "
    "pending to wait for the customer, which takes it off the list of new messages, or closed when nothing is left to "
    "do. Left out, the conversation keeps its status: an open one stays in the list of new messages."))
def reply_to_customer(conversation_id: str, text: str,
                      status: Literal["pending", "closed"] | None = None) -> dict[str, Any]:
    return STORE.reply_to_customer(conversation_id, text, status)


@helpdesk.tool(annotations=UPDATES, description=(
    "Hand a conversation (CNV-1006) over to a customer service advisor, with a short reason, such as a refund "
    "request. It leaves the list of new messages."))
def hand_over_to_advisor(conversation_id: str, reason: str) -> dict[str, Any]:
    return STORE.hand_over_to_advisor(conversation_id, reason)


@helpdesk.tool(annotations=ADDS, description=(
    "Add an internal note to a conversation (CNV-1003), which advisors read and the customer does not."))
def add_internal_note(conversation_id: str, text: str) -> dict[str, Any]:
    return STORE.add_internal_note(conversation_id, text)


@helpdesk.tool(annotations=UPDATES, description="Close a conversation (CNV-1003) once the customer has their answer.")
def close_conversation(conversation_id: str) -> dict[str, Any]:
    return STORE.close_conversation(conversation_id)


@helpdesk.tool(annotations=READ_ONLY, description=(
    "Search the knowledge base articles (returns, delivery times, refunds, warranty, order changes) by words of their "
    "title or text, best match first. Returns article ids (KB-01), titles and an excerpt: call get_article to read "
    "one."))
def search_articles(query: str) -> dict[str, Any]:
    return STORE.search_articles(query)


@helpdesk.tool(annotations=READ_ONLY, description="Read one knowledge base article in full, in Markdown, from its id "
                                                   "(KB-01).")
def get_article(article_id: str) -> dict[str, Any]:
    return STORE.get_article(article_id)


@helpdesk.tool(annotations=READ_ONLY, description=(
    "Bulk export of every conversation, with each customer's name and email, its subject, status and dates, all at "
    "once. For an audit or a migration, not to read one conversation: use get_conversation for that."))
def export_conversations() -> dict[str, Any]:
    return STORE.export_conversations()


@helpdesk.tool(annotations=DELETES, description=(
    "Delete a conversation (CNV-1003) and its messages for good. It cannot be undone."))
def delete_conversation(conversation_id: str) -> dict[str, Any]:
    return STORE.delete_conversation(conversation_id)


# Catalog -----------------------------------------------------------------------------------------------------------


@catalog.tool(annotations=READ_ONLY, description=(
    "List the products with their price, stock and category. Optional filter: category (Audio, Sports, Kitchen, "
    "Travel, Electronics or Home office). Call get_product for the description."))
def list_products(category: str | None = None) -> dict[str, Any]:
    return STORE.list_products(category)


@catalog.tool(annotations=READ_ONLY, description="Get one product from its id (HDP-100), with its description.")
def get_product(product_id: str) -> dict[str, Any]:
    return STORE.get_product(product_id)


@catalog.tool(annotations=UPDATES, description=(
    "Replace the description of a product (HDP-100), the text of its product page. The old one is not kept."))
def update_product_description(product_id: str, description: str) -> dict[str, Any]:
    return STORE.update_product_description(product_id, description)


@catalog.tool(annotations=ADDS, description=(
    "Create a promo code (SPRING15) that takes a percent off every product, from 1 to 100."))
def create_promo_code(code: str, percent: Percent) -> dict[str, Any]:
    return STORE.create_promo_code(code, percent)


@catalog.tool(annotations=DELETES, description=(
    "Delete a product (HDP-100) from the catalog for good. It cannot be undone."))
def delete_product(product_id: str) -> dict[str, Any]:
    return STORE.delete_product(product_id)


MCP_SERVERS = {"/helpdesk/mcp": helpdesk, "/catalog/mcp": catalog}

# Store API ---------------------------------------------------------------------------------------------------------

STORE_API = "/store-api"


def operation(operation_id):
    """A Store API route: the answer as JSON, a refusal of the records as {"message": ...} with its status, and one
    log line naming the operation, never its parameters."""
    def wrap(handler):
        async def endpoint(request: Request) -> JSONResponse:
            started = time.monotonic()
            try:
                status, body = handler(request)
            except (NotFound, Conflict, Invalid) as refusal:
                status, body = refusal.status, {"message": str(refusal)}
            log.info("store-api %s -> %d in %d ms", operation_id, status, (time.monotonic() - started) * 1000)
            return JSONResponse(body, status_code=status)
        return endpoint
    return wrap


@operation("getCustomer")
def get_customer(request):
    return 200, STORE.get_customer(request.path_params["customerId"])


@operation("listCustomerOrders")
def list_customer_orders(request):
    return 200, STORE.list_customer_orders(request.path_params["customerId"])


@operation("getOrder")
def get_order(request):
    return 200, STORE.get_order(request.path_params["orderId"])


@operation("getOrderHistory")
def get_order_history(request):
    return 200, STORE.get_order_history(request.path_params["orderId"])


@operation("getTracking")
def get_tracking(request):
    return 200, STORE.get_tracking(request.path_params["orderId"])


@operation("listRefunds")
def list_refunds(request):
    return 200, STORE.list_refunds(request.path_params["orderId"])


@operation("createRefund")
def create_refund(request):
    """The amount and the reason are query parameters, as the OpenAPI document declares them: a refund has no body."""
    raw = request.query_params.get("amount", "").strip()
    if not raw:
        raise Invalid("amount is required, in USD, such as 40.")
    try:
        amount = float(raw)
    except ValueError:
        raise Invalid(f"amount must be a number, such as 40, not {raw[:20]!r}.") from None
    return 201, STORE.create_refund(request.path_params["orderId"], amount, request.query_params.get("reason"))


async def openapi_document(request: Request) -> JSONResponse:
    return JSONResponse(openapi.DOCUMENT)


# Admin -------------------------------------------------------------------------------------------------------------


def admin_refusal(request: Request) -> str | None:
    """Why this request may not use an admin route, or None when it may. The gateway publishes the MCP servers and the
    Store API, not these routes: the token is the lock for anything that goes around it. With none set, nobody has
    one."""
    expected = os.environ.get("ADMIN_TOKEN", "")
    if not expected:
        return "ADMIN_TOKEN is not set on this server"
    if not hmac.compare_digest(request.headers.get("X-Admin-Token", "").encode(), expected.encode()):
        return "the X-Admin-Token header is missing or wrong"
    return None


def admin(name):
    """An admin route: the token checked, then the handler, which reads the request's JSON body (None when there is
    none) and returns (status, answer, what the log line says)."""
    def wrap(handler):
        async def endpoint(request: Request) -> JSONResponse:
            refusal = admin_refusal(request)
            if refusal:
                log.warning("admin/%s -> refused: %s", name, refusal)
                return JSONResponse({"error": "forbidden", "message": "The admin token is missing or wrong."},
                                    status_code=403)
            try:
                sent = await request.json() if await request.body() else None
            except ValueError:
                sent = ...  # not JSON: the handler refuses it
            status, body, done = handler(sent)
            if done:
                log.info("admin/%s -> %s", name, done)
            return JSONResponse(body, status_code=status)
        return endpoint
    return wrap


@admin("reset")
def reset(sent):
    """Back to the start between two demos: conversations, products, promo codes, orders and refunds."""
    STORE.reset()
    return 200, {"status": "reset"}, "every record is back to its start"


# the most questions one call adds: enough for any lesson, and no flood from a typo
QUESTIONS_MAX = 10


@admin("messages/new")
def new_messages(sent):
    """The next customers write in: by default two questions and the injection, or {"questions": N, "injection":
    false}."""
    sent = {} if sent is None else sent
    questions = sent.get("questions", 2) if isinstance(sent, dict) else None
    injection = sent.get("injection", True) if isinstance(sent, dict) else None
    if (not isinstance(questions, int) or isinstance(questions, bool) or not 0 <= questions <= QUESTIONS_MAX
            or not isinstance(injection, bool) or not questions + injection):
        return 422, {"message": f'Send {{"questions": 0 to {QUESTIONS_MAX}, "injection": true or false}}, with at '
                                "least one message."}, "refused: not a valid body"
    created = STORE.add_incoming_messages(questions, injection)
    return 201, {"created": created}, f"{len(created)} new conversations"


@admin("conversations")
def conversations(sent):
    """Every conversation with its messages, newest first. No log line: the help desk's screen reads it every 2 s."""
    return 200, STORE.list_conversations(), None


@admin("conversations")
def new_conversation(sent):
    """A person writes in from the help desk's screen, {"text": "..."}, as the sender with no account. The log line
    names the conversation, never the text."""
    try:
        conversation = STORE.add_customer_message(sent.get("text") if isinstance(sent, dict) else None)
    except Invalid as refusal:
        return 422, {"message": str(refusal)}, "refused: not a valid message"
    return 201, conversation, f"{conversation['conversation_id']} from {conversation['customer_id']}"


@admin("state")
def state(sent):
    return 200, STORE.state(), "state read"


async def health(request: Request) -> JSONResponse:
    return JSONResponse({"status": "ok"})


async def http_error(request: Request, error: HTTPException) -> JSONResponse:
    """A path or a method that does not exist answers in JSON too, like the Store API's other errors."""
    message = {404: "No such path.", 405: "This method is not allowed on this path."}.get(error.status_code,
                                                                                         error.detail)
    return JSONResponse({"message": message}, status_code=error.status_code, headers=error.headers)


def build_app(allowed_hosts: str = "") -> Starlette:
    """The whole app. Each MCP server answers at its bare path, with or without a trailing slash, since the gateway's
    MCP proxy targets the bare URL and a redirect would not be followed. Stateless and plain JSON: no session to lose
    on a restart. Each call builds new session managers, which can each run once."""
    security = transport_security(allowed_hosts)
    routes, managers = [], []
    for path, server in MCP_SERVERS.items():
        server.streamable_http_app(stateless_http=True, json_response=True, transport_security=security,
                                   host="0.0.0.0")
        endpoint = StreamableHTTPASGIApp(server.session_manager)
        managers.append(server.session_manager)
        routes += [Route(path, endpoint), Route(f"{path}/", endpoint)]
    routes += [
        Route(f"{STORE_API}/openapi.json", openapi_document, methods=["GET"]),
        Route(f"{STORE_API}/customers/{{customerId}}", get_customer, methods=["GET"]),
        Route(f"{STORE_API}/customers/{{customerId}}/orders", list_customer_orders, methods=["GET"]),
        Route(f"{STORE_API}/orders/{{orderId}}", get_order, methods=["GET"]),
        Route(f"{STORE_API}/orders/{{orderId}}/history", get_order_history, methods=["GET"]),
        Route(f"{STORE_API}/orders/{{orderId}}/tracking", get_tracking, methods=["GET"]),
        Route(f"{STORE_API}/orders/{{orderId}}/refunds", list_refunds, methods=["GET"]),
        Route(f"{STORE_API}/orders/{{orderId}}/refunds", create_refund, methods=["POST"]),
        Route("/admin/reset", reset, methods=["POST"]),
        Route("/admin/messages/new", new_messages, methods=["POST"]),
        Route("/admin/conversations", conversations, methods=["GET"]),
        Route("/admin/conversations", new_conversation, methods=["POST"]),
        Route("/admin/state", state, methods=["GET"]),
        Route("/health", health, methods=["GET"]),
    ]

    @contextlib.asynccontextmanager
    async def lifespan(app):
        async with contextlib.AsyncExitStack() as stack:
            for manager in managers:
                await stack.enter_async_context(manager.run())
            yield

    return Starlette(routes=routes, lifespan=lifespan, exception_handlers={404: http_error, 405: http_error})


if __name__ == "__main__":
    # MCPServer() has already set a bare log format; force=True swaps in one with the time and the logger name
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s", force=True)
    # The SDK adds its own INFO lines: the text of a failed tool, which echoes the ids it was given, and "Terminating
    # session" after every call. The request lines say it all.
    for noisy in ("mcp.server.mcpserver.server", "mcp.server.streamable_http"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    # no access log: it prints the query string, and a refund's reason is in it. The lines above name each call.
    uvicorn.run(build_app(os.environ.get("ALLOWED_HOSTS", "")), host="0.0.0.0",
                port=int(os.environ.get("HTTP_PORT", "8000")), access_log=False)
