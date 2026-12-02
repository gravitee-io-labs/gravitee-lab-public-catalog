"""The relay between a client and a fake provider, both served by uvicorn on real local sockets: a stream must be seen
arriving chunk by chunk, which an in-memory transport cannot show, since it reads the whole answer first."""
import asyncio
import contextlib
import json
import logging
import os
import re
import socket
import unittest
from types import SimpleNamespace
from unittest import mock

import httpx
import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Route

import server as srv

TOKEN = "relay-test-admin-token"
KEY = "sk-ant-test-key-never-logged"
PROMPT = "Which of my lighthouse orders shipped?"
OUTAGE = {"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded (simulated outage)"}}

logging.getLogger("uvicorn").setLevel(logging.WARNING)
logging.getLogger("relay").setLevel(logging.ERROR)  # the tests that read it set its level


class Quiet(uvicorn.Server):
    """A server inside the test's own loop: the signals stay the test runner's."""

    def capture_signals(self):
        return contextlib.nullcontext()


def bound():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    return sock


def closed_port():
    with bound() as sock:
        return sock.getsockname()[1]


class Fake:
    """A provider that writes down what reached it and answers what the test needs."""

    def __init__(self):
        self.calls = []
        self.gate = asyncio.Event()

    async def echo(self, request: Request) -> Response:
        body = await request.body()
        self.calls.append({"method": request.method, "path": request.scope["raw_path"].decode(),
                           "query": request.url.query, "headers": dict(request.headers), "body": body})
        answer = JSONResponse({"echo": len(self.calls)}, status_code=201 if request.method == "POST" else 200,
                              headers={"x-provider": "fake", "request-id": "req_123"})
        answer.raw_headers += [(b"set-cookie", b"a=1"), (b"set-cookie", b"b=2")]
        return answer

    async def stream(self, request: Request) -> Response:
        await request.body()
        self.calls.append({"method": request.method, "path": "/v1/stream"})

        async def events():
            yield b"event: message_start\ndata: {}\n\n"
            # the second event waits for the test: it is sent only once the first has reached the client
            await self.gate.wait()
            yield b"event: message_stop\ndata: {}\n\n"
        return StreamingResponse(events(), media_type="text/event-stream")

    def app(self):
        return Starlette(routes=[Route("/v1/stream", self.stream, methods=["POST"]),
                                 Route("/{path:path}", self.echo, methods=srv.METHODS)])


@contextlib.asynccontextmanager
async def serving(app):
    sock = bound()
    server = Quiet(uvicorn.Config(app, log_level="warning", access_log=False, lifespan="on"))
    task = asyncio.create_task(server.serve(sockets=[sock]))
    try:
        while not server.started:
            if task.done():
                task.result()
            await asyncio.sleep(0.01)
        yield f"http://127.0.0.1:{sock.getsockname()[1]}"
    finally:
        server.should_exit = True
        await task
        sock.close()


class Relay(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.stack = contextlib.AsyncExitStack()
        self.stack.enter_context(mock.patch.dict(os.environ, {"ADMIN_TOKEN": TOKEN}))
        self.fake = Fake()
        upstream = await self.stack.enter_async_context(serving(self.fake.app()))
        offline = f"http://127.0.0.1:{closed_port()}"
        self.app = srv.create_app({"anthropic": upstream, "ollama": upstream, "offline": offline}, ollama_model="")
        relay = await self.stack.enter_async_context(serving(self.app))
        self.http = await self.stack.enter_async_context(httpx.AsyncClient(base_url=relay, timeout=10))

    async def asyncTearDown(self):
        await self.stack.aclose()

    async def admin(self, provider, state=None, token=TOKEN):
        headers = {"X-Admin-Token": token} if token is not None else {}
        if state is None:
            return await self.http.get(f"/admin/{provider}/state", headers=headers)
        return await self.http.post(f"/admin/{provider}/state", headers=headers, json={"state": state})

    async def logged(self, records, pattern):
        """The relay's line for a stream comes when the stream is closed on its side: wait a moment for it."""
        for _ in range(100):
            if any(re.fullmatch(pattern, line) for line in self.relay_lines(records)):
                return
            await asyncio.sleep(0.01)
        self.fail(f"no log line matches {pattern!r}: {self.lines}")

    @contextlib.contextmanager
    def capture(self):
        """Every record of every logger while it runs, at every level: httpx's and httpcore's debug lines too."""
        records = []
        handler = logging.Handler(logging.DEBUG)
        handler.emit = records.append
        root, relay = logging.getLogger(), logging.getLogger("relay")
        levels = root.level, relay.level
        root.addHandler(handler)
        root.setLevel(logging.DEBUG)
        relay.setLevel(logging.DEBUG)
        self.lines = []
        try:
            yield records
        finally:
            root.removeHandler(handler)
            root.setLevel(levels[0])
            relay.setLevel(levels[1])

    def relay_lines(self, records):
        self.lines[:] = [record.getMessage() for record in records if record.name == "relay"]
        return self.lines

    async def test_a_call_goes_on_as_it_came_and_its_answer_comes_back_as_it_was(self):
        body = json.dumps({"model": "claude", "messages": [{"role": "user", "content": PROMPT}]}).encode()
        # the test's own client sends none of the headers httpx adds by default: the relay must not add them either
        for added in ("accept", "accept-encoding", "user-agent"):
            del self.http.headers[added]
        answer = await self.http.post("/anthropic/v1/messages?beta=true&x=a%26b", content=body, headers={
            "x-api-key": KEY, "anthropic-version": "2023-06-01", "content-type": "application/json",
            "proxy-authorization": "Basic cHJveHk6cHJveHk=", "connection": "keep-alive, x-for-this-hop",
            "x-for-this-hop": "1", "te": "trailers"})
        self.assertEqual(answer.status_code, 201)
        self.assertEqual(answer.json(), {"echo": 1})
        self.assertEqual(answer.headers["content-length"], str(len(answer.content)))
        self.assertEqual(answer.headers["x-provider"], "fake")
        self.assertEqual(answer.headers["request-id"], "req_123")
        self.assertEqual(answer.headers.get_list("set-cookie"), ["a=1", "b=2"])
        [seen] = self.fake.calls
        self.assertEqual((seen["method"], seen["path"], seen["query"], seen["body"]),
                         ("POST", "/v1/messages", "beta=true&x=a%26b", body))
        self.assertEqual(seen["headers"]["x-api-key"], KEY)
        self.assertEqual(seen["headers"]["anthropic-version"], "2023-06-01")
        self.assertEqual(seen["headers"]["content-length"], str(len(body)))
        self.assertEqual(seen["headers"]["host"], self.fake_host())
        for hop in ("proxy-authorization", "x-for-this-hop", "te", "accept", "accept-encoding", "user-agent"):
            self.assertNotIn(hop, seen["headers"])

    def fake_host(self):
        return httpx.URL(self.app.state.providers["anthropic"].url).netloc.decode()

    async def test_every_method_path_and_provider_reaches_its_own_upstream(self):
        for method, path, upstream in (("GET", "/ollama/v1/models", "/v1/models"),
                                       ("GET", "/ollama/v1/a%2Fb", "/v1/a%2Fb"),
                                       ("DELETE", "/anthropic/v1/files/file_1", "/v1/files/file_1"),
                                       ("HEAD", "/anthropic/v1/models", "/v1/models"),
                                       ("GET", "/anthropic", "/")):
            with self.subTest(path=path):
                answer = await self.http.request(method, path)
                self.assertEqual(answer.status_code, 200)
                self.assertEqual((self.fake.calls[-1]["method"], self.fake.calls[-1]["path"]), (method, upstream))
                self.assertEqual(self.fake.calls[-1]["body"], b"")

    async def test_a_call_to_ollama_asks_it_to_keep_the_model_loaded(self):
        for sent, upstream in (({"model": "m", "messages": []}, {"model": "m", "messages": [], "keep_alive": "2h"}),
                               ({"model": "m", "keep_alive": -1}, {"model": "m", "keep_alive": -1})):
            with self.subTest(sent=sent):
                answer = await self.http.post("/ollama/v1/chat/completions", json=sent)
                self.assertEqual(answer.status_code, 201)
                self.assertEqual(json.loads(self.fake.calls[-1]["body"]), upstream)
                seen = self.fake.calls[-1]
                self.assertEqual(seen["headers"]["content-length"], str(len(seen["body"])))
        for raw in (b"not json", b"[1, 2]"):
            with self.subTest(raw=raw):
                await self.http.post("/ollama/v1/chat/completions", content=raw)
                self.assertEqual(self.fake.calls[-1]["body"], raw)
        await self.http.post("/anthropic/v1/messages", json={"model": "claude"})
        self.assertEqual(json.loads(self.fake.calls[-1]["body"]), {"model": "claude"})

    async def test_a_stream_comes_back_chunk_by_chunk(self):
        async with self.http.stream("POST", "/anthropic/v1/stream", json={"stream": True}) as answer:
            self.assertEqual(answer.status_code, 200)
            self.assertTrue(answer.headers["content-type"].startswith("text/event-stream"))
            chunks = answer.aiter_raw()
            # had the relay waited for the whole answer, this would wait for ever: the provider holds the rest back
            first = await asyncio.wait_for(chunks.__anext__(), timeout=5)
            self.assertEqual(first, b"event: message_start\ndata: {}\n\n")
            self.fake.gate.set()
            rest = b"".join([chunk async for chunk in chunks])
        self.assertEqual(rest, b"event: message_stop\ndata: {}\n\n")

    async def test_no_path_takes_a_call_to_another_host(self):
        # an encoded slash or letter in the provider's segment: joined as text to the base, `%2F@host` would have
        # made the rest of the URL a user name and sent the key to that host
        elsewhere = Fake()
        async with serving(elsewhere.app()) as other:
            netloc = httpx.URL(other).netloc.decode()
            for path, status in ((f"/anthropic%2F@{netloc}/v1/messages", 404),
                                 (f"/%61nthropic/@{netloc}/v1/messages", 404),
                                 (f"/anthropic/%2F@{netloc}/v1/messages", 201)):
                with self.subTest(path=path):
                    answer = await self.http.post(path, json={}, headers={"x-api-key": KEY})
                    self.assertEqual(answer.status_code, status)
        self.assertEqual(elsewhere.calls, [])
        # the one that is relayed stays on the provider, its path as it came
        self.assertEqual([call["path"] for call in self.fake.calls], [f"/%2F@{netloc}/v1/messages"])

    async def test_a_client_that_leaves_mid_stream_ends_the_call_at_once(self):
        with self.capture() as records:
            async with self.http.stream("POST", "/anthropic/v1/stream", json={"stream": True}) as answer:
                await asyncio.wait_for(answer.aiter_raw().__anext__(), timeout=5)
            # the provider still holds its second event: only the client leaving can have ended the call
            await self.logged(records, r"anthropic 200 \d+\.\ds \(client left\)")
        self.fake.gate.set()

    async def test_anthropic_down_answers_529_overloaded_at_once_and_nothing_reaches_it(self):
        self.assertEqual((await self.admin("anthropic", "down")).json()["state"], "down")
        with self.capture() as records:
            answer = await self.http.post("/anthropic/v1/messages", json={"messages": []}, headers={"x-api-key": KEY})
            await self.logged(records, r"anthropic down 529")
        self.assertEqual(answer.status_code, 529)
        self.assertEqual(answer.json(), OUTAGE)
        self.assertEqual(self.fake.calls, [])
        # the other provider is still up
        self.assertEqual((await self.http.get("/ollama/v1/models")).status_code, 200)
        state = (await self.admin("anthropic")).json()
        self.assertEqual((state["state"], state["calls"]), ("down", 1))
        self.assertRegex(state["since"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        # back up: the count starts again, and the calls reach the provider
        self.assertEqual((await self.admin("anthropic", "up")).json()["calls"], 0)
        self.assertEqual((await self.http.post("/anthropic/v1/messages", json={})).status_code, 201)
        self.assertEqual((await self.admin("anthropic")).json()["calls"], 1)

    async def test_setting_the_same_state_again_keeps_its_start_and_its_count(self):
        await self.http.get("/ollama/v1/models")
        before = (await self.admin("ollama")).json()
        self.assertEqual(before["calls"], 1)
        self.assertEqual((await self.admin("ollama", "up")).json(), before)

    async def test_the_admin_routes_need_the_token(self):
        for token in (None, "", "wrong-token"):
            with self.subTest(token=token):
                self.assertEqual((await self.admin("anthropic", token=token)).status_code, 403)
                self.assertEqual((await self.admin("anthropic", "down", token=token)).status_code, 403)
        self.assertEqual(self.app.state.providers["anthropic"].state, "up")
        with mock.patch.dict(os.environ):
            os.environ.pop("ADMIN_TOKEN")
            self.assertEqual((await self.admin("anthropic")).status_code, 403)
        answer = await self.admin("anthropic")
        self.assertEqual(answer.status_code, 200)
        self.assertEqual(set(answer.json()), {"state", "since", "calls"})
        self.assertEqual((await self.admin("openai")).status_code, 404)
        for body in ({"state": "sideways"}, {}, ["down"], "down"):
            with self.subTest(body=body):
                answer = await self.http.post("/admin/anthropic/state", json=body, headers={"X-Admin-Token": TOKEN})
                self.assertEqual(answer.status_code, 422)
        answer = await self.http.post("/admin/anthropic/state", content=b"down", headers={"X-Admin-Token": TOKEN})
        self.assertEqual(answer.status_code, 422)

    async def test_a_provider_that_cannot_be_reached_is_a_502(self):
        answer = await self.http.post("/offline/v1/messages", json={})
        self.assertEqual(answer.status_code, 502)
        self.assertEqual(answer.json()["error"]["type"], "api_error")

    async def test_the_log_says_provider_status_and_time_never_a_key_or_a_prompt(self):
        refused = "wrong-admin-token-value"
        with self.capture() as records:
            await self.http.post("/anthropic/v1/messages?beta=true", json={"messages": [{"content": PROMPT}]},
                                 headers={"x-api-key": KEY, "authorization": f"Bearer {KEY}"})
            async with self.http.stream("POST", "/anthropic/v1/stream", json={"content": PROMPT},
                                        headers={"x-api-key": KEY}) as answer:
                self.fake.gate.set()
                await answer.aread()
            await self.admin("ollama", "down", token=refused)
            await self.logged(records, r"anthropic 200 \d+\.\ds")
        self.assertTrue(any(re.fullmatch(r"anthropic 201 \d+\.\ds", line) for line in self.lines), self.lines)
        everything = "\n".join(str(record.getMessage()) for record in records)
        for secret in (KEY, PROMPT, "lighthouse", refused, TOKEN):
            self.assertNotIn(secret, everything)


class Warm(unittest.IsolatedAsyncioTestCase):
    """The on-prem model loaded on demand, from the demo terminal: the relay warms nothing at start, when the model
    would be unloaded again long before a lesson needs it."""

    async def relay(self, url, model="local-model"):
        app = srv.create_app({"anthropic": url, "ollama": url}, ollama_model=model)
        return serving(app)

    async def test_it_asks_ollama_to_load_the_model_and_keep_it(self):
        fake = Fake()
        with mock.patch.dict(os.environ, {"ADMIN_TOKEN": TOKEN}):
            async with serving(fake.app()) as url, await self.relay(url) as relay, \
                    httpx.AsyncClient(base_url=relay) as http:
                self.assertEqual(fake.calls, [])  # nothing at start
                answer = await http.post("/admin/ollama/warm", headers={"X-Admin-Token": TOKEN})
        self.assertEqual(answer.status_code, 200)
        self.assertEqual((answer.json()["model"], answer.json()["kept_for"]), ("local-model", "2h"))
        self.assertIsInstance(answer.json()["seconds"], float)
        [call] = fake.calls
        self.assertEqual((call["method"], call["path"]), ("POST", "/api/generate"))
        self.assertEqual(json.loads(call["body"]), {"model": "local-model", "keep_alive": "2h"})

    async def test_it_needs_the_token_a_model_and_an_ollama_that_answers(self):
        fake = Fake()
        with mock.patch.dict(os.environ, {"ADMIN_TOKEN": TOKEN}):
            async with serving(fake.app()) as url:
                async with await self.relay(url) as relay, httpx.AsyncClient(base_url=relay) as http:
                    for token in (None, "wrong-token"):
                        headers = {"X-Admin-Token": token} if token else {}
                        self.assertEqual((await http.post("/admin/ollama/warm", headers=headers)).status_code, 403)
                async with await self.relay(url, model="") as relay, httpx.AsyncClient(base_url=relay) as http:
                    answer = await http.post("/admin/ollama/warm", headers={"X-Admin-Token": TOKEN})
                    self.assertEqual((answer.status_code, answer.json()["message"]),
                                     (409, "OLLAMA_MODEL is not set on the relay."))
            self.assertEqual(fake.calls, [])
            offline = f"http://127.0.0.1:{closed_port()}"
            async with await self.relay(offline) as relay, httpx.AsyncClient(base_url=relay) as http:
                answer = await http.post("/admin/ollama/warm", headers={"X-Admin-Token": TOKEN})
                self.assertEqual((answer.status_code, answer.json()["message"]),
                                 (502, f"Ollama cannot be reached at {offline}."))

    async def test_a_model_ollama_does_not_have_says_so(self):
        async def missing(request: Request) -> Response:
            return JSONResponse({"error": "model 'local-model' not found"}, status_code=404)
        ollama = Starlette(routes=[Route("/api/generate", missing, methods=["POST"])])
        with mock.patch.dict(os.environ, {"ADMIN_TOKEN": TOKEN}):
            async with serving(ollama) as url, await self.relay(url) as relay, \
                    httpx.AsyncClient(base_url=relay) as http:
                answer = await http.post("/admin/ollama/warm", headers={"X-Admin-Token": TOKEN})
        self.assertEqual((answer.status_code, answer.json()["message"]),
                         (502, "Ollama answered 404 for local-model: model 'local-model' not found"))


class Headers(unittest.TestCase):
    def test_hop_by_hop_headers_and_those_connection_names_stop_here(self):
        pairs = [("Connection", "close, X-Hop"), ("X-Hop", "1"), ("Keep-Alive", "5"), ("Transfer-Encoding", "chunked"),
                 ("Upgrade", "h2c"), ("Trailer", "x"), ("Proxy-Connection", "keep-alive"), ("X-Api-Key", "k"),
                 ("Set-Cookie", "a=1"), ("Set-Cookie", "b=2")]
        self.assertEqual(srv.kept(pairs), [("X-Api-Key", "k"), ("Set-Cookie", "a=1"), ("Set-Cookie", "b=2")])

    def test_the_headers_a_web_page_adds_do_not_reach_the_provider(self):
        request = SimpleNamespace(headers=SimpleNamespace(items=lambda: [
            ("Host", "relay"), ("Origin", "http://localhost:3090"), ("Referer", "http://localhost:3090/"),
            ("X-Api-Key", "k"), ("Content-Type", "application/json")]))
        self.assertEqual(srv.request_headers(request), [("X-Api-Key", "k"), ("Content-Type", "application/json")])


if __name__ == "__main__":
    unittest.main()
