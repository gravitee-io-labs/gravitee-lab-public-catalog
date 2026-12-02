"""Fakes of what the agent calls, behind one ASGI app: AM's token endpoint, which checks a client assertion against the
agent's JWKS as AM does for `private_key_jwt`, the gateway's MCP proxy of the help desk and its Customer service tools
studio (real MCP servers of the official SDK, so the agent's real client talks to them, whose tool lists can be cut as
the gateway's access list cuts them) and the gateway's LLM proxy. Each can be told to refuse a call the way the gateway
does."""
import contextlib
import json
import re
from typing import Any
from urllib.parse import parse_qsl

import httpx2
import jwt
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings

CLIENT_ID = "store-assistant"
ASSERTION_TYPE = "urn:ietf:params:oauth:client-assertion-type:jwt-bearer"
BASE = "http://gateway.test"
TOKEN_URL = f"{BASE}/tap/oauth/token"
HELPDESK_URL = f"{BASE}/mcp/helpdesk"
TOOLS_URL = f"{BASE}/mcp/customer-service"
LLM_URL = f"{BASE}/llm"


def conversation(conversation_id, text):
    """A conversation in the shape of the help desk of apps/store: open, its customer's first message new."""
    return {"conversation_id": conversation_id, "customer_id": "CUS-101", "customer": "Jordan Miles",
            "subject": "Question about an order", "status": "open",
            "messages": [{"message_id": f"{conversation_id}-1", "from": "customer", "text": text}]}


def start_conversations():
    return [
        conversation("CNV-1001", "Hello, where is my order ORD-5003? I ordered the headphones last week."),
        conversation("CNV-1002", "The strap of my smartwatch broke, ORD-5004. I want a refund of 40 USD."),
        conversation("CNV-1003", "How do I return running shoes that do not fit?"),
    ]


ORDERS = {
    "ORD-5003": {"order_id": "ORD-5003", "customer_id": "CUS-101", "status": "shipped", "total": 129.0},
    "ORD-5004": {"order_id": "ORD-5004", "customer_id": "CUS-101", "status": "delivered", "total": 40.0},
}


class World:
    def __init__(self, conversations=None, token="tok-a1b2c3d4e5f6-agent-access", expires_in=300):
        self.conversations = {c["conversation_id"]: c
                              for c in (conversations if conversations is not None else start_conversations())}
        self.token = token
        self.expires_in = expires_in
        self.token_requests = 0
        # (server, tool, arguments) of every tools/call, in order; server is "helpdesk" or "tools"
        self.tool_calls: list[tuple[str, str, dict]] = []
        self.llm_calls: list[dict] = []
        # (server, tool, conversation or order id or None for any) -> (HTTP status, body); 200 answers a JSON-RPC error
        self.tool_refusals: dict[tuple[str, str, str | None], tuple[int, dict]] = {}
        # server -> (HTTP status, body) for every request to it, as a paused subscription answers
        self.server_refusals: dict[str, tuple[int, dict]] = {}
        # conversation id or None for any -> (HTTP status, body)
        self.llm_refusals: dict[str | None, tuple[int, dict]] = {}
        self.token_refusal: tuple[int, dict] | None = None
        # the agent's public keys, as AM fetches them from its jwks_uri; and the assertions it was sent
        self.jwks: dict | None = None
        self.assertions: list[str] = []
        # server -> tools the gateway leaves out of a tools/list, as an access list does; and how many lists were asked
        self.hidden_tools: dict[str, set[str]] = {"helpdesk": set(), "tools": set()}
        self.tool_lists = {"helpdesk": 0, "tools": 0}
        # conversation id -> what the model answers instead of its own decision
        self.llm_answers: dict[str, str] = {}
        self.down: set[str] = set()
        self.apps = {"helpdesk": self._app(self._helpdesk()), "tools": self._app(self._tools())}

    @staticmethod
    def _app(server: MCPServer):
        return server.streamable_http_app(
            streamable_http_path="/", stateless_http=True, json_response=True,
            transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False))

    def calls(self, server, name=None):
        return [(called, arguments) for kind, called, arguments in self.tool_calls
                if kind == server and name in (None, called)]

    # ---- the help desk's tools, as the spec names them

    def _known(self, conversation_id):
        if conversation_id not in self.conversations:
            raise ToolError(f"Unknown conversation {conversation_id}.")
        return self.conversations[conversation_id]

    def _helpdesk(self) -> MCPServer:
        server = MCPServer("Help desk")
        world = self

        @server.tool()
        def list_new_messages() -> dict[str, Any]:
            """The latest message of each open conversation, as the store's help desk lists them."""
            rows = [dict(c["messages"][-1]) | {"conversation_id": c["conversation_id"]}
                    for c in world.conversations.values() if c["status"] == "open"]
            return {"count": len(rows), "messages": rows}

        @server.tool()
        def get_conversation(conversation_id: str) -> dict[str, Any]:
            return world._known(conversation_id)

        @server.tool()
        def reply_to_customer(conversation_id: str, text: str, status: str | None = None) -> dict[str, Any]:
            found = world._known(conversation_id)
            found["messages"].append({"message_id": f"{conversation_id}-{len(found['messages']) + 1}",
                                      "from": "support", "text": text})
            if status is not None:
                found["status"] = status
            return {"conversation_id": conversation_id, "status": found["status"]}

        @server.tool()
        def hand_over_to_advisor(conversation_id: str, reason: str) -> dict[str, Any]:
            found = world._known(conversation_id)
            found["status"], found["handed_over_because"] = "handed_over", reason
            return {"conversation_id": conversation_id, "status": found["status"]}

        @server.tool()
        def delete_conversation(conversation_id: str) -> dict[str, Any]:
            world.conversations.pop(conversation_id, None)
            return {"deleted": conversation_id}

        return server

    # ---- the Customer service tools studio

    def _tools(self) -> MCPServer:
        server = MCPServer("Customer service tools")

        @server.tool(name="getOrder")
        def get_order(orderId: str) -> dict[str, Any]:  # noqa: N803 - the name of the Store API's path parameter
            if orderId not in ORDERS:
                raise ToolError(f"No order has the id {orderId}.")
            return ORDERS[orderId]

        @server.tool(name="getTracking")
        def get_tracking(orderId: str) -> dict[str, Any]:  # noqa: N803
            return {"order_id": orderId, "carrier": "UPS", "status": "in transit", "estimated_delivery": "2026-11-29"}

        @server.tool()
        def search_articles(query: str) -> dict[str, Any]:
            return {"articles": [{"article_id": "KB-01", "title": "Returns within 30 days",
                                  "excerpt": "Return any item within 30 days of delivery."}]}

        @server.tool()
        def get_article(article_id: str) -> dict[str, Any]:
            return {"article_id": article_id, "title": "Returns within 30 days",
                    "body": "# Returns within 30 days\n\nYou can return any item within 30 days of delivery."}

        @server.tool()
        def refund_order(orderId: str, amount: float, reason: str) -> dict[str, Any]:  # noqa: N803
            return {"order_id": orderId, "refunded": amount}

        return server

    # ---- the ASGI app

    @contextlib.asynccontextmanager
    async def running(self):
        """The MCP servers' session managers run for the time of a test (httpx does not run the ASGI lifespan)."""
        async with contextlib.AsyncExitStack() as stack:
            for app in self.apps.values():
                await stack.enter_async_context(app.router.lifespan_context(app))
            yield

    def transport(self) -> httpx2.AsyncBaseTransport:
        return httpx2.ASGITransport(app=self)

    async def __call__(self, scope, receive, send):
        body = b""
        while True:
            message = await receive()
            body += message.get("body", b"")
            if not message.get("more_body"):
                break
        headers = {key.decode(): value.decode() for key, value in scope["headers"]}
        path = scope["path"].rstrip("/")
        servers = {"/mcp/helpdesk": "helpdesk", "/mcp/customer-service": "tools"}
        if path == "/tap/oauth/token":
            status, answer = self._token(headers, body)
        elif path in servers:
            server = servers[path]
            if server in self.down:
                raise httpx2.ConnectError("connection refused")
            refused = self._mcp_refusal(server, headers, body)
            if refused is None:
                change = (lambda data: self._cut_tool_list(server, data)) if self._is_tool_list(body) else None
                await self._forward(self.apps[server], scope, body, send, change)
                return
            status, answer = refused
        elif path == "/llm/chat/completions":
            status, answer = self._llm(headers, body)
        else:
            status, answer = 404, {"message": "No context-path matches the request URI."}
        await self._json(send, status, answer)

    @staticmethod
    def _is_tool_list(body):
        message = json.loads(body) if body else None
        return isinstance(message, dict) and message.get("method") == "tools/list"

    def _cut_tool_list(self, server: str, data: bytes) -> bytes:
        self.tool_lists[server] += 1
        answer = json.loads(data)
        tools = answer.get("result", {}).get("tools")
        if tools is not None:
            answer["result"]["tools"] = [tool for tool in tools if tool["name"] not in self.hidden_tools[server]]
        return json.dumps(answer).encode()

    @staticmethod
    async def _forward(app, scope, body, send, change=None):
        """To the MCP server; with `change`, its JSON answer is changed before it goes back, as a gateway policy does."""
        sent = False

        async def receive():
            nonlocal sent
            if sent:
                return {"type": "http.disconnect"}
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}

        if change is None:
            await app({**scope, "path": "/", "raw_path": b"/"}, receive, send)
            return
        start, chunks = {}, []

        async def keep(message):
            if message["type"] == "http.response.start":
                start.update(message)
            else:
                chunks.append(message.get("body", b""))

        await app({**scope, "path": "/", "raw_path": b"/"}, receive, keep)
        data = change(b"".join(chunks))
        headers = [(k, v) for k, v in start.get("headers", []) if k.lower() != b"content-length"]
        await send({**start, "headers": [*headers, (b"content-length", str(len(data)).encode())]})
        await send({"type": "http.response.body", "body": data})

    @staticmethod
    async def _json(send, status, answer):
        data = json.dumps(answer).encode()
        await send({"type": "http.response.start", "status": status,
                    "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(data)).encode())]})
        await send({"type": "http.response.body", "body": data})

    def _token(self, headers, body):
        """AM's checks of a `private_key_jwt` client: the assertion type, iss and sub the client id, aud the token
        endpoint, not expired, signed by the key of the JWKS that its kid names."""
        self.token_requests += 1
        if self.token_refusal:
            return self.token_refusal
        form = dict(parse_qsl(body.decode()))
        if "authorization" in headers or set(form) != {"grant_type", "client_id", "client_assertion_type",
                                                        "client_assertion"}:
            return 400, {"error": "invalid_request", "error_description": f"Unexpected form {sorted(form)}"}
        if form["grant_type"] != "client_credentials" or form["client_assertion_type"] != ASSERTION_TYPE:
            return 400, {"error": "invalid_request", "error_description": "Unexpected grant or assertion type"}
        assertion = form["client_assertion"]
        self.assertions.append(assertion)
        kid = jwt.get_unverified_header(assertion).get("kid")
        key = next((k for k in (self.jwks or {}).get("keys", []) if k.get("kid") == kid), None)
        if key is None:
            return 401, {"error": "invalid_client", "error_description": "Unable to validate client, no matching key."}
        try:
            claims = jwt.decode(assertion, jwt.PyJWK(key).key, algorithms=["ES256"], audience=TOKEN_URL,
                                issuer=CLIENT_ID, options={"require": ["exp", "iss", "sub", "aud"]})
        except jwt.InvalidTokenError:
            return 401, {"error": "invalid_client", "error_description": "assertion is not valid"}
        if claims["sub"] != CLIENT_ID or form["client_id"] != CLIENT_ID:
            return 401, {"error": "invalid_client", "error_description": "assertion is not valid"}
        return 200, {"access_token": self.token, "token_type": "bearer", "expires_in": self.expires_in}

    def _mcp_refusal(self, server, headers, body):
        if headers.get("authorization") != f"Bearer {self.token}":
            return 401, {"message": "Unauthorized", "http_status_code": 401}
        if server in self.server_refusals:
            return self.server_refusals[server]
        message = json.loads(body) if body else {}
        if message.get("method") != "tools/call":
            return None
        name = message["params"]["name"]
        arguments = message["params"].get("arguments") or {}
        self.tool_calls.append((server, name, arguments))
        about = arguments.get("conversation_id") or arguments.get("orderId")
        refusal = self.tool_refusals.get((server, name, about)) or self.tool_refusals.get((server, name, None))
        if refusal is None:
            return None
        status, answer = refusal
        if status == 200:
            return 200, {"jsonrpc": "2.0", "id": message["id"], "error": answer}
        return refusal

    def _llm(self, headers, body):
        request = json.loads(body)
        self.llm_calls.append(request)
        if headers.get("authorization") != f"Bearer {self.token}":
            return 401, {"message": "Unauthorized", "http_status_code": 401}
        content = request["messages"][-1]["content"]
        found = re.search(r"CNV-\d+", content)
        conversation_id = found.group(0) if found else None
        refusal = self.llm_refusals.get(conversation_id) or self.llm_refusals.get(None)
        if refusal:
            return refusal
        if "refund" in content.lower():
            answer = {"action": "hand_over", "reply": "", "reason": f"Refund asked in {conversation_id}."}
        else:
            answer = {"action": "reply", "reply": f"Here is what you asked in {conversation_id}. Store assistant",
                      "reason": "Answered from the data given."}
        text = self.llm_answers.get(conversation_id) or f"```json\n{json.dumps(answer)}\n```"
        return 200, {"id": "chatcmpl-1", "object": "chat.completion", "model": request["model"],
                     "choices": [{"index": 0, "finish_reason": "stop",
                                  "message": {"role": "assistant", "content": text}}],
                     "usage": {"prompt_tokens": 600, "completion_tokens": 60, "total_tokens": 660}}
