"""The checks of studios.yaml: the step of a studio's flow that `protection NAME on|off` enables or disables, writes back
and deploys, and that `protection` reports, against a fake management API. Run with the seed's code on the path
(PYTHONPATH=/app in the tap-protections container)."""
import copy
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

import server
from lab_seeder.common import SeedError

STUDIO = {"product": "aim-proxies", "kind": "studio", "name": "Marketing tools", "id": "studio-1"}


def entity():
    """The studio's API as the management API v2 gives it once its authorization check is on."""
    return {"name": "Marketing tools", "deploymentState": "DEPLOYED", "flows": [
        {"name": "FGA Authorization", "enabled": True, "request": [
            {"name": "Call arguments", "policy": "policy-assign-attributes", "enabled": True},
            {"name": "Fine-Grained Authorization", "policy": "authz-pep", "enabled": True}]}]}


class FakeV2:
    def __init__(self, api):
        self.api, self.puts, self.deployments = api, [], []

    def get(self, path, what=None):
        return SimpleNamespace(json=lambda: copy.deepcopy(self.api))

    def put(self, path, json=None, what=None):
        self.puts.append(path)
        self.api = {**copy.deepcopy(json), "deploymentState": "NEED_REDEPLOY"}

    def post(self, path, json=None, what=None, idempotent=False):
        self.deployments.append(path)
        self.api["deploymentState"] = "DEPLOYED"


class Checks(unittest.TestCase):
    def setUp(self):
        self.v2 = FakeV2(entity())
        for patch in (mock.patch.object(server, "Gamma", lambda: SimpleNamespace(v2=self.v2)),
                      mock.patch.object(server, "created", lambda: [STUDIO]),
                      mock.patch.object(server.controls, "declared", lambda: []),
                      mock.patch.object(server, "MOVES", os.path.join(tempfile.gettempdir(), "no-such-aliases.yaml")),
                      mock.patch.object(server, "PAUSES", os.path.join(tempfile.gettempdir(), "no-such-pauses.yaml")),
                      mock.patch.object(server, "log", lambda *args: None),
                      mock.patch.dict(os.environ, {"SEED_WAIT_GATEWAY": "0"})):   # no gateway to wait for
            patch.start()
            self.addCleanup(patch.stop)
        self.protections = server.Protections()

    def test_all_leaves_the_pause_of_pauses_yaml_alone(self):
        with mock.patch.object(server, "PAUSES", os.path.join(os.path.dirname(server.__file__), "pauses.yaml")):
            self.assertEqual([(c.id, c.kind, c.target) for c in server.named("kill-switch")],
                             [("kill-switch", "agent", "Store assistant")])
            self.assertNotIn("kill-switch", [c.id for c in server.named(server.ALL)])

    def step(self, name):
        return next(s for s in self.v2.api["flows"][0]["request"] if s["name"] == name)

    def test_the_chapter_1_check_is_the_authorization_step_of_the_marketing_tools(self):
        check, = server.local(server.CHECKS, server.Check)
        self.assertEqual((check.id, check.kind, check.target, check.flow, check.steps),
                         ("user-rights", "studio", "Marketing tools", "FGA Authorization",
                          {"request": ["Fine-Grained Authorization"]}))

    def test_a_check_without_its_flow_is_refused(self):
        with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False) as f:
            f.write("broken:\n  studio: Marketing tools\n  steps:\n    request: [Fine-Grained Authorization]\n")
        self.addCleanup(os.remove, f.name)
        with self.assertRaisesRegex(SeedError, "studios.yaml: broken"):
            server.local(f.name, server.Check)

    def test_off_disables_the_step_alone_writes_and_deploys_the_studio_and_again_changes_nothing(self):
        line = self.protections.switch("user-rights", "off")
        self.assertTrue(line.startswith("user-rights off: Marketing tools saved and deployed"), line)
        self.assertFalse(self.step("Fine-Grained Authorization")["enabled"])
        self.assertTrue(self.step("Call arguments")["enabled"])
        self.assertEqual((self.v2.puts, self.v2.deployments), (["/apis/studio-1"], ["/apis/studio-1/deployments"]))
        self.assertIn("already had it off", self.protections.switch("user-rights", "off"))
        self.assertEqual((len(self.v2.puts), len(self.v2.deployments)), (1, 1))

    def test_the_state_follows_the_step_and_all_off_switches_it(self):
        self.assertEqual(self.protections.states(), "Protections: user-rights on")
        self.assertIn("(user-rights)", self.protections.switch("all", "off"))
        self.assertEqual(self.protections.states(), "Protections: user-rights off")
        self.protections.switch("user-rights", "on")
        self.assertTrue(self.step("Fine-Grained Authorization")["enabled"])
        self.assertEqual(self.protections.states(), "Protections: user-rights on")

    def test_a_studio_whose_check_flow_is_gone_is_an_error_not_a_switch(self):
        self.v2.api["flows"] = []   # the authorization check turned off in Gamma takes its flow away
        with self.assertRaisesRegex(SeedError, "no flow named 'FGA Authorization' in studio 'Marketing tools'"):
            self.protections.switch("user-rights", "on")
        self.assertEqual(self.v2.puts, [])

    def test_a_failover_is_switched_with_its_api(self):
        failover = server.controls.Control("failover", {"api": "Marketing tools", "failover": True})
        self.v2.api["failover"] = {"enabled": True, "maxRetries": 1}
        with mock.patch.object(server.controls, "declared", lambda: [failover]), \
                mock.patch.dict(server.RECORDS, {"api": server.RECORDS["studio"]}):
            self.protections.switch("failover", "off")
            self.assertEqual(self.v2.api["failover"], {"enabled": False, "maxRetries": 1})
            self.assertEqual(self.protections.states(), "Protections: user-rights on, failover off")

    def test_a_studio_the_seed_has_not_made_is_named(self):
        with mock.patch.object(server, "created", lambda: []):
            with self.assertRaisesRegex(SeedError, "the seed has not made the studio 'Marketing tools'"):
                self.protections.switch("user-rights", "off")


if __name__ == "__main__":
    unittest.main()
