"""The routes and the status page, through the real ASGI app with the agent's loop off."""
import base64
import contextlib
import hashlib
import logging
import os
import re
import unittest
from unittest import mock

import httpx2

import agent as assistant
import server
from tests.test_agent import settings

logging.getLogger("store-assistant").setLevel(logging.ERROR)  # a refused admin call warns; the tests check the answer

ADMIN = "admin-token-for-tests"
HOSTS = "tap-store-assistant,localhost,127.0.0.1,[::1]"


@contextlib.contextmanager
def admin_token(value):
    """ADMIN_TOKEN as the container would have it: set to value, or not set at all when value is None."""
    with mock.patch.dict(os.environ):
        os.environ.pop("ADMIN_TOKEN", None)
        if value is not None:
            os.environ["ADMIN_TOKEN"] = value
        yield


class Routes(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.agent = assistant.Agent(settings())
        app = server.create_app(self.agent, HOSTS, run_loop=False)
        self.http = httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url="http://localhost:3076")
        await self.http.__aenter__()

    async def asyncTearDown(self):
        await self.http.__aexit__(None, None, None)

    async def test_the_page_is_framed_only_by_the_lab_ui_and_runs_only_its_own_code(self):
        answer = await self.http.get("/")
        self.assertEqual(answer.status_code, 200)
        policy = answer.headers["content-security-policy"]
        self.assertIn("frame-ancestors http://localhost:9000 http://127.0.0.1:9000", policy)
        self.assertNotIn("x-frame-options", answer.headers)
        script = re.search(r"<script>(.*?)</script>", answer.text, re.S).group(1)
        digest = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
        self.assertIn(f"script-src 'sha256-{digest}';", policy)
        self.assertNotIn("unsafe-inline", policy)
        # no external asset, no inline handler the policy would block
        self.assertIsNone(re.search(r"""(src|href)=["']https?:""", answer.text))
        self.assertIsNone(re.search(r"""\son[a-z]+=|\sstyle=""", answer.text))

    async def test_the_page_shows_the_mode_and_switches_nothing(self):
        """The terminal is the one place the agent is switched: no button, no guide action, no route without a token."""
        page = (await self.http.get("/")).text
        self.assertNotIn("<button", page)
        self.assertNotIn("gravitee-lab:action", page)
        self.assertNotIn("/ui/mode", page)
        for path in ("/ui/mode", "/admin/mode"):
            with self.subTest(path=path):
                answer = await self.http.post(path, json={"mode": "paused"}, headers={"Origin": "http://localhost:3076"})
                self.assertIn(answer.status_code, (403, 404, 405))
        self.assertEqual(self.agent.mode, "normal")

    async def test_the_page_opens_gamma_in_its_tab(self):
        """Its links ask the Lab UI to open the address in the Gamma tab, the documented gravitee-lab:open."""
        page = (await self.http.get("/")).text
        self.assertIn('{ type: "gravitee-lab:open", url }', page)
        self.assertIn('["http://localhost:9000", "http://127.0.0.1:9000"]', page)
        for path in ("/aim/catalog/agents", "/aim/llm-proxy/${LLM_PROXY}/plans/${AGENTS_PLAN}/edit", "/aim/observe/logs?q=",
                     "/aim/observe/dashboards/mcp-overview"):
            self.assertIn(path, page)
        # the only ids it holds are the ones the seed fixes: the LLM proxy and its plan
        ids = set(re.findall(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", page))
        self.assertEqual(ids, {"00000000-0000-4000-8000-a9e000000001", "00000000-0000-4000-8000-a9e00000a002"})

    async def test_status(self):
        self.agent.record("message", "CNV-1001", "answered", 200, "Replied: Your order is on its way.")
        status = (await self.http.get("/status")).json()
        self.assertEqual((status["agent"], status["mode"], status["release"]),
                         ("store-assistant", "normal", {"version": "1.4.0", "marks_handled": True}))
        self.assertEqual(set(status["counters"]), {"runs", "messages_answered", "handed_over", "duplicate_replies",
                                                   "llm_calls", "tool_calls", "refusals"})
        self.assertEqual(set(status), {"agent", "mode", "release", "running", "interval_seconds", "model",
                                       "identity", "credential", "tools", "missing_settings", "counters", "last_runs",
                                       "last_work", "events"})
        self.assertEqual(set(status["tools"]), {"helpdesk", "tools"})
        self.assertEqual(set(status["events"][0]), {"at", "kind", "conversation", "outcome", "status", "message"})
        self.assertEqual(status["last_runs"], [])

    async def test_the_jwks_is_served_with_the_public_key_only(self):
        answer = await self.http.get("/.well-known/jwks.json", headers={"Host": "tap-store-assistant:8000"})
        self.assertEqual(answer.status_code, 200)
        self.assertEqual(answer.json(), self.agent.key.jwks())
        self.assertNotIn("d", answer.json()["keys"][0])

    async def test_the_page_says_only_what_the_agent_saw(self):
        """The tool count comes from its latest tools/list, and a refusal from the gateway's own status and message."""
        page = (await self.http.get("/")).text
        self.assertNotIn("no active subscription", page)
        self.assertIn("listing.listed.length", page)

    async def test_the_admin_route_needs_the_token(self):
        cases = [(None, ADMIN, 403), (ADMIN, None, 403), (ADMIN, "wrong", 403), (ADMIN, ADMIN, 200)]
        for configured, sent, expected in cases:
            with self.subTest(configured=configured, sent=sent), admin_token(configured):
                headers = {"X-Admin-Token": sent} if sent else {}
                answer = await self.http.post("/admin/mode", json={"mode": "paused"}, headers=headers)
                self.assertEqual(answer.status_code, expected)
        self.assertEqual(self.agent.mode, "paused")
        self.assertEqual(self.agent.status()["events"][0]["message"], "Mode set to paused from the demo terminal")

    async def test_the_release_route_needs_the_token_and_a_known_version(self):
        cases = [(None, ADMIN, {"version": "1.5.0"}, 403), (ADMIN, "wrong", {"version": "1.5.0"}, 403),
                 (ADMIN, ADMIN, {"version": "2.0.0"}, 422), (ADMIN, ADMIN, {}, 422), (ADMIN, ADMIN, ["1.5.0"], 422)]
        for configured, sent, body, expected in cases:
            with self.subTest(configured=configured, sent=sent, body=body), admin_token(configured):
                answer = await self.http.post("/admin/release", json=body, headers={"X-Admin-Token": sent})
                self.assertEqual(answer.status_code, expected)
        self.assertEqual(self.agent.release, "1.4.0")
        with admin_token(ADMIN):
            answer = await self.http.post("/admin/release", json={"version": "1.5.0"}, headers={"X-Admin-Token": ADMIN})
        self.assertEqual((answer.status_code, answer.json()),
                         (200, {"release": {"version": "1.5.0", "marks_handled": False}}))
        self.assertEqual(self.agent.status()["events"][0]["message"], "Release 1.5.0 deployed from the demo terminal")

    async def test_the_reset_route_needs_the_token_and_sets_the_agent_back(self):
        self.agent.set_mode("paused", "test")
        self.agent.set_release("1.5.0", "test")
        cases = [(None, ADMIN, 403), (ADMIN, None, 403), (ADMIN, "wrong", 403)]
        for configured, sent, expected in cases:
            with self.subTest(configured=configured, sent=sent), admin_token(configured):
                headers = {"X-Admin-Token": sent} if sent else {}
                self.assertEqual((await self.http.post("/admin/reset", headers=headers)).status_code, expected)
        self.assertEqual(self.agent.mode, "paused")
        with admin_token(ADMIN):
            answer = await self.http.post("/admin/reset", headers={"X-Admin-Token": ADMIN})
        self.assertEqual((answer.status_code, answer.json()),
                         (200, {"mode": "normal", "release": {"version": "1.4.0", "marks_handled": True},
                                "reset": True}))
        self.assertEqual(self.agent.status()["events"], [])

    async def test_a_mode_must_be_normal_or_paused(self):
        with admin_token(ADMIN):
            for body in ({"mode": "runaway"}, {}, ["paused"]):
                with self.subTest(body=body):
                    answer = await self.http.post("/admin/mode", json=body, headers={"X-Admin-Token": ADMIN})
                    self.assertEqual(answer.status_code, 422)
        self.assertEqual(self.agent.mode, "normal")

    async def test_every_route_but_health_checks_the_host(self):
        for path in ("/", "/status", "/.well-known/jwks.json"):
            with self.subTest(path=path):
                self.assertEqual((await self.http.get(path, headers={"Host": "attacker.test"})).status_code, 421)
        self.assertEqual((await self.http.get("/health", headers={"Host": "attacker.test"})).json(), {"status": "ok"})
        answer = await self.http.get("/status", headers={"Host": "tap-store-assistant:8000"})
        self.assertEqual(answer.status_code, 200)

    def test_host_names(self):
        for netloc, name in (("localhost:3076", "localhost"), ("[::1]:3075", "[::1]"), ("[::1]", "[::1]"),
                             ("Tap-Store-Assistant", "tap-store-assistant")):
            with self.subTest(netloc=netloc):
                self.assertEqual(server.host_name(netloc), name)
        self.assertEqual(server.allowed_names(""), {"localhost", "127.0.0.1", "[::1]"})
