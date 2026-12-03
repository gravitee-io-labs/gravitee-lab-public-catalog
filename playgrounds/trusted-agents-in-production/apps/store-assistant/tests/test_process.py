"""The agent as the container runs it: `python server.py` on a real port, then a real SIGTERM."""
import json
import os
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def get(port, path):
    with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=2) as answer:
        return answer.status, json.loads(answer.read())


class Process(unittest.TestCase):
    def test_it_serves_on_http_port_waits_for_its_settings_and_stops_on_sigterm(self):
        port = free_port()
        env = {key: value for key, value in os.environ.items() if key not in (
            "AM_TOKEN_URL", "AGENT_CLIENT_ID", "HELPDESK_MCP_URL", "CUSTOMER_SERVICE_MCP_URL", "LLM_URL", "ADMIN_TOKEN",
            "ALLOWED_HOSTS")}
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        key_file = os.path.join(folder.name, "agent-key.pem")
        # a key file but no token endpoint: the agent makes its key, waits and says what is missing, and never prints
        # the key
        process = subprocess.Popen([sys.executable, "server.py"], cwd=APP, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, text=True,
                                   env={**env, "HTTP_PORT": str(port), "AGENT_KEY_FILE": key_file})
        try:
            deadline = time.monotonic() + 30
            while True:
                try:
                    self.assertEqual(get(port, "/health"), (200, {"status": "ok"}))
                    break
                except OSError:
                    if process.poll() is not None or time.monotonic() > deadline:
                        raise
                    time.sleep(0.2)
            status = get(port, "/status")[1]
            self.assertEqual(status["missing_settings"], ["AM_TOKEN_URL", "AGENT_CLIENT_ID", "HELPDESK_MCP_URL",
                                                          "CUSTOMER_SERVICE_MCP_URL", "LLM_URL"])
            self.assertEqual(status["last_runs"][0]["outcome"], "not configured")
            process.send_signal(signal.SIGTERM)
            output, _ = process.communicate(timeout=15)
        finally:
            if process.poll() is None:
                process.kill()
                process.communicate()
        # uvicorn ends a clean shutdown by raising the signal it caught again: as PID 1 in a container that is exit
        # code 0, anywhere else the process ends "by SIGTERM"
        self.assertIn(process.returncode, (0, -signal.SIGTERM), output)
        self.assertIn("Application shutdown complete", output)
        self.assertIn("not configured, the agent waits: AM_TOKEN_URL", output)
        self.assertEqual(stat.S_IMODE(os.stat(key_file).st_mode), 0o600)
        with open(key_file, encoding="utf-8") as kept:
            body = kept.read().splitlines()[1]
        self.assertNotIn(body, output)
        self.assertNotIn("PRIVATE KEY", output)
