"""The page and the routes, through the real ASGI app, with the store played by a mock transport."""
import base64
import hashlib
import json
import logging
import re
import unittest

import httpx2

import server

logging.getLogger("helpdesk").setLevel(logging.ERROR)  # a store that does not answer warns; the tests check the answer

TOKEN = "admin-token-for-tests"
HOSTS = "tap-helpdesk,localhost,127.0.0.1,[::1]"
PAGE = "http://localhost:3078"
LISTED = {"count": 1, "started_at": "2026-11-29T22:00:00Z",
          "visitor": {"customer_id": "CUS-111", "customer_name": "Ryan Cole"},
          "conversations": [{"conversation_id": "CNV-1009", "customer_name": "Ryan Cole", "status": "open",
                             "messages": [{"from": "customer", "text": "Do you ship to Canada?",
                                           "at": "2026-11-29T22:01:00Z"}]}]}


class FakeStore:
    """The store's admin routes: what it was asked, and the answer it is told to give."""

    def __init__(self):
        self.asked, self.status, self.down = [], None, False

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        body = json.loads(request.content) if request.content else None
        self.asked.append((request.method, request.url.path, request.headers.get("x-admin-token"), body))
        if self.down:
            raise httpx2.ConnectError("connection refused", request=request)
        if request.method == "POST":
            return httpx2.Response(self.status or 201, json={"conversation_id": "CNV-1010", "text": body["text"]})
        return httpx2.Response(self.status or 200, json=LISTED)


class Routes(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.store = FakeStore()
        app = server.create_app("http://tap-store:8000", TOKEN, HOSTS, transport=httpx2.MockTransport(self.store))
        self.http = httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url=PAGE)

    async def asyncTearDown(self):
        await self.http.aclose()

    async def write(self, body, **headers):
        return await self.http.post("/conversations", content=body if isinstance(body, str) else json.dumps(body),
                                    headers={"Content-Type": "application/json", "Origin": PAGE, **headers})

    async def test_the_page_is_framed_only_by_the_lab_ui_and_runs_only_its_own_code(self):
        answer = await self.http.get("/")
        self.assertEqual(answer.status_code, 200)
        policy = answer.headers["content-security-policy"]
        self.assertIn("frame-ancestors http://localhost:9000 http://127.0.0.1:9000", policy)
        self.assertNotIn("x-frame-options", answer.headers)
        for tag in ("script", "style"):
            body = re.search(rf"<{tag}>(.*?)</{tag}>", answer.text, re.S).group(1)
            digest = base64.b64encode(hashlib.sha256(body.encode()).digest()).decode()
            self.assertIn(f"{tag}-src 'sha256-{digest}';", policy)
        for part in ("font-src 'self';", "connect-src 'self';", "form-action 'none';", "default-src 'none';"):
            self.assertIn(part, policy)
        self.assertNotIn("unsafe-inline", policy)
        # no external asset, no inline handler or style the policy would block, no token
        self.assertIsNone(re.search(r"""(src|href|url)\(?=?["']?https?:""", answer.text))
        self.assertIsNone(re.search(r"""\son[a-z]+=|\sstyle=""", answer.text))
        self.assertNotIn(TOKEN, answer.text)

    async def test_its_font_is_its_own(self):
        answer = await self.http.get("/fonts/manrope-latin.woff2")
        self.assertEqual((answer.status_code, answer.headers["content-type"]), (200, "font/woff2"))
        self.assertTrue(answer.content.startswith(b"wOF2"))

    async def test_the_conversations_are_the_store_s_read_with_the_admin_token(self):
        answer = await self.http.get("/conversations")
        self.assertEqual((answer.status_code, answer.json()), (200, LISTED))
        self.assertEqual(answer.headers["cache-control"], "no-store")
        self.assertEqual(self.store.asked, [("GET", "/admin/conversations", TOKEN, None)])

    async def test_a_message_goes_to_the_store_with_its_text_only(self):
        """Whatever else the body says, the store is sent the text: the store decides who writes, and from which
        order."""
        answer = await self.write({"text": "Do you ship to Canada?", "customer_id": "CUS-101", "order_id": "ORD-5001"})
        self.assertEqual((answer.status_code, answer.json()["conversation_id"]), (201, "CNV-1010"))
        self.assertEqual(self.store.asked,
                         [("POST", "/admin/conversations", TOKEN, {"text": "Do you ship to Canada?"})])
        for body in (["x"], "not json"):
            with self.subTest(body=body):
                await self.write(body)
                self.assertEqual(self.store.asked[-1][3], {"text": None})

    async def test_the_store_s_refusal_of_a_message_is_passed_on(self):
        self.store.status = 422
        self.assertEqual((await self.write({"text": ""})).status_code, 422)

    async def test_only_the_page_s_own_json_reaches_the_store(self):
        """A form or a script of another site sends no JSON without asking first, and says where it comes from."""
        cases = [({"Content-Type": "text/plain"}, 415), ({"Content-Type": "application/x-www-form-urlencoded"}, 415),
                 ({"Content-Type": "multipart/form-data; boundary=x"}, 415),
                 ({"Origin": "http://attacker.test"}, 403), ({"Origin": "http://localhost:9000"}, 403),
                 ({"Origin": "null"}, 403)]
        for headers, status in cases:
            with self.subTest(headers=headers):
                answer = await self.write({"text": "Hello"}, **headers)
                self.assertEqual(answer.status_code, status)
                self.assertEqual(list(answer.json()), ["message"])
        self.assertEqual(self.store.asked, [])
        # no Origin at all, as curl sends it, is a call from this machine
        answer = await self.http.post("/conversations", json={"text": "Hello"})
        self.assertEqual(answer.status_code, 201)

    async def test_a_store_that_does_not_answer_or_refuses_the_token_is_a_502(self):
        for down, status in ((True, None), (False, 403)):
            with self.subTest(down=down, status=status):
                self.store.down, self.store.status = down, status
                for answer in (await self.http.get("/conversations"), await self.write({"text": "Hello"})):
                    self.assertEqual(answer.status_code, 502)
                    self.assertEqual(list(answer.json()), ["message"])

    async def test_every_route_but_health_checks_the_host(self):
        for method, path in (("GET", "/"), ("GET", "/conversations"), ("POST", "/conversations"),
                             ("GET", "/fonts/manrope-latin.woff2")):
            with self.subTest(path=path):
                answer = await self.http.request(method, path, headers={"Host": "attacker.test"})
                self.assertEqual(answer.status_code, 421)
        self.assertEqual(self.store.asked, [])
        self.assertEqual((await self.http.get("/health", headers={"Host": "attacker.test"})).json(), {"status": "ok"})
        answer = await self.http.get("/conversations", headers={"Host": "tap-helpdesk:8000"})
        self.assertEqual(answer.status_code, 200)

    async def test_the_methods_of_the_routes(self):
        for method, path in (("DELETE", "/conversations"), ("POST", "/"), ("PUT", "/conversations")):
            with self.subTest(method=method, path=path):
                self.assertEqual((await self.http.request(method, path)).status_code, 405)

    def test_host_names(self):
        for netloc, name in (("localhost:3078", "localhost"), ("[::1]:3078", "[::1]"), ("[::1]", "[::1]"),
                             ("Tap-Helpdesk", "tap-helpdesk")):
            with self.subTest(netloc=netloc):
                self.assertEqual(server.host_name(netloc), name)
        self.assertEqual(server.allowed_names(""), {"localhost", "127.0.0.1", "[::1]"})


if __name__ == "__main__":
    unittest.main()
