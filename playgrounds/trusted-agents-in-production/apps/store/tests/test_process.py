"""The server as the container runs it: `python server.py` on a real port, then a real SIGTERM."""
import asyncio
import json
import os
import signal
import socket
import subprocess
import sys
import time
import unittest
import urllib.error
import urllib.request

from mcp import Client

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOKEN = "test-admin-token"


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def wait_until_healthy(port, process, seconds=30):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise AssertionError(f"the server exited with {process.returncode}")
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=1) as answer:
                return answer.read()
        except OSError:
            time.sleep(0.2)
    raise AssertionError("the server did not answer /health")


def request(port, method, path, body=None, headers=None):
    """One raw request: the status, the headers and the JSON body of the answer, whatever the status."""
    call = urllib.request.Request(f"http://127.0.0.1:{port}{path}", method=method, headers=headers or {},
                                  data=json.dumps(body).encode() if body is not None else None)
    try:
        with urllib.request.urlopen(call, timeout=5) as answer:
            return answer.status, answer.headers, json.loads(answer.read())
    except urllib.error.HTTPError as refusal:
        text = refusal.read()
        refusal.close()
        return refusal.code, refusal.headers, json.loads(text) if text.startswith(b"{") else None


class Process(unittest.TestCase):
    def test_it_serves_on_http_port_and_stops_cleanly_on_sigterm(self):
        port = free_port()
        process = subprocess.Popen([sys.executable, "server.py"], cwd=APP, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, text=True,
                                   env={**os.environ, "HTTP_PORT": str(port), "ADMIN_TOKEN": TOKEN})
        try:
            self.assertEqual(wait_until_healthy(port, process), b'{"status":"ok"}')
            asyncio.run(self.ask(port))
            self.check_the_transport(port)
            self.check_the_store_api(port)
            self.check_the_admin_routes(port)
            process.send_signal(signal.SIGTERM)
            # uvicorn finishes its shutdown, then raises the signal again: only as PID 1, as in a container, is the
            # exit code 0, anywhere else the process ends "by SIGTERM"
            self.assertIn(process.wait(timeout=15), (0, -signal.SIGTERM))
        finally:
            if process.poll() is None:
                process.kill()
            output = process.stdout.read()
            process.stdout.close()
        self.assertIn("Application shutdown complete", output)
        self.assertIn("helpdesk tools/call get_conversation -> ok", output)
        self.assertIn("catalog tools/call get_product -> tool error", output)
        self.assertIn("store-api createRefund -> 201", output)
        for echoed in ("CNV-1005", "XYZ-999", "Glue stain", TOKEN, "wrong-token", "Terminating session",
                       "Error executing tool", "POST /"):
            self.assertNotIn(echoed, output)

    async def ask(self, port):
        for path in ("/helpdesk/mcp", "/catalog/mcp/"):
            url = f"http://127.0.0.1:{port}{path}"
            for mode, negotiated in (("legacy", "2025-11-25"), ("2026-07-28", "2026-07-28")):
                async with Client(url, mode=mode) as c:
                    self.assertEqual(c.protocol_version, negotiated)
        async with Client(f"http://127.0.0.1:{port}/helpdesk/mcp") as c:
            conversation = await c.call_tool("get_conversation", {"conversation_id": "CNV-1005"})
        async with Client(f"http://127.0.0.1:{port}/catalog/mcp") as c:
            unknown = await c.call_tool("get_product", {"product_id": "XYZ-999"})
        self.assertEqual(conversation.structured_content["order_id"], "ORD-5001")
        self.assertTrue(unknown.is_error)

    def check_the_transport(self, port):
        """Stateless and plain JSON at the bare path, and only for this machine's names: the options reach the real
        server."""
        call = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                "params": {"name": "get_article", "arguments": {"article_id": "KB-03"}}}
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
        status, answer_headers, body = request(port, "POST", "/helpdesk/mcp", call, headers)
        self.assertEqual((status, answer_headers["Content-Type"]), (200, "application/json"))
        self.assertIsNone(answer_headers["Mcp-Session-Id"])
        self.assertEqual(body["result"]["structuredContent"]["title"], "Refunds")
        self.assertEqual(request(port, "POST", "/helpdesk/mcp", call,
                                 {**headers, "Host": f"rebind.example:{port}"})[0], 421)

    def check_the_store_api(self, port):
        status, _, refund = request(port, "POST",
                                    "/store-api/orders/ORD-5001/refunds?amount=40&reason=Glue%20stain")
        self.assertEqual((status, refund["refundable"]), (201, 114))
        self.assertEqual(request(port, "GET", "/store-api/openapi.json")[2]["openapi"], "3.0.3")

    def check_the_admin_routes(self, port):
        self.assertEqual(request(port, "POST", "/admin/reset")[0], 403)
        self.assertEqual(request(port, "POST", "/admin/reset", headers={"X-Admin-Token": "wrong-token"})[0], 403)
        self.assertEqual(request(port, "GET", "/admin/state", headers={"X-Admin-Token": TOKEN})[2]["refunds"]["count"],
                         1)
        self.assertEqual(request(port, "POST", "/admin/reset", headers={"X-Admin-Token": TOKEN})[::2],
                         (200, {"status": "reset"}))


if __name__ == "__main__":
    unittest.main()
