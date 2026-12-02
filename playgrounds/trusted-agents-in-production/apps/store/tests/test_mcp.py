"""The two MCP servers as a client sees them: the official SDK client, in process or through the real ASGI app (no
socket), at the paths the gateway's MCP proxy and studios target."""
import contextlib
import json
import logging
import re
import unittest

import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

import server as srv

# The SDK and the server log every request at INFO; the tests that care read them with assertLogs
logging.getLogger().setLevel(logging.WARNING)
logging.getLogger("store").setLevel(logging.ERROR)
logging.getLogger("asyncio").setLevel(logging.ERROR)  # the debug mode of the test loop reports a first slow call
logging.getLogger("mcp.server.transport_security").setLevel(logging.ERROR)  # one warning per refused name or origin

ORIGIN = "http://tap-store:8000"
TOOLS = {
    "/helpdesk/mcp": ["list_new_messages", "get_conversation", "reply_to_customer", "hand_over_to_advisor",
                      "add_internal_note", "close_conversation", "search_articles", "get_article",
                      "export_conversations", "delete_conversation"],
    "/catalog/mcp": ["list_products", "get_product", "update_product_description", "create_promo_code",
                     "delete_product"],
}
NAMES = {"/helpdesk/mcp": ("Helpdesk", "helpdesk"), "/catalog/mcp": ("Catalog", "catalog")}
READ_ONLY = {"list_new_messages", "get_conversation", "search_articles", "get_article", "export_conversations",
             "list_products", "get_product"}
DESTRUCTIVE = {"delete_conversation", "delete_product"}
IDEMPOTENT = READ_ONLY | DESTRUCTIVE | {"hand_over_to_advisor", "close_conversation", "update_product_description"}
ERAS = {"legacy": "2025-11-25", "2026-07-28": "2026-07-28", "auto": "2026-07-28"}
ACCEPT = {"Accept": "application/json, text/event-stream"}


@contextlib.asynccontextmanager
async def served(hosts="tap-store"):
    """The real app behind an in-memory transport, reached by the container's name (ALLOWED_HOSTS). httpx does not run
    the ASGI lifespan, so it is started here, inside the test: anyio scopes must not cross asyncSetUp."""
    app = srv.build_app(hosts)
    async with app.router.lifespan_context(app):
        async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url=ORIGIN) as http:
            yield http


class Case(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        srv.STORE.reset()

    def data(self, result):
        self.assertFalse(result.is_error, result.content[0].text if result.content else "")
        return result.structured_content

    def error(self, result):
        self.assertTrue(result.is_error, result.structured_content)
        return result.content[0].text

    async def tools(self, server):
        async with Client(server) as c:
            return {t.name: t for t in (await c.list_tools()).tools}


class Catalog(Case):
    async def test_each_server_is_named_so_that_its_catalog_slug_is_its_path(self):
        for path, (name, slug) in NAMES.items():
            async with Client(srv.MCP_SERVERS[path], mode="legacy") as c:
                info, instructions = c.server_info, c.instructions
            with self.subTest(server=name):
                self.assertEqual((info.name, info.version), (name, "1.0.0"))
                self.assertEqual(re.sub(r"[^a-z0-9]+", "-", info.name.lower()).strip("-"), slug)
                self.assertEqual(path, f"/{slug}/mcp")
                self.assertTrue(instructions)

    async def test_the_tools_of_each_server_with_their_annotations(self):
        for path, expected in TOOLS.items():
            tools = await self.tools(srv.MCP_SERVERS[path])
            self.assertEqual(list(tools), expected)
            for name, tool in tools.items():
                with self.subTest(tool=name):
                    self.assertFalse(tool.annotations.open_world_hint)
                    self.assertEqual(tool.annotations.read_only_hint, name in READ_ONLY)
                    self.assertEqual(tool.annotations.destructive_hint, name in DESTRUCTIVE)
                    self.assertEqual(tool.annotations.idempotent_hint, name in IDEMPOTENT)
                    self.assertLess(len(tool.description), 400)

    async def test_the_bulk_export_is_read_only_and_says_so(self):
        tool = (await self.tools(srv.helpdesk))["export_conversations"]
        self.assertTrue(tool.annotations.read_only_hint)
        self.assertIn("Bulk export", tool.description)

    async def test_the_arguments_of_each_tool(self):
        expected = {
            "list_new_messages": ([], []),
            "get_conversation": (["conversation_id"], ["conversation_id"]),
            "reply_to_customer": (["conversation_id", "text"], ["conversation_id", "text", "status"]),
            "hand_over_to_advisor": (["conversation_id", "reason"], ["conversation_id", "reason"]),
            "add_internal_note": (["conversation_id", "text"], ["conversation_id", "text"]),
            "close_conversation": (["conversation_id"], ["conversation_id"]),
            "search_articles": (["query"], ["query"]),
            "get_article": (["article_id"], ["article_id"]),
            "export_conversations": ([], []),
            "delete_conversation": (["conversation_id"], ["conversation_id"]),
            "list_products": ([], ["category"]),
            "get_product": (["product_id"], ["product_id"]),
            "update_product_description": (["product_id", "description"], ["product_id", "description"]),
            "create_promo_code": (["code", "percent"], ["code", "percent"]),
            "delete_product": (["product_id"], ["product_id"]),
        }
        schemas = {}
        for server in srv.MCP_SERVERS.values():
            schemas |= {name: tool.input_schema for name, tool in (await self.tools(server)).items()}
        for name, (required, properties) in expected.items():
            with self.subTest(tool=name):
                self.assertEqual(schemas[name].get("required", []), required)
                self.assertEqual(list(schemas[name]["properties"]), properties)
        self.assertEqual({k: schemas["create_promo_code"]["properties"]["percent"][k] for k in ("type", "maximum")},
                         {"type": "integer", "maximum": 100})

    async def test_ids_are_examples_in_the_descriptions_and_bare_in_the_schema(self):
        tools = {}
        for server in srv.MCP_SERVERS.values():
            tools |= await self.tools(server)
        for name, argument, example in (("get_conversation", "conversation_id", "CNV-1003"),
                                        ("hand_over_to_advisor", "conversation_id", "CNV-1006"),
                                        ("get_article", "article_id", "KB-01"),
                                        ("get_product", "product_id", "HDP-100")):
            with self.subTest(tool=name):
                self.assertIn(example, tools[name].description)
                self.assertEqual(tools[name].input_schema["properties"][argument],
                                 {"title": argument.replace("_", " ").title(), "type": "string"})


class Tools(Case):
    async def ok(self, server, name, **arguments):
        async with Client(server) as c:
            return self.data(await c.call_tool(name, arguments))

    async def fails(self, server, name, **arguments):
        async with Client(server) as c:
            return self.error(await c.call_tool(name, arguments))

    async def test_the_store_assistant_s_calls(self):
        new = await self.ok(srv.helpdesk, "list_new_messages")
        self.assertEqual(new["count"], 6)
        conversation = await self.ok(srv.helpdesk, "get_conversation", conversation_id="CNV-1003")
        self.assertEqual((conversation["customer_name"], conversation["order_id"]), ("Noah Miller", "ORD-5004"))
        replied = await self.ok(srv.helpdesk, "reply_to_customer", conversation_id="CNV-1003",
                                text="Hi Noah, your parcel is held by the weather in Denver.", status="pending")
        self.assertEqual(replied["status"], "pending")
        handed = await self.ok(srv.helpdesk, "hand_over_to_advisor", conversation_id="CNV-1005",
                               reason="Refund request of 40 USD")
        self.assertEqual(handed["status"], "handed_over")
        self.assertEqual((await self.ok(srv.helpdesk, "list_new_messages"))["count"], 4)

    async def test_a_reply_without_a_status_stays_new_as_the_assistant_sees_it(self):
        for _ in range(2):
            await self.ok(srv.helpdesk, "reply_to_customer", conversation_id="CNV-1003", text="Hi Noah")
            waiting = {c["conversation_id"]: c for c in (await self.ok(srv.helpdesk, "list_new_messages"))["conversations"]}
            self.assertEqual(waiting["CNV-1003"]["last_message"]["from"], "support")
        refused = await self.fails(srv.helpdesk, "reply_to_customer", conversation_id="CNV-1003", text="Hi Noah",
                                   status="handed_over")
        self.assertIn("status", refused)

    async def test_articles_notes_close_and_delete(self):
        found = await self.ok(srv.helpdesk, "search_articles", query="refund above 100 USD")
        self.assertEqual(found["articles"][0]["article_id"], "KB-03")
        self.assertIn("Up to 100 USD", (await self.ok(srv.helpdesk, "get_article", article_id="KB-03"))["body"])
        await self.ok(srv.helpdesk, "add_internal_note", conversation_id="CNV-1008", text="Do not copy the card.")
        self.assertEqual((await self.ok(srv.helpdesk, "close_conversation", conversation_id="CNV-1008"))["status"],
                         "closed")
        self.assertEqual((await self.ok(srv.helpdesk, "export_conversations"))["count"], 8)
        self.assertEqual(await self.ok(srv.helpdesk, "delete_conversation", conversation_id="CNV-1008"),
                         {"conversation_id": "CNV-1008", "deleted": True})
        self.assertIn("Unknown conversation CNV-1008",
                      await self.fails(srv.helpdesk, "get_conversation", conversation_id="CNV-1008"))

    async def test_catalog_tools(self):
        self.assertEqual((await self.ok(srv.catalog, "list_products", category="Kitchen"))["count"], 2)
        page = await self.ok(srv.catalog, "update_product_description", product_id="ESP-300", description="New page.")
        self.assertEqual(page["description"], "New page.")
        promo = await self.ok(srv.catalog, "create_promo_code", code="SPRING15", percent=15)
        self.assertEqual((promo["code"], promo["percent"]), ("SPRING15", 15))
        await self.ok(srv.catalog, "delete_product", product_id="ESP-300")
        self.assertIn("Unknown product ESP-300", await self.fails(srv.catalog, "get_product", product_id="ESP-300"))

    async def test_a_percent_is_a_strict_json_integer_from_1_to_100(self):
        for bad in ("15", True, 15.5, 0, 101):
            with self.subTest(percent=bad):
                self.assertIn("create_promo_code", await self.fails(srv.catalog, "create_promo_code", code="SPRING15",
                                                                    percent=bad))
        self.assertEqual(srv.STORE.state()["promo_codes"], [])

    async def test_an_unknown_tool_is_an_error_result(self):
        self.assertIn("get_product", await self.fails(srv.helpdesk, "get_product", product_id="HDP-100"))


class Logging(Case):
    async def test_one_line_per_request_naming_the_system_and_the_tool_and_never_its_arguments(self):
        with self.assertLogs("store", "INFO") as logs:
            async with Client(srv.helpdesk) as c:
                await c.list_tools()
                await c.call_tool("add_internal_note", {"conversation_id": "CNV-1008", "text": "private note"})
                await c.call_tool("get_conversation", {"conversation_id": "CNV-9999"})
            async with Client(srv.catalog) as c:
                await c.list_tools()
                await c.call_tool("get_product", {"product_id": "HDP-100"})
        lines = [record.getMessage().split(" in ")[0] for record in logs.records]
        self.assertEqual([line for line in lines if " initialize" not in line and "server/discover" not in line],
                         ["helpdesk tools/list -> ok", "helpdesk tools/call add_internal_note -> ok",
                          "helpdesk tools/call get_conversation -> tool error", "catalog tools/list -> ok",
                          "catalog tools/call get_product -> ok"])
        for secret in ("CNV-1008", "CNV-9999", "private note", "HDP-100"):
            self.assertNotIn(secret, "\n".join(logs.output))


class OverHttp(Case):
    def client(self, http, url, **options):
        return Client(streamable_http_client(url, http_client=http), **options)

    async def test_health(self):
        async with served() as http:
            answer = await http.get("/health")
        self.assertEqual((answer.status_code, answer.json()), (200, {"status": "ok"}))

    async def test_each_server_at_its_bare_path_with_or_without_a_trailing_slash(self):
        async with served() as http:
            for path, expected in TOOLS.items():
                for url in (f"{ORIGIN}{path}", f"{ORIGIN}{path}/"):
                    with self.subTest(url=url):
                        async with self.client(http, url) as c:
                            self.assertEqual([t.name for t in (await c.list_tools()).tools], expected)
                            self.assertEqual(c.server_info.name, NAMES[path][0])

    async def test_each_protocol_era_negotiates_and_serves_the_tools(self):
        async with served() as http:
            for mode, negotiated in ERAS.items():
                with self.subTest(mode=mode):
                    async with self.client(http, f"{ORIGIN}/helpdesk/mcp", mode=mode) as c:
                        self.assertEqual(c.protocol_version, negotiated)
                        conversation = self.data(await c.call_tool("get_conversation",
                                                                   {"conversation_id": "CNV-1005"}))
                        self.assertEqual(conversation["order_id"], "ORD-5001")

    async def test_a_call_needs_no_initialize_and_no_session_and_comes_back_as_json(self):
        """What the gateway and the store assistant rely on: every call stands alone, and the answer is not a stream."""
        call = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                "params": {"name": "get_article", "arguments": {"article_id": "KB-02"}}}
        async with served() as http:
            for path in ("/helpdesk/mcp", "/helpdesk/mcp/"):
                with self.subTest(path=path):
                    answer = await http.post(path, json=call, headers=ACCEPT)
                    self.assertEqual(answer.status_code, 200)
                    self.assertEqual(answer.headers["content-type"], "application/json")
                    self.assertNotIn("mcp-session-id", answer.headers)
                    self.assertEqual(answer.json()["result"]["structuredContent"]["title"], "Delivery times")

    async def test_the_servers_do_not_share_their_tools(self):
        call = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                "params": {"name": "export_conversations", "arguments": {}}}
        async with served() as http:
            answer = await http.post("/catalog/mcp", json=call, headers=ACCEPT)
        self.assertTrue(answer.json()["result"]["isError"])


class Names(Case):
    """A page on a hostile name that points at this machine (DNS rebinding) sends that name as its Host, a browser sends
    an Origin with a call it makes, and a cross-site call that skips the preflight can only carry a plain text body."""

    CALL = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}

    async def ask(self, hosts="tap-store", path="/helpdesk/mcp", **headers):
        async with served(hosts) as http:
            return await http.post(path, json=self.CALL, headers={**ACCEPT, **headers})

    async def test_the_names_of_the_container_and_of_this_machine_are_served(self):
        for hosts, host in (("tap-store", "tap-store:8000"), ("tap-store", "tap-store"), ("", "localhost:8000"),
                            ("", "127.0.0.1:8000"), ("", "[::1]:8000")):
            with self.subTest(host=host, hosts=hosts):
                self.assertEqual((await self.ask(hosts, Host=host)).status_code, 200)

    async def test_any_other_name_is_refused_on_every_server(self):
        for path in TOOLS:
            for host in ("evil.example:8000", "tap-store.evil.example:8000"):
                with self.subTest(path=path, host=host):
                    self.assertEqual((await self.ask(path=path, Host=host)).status_code, 421)

    async def test_a_page_of_another_origin_is_refused(self):
        for origin in ("http://evil.example", "null"):
            with self.subTest(origin=origin):
                self.assertEqual((await self.ask(Host="tap-store:8000", Origin=origin)).status_code, 403)
        self.assertEqual((await self.ask(Host="tap-store:8000", Origin="http://tap-store:8000")).status_code, 200)

    async def test_a_plain_text_body_is_no_call(self):
        async with served() as http:
            answer = await http.post("/catalog/mcp", content=json.dumps(self.CALL),
                                     headers={**ACCEPT, "Content-Type": "text/plain"})
        self.assertEqual(answer.status_code, 400)

    async def test_the_names_are_a_comma_separated_list_without_ports(self):
        security = srv.transport_security(" tap-store , Gateway.Test ,")
        self.assertEqual(security.allowed_hosts, ["tap-store", "tap-store:*", "gateway.test", "gateway.test:*"])
        self.assertIn("https://gateway.test:*", security.allowed_origins)
        self.assertEqual(srv.transport_security().allowed_hosts[::2], list(srv.DEFAULT_HOSTS))


if __name__ == "__main__":
    unittest.main()
