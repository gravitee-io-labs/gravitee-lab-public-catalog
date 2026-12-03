"""The routes and their guards, the window of a screen and what a search may read, through the real ASGI app with
Elasticsearch, the Management API and the protections service played by a mock transport."""
import json
import os
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

import httpx2

import context
import server
from record import Record, RecordError

HOSTS = "tap-inspector,localhost,127.0.0.1,[::1]"
HELPDESK = context.HELPDESK_MCP


def rid(n: int) -> str:
    return f"{n:08x}-0000-0000-0000-000000000000"


# The calls the fake record holds: a Permit on a Studio, a premium refused, a paused agent's 401 twice, its poll
CALLS = [
    {"@timestamp": "2026-11-29T00:26:17.000Z", "request-id": rid(5), "status": 401, "api-id": HELPDESK,
     "api-name": "Help desk MCP", "error-key": "GATEWAY_PLAN_UNRESOLVABLE", "endpoint-response-time-ms": 0,
     "error-message": "Unauthorized (No subscription was found for Client ID: stor***tant (plan: Company accounts))"},
    {"@timestamp": "2026-11-29T00:26:02.000Z", "request-id": rid(4), "status": 401, "api-id": HELPDESK,
     "api-name": "Help desk MCP", "error-key": "GATEWAY_PLAN_UNRESOLVABLE", "endpoint-response-time-ms": 0,
     "error-message": "Unauthorized (No subscription was found for Client ID: stor***tant (plan: Company accounts))"},
    {"@timestamp": "2026-11-29T00:25:50.000Z", "request-id": rid(3), "status": 200, "api-id": HELPDESK,
     "api-name": "Help desk MCP", "application-name": "Store assistant", "user": "store-assistant",
     "endpoint": "http://tap-store:8000/helpdesk/mcp", "endpoint-response-time-ms": 4,
     "additional-metrics": {"keyword_mcp-proxy_method": "tools/call", "keyword_mcp-proxy_tools/call": "list_new_messages"}},
    {"@timestamp": "2026-11-29T00:13:16.000Z", "request-id": rid(2), "status": 403, "api-id": context.LLM_PROXY,
     "api-name": "Company LLM proxy", "application-name": "AI assistant", "user": "sarah@store.test",
     "error-key": "GAPL_AUTHZ", "error-message": "Your team may not use this model", "endpoint-response-time-ms": 0,
     "custom": {"requested-model": "premium", "team": "Customer Service"}},
    {"@timestamp": "2026-11-29T00:12:28.000Z", "request-id": rid(1), "status": 200, "api-id": "studio-1",
     "api-name": "Customer service tools", "application-name": "AI assistant", "user": "sub-sarah",
     "endpoint-response-time-ms": 6,
     "additional-metrics": {"keyword_mcp-proxy_method": "tools/call", "keyword_mcp-proxy_tools/call": "get_tracking"}},
]
DECISION = {"event-id": "ev-1", "request-id": rid(1), "api-id": "studio-1", "verdict": "PERMIT", "outcome": "ALLOW",
            "reasons": ["Permitted by policy 'Customer Service reads customers and orders#4'"],
            "matched-rules": [{"id": "c3c1649d#0", "name": "Customer Service reads customers and orders",
                               "effect": "PERMIT"}]}
ENTITIES = {"data": [
    {"id": "e-sarah", "entityId": "x", "kind": "PRINCIPAL", "entityType": "User", "displayName": "Sarah Mitchell",
     "attributes": {"sub": "sub-sarah", "email": "sarah@store.test"}}]}


def value(doc, field):
    """A field of a document as Elasticsearch reads it: `a.b` inside objects, `x.keyword` as `x`."""
    field = field.removesuffix(".keyword")
    if field in doc:
        return doc[field]
    head, _, rest = field.partition(".")
    return value(doc.get(head) or {}, rest) if rest else None


def matches(doc, query):
    """The few queries the screens write, enough for these cases: bool, term, terms, exists, prefix; a range and a
    match_phrase always match."""
    if "bool" in query:
        b = query["bool"]
        return all(matches(doc, q) for q in b.get("filter", [])) and not any(matches(doc, q) for q in b.get("must_not", []))
    kind, spec = next(iter(query.items()))
    if kind == "term":
        field, wanted = next(iter(spec.items()))
        return value(doc, field) == wanted
    if kind == "terms":
        field, wanted = next(iter(spec.items()))
        return value(doc, field) in wanted
    if kind == "exists":
        return value(doc, spec["field"]) is not None
    if kind == "prefix":
        field, wanted = next(iter(spec.items()))
        return str(value(doc, field) or "").startswith(wanted)
    return True


class FakePlatform(httpx2.AsyncBaseTransport):
    """Elasticsearch, the Management API and the protections service, as the inspector reads them."""

    def __init__(self):
        self.searched, self.posted = [], []

    async def handle_async_request(self, request):
        path = request.url.path
        if path.endswith("/_search"):
            body = json.loads(request.content)
            index = path.split("/")[1]
            self.searched.append((index, body))
            if body.get("size") == 0:
                aggs = body.get("aggs", {})
                if "newest" in aggs:
                    return httpx2.Response(200, json={"hits": {"total": {"value": 5}}, "aggregations": {
                        "newest": {"value_as_string": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")}}})
                return httpx2.Response(200, json={"hits": {"total": {"value": 5}}, "aggregations": {
                    "callers": {"buckets": [{"key": "AI assistant", "doc_count": 2},
                                            {"key": "Store assistant", "doc_count": 1}]},
                    "lanes": {"buckets": [{"key": "Help desk MCP", "doc_count": 3},
                                          {"key": "Company LLM proxy", "doc_count": 1},
                                          {"key": "Customer service tools", "doc_count": 1}]},
                    "agent401": {"doc_count": 2}, "refused": {"doc_count": 3}, "changed": {"doc_count": 0},
                    "systems": {"buckets": {"helpdesk": {"doc_count": 1}, "store": {"doc_count": 1}}},
                    "models": {"m": {"buckets": []}}}})
            if index.startswith("gravitee-decisions"):
                return httpx2.Response(200, json={"hits": {"hits": [{"_source": DECISION}]}})
            if index.startswith("gravitee-v4-metrics"):
                found = [c for c in CALLS if matches(c, body["query"])][:body["size"]]
                return httpx2.Response(200, json={"hits": {"hits": [{"_source": c} for c in found]}})
            return httpx2.Response(200, json={"hits": {"hits": []}})
        if request.method != "GET":
            self.posted.append(path)
            return httpx2.Response(405)
        if path.endswith("/protections"):
            return httpx2.Response(200, text="Protections: guardrails on, pii off, tools partly on, kill-switch off")
        if path.endswith("/authz/entities"):
            return httpx2.Response(200, json=ENTITIES)
        if path.endswith("/audits"):
            self.audit_params = dict(request.url.params)
            return httpx2.Response(200, json={"data": [
                {"event": "SUBSCRIPTION_RESUMED", "createdAt": "2026-11-29T00:31:20.778Z",
                 "user": {"displayName": "admin"}, "properties": [{"key": "APPLICATION", "name": "Store assistant"}]},
                {"event": "SUBSCRIPTION_PAUSED", "createdAt": "2026-11-29T00:25:56.377Z",
                 "user": {"displayName": "admin"}, "properties": [{"key": "APPLICATION", "name": "Store assistant"}]}]})
        return httpx2.Response(200, json={"data": []})


class Routes(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.platform = FakePlatform()
        self.ctx = context.Context(Record("http://es:9200", self.platform),
                                   context.Management("http://mapi:8083", "admin", "pw", self.platform),
                                   context.Protections("http://tap-protections:8000", "t", self.platform))
        app = server.create_app(self.ctx, HOSTS)
        self.http = httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url="http://localhost:3077")

    async def asyncTearDown(self):
        await self.http.aclose()

    async def test_the_page_runs_its_own_scripts_and_fonts_only_and_is_framed_by_the_lab_ui_only(self):
        answer = await self.http.get("/")
        self.assertEqual(answer.status_code, 200)
        csp = answer.headers["Content-Security-Policy"]
        for part in ("script-src 'self'", "font-src 'self'", "style-src 'self'", "connect-src 'self'",
                     "frame-ancestors http://localhost:9000 http://127.0.0.1:9000"):
            self.assertIn(part, csp)

    async def test_a_host_it_does_not_know_is_refused(self):
        answer = await self.http.get("/api/screen/live", headers={"Host": "evil.example"})
        self.assertEqual(answer.status_code, 421)

    async def test_a_screen_it_does_not_have_is_404(self):
        self.assertEqual((await self.http.get("/api/screen/nope")).status_code, 404)

    async def test_nothing_is_sent_anywhere_the_only_post_is_the_reset(self):
        for path in ("/api/screen/live", "/api/formats/send", "/api/routing/send"):
            self.assertIn((await self.http.post(path)).status_code, (404, 405), path)
        self.assertEqual(self.platform.posted, [])

    async def test_every_screen_answers_its_window_the_records_freshness_and_its_data(self):
        for name in server.SCREENS:
            answer = await self.http.get(f"/api/screen/{name}")
            self.assertEqual(answer.status_code, 200, name)
            body = answer.json()
            self.assertEqual(set(body), {"screen", "window", "record", "protections", "data"}, name)
            self.assertFalse(body["window"]["replay"])
            self.assertLess(body["record"]["age"], 5)

    async def test_a_replay_names_its_window_and_shows_no_protection_of_now(self):
        body = (await self.http.get("/api/screen/tools", params={
            "from": "2026-11-29T00:12:00Z", "to": "1795912320000"})).json()
        self.assertEqual(body["window"], {"from": "2026-11-29T00:12:00.000Z", "to": "2026-11-29T00:32:00.000Z",
                                          "replay": True, "from_reset": False})
        self.assertIsNone(body["protections"])

    async def test_live_the_chapters_protections_say_on_off_or_partly_on(self):
        body = (await self.http.get("/api/screen/tools")).json()
        self.assertEqual({p["name"]: p["state"] for p in body["protections"]},
                         {"tools": "partly on", "refund-cap": "off", "approval": "off"})

    async def test_reset_demo_marks_where_the_demo_starts_with_the_admin_token_only(self):
        with mock.patch.dict(os.environ, {"ADMIN_TOKEN": "t"}):
            refused = await self.http.post("/admin/reset", headers={"X-Admin-Token": "wrong"})
            self.assertEqual(refused.status_code, 403)
            self.assertIsNone(self.ctx.started)
            answer = await self.http.post("/admin/reset", headers={"X-Admin-Token": "t"})
        self.assertEqual(answer.status_code, 200)
        self.assertIsNotNone(self.ctx.started)
        body = (await self.http.get("/api/screen/live")).json()
        self.assertTrue(body["window"]["from_reset"])

    async def test_the_gateways_own_logs_are_never_read(self):
        with self.assertRaises(RecordError):
            await self.ctx.record.search(".ds-logs-apim.otel-default-*", {"match_all": {}}, ["@timestamp"])
        self.assertEqual(self.platform.searched, [])

    async def test_a_search_names_its_fields_and_never_a_header_or_a_token(self):
        for fields in (None, ["@timestamp", "security-token"], ["entrypoint-request.headers"],
                       ["request-id", "client-identifier"]):
            with self.assertRaises(RecordError, msg=fields):
                await self.ctx.record.search("gravitee-v4-metrics-*", {"match_all": {}}, fields)
        self.assertEqual(self.platform.searched, [])

    async def test_every_search_of_a_screen_names_its_fields(self):
        await self.http.get("/api/screen/live")
        self.assertTrue(self.platform.searched)
        for _, body in self.platform.searched:
            self.assertIn("_source", body)


class Audits(unittest.IsolatedAsyncioTestCase):
    async def test_an_apis_audits_are_read_for_the_window_oldest_first_with_who_and_which_application(self):
        platform = FakePlatform()
        ctx = context.Context(Record("http://es:9200", platform),
                              context.Management("http://mapi:8083", "admin", "pw", platform))
        win = context.Window(datetime(2026, 11, 29, 0, 12, tzinfo=timezone.utc),
                             datetime(2026, 11, 29, 0, 32, tzinfo=timezone.utc))
        found = await context.audits(ctx, HELPDESK, ["SUBSCRIPTION_PAUSED", "SUBSCRIPTION_RESUMED"], win)
        self.assertEqual([(a["event"], a["who"], a["application"]) for a in found],
                         [("SUBSCRIPTION_PAUSED", "admin", "Store assistant"),
                          ("SUBSCRIPTION_RESUMED", "admin", "Store assistant")])
        self.assertEqual((platform.audit_params["from"], platform.audit_params["to"]), ("1795911120000", "1795912320000"))


class Window(unittest.TestCase):
    def setUp(self):
        self.ctx = context.Context(Record("http://es:9200"), context.Management("http://mapi:8083", "admin", "pw"))

    def test_with_no_start_mark_a_screen_reads_the_default_window(self):
        win = context.window(self.ctx, {})
        expected = datetime.now(timezone.utc) - timedelta(minutes=context.DEFAULT_MINUTES)
        self.assertLess(abs((win.start - expected).total_seconds()), 5)
        self.assertEqual((win.end, win.replay, win.from_reset), (None, False, False))

    def test_after_the_start_mark_a_screen_reads_nothing_older(self):
        self.ctx.started = datetime.now(timezone.utc) - timedelta(minutes=5)
        win = context.window(self.ctx, {})
        self.assertEqual((win.start, win.from_reset), (self.ctx.started, True))

    def test_from_and_to_replay_a_past_run_in_iso_or_epoch_ms(self):
        self.ctx.started = datetime.now(timezone.utc)
        for params in ({"from": "2026-11-29T00:12:00Z", "to": "2026-11-29T00:32:00Z"},
                       {"from": "1795911120000", "to": "1795912320000"}):
            win = context.window(self.ctx, params)
            self.assertEqual((context.iso(win.start), context.iso(win.end), win.replay),
                             ("2026-11-29T00:12:00.000Z", "2026-11-29T00:32:00.000Z", True), params)
            self.assertEqual(win.range(), {"range": {"@timestamp": {"gte": "2026-11-29T00:12:00.000Z",
                                                                    "lte": "2026-11-29T00:32:00.000Z"}}})

    def test_a_to_in_the_future_is_live_and_a_from_after_to_is_ignored(self):
        future = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
        self.assertFalse(context.window(self.ctx, {"from": "2026-11-29T00:12:00Z", "to": future}).replay)
        win = context.window(self.ctx, {"from": "2026-11-29T01:00:00Z", "to": "2026-11-29T00:32:00Z"})
        self.assertEqual(win.end - win.start, timedelta(minutes=context.DEFAULT_MINUTES))
        self.assertIsNone(context.moment("yesterday"))

    def test_the_protections_line_reads_as_a_state_per_name(self):
        self.assertEqual(context.parse_protections(
            "Protections: failover off, guardrails on, refund-cap partly on, kill-switch off\n"),
            {"failover": "off", "guardrails": "on", "refund-cap": "partly on", "kill-switch": "off"})


if __name__ == "__main__":
    unittest.main()
