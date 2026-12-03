"""The relay as the container runs it: `python server.py` on a real port with no Ollama behind it, then a SIGTERM."""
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

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOKEN = "relay-process-admin-token"


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def call(port, path, method="GET", body=None, headers=None):
    request = urllib.request.Request(f"http://127.0.0.1:{port}{path}", method=method, headers=headers or {},
                                     data=json.dumps(body).encode() if body is not None else None)
    try:
        with urllib.request.urlopen(request, timeout=5) as answer:
            return answer.status, json.loads(answer.read())
    except urllib.error.HTTPError as refusal:
        with refusal:
            return refusal.code, json.loads(refusal.read())


class Process(unittest.TestCase):
    def test_it_starts_without_ollama_serves_and_stops_cleanly_on_sigterm(self):
        port = free_port()
        process = subprocess.Popen([sys.executable, "server.py"], cwd=APP, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, text=True,
                                   env={**os.environ, "HTTP_PORT": str(port), "ADMIN_TOKEN": TOKEN,
                                        "OLLAMA_URL": f"http://127.0.0.1:{free_port()}", "OLLAMA_MODEL": "local-model"})
        try:
            self.wait_until_healthy(port, process)
            admin = {"X-Admin-Token": TOKEN, "Content-Type": "application/json"}
            self.assertEqual(call(port, "/admin/ollama/state", "POST", {"state": "down"}, admin)[1]["state"], "down")
            status, body = call(port, "/ollama/v1/chat/completions", "POST", {"model": "local-model"})
            self.assertEqual((status, body["error"]["type"]), (503, "server_error"))
            self.assertEqual(call(port, "/admin/ollama/state", headers={"X-Admin-Token": "nope"})[0], 403)
            self.assertEqual(call(port, "/ollama/v1/models", "POST", {}, {"Content-Type": "application/json"})[0], 503)
            # the on-prem model is loaded on demand only: an Ollama that is not there is said, the relay serves on
            status, body = call(port, "/admin/ollama/warm", "POST", {}, admin)
            self.assertEqual((status, body["error"]), (502, "unreachable"))
            process.send_signal(signal.SIGTERM)
            # uvicorn raises the signal again once it has shut down: exit code 0 only as PID 1, as in a container
            self.assertIn(process.wait(timeout=15), (0, -signal.SIGTERM))
        finally:
            if process.poll() is None:
                process.kill()
            output = process.stdout.read()
            process.stdout.close()
        self.assertIn("warm local-model -> unreachable (ConnectError)", output)
        self.assertIn("relay ollama down 503", output)
        self.assertIn("admin ollama -> down", output)
        self.assertIn("Application shutdown complete", output)
        for hidden in (TOKEN, "nope", "/ollama/v1", "HTTP Request"):
            self.assertNotIn(hidden, output)

    def wait_until_healthy(self, port, process, seconds=30):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise AssertionError(f"the relay exited with {process.returncode}: {process.stdout.read()}")
            try:
                self.assertEqual(call(port, "/health"), (200, {"status": "ok"}))
                return
            except OSError:
                time.sleep(0.2)
        raise AssertionError("the relay did not answer /health")


if __name__ == "__main__":
    unittest.main()
