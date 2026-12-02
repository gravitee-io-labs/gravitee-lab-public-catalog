"""What the screen 01 Identity decides: whose two decisions it shows (a person's own, never an agent's), the plain word
of each from the verdict (Not applicable is Denied) with its why, the system each call reached or was stopped before
(read from the call, never chosen), the guide's gesture while a lane waits, and the agent's name and sponsor from the
AI catalog."""
import json
import unittest

import httpx2

import context
import view_identity as v
from record import Record

SARAH, DAVID = "sub-sarah", "sub-david"
HELPDESK = context.HELPDESK_MCP
WIN = context.Window(context.moment("2026-11-29T00:12:00Z"), context.moment("2026-11-29T00:32:00Z"))


def decision(n, action, subject, verdict, reasons, actor=None, t="2026-11-29T00:20:00.000Z"):
    out = {"@timestamp": t, "event-id": f"ev-{n}", "request-id": f"req-{n}", "api-id": "studio", "action": action,
           "subject-type": "User", "subject-id": subject, "verdict": verdict, "reasons": reasons,
           "matched-rules": [{"id": f"rule-{n}#4", "name": reasons[0].split("'")[1] if "'" in reasons[0] else "",
                              "effect": verdict}] if verdict == "PERMIT" else []}
    if actor:
        out.update({"actor-type": "AgentIdentity", "actor-id": actor})
    return out


PERMIT = decision(1, "get_tracking", SARAH, "PERMIT",
                  ["Permitted by policy 'Customer Service reads customers and orders#4'"], t="2026-11-29T00:21:00.000Z")
DENIED = decision(2, "catalog.update_product_description", SARAH, "NOT_APPLICABLE", ["No applicable policy"],
                  t="2026-11-29T00:22:00.000Z")
AGENT = decision(3, "helpdesk.get_article", "store-assistant", "PERMIT",
                 ["Permitted by policy 'The store assistant reads the knowledge base#1'"], actor="actor-1",
                 t="2026-11-29T00:23:00.000Z")


class Picking(unittest.TestCase):
    def test_the_person_of_the_newest_decision_and_their_newest_decision_per_tool(self):
        older = decision(4, "get_tracking", SARAH, "PERMIT", ["Permitted by policy 'X'"], t="2026-11-29T00:13:00.000Z")
        david = decision(5, "get_tracking", DAVID, "PERMIT", ["Permitted by policy 'X'"], t="2026-11-29T00:14:00.000Z")
        subject, chosen = v.pick([DENIED, PERMIT, david, older])
        self.assertEqual(subject, SARAH)
        self.assertEqual({k: d["request-id"] for k, d in chosen.items()},
                         {"get_tracking": "req-1", "catalog.update_product_description": "req-2"})

    def test_an_agents_decision_is_never_a_persons(self):
        subject, chosen = v.pick([AGENT, PERMIT])
        self.assertEqual(subject, SARAH)
        self.assertEqual(chosen["get_tracking"]["request-id"], "req-1")
        self.assertEqual(v.pick([AGENT]), (None, {}))

    def test_another_tool_is_not_a_proof_of_the_chapter(self):
        self.assertEqual(v.pick([decision(6, "refund_order", SARAH, "PERMIT", ["Permitted by policy 'X'"])]), (None, {}))


class Words(unittest.TestCase):
    STUDIO = {"api-id": "studio", "api-name": "Customer service tools", "endpoint-response-time-ms": 8}

    def test_a_permit_is_allowed_by_its_policy_without_its_version_and_reaches_the_store_api(self):
        out = v.lane("get_tracking", PERMIT, self.STUDIO, "Customer Service", HELPDESK)
        self.assertEqual((out["word"], out["tone"], out["product"]), ("Allowed", "ok", "Authorization Management"))
        self.assertEqual(out["why"], ["Customer Service reads customers and orders"])
        self.assertEqual((out["tool"], out["ask"], out["reached"], out["system"]),
                         ("get_tracking", "Track an order", True, "store"))
        # one way into Gamma: the decision Authorization Management made
        self.assertTrue(out["link"].endswith("/authz/observe/logs/ev-1?apiId=studio"))

    def test_not_applicable_is_denied_and_says_no_policy_lets_the_team_change_the_catalog(self):
        out = v.lane("catalog.update_product_description", DENIED,
                     {"api-id": "marketing", "api-name": "Marketing tools", "endpoint-response-time-ms": 0,
                      "additional-metrics": {"keyword_mcp-proxy_tools/call": "update_product_description"}},
                     "Customer Service", HELPDESK)
        self.assertEqual((out["word"], out["tone"]), ("Denied", "deny"))
        self.assertEqual(out["why"], ["No policy lets ", {"b": "Customer Service"}, " change the catalog"])
        # the bare tool on the arrow; the system the decision's namespace names, not reached
        self.assertEqual((out["tool"], out["reached"], out["system"]), ("update_product_description", False, "store"))

    def test_a_forbid_names_the_policy_that_forbade(self):
        forbid = decision(7, "get_tracking", SARAH, "FORBID", ["Forbidden by policy 'No tracking#2'"])
        out = v.lane("get_tracking", forbid, None, None, HELPDESK)
        self.assertEqual((out["word"], out["why"]), ("Denied", ["No tracking"]))

    def test_a_decision_whose_call_the_record_does_not_hold_yet_does_not_say_whether_it_reached(self):
        out = v.lane("get_tracking", PERMIT, None, None, HELPDESK)
        self.assertEqual((out["reached"], out["system"]), (None, "store"))

    def test_a_proof_not_in_the_record_waits_for_the_guides_gesture(self):
        self.assertEqual(v.lane("get_tracking", None, None, None, HELPDESK),
                         {"tool": "get_tracking", "ask": "Track an order", "waiting": True,
                          "next": "Sarah asks where her order is", "system": "store"})
        self.assertEqual(v.lane("agent", None, None, None, HELPDESK, "agent")["next"], v.NEXT["agent"])


CATALOG = {"data": [{"id": "cat-1", "definition": {"name": "Store assistant"}, "sponsorName": "Rachel Adams",
                     "riskClassification": "LIMITED"},
                    {"id": "cat-2", "definition": {"name": "Other agent"}, "sponsorName": "Someone"}]}
IDENTITIES = {"cat-1": {"clientId": "store-assistant"}, "cat-2": {"clientId": "other"}}
ENTITIES = {"data": [
    {"id": "ent-agent", "entityId": "actor-1", "kind": "PRINCIPAL", "entityType": "AgentIdentity",
     "displayName": "Store assistant", "attributes": {"sub": "am-agent", "clientId": "store-assistant",
                                                      "agentType": "AUTONOMOUS"}},
    {"id": "ent-sarah", "entityId": SARAH, "kind": "PRINCIPAL", "entityType": "User", "displayName": "Sarah Mitchell",
     "attributes": {"sub": SARAH, "email": "sarah@store.test"}}]}


class Card(unittest.TestCase):
    def test_the_agent_of_the_client_with_the_person_who_answers_for_it(self):
        card = v.card_of("store-assistant", CATALOG["data"], [IDENTITIES["cat-1"], IDENTITIES["cat-2"]],
                         ENTITIES["data"])
        self.assertEqual(card, {"name": "Store assistant", "sponsor": "Rachel Adams"})

    def test_a_client_nobody_knows_has_no_card(self):
        self.assertIsNone(v.card_of("nobody", CATALOG["data"], [IDENTITIES["cat-1"], IDENTITIES["cat-2"]],
                                    ENTITIES["data"]))


class Platform(httpx2.AsyncBaseTransport):
    """Elasticsearch and the Management API as the screen reads them, for the window of one run."""

    def __init__(self, person_decisions, agent=(AGENT,)):
        self.person_decisions, self.agent = person_decisions, list(agent)

    async def handle_async_request(self, request):
        path = request.url.path
        if path.endswith("/_search"):
            body = json.loads(request.content)
            index, text = path.split("/")[1], json.dumps(body["query"])
            if index.startswith("gravitee-decisions"):
                if '"Model"' in text:
                    return self.hits([{"request-id": "req-model"}])
                return self.hits(self.agent if "AgentIdentity" in text else self.person_decisions)
            if "req-model" in text:
                return self.hits([{"user": "sarah@store.test"}])
            if "custom.team" in text:
                return self.hits([{"custom": {"team": "Customer Service"}}])
            return self.hits([
                {"request-id": "req-1", "api-id": "studio", "api-name": "Customer service tools",
                 "application-name": "AI assistant", "endpoint-response-time-ms": 8},
                {"request-id": "req-2", "api-id": "marketing", "api-name": "Marketing tools",
                 "application-name": "AI assistant", "endpoint-response-time-ms": 0},
                # the store assistant's article, which a Studio's tool reads on the help desk
                {"request-id": "req-3", "api-id": "studio", "api-name": "Customer service tools",
                 "endpoint": "http://tap-store:8000/helpdesk/mcp", "endpoint-response-time-ms": 5}])
        if request.method != "GET":
            return httpx2.Response(405)
        if path.endswith("/catalog/agents"):
            return httpx2.Response(200, json=CATALOG)
        if "/catalog/agents/" in path and path.endswith("/identity"):
            return httpx2.Response(200, json=IDENTITIES[path.split("/")[-2]])
        if path.endswith("/authz/entities"):
            return httpx2.Response(200, json=ENTITIES)
        return httpx2.Response(200, json={"data": []})

    @staticmethod
    def hits(docs):
        return httpx2.Response(200, json={"hits": {"total": {"value": len(docs)}, "hits": [{"_source": d} for d in docs]}})


def ctx_with(platform):
    return context.Context(Record("http://es:9200", platform),
                           context.Management("http://mapi:8083", "admin", "pw", platform))


class Screen(unittest.IsolatedAsyncioTestCase):
    async def test_the_run_the_agent_as_itself_and_sarahs_two_decisions(self):
        out = await v.data(ctx_with(Platform([DENIED, PERMIT])), WIN)
        agent = out["agent"]
        self.assertEqual((agent["name"], agent["sponsor"]), ("Store assistant", "Rachel Adams"))
        call = agent["call"]
        self.assertEqual((call["tool"], call["ask"], call["word"], call["why"]),
                         ("get_article", "Read a help desk article", "Allowed",
                          ["The store assistant reads the knowledge base"]))
        # the system it reached, read from the call's own endpoint, not chosen
        self.assertEqual((call["reached"], call["system"]), (True, "helpdesk"))
        self.assertEqual(out["person"], {"first": "Sarah", "name": "Sarah Mitchell", "team": "Customer Service",
                                         "app": "AI assistant", "known": True})
        permit, denied = out["proofs"]
        self.assertEqual((permit["word"], permit["system"], permit["reached"]), ("Allowed", "store", True))
        self.assertEqual((denied["word"], denied["system"], denied["reached"]), ("Denied", "store", False))

    async def test_before_any_call_each_lane_waits_for_the_guides_gesture_and_the_guides_person(self):
        out = await v.data(ctx_with(Platform([], agent=())), WIN)
        self.assertEqual(out["person"], {"first": "Sarah", "name": None, "team": None, "app": "AI assistant",
                                         "known": False})
        self.assertEqual([p["waiting"] for p in out["proofs"]], [True, True])
        self.assertEqual((out["agent"]["call"]["waiting"], out["agent"]["call"]["system"]), (True, "helpdesk"))

    async def test_a_subject_from_before_a_seed_is_named_by_the_email_of_its_model_calls(self):
        old = {**PERMIT, "subject-id": "sub-before-the-seed"}
        out = await v.data(ctx_with(Platform([old])), WIN)
        self.assertEqual((out["person"]["name"], out["person"]["team"]), ("Sarah Mitchell", "Customer Service"))
