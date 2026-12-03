"""00 Live: the map's callers, entrypoints and systems, the protections a replay draws from the record, and the last
decisions in the stage's plain words, one per caller, through view_live.data with the fake platform of
test_server."""
import base64
import json
import unittest
from datetime import datetime, timezone

import context
import view_live
from record import Record
from tests.test_server import HELPDESK, FakePlatform, rid

AM = "additional-metrics"


def call(n, t, **fields):
    return {"@timestamp": f"2026-11-29T00:{t}.000Z", "request-id": rid(n), "status": 200, **fields}


def studio(n, t, tool, **fields):
    return call(n, t, **{"api-id": "studio-1", "api-name": "Customer service tools", "application-name": "AI assistant",
                         "endpoint-response-time-ms": 5, AM: {"keyword_mcp-proxy_tools/call": tool}, **fields})


def model(n, t, **fields):
    return call(n, t, **{"api-id": context.LLM_PROXY, "api-name": "Company LLM proxy", "application-name": "AI assistant",
                         "endpoint": "http://llm-egress:8000/anthropic/v1/messages", "endpoint-response-time-ms": 900,
                         "custom": {"requested-model": "standard"},
                         AM: {"keyword_llm-proxy_model": "claude-haiku-4-5"}, **fields})


def decision(verdict, reason):
    return {"event-id": "ev", "verdict": verdict, "reasons": [reason] if reason else [],
            "matched-rules": [{"id": "p#0", "name": reason.split("'")[1], "effect": verdict}] if reason and "'" in reason
            else []}


class Decided(unittest.TestCase):
    """What the gateway did with a call, as a lane says it: a plain word, never the record's verdict, and the
    product that decided."""

    def test_each_decision_in_plain_words_with_the_product_that_made_it(self):
        refused_tool = {"error-key": "GAPL_AUTHZ", "error-message": "Unknown technical error"}
        cases = [
            ("permit on a studio", studio(1, "21:39", "refund_order"),
             decision("PERMIT", "Permitted by policy 'Customer Service refunds orders#2'"), False,
             ("Allowed", "ok", "Authorization Management")),
            ("the refund cap forbids", studio(2, "22:04", "refund_order", **refused_tool),
             decision("FORBID", "Forbidden by policy 'Refunds above 500 USD are refused'"), False,
             ("Refused", "deny", "Authorization Management")),
            ("no policy applies", studio(3, "12:28", "update_product_description", **refused_tool),
             decision("NOT_APPLICABLE", "No applicable policy"), False, ("Denied", "deny", "Authorization Management")),
            ("a model a team may not use", model(4, "13:16", status=403, **{
                "error-key": "GAPL_AUTHZ", "error-message": "Your team may not use this model"}), None, True,
             ("Denied", "deny", "AI Model Policies")),
            ("a model its team may use", model(5, "19:10"), decision("PERMIT", "Permitted by policy 'Models#1'"), True,
             ("Allowed", "ok", "AI Model Policies")),
            ("a tool MCP ACL leaves out", call(6, "21:24", **{"api-id": HELPDESK, AM: {
                "keyword_mcp-proxy_tools/call": "export_conversations", "long_mcp-proxy_response-error-code": -32602}}),
             None, False, ("Refused", "deny", "MCP ACL")),
            ("a hidden instruction", model(7, "20:10", status=400, **{AM: {"keyword_content_violations": "MALICIOUS"}}),
             None, True, ("Blocked", "deny", "AI - Prompt Guard Rails")),
            ("a budget spent", model(8, "13:51", status=429, **{"error-key": "COST_BUDGET_EXCEEDED"}), None, True,
             ("Stopped", "deny", "Cost Rate Limit")),
            ("a token quota reached", model(9, "25:43", status=429, **{"error-key": "TOKEN_RATE_LIMIT_TOO_MANY_REQUESTS"}),
             None, True, ("Refused", "deny", "Token Rate Limit")),
            ("waiting for a person", studio(10, "22:28", "refund_order", **{AM: {
                "keyword_mcp-proxy_tools/call": "refund_order", "keyword_human-approval_result": "pending"}}), None, False,
             ("Waiting", "wait", "Human In the Lead")),
            ("approved, then ran", studio(11, "23:11", "refund_order", **{AM: {
                "keyword_mcp-proxy_tools/call": "refund_order", "keyword_human-approval_result": "executed"}}), None,
             False, ("Ran once", "ok", "Human In the Lead")),
            ("masked before the model", model(12, "20:03", **{AM: {"long_pii_total": 5}}), None, True,
             ("Masked", "ok", "PII Filtering")),
            ("a paused agent", call(13, "26:02", status=401, **{"api-id": HELPDESK, "error-message":
                "Unauthorized (No subscription was found for Client ID: stor***tant (plan: Company accounts))"}), None,
             False, ("Refused", "deny", None)),
            ("a subscribed caller, nothing more to decide", call(14, "31:58", **{"api-id": HELPDESK, AM: {
                "keyword_mcp-proxy_tools/call": "hand_over_to_advisor"}}), None, False, ("Allowed", "ok", None)),
        ]
        for name, row, dec, llm, want in cases:
            got = view_live.decided(row, dec, llm)
            self.assertEqual((got["word"], got["tone"], got["product"]), want, name)
            self.assertNotIn(got["word"], ("Permit", "Forbid", "PERMIT", "FORBID", "NOT_APPLICABLE"), name)


class Lanes(unittest.TestCase):
    def test_the_request_in_plain_words_and_the_bare_tool_or_the_tier_asked_for(self):
        self.assertEqual(view_live.ask(studio(1, "12:28", "catalog.update_product_description"), False),
                         ("Change a product page", "update_product_description"))
        self.assertEqual(view_live.ask(studio(2, "12:28", "close_conversation"), False),
                         ("Close a conversation", "close_conversation"))
        self.assertEqual(view_live.ask(studio(3, "12:28", "get_store_hours"), False), ("Get store hours", "get_store_hours"))
        # the tier the app asked for, as 02 shows it, not the model behind it
        self.assertEqual(view_live.ask(model(4, "12:41"), True), ("Ask a question", "standard"))
        refused = {**model(5, "13:16", status=403), AM: {}, "custom": {"requested-model": "premium"}}
        self.assertEqual(view_live.ask(refused, True), ("Ask a question", "premium"))
        # the batch writes pages; its refused call names no tier: the one its other calls asked for
        spent = {**model(7, "13:51", status=429), AM: {}, "custom": {}}
        self.assertEqual(view_live.ask(spent, True, "batch", "auto"), ("Write a page", "auto"))
        self.assertEqual(view_live.ask({**spent, AM: {"keyword_llm-proxy_model": "claude-haiku-5-5"}}, True),
                         ("Ask a question", "claude-haiku-5-5"))
        self.assertEqual(view_live.ask(call(6, "26:02", status=401, **{"api-name": "Help desk MCP"}), False),
                         ("Call the help desk", None))

    def test_a_lane_names_the_system_it_reached_or_was_stopped_before(self):
        caller = view_live.caller_card("people")
        reached = view_live.lane(studio(1, "21:39", "refund_order"), None, caller, HELPDESK)
        self.assertEqual((reached["system"], reached["reached"]), ("store", True))
        export = call(2, "21:24", **{"api-id": HELPDESK, "endpoint-response-time-ms": 0, AM: {
            "keyword_mcp-proxy_tools/call": "export_conversations", "long_mcp-proxy_response-error-code": -32602}})
        stopped = view_live.lane(export, None, caller, HELPDESK)
        self.assertEqual((stopped["system"], stopped["reached"], stopped["key"]), ("helpdesk", False, "people"))
        self.assertEqual(caller, {"key": "people", "icon": "assistant", "name": "AI assistant"})
        # a model call the gateway stopped is for the provider of the tier asked for, else a model
        spent = {**model(3, "13:51", status=429, **{"error-key": "COST_BUDGET_EXCEEDED"}), "endpoint-response-time-ms": 0,
                 AM: {}, "custom": {}}
        models = {"aliases": {"auto": ["claude-haiku-5-5"]}, "providers": {"claude-haiku-5-5": "anthropic"}}
        batch = view_live.lane(spent, None, view_live.caller_card("batch"), HELPDESK, {"model": "auto"}, models)
        self.assertEqual((batch["ask"], batch["tool"], batch["system"], batch["reached"]),
                         ("Write a page", "auto", "anthropic", False))
        # a tier the definition does not carry (`auto` is routed): what the caller's model calls reached
        reached = view_live.lane(spent, None, view_live.caller_card("batch"), HELPDESK,
                                 {"model": "auto", "system": "onprem"})
        self.assertEqual((reached["tool"], reached["system"]), ("auto", "onprem"))
        self.assertEqual(view_live.lane(spent, None, view_live.caller_card("batch"), HELPDESK)["system"],
                         {"name": "Model", "icon": "server"})

    def test_a_caller_shows_its_newest_tool_call_over_the_model_call_that_follows_it(self):
        agent = {"error-message": ""}
        rows = [model(1, "22:06"), studio(2, "22:04", "refund_order", **{"error-key": "GAPL_AUTHZ"}),
                model(3, "22:01"),
                call(4, "22:05", **{"api-name": "Company LLM proxy", "application-name": "Claude Code, Ethan Brooks",
                                    "custom": {"requested-model": "claude-opus-5-5"}, **agent}),
                call(5, "22:03", **{"api-name": "Company LLM proxy", "application-name": "Claude Code, Ethan Brooks",
                                    "custom": {"requested-model": "claude-opus-5-5"}})]
        picked = view_live.chosen(rows, "store-assistant")
        self.assertEqual(picked["people"]["request-id"], rid(2))
        # a caller whose calls are all plain model calls shows its newest
        self.assertEqual(picked["ethan"]["request-id"], rid(4))

    def test_what_a_callers_model_calls_asked_for_and_reached_newest_first(self):
        batch = {"application-name": "Marketing catalog app"}
        rows = [model(1, "13:51", status=429, **batch, custom={}, **{"endpoint-response-time-ms": 0}),
                model(2, "13:40", **batch, custom={"requested-model": "auto"}),
                model(3, "13:30", **batch, custom={"requested-model": "standard"},
                      endpoint="http://llm-egress:8000/ollama/api/chat"),
                studio(4, "13:20", "refund_order")]
        self.assertEqual(view_live.asked_of(rows, "store-assistant", HELPDESK),
                         {"batch": {"model": "auto", "system": "anthropic"}})

    def test_a_tool_call_older_than_the_last_calls_gives_way_to_the_newest(self):
        rows = [model(n, f"23:{10 + n:02d}") for n in range(1, view_live.RECENT + 1)]
        rows.append(studio(9, "22:04", "refund_order", **{"error-key": "GAPL_AUTHZ"}))
        self.assertEqual(view_live.chosen(rows, "store-assistant")["people"]["request-id"], rid(view_live.RECENT))


class Map(unittest.TestCase):
    def test_callers_say_whom_they_act_for_and_whether_they_called(self):
        callers = view_live.callers_of({"AI assistant": 3, "Claude Code, Ethan Brooks": 1}, 2, "Sarah")
        self.assertEqual([(c["name"], c["for"], c["itself"], c["active"]) for c in callers],
                         [("AI assistant", "Sarah", False, True), ("Claude Code", "Ethan", False, True),
                          ("Marketing batch", None, False, False), ("Store assistant", None, True, True)])
        # before the record names her, the guide's person
        self.assertEqual(view_live.callers_of({}, 0, None)[0]["for"], "Sarah")

    def test_each_entrypoint_carries_its_protections_and_the_products_of_the_lanes_under_it(self):
        lanes = [{"product": "Cost Rate Limit"}, {"product": "Human In the Lead"}, {"product": None},
                 {"product": "AI Model Policies"}]
        entries = {e["key"]: e for e in view_live.entries_of(lanes, ["llm", "studio", "mcp", "llm"])}
        # one name each: a Marketing tools call is counted with the Studio the chapters protect
        self.assertEqual([e["names"] for e in entries.values()],
                         [["Company LLM proxy"], ["Help desk MCP"], ["Customer service tools"]])
        self.assertEqual(entries["llm"]["products"], ["Cost Rate Limit", "AI Model Policies"])
        self.assertEqual((entries["mcp"]["products"], entries["studio"]["products"]), ([], ["Human In the Lead"]))
        self.assertEqual([p["label"] for p in entries["llm"]["protections"]], ["AI - Prompt Guard Rails", "PII Filtering"])
        # the refund cap is an Authorization Management policy, as 04 names it
        self.assertEqual([p["label"] for p in entries["studio"]["protections"]],
                         ["Human In the Lead", "Authorization Management"])

    def test_a_replay_draws_the_protections_the_record_shows_acting(self):
        agg = {"guardrails": {"doc_count": 2}, "pii": {"doc_count": 0}, "tools": {"doc_count": 1},
               "approval": {"doc_count": 0}}
        cap = decision("FORBID", "Forbidden by policy 'Refunds above 500 USD are refused'")
        other = decision("FORBID", "Forbidden by policy 'Something else'")
        self.assertEqual(view_live.acted(agg, [other]), ["guardrails", "tools"])
        self.assertEqual(view_live.acted(agg, [other, cap]), ["guardrails", "tools", "refund-cap"])
        self.assertEqual(view_live.acted({}, []), [])


class Data(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.platform = FakePlatform()
        self.ctx = context.Context(Record("http://es:9200", self.platform),
                                   context.Management("http://mapi:8083", "admin", "pw", self.platform))
        self.win = context.Window(datetime(2026, 11, 29, 0, 12, tzinfo=timezone.utc),
                                  datetime(2026, 11, 29, 0, 32, tzinfo=timezone.utc))

    async def test_the_last_decisions_one_per_caller_newest_first_and_the_map(self):
        data = await view_live.data(self.ctx, self.win)
        lanes = [(lane["key"], lane["ask"], lane["tool"], lane["word"], lane["product"], lane["system"],
                  lane["reached"]) for lane in data["lanes"]]
        # the paused agent's 401 is its own, found by the client id its message masks; Sarah's newest call that did
        # something is the premium model refused
        self.assertEqual(lanes, [("agent", "Call the help desk", None, "Refused", None, "helpdesk", False),
                                 ("people", "Ask a question", "premium", "Denied", "AI Model Policies",
                                  {"name": "Model", "icon": "server"}, False)])
        callers = {c["key"]: c for c in data["callers"]}
        self.assertEqual((callers["agent"]["active"], callers["people"]["for"], callers["batch"]["active"]),
                         (True, "Sarah", False))
        self.assertEqual({s["key"]: s["reached"] for s in data["systems"]},
                         {"anthropic": False, "onprem": False, "helpdesk": True, "store": True})
        pulses = {p["id"]: p for p in data["pulses"]}
        self.assertEqual((pulses[rid(4)]["caller"], pulses[rid(4)]["tone"], pulses[rid(4)]["system"]),
                         ("agent", "deny", None))
        self.assertTrue(pulses[rid(3)]["faint"])
        self.assertEqual(pulses[rid(1)]["system"], "store")
        # nothing on screen carries a request id but the pulses, which the page keys its dots on
        self.assertNotIn(rid(1), str({k: v for k, v in data.items() if k != "pulses"}))

    async def test_before_any_decision_the_lane_is_the_guides_first_gesture(self):
        win = context.Window(datetime(2026, 11, 29, 5, 0, tzinfo=timezone.utc),
                             datetime(2026, 11, 29, 5, 5, tzinfo=timezone.utc))
        original = self.ctx.record.search

        async def nothing(index, query, fields, size=10, sort="desc"):
            return [] if index.startswith("gravitee-v4-metrics") else await original(index, query, fields, size, sort)
        self.ctx.record.search = nothing
        data = await view_live.data(self.ctx, win)
        self.assertEqual(data["lanes"], [{"key": "agent", "caller": view_live.caller_card("agent"), "waiting": True,
                                          "next": "The store opens, customers write in", "system": "helpdesk"}])

    async def test_a_replay_links_gammas_logs_for_its_own_window(self):
        data = await view_live.data(self.ctx, self.win)
        q = data["link"].split("?q=")[1].split("&")[0]
        shown = json.loads(base64.urlsafe_b64decode(q + "=" * (-len(q) % 4)))
        self.assertEqual(shown["t"], {"type": "absolute", "from": 1795911120000, "to": 1795912320000})
        self.assertEqual(shown["c"][0]["value"][:2], [context.LLM_PROXY, HELPDESK])
