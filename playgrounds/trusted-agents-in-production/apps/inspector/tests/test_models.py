"""02 Models and cost: which call shows a tier's move and with which model before it, the aliases and providers a
replay reads from its own saves, the batch's bar read from its own documents (its budget, each page's part of it, the
429, a budget changed in the window), each lane in plain words (Answered, Moved, Denied with the team, Allowed on a
team's plan, Stopped at its own budget, a person's own budget), Ethan's call chosen by the model of `premium`, and the
screen's five lanes, whole and waiting, through a fake record."""
import json
import unittest

import context
import facts
import view_models as vm
from record import Record
from tests.test_server import matches

import httpx2

LLM = context.LLM_PROXY
PLANS = context.PLANS
AM = "additional-metrics"
HELPDESK = context.HELPDESK_MCP


def call(rid, t, model=None, asked="standard", app="AI assistant", user="sarah@store.test", status=200,
         endpoint="http://llm-egress:8000/anthropic/v1/messages", plan="employees", **more):
    row = {"@timestamp": t, "request-id": rid, "trace-id": f"tr-{rid}", "status": status, "api-id": LLM,
           "plan-id": PLANS[plan], "application-name": app, "user": user, "uri": "/llm/chat/completions",
           "custom": {"requested-model": asked}, AM: {}}
    if model:
        row[AM]["keyword_llm-proxy_model"] = model
        row["endpoint"] = endpoint
        row["endpoint-response-time-ms"] = 600
    else:
        row["endpoint-response-time-ms"] = 0
    row[AM].update(more.pop("am", {}))
    row.update(more)
    return row


def definition(standard_on):
    """An LLM proxy's definition, as its audit's patch and the API's GET carry it."""
    models = [{"name": n, "aliases": (["standard"] if n == standard_on else []) + (["premium"] if n == "claude-opus-5-5" else [])}
              for n in ("claude-haiku-4-5", "claude-haiku-5-5", "claude-opus-5-5")]
    return {"endpointGroups": [
        {"endpoints": [{"configuration": {"target": "http://llm-egress:8000/anthropic", "models": models,
                                          "authentication": {"apiKey": "never-read"}}}]},
        {"endpoints": [{"configuration": json.dumps({"target": "http://llm-egress:8000/ollama/v1",
                                                     "models": [{"name": "gemma4:e4b-mlx", "aliases": ["on-prem", "standard"]}]})}]}]}


def save(at, standard_on):
    patch = json.dumps([{"op": "replace", "path": "/definition", "value": json.dumps(definition(standard_on))}])
    return {"event": "API_UPDATED", "createdAt": at, "user": {"displayName": "admin"}, "properties": [], "patch": patch}


def page(rid, t, spent, budget=2000, status=200, key=None, message=None):
    am = {"long_llm-proxy_current-cost-quota": spent, "long_llm-proxy_max-cost-budget": budget,
          "long_llm-proxy_cost-window-reset": 1798503207463}
    row = call(rid, t, None if status != 200 else "claude-haiku-5-5", asked="auto", app="Marketing catalog app",
               user=None, plan="team", status=status, am=am, **({"error-key": key, "error-message": message} if key else {}))
    row["custom"]["team"] = "Marketing"
    return row


LIMIT_MESSAGE = "Cost budget exceeded! Limit is $0.002 per 30 days. Current spend: $0.002086."
CUSTOMER_SERVICE = {"team": "Customer Service"}
CALLS = [
    call("s1", "2026-11-28T00:43:01.272Z", "claude-haiku-4-5"),
    call("e1", "2026-11-28T00:43:05.000Z", "claude-haiku-4-5", app="Claude Code, Ethan Brooks", user=None, plan="developer"),
    call("s2", "2026-11-28T00:43:24.827Z", "claude-haiku-5-5"),
    call("s3", "2026-11-28T00:44:07.586Z", "e4b-mlx", endpoint="http://llm-egress:8000/ollama/v1/chat/completions"),
    call("p1", "2026-11-28T00:45:00.000Z", None, asked="premium", status=403, **{"error-key": "GAPL_AUTHZ",
         "error-message": "Your team may not use this model", "custom": {"requested-model": "premium", **CUSTOMER_SERVICE}}),
    call("o1", "2026-11-28T00:45:10.000Z", "claude-opus-5-5", asked="claude-opus-5-5", app="Claude Code, Ethan Brooks",
         user=None, plan="developer", custom={"requested-model": "claude-opus-5-5", "team": "Engineering"}),
    call("o2", "2026-11-28T00:45:20.000Z", "claude-sonnet-5-5", asked="claude-sonnet-5-5", app="Claude Code, Ethan Brooks",
         user=None, plan="developer"),
    page("b1", "2026-11-28T00:46:00.000Z", 440),
    page("b2", "2026-11-28T00:46:05.000Z", 1267),
    page("b3", "2026-11-28T00:46:10.000Z", 2086),
    page("b4", "2026-11-28T00:46:15.000Z", 2086, status=429, key="COST_BUDGET_EXCEEDED", message=LIMIT_MESSAGE),
    call("a0", "2026-11-28T00:46:10.500Z", "claude-haiku-4-5", asked="auto"),
    call("a1", "2026-11-28T00:47:00.000Z", "claude-haiku-4-5", asked="auto", am={"long_llm-proxy_max-cost-budget": 2000000}),
    call("a2", "2026-11-28T00:48:00.000Z", "claude-haiku-4-5", asked="auto"),
]
PREMIUM_DECISION = {"event-id": "ev-p1", "request-id": "p1", "api-id": LLM, "verdict": "NOT_APPLICABLE",
                    "outcome": "INDETERMINATE", "resource-type": "Model", "resource-id": "premium",
                    "reasons": ["No applicable policy"], "matched-rules": []}
CATALOG = {"data": [{"definition": {"name": n, "queryName": q}} for n, q in (
    ("Claude Haiku 4.5", "claude-haiku-4-5"), ("Claude Haiku 5.5", "claude-haiku-5-5"),
    ("Claude Opus 5.5", "claude-opus-5-5"), ("On-prem model", "gemma4:e4b-mlx"))]}
NAMES = vm.model_names(CATALOG)
PEOPLE = {"data": [{"kind": "PRINCIPAL", "entityType": "User", "entityId": "u-sarah", "displayName": "Sarah Mitchell",
                    "attributes": {"email": "sarah@store.test", "sub": "sub-sarah"}}]}
WHO = {"sarah@store.test": {"name": "Sarah Mitchell"}}


class Platform(httpx2.AsyncBaseTransport):
    """The record of one run, and the Management API's catalog, definition, people and saves."""

    def __init__(self, calls=CALLS):
        self.calls = calls

    async def handle_async_request(self, request):
        path = request.url.path
        if path.endswith("/_search"):
            body = json.loads(request.content)
            index = path.split("/")[1]
            if index.startswith("gravitee-v4-metrics"):
                found = [c for c in self.calls if matches(c, body["query"])
                         and all(lo <= c["@timestamp"] for lo in _after(body["query"]))]
                found.sort(key=lambda c: c["@timestamp"], reverse=body["sort"][0]["@timestamp"] == "desc")
                return httpx2.Response(200, json={"hits": {"hits": [{"_source": c} for c in found[:body["size"]]]}})
            if index.startswith("gravitee-decisions"):
                return httpx2.Response(200, json={"hits": {"hits": [{"_source": PREMIUM_DECISION}]}})
            return httpx2.Response(200, json={"hits": {"hits": []}})
        if path.endswith("/catalog/models"):
            return httpx2.Response(200, json=CATALOG)
        if path.endswith("/authz/entities"):
            return httpx2.Response(200, json=PEOPLE)
        if path.endswith("/audits"):
            return httpx2.Response(200, json={"data": [save("2026-11-28T00:40:06.817Z", "claude-haiku-4-5"),
                                                       save("2026-11-28T00:43:09.732Z", "claude-haiku-5-5")]})
        if path.endswith(f"/apis/{LLM}"):
            return httpx2.Response(200, json=definition("claude-haiku-5-5"))
        return httpx2.Response(200, json={"data": []})


def _after(query):
    """The lower bounds of `gt` ranges in a bool filter (the call after the 429)."""
    for q in query.get("bool", {}).get("filter", []):
        bound = q.get("range", {}).get("@timestamp", {}).get("gt")
        if bound:
            yield bound + "\x00"


def drawn(lane):
    """What a lane draws, without its link and caller."""
    return {k: v for k, v in lane.items() if k not in ("link", "caller", "key")}


class Move(unittest.TestCase):
    def test_the_pair_is_the_same_callers_call_before_the_first_call_to_the_new_model(self):
        before, after = vm.move(CALLS[:4], HELPDESK)
        self.assertEqual((before["request-id"], after["request-id"]), ("s1", "s2"))

    def test_a_call_the_on_prem_model_served_is_no_move(self):
        self.assertIsNone(vm.move([CALLS[0], CALLS[3]], HELPDESK))

    def test_every_call_to_one_model_is_no_move(self):
        self.assertIsNone(vm.move([CALLS[0], CALLS[1]], HELPDESK))

    def test_no_app_changed_when_one_app_asked_one_tier_at_one_address(self):
        self.assertTrue(vm.same_app(CALLS[0], CALLS[2]))
        self.assertFalse(vm.same_app(CALLS[0], CALLS[1]))
        self.assertFalse(vm.same_app(CALLS[0], {**CALLS[2], "uri": "/llm/v1/messages"}))

    def test_a_replay_reads_the_definition_its_newest_save_left(self):
        saves = [{"at": a["createdAt"], "patch": a["patch"]} for a in
                 (save("2026-11-29T00:12:46.698Z", "claude-haiku-5-5"), save("2026-11-29T00:17:26.043Z", "claude-haiku-4-5"))]
        self.assertEqual(vm.aliases(vm.saved_definition(saves))["standard"], ["claude-haiku-4-5", "gemma4:e4b-mlx"])
        self.assertEqual(vm.aliases(vm.saved_definition(saves + [{"at": "2026-11-29T00:20:00Z", "patch": None}]))["premium"],
                         ["claude-opus-5-5"])
        self.assertIsNone(vm.saved_definition([]))

    def test_aliases_are_read_from_a_definition_whatever_form_its_configuration_takes(self):
        self.assertEqual(vm.aliases(definition("claude-haiku-4-5")),
                         {"standard": ["claude-haiku-4-5", "gemma4:e4b-mlx"], "premium": ["claude-opus-5-5"],
                          "on-prem": ["gemma4:e4b-mlx"]})

    def test_each_model_is_served_by_the_system_its_endpoint_targets_and_no_key_is_kept(self):
        kept = vm.tiers(definition("claude-haiku-4-5"))
        self.assertEqual(kept["providers"], {"claude-haiku-4-5": "anthropic", "claude-haiku-5-5": "anthropic",
                                             "claude-opus-5-5": "anthropic", "gemma4:e4b-mlx": "onprem"})
        self.assertNotIn("never-read", json.dumps(kept))
        self.assertEqual(vm.providers({"endpointGroups": [{"endpoints": [{"configuration": {"target": "http://x/other",
                                                                                            "models": [{"name": "m"}]}}]}]}), {})
        # a model or a tier asked for is served by its provider, a tier by its first model's
        self.assertEqual([vm.provider(a, kept) for a in ("claude-opus-5-5", "premium", "on-prem", "auto", None)],
                         ["anthropic", "anthropic", "onprem", None, None])

    def test_the_record_names_the_on_prem_model_without_its_family(self):
        self.assertEqual(vm.name_of("e4b-mlx", NAMES), "On-prem model")
        self.assertEqual(vm.name_of("claude-haiku-5-5", NAMES), "Claude Haiku 5.5")
        self.assertIsNone(vm.name_of("gpt-x", NAMES))


class Budget(unittest.TestCase):
    def test_the_bar_reads_the_budget_from_the_documents_and_draws_each_page_as_its_part_of_it(self):
        found = vm.bar(vm.budget_window([CALLS[7], CALLS[8], CALLS[9], CALLS[10]]))
        self.assertEqual(found["limit"], 0.002)
        # the last page went over the budget: its segment ends at the bar's end
        self.assertEqual(found["pages"], [[0.0, 0.22], [0.22, 0.6335], [0.6335, 1]])
        self.assertEqual((found["last"]["request-id"], found["refused"]["request-id"]), ("b3", "b4"))
        self.assertEqual(found["period"], "30 days")

    def test_a_budget_of_another_run_is_drawn_as_its_documents_say(self):
        self.assertEqual(vm.bar([page("r1", "2026-11-29T00:06:25.000Z", 3000, budget=5000)])["limit"], 0.005)

    def test_a_refusal_with_no_counter_reads_its_limit_in_its_message(self):
        refused = page("r2", "2026-11-29T00:06:25.000Z", None, status=429, key="COST_BUDGET_EXCEEDED", message=LIMIT_MESSAGE)
        refused[AM] = {"long_llm-proxy_cost-window-reset": 1}
        self.assertEqual(vm.bar([refused])["limit"], 0.002)

    def test_a_budget_changed_in_the_window_draws_only_the_calls_counted_against_the_new_one(self):
        rows = [page("x1", "2026-11-29T00:06:25.000Z", 3000, budget=5000), page("x2", "2026-11-29T00:13:27.000Z", 3440)]
        self.assertEqual([r["request-id"] for r in vm.budget_window(rows)], ["x2"])

    def test_the_period_of_a_refusal_and_the_budget_in_words(self):
        self.assertEqual(vm.period(LIMIT_MESSAGE), "30 days")
        self.assertEqual(vm.money(0.002), "0.002\u00a0USD")


class Lanes(unittest.TestCase):
    def test_before_any_move_the_tier_is_answered_by_the_model_the_gateway_picked(self):
        lane = vm.move_lane([CALLS[0]], NAMES, WHO, HELPDESK)
        self.assertEqual(drawn(lane), {"system": "anthropic", "ask": "Ask a question", "tool": "standard",
                                       "word": "Answered", "tone": "ok", "product": "LLM Proxy models",
                                       "why": [{"mono": "standard"}, " is ", {"b": "Claude Haiku 4.5"}],
                                       "reached": True, "got": "Claude Haiku 4.5",
                                       "waiting": False})
        self.assertEqual(lane["caller"], {"key": "sarah@store.test", "kind": "person", "app": "AI assistant",
                                          "first": "Sarah", "name": "Sarah Mitchell", "team": None})

    def test_the_move_names_the_model_before_it_and_no_app_changed(self):
        lane = vm.move_lane(CALLS[:4], NAMES, WHO, HELPDESK)
        self.assertEqual((lane["word"], lane["tone"], lane["got"]), ("Moved", facts.WAIT, "Claude Haiku 5.5"))
        self.assertEqual(lane["why"], ["From\u00a0", {"b": "Claude Haiku 4.5"}, ". No\u00a0app\u00a0changed."])
        # another app at the other end of the move: the lane does not say no app changed
        other = {**CALLS[2], "application-name": "Store assistant", "user": None}
        self.assertEqual(vm.move_lane([CALLS[0], other], NAMES, WHO, HELPDESK)["why"][-1], ".")

    def test_premium_denied_names_the_team_and_reaches_no_model(self):
        models = vm.tiers(definition("claude-haiku-4-5"))
        lane = vm.premium_lane(CALLS[4], PREMIUM_DECISION, models, NAMES, WHO, HELPDESK)
        self.assertEqual((lane["word"], lane["product"], lane["why"], lane["reached"], lane["system"]),
                         ("Denied", "AI Model Policies", "Not for Customer Service", False, "anthropic"))
        self.assertIn("ev-p1", lane["link"])
        # a model the definition does not carry: no system is named
        self.assertIsNone(vm.premium_lane(CALLS[4], PREMIUM_DECISION, {"aliases": {}, "providers": {}}, NAMES, WHO,
                                          HELPDESK)["system"])

    def test_the_batch_within_its_budget_then_stopped_at_it(self):
        going = vm.batch_lane(vm.bar(CALLS[7:9]), NAMES, WHO, HELPDESK)
        self.assertEqual((going["word"], going["why"], going["reached"], going["got"], going["budget"]["spent"]),
                         ("Answered", "Within its own budget", True, "Claude Haiku 5.5", False))
        stopped = vm.batch_lane(vm.bar(CALLS[7:11]), NAMES, WHO, HELPDESK)
        self.assertEqual((stopped["word"], stopped["tone"], stopped["product"], stopped["why"], stopped["reached"],
                          stopped["system"], stopped["tool"]),
                         ("Stopped", "deny", "Cost Rate Limit", "Its own budget is spent", False, "anthropic", "auto"))
        self.assertEqual(stopped["budget"], {"limit": "0.002\u00a0USD", "period": "30 days", "spent": True,
                                             "pages": [[0.0, 0.22], [0.22, 0.6335], [0.6335, 1]]})
        self.assertEqual(stopped["caller"]["app"], "Marketing batch")

    def test_ethan_is_allowed_on_his_teams_plan_and_named_from_his_application(self):
        lane = vm.ethan_lane(CALLS[5], NAMES, WHO, HELPDESK)
        self.assertEqual((lane["word"], lane["product"], lane["why"], lane["got"]),
                         ("Allowed", None, "On Engineering's plan", "Claude Opus 5.5"))
        self.assertEqual({k: lane["caller"][k] for k in ("kind", "app", "first", "name", "team")},
                         {"kind": "terminal", "app": "Claude Code", "first": "Ethan", "name": "Ethan Brooks",
                          "team": "Engineering"})

    def test_the_person_after_the_429_has_a_budget_of_their_own(self):
        self.assertEqual(vm.after_lane(CALLS[12], NAMES, WHO, HELPDESK)["why"], "Sarah's own budget")
        self.assertEqual(vm.after_lane({**CALLS[12], "user": "someone@store.test"}, NAMES, WHO, HELPDESK)["why"],
                         "Their own budget")


class Screen(unittest.IsolatedAsyncioTestCase):
    def ctx(self, platform):
        return context.Context(Record("http://es:9200", platform), context.Management("http://mapi:8083", "admin", "pw", platform))

    async def test_the_five_lanes_of_one_run(self):
        win = context.Window(context.when("2026-11-28T00:42:00Z"), context.when("2026-11-28T00:50:00Z"))
        lanes = (await vm.data(self.ctx(Platform()), win))["lanes"]
        self.assertEqual([(x["key"], x.get("word"), x.get("got")) for x in lanes],
                         [("move", "Moved", "Claude Haiku 5.5"), ("premium", "Denied", None),
                          # the newest Developer tools call is to Sonnet: Ethan's lane is his call to the model of premium
                          ("ethan", "Allowed", "Claude Opus 5.5"),
                          ("batch", "Stopped", None),
                          # the first person answered after the 429, not the one before it, not the newest
                          ("after", "Answered", "Claude Haiku 4.5")])
        self.assertIn("/a1?", lanes[4]["link"])
        self.assertEqual([x["caller"]["key"] for x in lanes],
                         ["sarah@store.test", "sarah@store.test", "app:Claude Code, Ethan Brooks",
                          "app:Marketing catalog app", "sarah@store.test"])
        self.assertNotIn("never-read", json.dumps(lanes))

    async def test_a_window_with_no_proof_yet_waits_for_each_gesture_of_the_guide(self):
        win = context.Window(context.when("2026-11-29T11:00:00Z"), context.when("2026-11-29T11:05:00Z"))
        lanes = (await vm.data(self.ctx(Platform([])), win))["lanes"]
        self.assertEqual([(x["key"], x["waiting"], x["next"], x["system"], x["caller"]["app"], x["caller"]["first"])
                          for x in lanes],
                         [("move", True, "Sarah asks on standard", "anthropic", "AI assistant", "Sarah"),
                          ("premium", True, "Sarah asks for premium", "anthropic", "AI assistant", "Sarah"),
                          ("ethan", True, "Ethan asks Opus", "anthropic", "Claude Code", "Ethan"),
                          ("batch", True, "The batch runs", "anthropic", "Marketing batch", None),
                          ("after", True, "Sarah asks again", "anthropic", "AI assistant", "Sarah")])

    async def test_a_lane_that_waits_keeps_the_person_the_record_names(self):
        win = context.Window(context.when("2026-11-28T00:42:00Z"), context.when("2026-11-28T00:43:30Z"))
        lanes = (await vm.data(self.ctx(Platform(CALLS[:3])), win))["lanes"]
        self.assertEqual((lanes[0]["word"], lanes[1]["waiting"], lanes[1]["caller"]["name"], lanes[4]["caller"]["name"]),
                         ("Moved", True, "Sarah Mitchell", "Sarah Mitchell"))

    async def test_a_replay_reads_the_model_of_premium_from_its_saves_not_from_now(self):
        class Changed(Platform):
            async def handle_async_request(self, request):
                if request.url.path.endswith(f"/apis/{LLM}"):
                    return httpx2.Response(200, json={"endpointGroups": []})
                return await super().handle_async_request(request)
        win = context.Window(context.when("2026-11-28T00:42:00Z"), context.when("2026-11-28T00:50:00Z"))
        lanes = (await vm.data(self.ctx(Changed()), win))["lanes"]
        self.assertEqual((lanes[1]["system"], lanes[2]["got"]), ("anthropic", "Claude Opus 5.5"))


if __name__ == "__main__":
    unittest.main()
