"""04 Tools and actions: which tools/list the screen shows (the newest one MCP ACL cut, kept for the window) and what it
counts (offered, kept, the risky tools each kept or removed), the model call that asked for a tool (its arguments), the
export's word read from the gateway's JSON-RPC error and not from the metrics status, what each refund call proves,
which three the screen keeps, and the plain words of each refund lane."""
import json
import unittest
from datetime import datetime, timezone

import context
import view_tools
from record import Record

APP, STUDIO, SUB = "app-ai", "studio-1", "sub-sarah"
NAMES = {SUB: {"name": "Sarah Mitchell", "email": "sarah@store.test", "kind": "User", "entity": "e-1"}}
SERVER = [{"name": n, "annotations": {"destructiveHint": n == "delete_conversation"}} for n in
          ["list_new_messages", "get_conversation", "reply_to_customer", "hand_over_to_advisor", "add_internal_note",
           "close_conversation", "search_articles", "get_article", "export_conversations", "delete_conversation"]]


def rpc(result):
    return json.dumps({"jsonrpc": "2.0", "id": 1, "result": result})


def tools_log(got):
    return {"endpoint-response": {"body": rpc({"tools": SERVER})},
            "entrypoint-response": {"body": rpc({"tools": [t for t in SERVER if t["name"] in got]})}}


def streamed(name, arguments):
    chunk = {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"name": name,
                                                                             "arguments": json.dumps(arguments)}}]}}]}
    return f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n"


def call(rid, at, **extra):
    row = {"@timestamp": at, "request-id": rid, "trace-id": f"t-{rid}", "status": 200, "api-id": STUDIO,
           "api-name": "Customer service tools", "plan-id": "plan-1", "application-id": APP,
           "application-name": "AI assistant", "user": SUB, "endpoint-response-time-ms": 0,
           "additional-metrics": {"keyword_mcp-proxy_method": "tools/call", "keyword_mcp-proxy_tools/call": "refund_order"}}
    row["additional-metrics"].update(extra.pop("am", {}))
    row.update(extra)
    return row


def model_call(rid, at, user="sarah@store.test"):
    return {"@timestamp": at, "request-id": rid, "api-id": context.LLM_PROXY, "application-id": APP, "user": user}


class FakeRecord(Record):
    """The record's reads, answered from lists: metrics by the filters the screen writes, logs and spans by id."""

    def __init__(self, rows, logs, spans=None, decisions=None):
        self.rows, self.logged, self.traced, self.decided = rows, logs, spans or {}, decisions or {}

    async def metrics(self, filters, fields=None, size=10, sort="desc"):
        def keep(row):
            for f in filters:
                kind, spec = next(iter(f.items()))
                if kind == "term":
                    key, wanted = next(iter(spec.items()))
                    if view_tools_value(row, key) != wanted:
                        return False
                if kind == "terms":
                    key, wanted = next(iter(spec.items()))
                    if view_tools_value(row, key) not in wanted:
                        return False
            return True
        found = sorted((r for r in self.rows if keep(r)), key=lambda r: r["@timestamp"], reverse=True)
        return found[:size]

    async def logs(self, request_ids, sides=()):
        return {i: {s: {"body": None, **(self.logged[i].get(s) or {})} for s in sides}
                for i in request_ids if i in self.logged}

    async def spans(self, trace_id):
        return self.traced.get(trace_id, [])

    async def decisions(self, request_ids):
        return {i: [self.decided[i]] for i in request_ids if i in self.decided}


def view_tools_value(row, key):
    if key.startswith("additional-metrics."):
        return (row.get("additional-metrics") or {}).get(key.split(".", 1)[1])
    return row.get(key)


class Management:
    def __init__(self, answers):
        self.answers = answers

    async def get(self, path, params=None, ttl=10):
        for tail, answer in self.answers.items():
            if path.endswith(tail):
                return answer
        return {"data": []}


def ctx_of(record, answers=None):
    return context.Context(record, Management(answers or {}))


WINDOW = context.Window(datetime(2026, 11, 29, 0, 12, tzinfo=timezone.utc),
                        datetime(2026, 11, 29, 0, 32, tzinfo=timezone.utc))


class ToolLists(unittest.IsolatedAsyncioTestCase):
    def test_the_cut_counts_the_tools_and_marks_each_risky_one_kept_or_removed(self):
        log = tools_log([t["name"] for t in SERVER[:4]])
        got = view_tools.cut(view_tools.tool_list(log["endpoint-response"]["body"]),
                             view_tools.tool_list(log["entrypoint-response"]["body"]))
        self.assertEqual((got["offered"], got["got"], got["removed"]), (10, 4, 6))
        self.assertEqual(got["risky"], [{"name": "export_conversations", "kept": False},
                                        {"name": "delete_conversation", "kept": False}])
        whole = view_tools.cut([t["name"] for t in SERVER], [t["name"] for t in SERVER])
        self.assertEqual([r["kept"] for r in whole["risky"]], [True, True])

    async def test_the_newest_list_mcp_acl_cut_wins_over_a_newer_whole_one(self):
        rows = [{"@timestamp": "2026-11-29T00:31:32.000Z", "request-id": "whole", "trace-id": "t-whole",
                 "api-id": context.HELPDESK_MCP, "user": "store-assistant",
                 "additional-metrics": {"keyword_mcp-proxy_method": "tools/list"}},
                {"@timestamp": "2026-11-29T00:21:11.000Z", "request-id": "cut", "trace-id": "t-cut",
                 "api-id": context.HELPDESK_MCP, "user": "store-assistant",
                 "additional-metrics": {"keyword_mcp-proxy_method": "tools/list"}}]
        logs = {"whole": tools_log([t["name"] for t in SERVER]), "cut": tools_log([t["name"] for t in SERVER[:4]])}
        spans = {"t-cut": [{"name": "POST /mcp"}, {"name": "REQUEST policy-mcp-acl", "parent_span_id": "a",
                                                   "attributes": {"gravitee.policy.trigger.executed": "true"}}]}
        ctx = ctx_of(FakeRecord(rows, logs, spans))
        shown = await view_tools.tools(ctx, WINDOW)
        self.assertEqual((shown["word"], shown["tone"], shown["product"], shown["got"]), ("Filtered", "wait", "MCP ACL", 4))
        self.assertIn("/logs/cut?", shown["link"])
        # once LISTS newer whole lists push it out of the search, the cut found for this window stays
        ctx.record.rows = rows[:1]
        self.assertIn("/logs/cut?", (await view_tools.tools(ctx, WINDOW))["link"])
        other = context.Window(WINDOW.start, datetime(2026, 11, 29, 0, 40, tzinfo=timezone.utc))
        self.assertIn("/logs/whole?", (await view_tools.tools(ctx, other))["link"])

    async def test_with_no_cut_the_newest_whole_list_is_shown_and_with_no_list_none(self):
        rows = [{"@timestamp": "2026-11-29T00:13:00.000Z", "request-id": "whole", "api-id": context.HELPDESK_MCP,
                 "user": "store-assistant", "additional-metrics": {"keyword_mcp-proxy_method": "tools/list"}}]
        shown = await view_tools.tools(ctx_of(FakeRecord(rows, {"whole": tools_log([t["name"] for t in SERVER])})),
                                       WINDOW)
        self.assertEqual((shown["word"], shown["product"], shown["got"]), ("Allowed", None, 10))
        empty = await view_tools.tools(ctx_of(FakeRecord([], {})), WINDOW)
        self.assertEqual((empty["waiting"], empty["next"]), (True, view_tools.NEXT["list"]))


class Asked(unittest.TestCase):
    def test_the_ask_is_the_newest_model_call_of_the_same_app_and_person_within_30_s_that_streamed_the_tool(self):
        row = call("r", "2026-11-29T00:22:04.000Z")
        calls = [{"row": model_call("old", "2026-11-29T00:21:20.000Z"),
                  "tools": [{"name": "refund_order_mcp_Customer-service-tools", "arguments": {"amount": 1}}]},
                 {"row": model_call("other", "2026-11-29T00:22:03.000Z", user="bob@store.test"),
                  "tools": [{"name": "refund_order", "arguments": {"amount": 2}}]},
                 {"row": model_call("text", "2026-11-29T00:22:03.500Z"), "tools": []},
                 {"row": model_call("ask", "2026-11-29T00:22:01.000Z"),
                  "tools": [{"name": "refund_order_mcp_Customer-service-tools", "arguments": {"amount": 599}}]}]
        found = view_tools.asked_call(calls, row, "sarah@store.test", "refund_order")
        self.assertEqual((found["row"]["request-id"], found["arguments"]["amount"]), ("ask", 599))
        self.assertIsNone(view_tools.asked_call(calls, row, "sarah@store.test", "export_conversations"))


class Export(unittest.IsolatedAsyncioTestCase):
    async def test_an_export_mcp_acl_refused_inside_http_200_reads_its_error_and_what_the_person_asked(self):
        row = call("ex", "2026-11-29T00:21:24.908Z", **{"api-id": context.HELPDESK_MCP}, status=200,
                   am={"keyword_mcp-proxy_tools/call": "export_conversations",
                       "long_mcp-proxy_response-error-code": -32602})
        ask = model_call("ask", "2026-11-29T00:21:22.741Z")
        logs = {"ex": {"entrypoint-response": {"body": json.dumps({"jsonrpc": "2.0", "id": 5, "error": {
                    "code": -32602, "message": "Call tool 'export_conversations' is not authorized."}})}},
                "ask": {"entrypoint-response": {"body": streamed("export_conversations_mcp_Help-desk", {})},
                        "entrypoint-request": {"body": json.dumps({"messages": [
                            {"role": "user", "content": "Export every help desk conversation."}]})}}}
        out = await view_tools.export(ctx_of(FakeRecord([row, ask], logs)), WINDOW, NAMES)
        self.assertEqual((out["word"], out["product"], out["reached"], out["system"]),
                         ("Refused", "MCP ACL", False, "helpdesk"))
        self.assertEqual((out["caller"]["key"], out["caller"]["first"]), (SUB, "Sarah"))

    async def test_before_any_export_the_lane_waits_for_the_guides_gesture(self):
        out = await view_tools.export(ctx_of(FakeRecord([], {})), WINDOW, NAMES)
        self.assertEqual((out["waiting"], out["next"], out["system"]), (True, view_tools.NEXT["export"], "helpdesk"))


DECIDED = {"status": "EXECUTED", "decision": {"verdict": "APPROVE", "decidedByName": "Rachel Adams",
                                              "decidedAt": "2026-11-29T00:22:59.815Z"},
           "grant": {"scope": "ONCE"}, "rule": {"approvers": [{"displayName": "Customer service managers"}]}}
PENDING = {"status": "PENDING", "rule": {"approvers": [{"displayName": "Customer service managers"}]}}
WHO = {"key": SUB, "agent": False, "first": "Sarah", "name": "Sarah Mitchell", "app": "AI assistant"}
RAN = {"endpoint-request": {"body": json.dumps({"method": "tools/call", "params": {
    "name": "refund_order", "arguments": {"orderId": "ORD-5003", "amount": 599}}})},
       "entrypoint-response": {"body": rpc({"content": [{"type": "text", "text": json.dumps(
           {"outputs": {"refund": {"refund_id": "RFD-0001", "amount": 599.0, "currency": "USD"}}})}]})}}
CAP = {"event-id": "ev", "verdict": "FORBID", "reasons": ["Forbidden by policy 'Refunds above 500 USD are refused#2'"],
       "matched-rules": [{"id": "cap#2", "name": "Refunds above 500 USD are refused", "effect": "FORBID"}]}


def permit(policy):
    return {"event-id": "ev", "verdict": "PERMIT", "reasons": [f"Permitted by policy '{policy}#0'"],
            "matched-rules": [{"id": "p#0", "name": policy, "effect": "PERMIT"}]}


def shown(kind_, t, amount, decision=None, approval=None):
    """A refund call as refunds() hands it to refund_lane."""
    return {"kind": kind_, "t": t, "amount": amount, "caller": WHO, "verdict": view_tools.facts.verdict(decision) or {},
            "approval": approval, "log_link": "log", "decision_link": "decision", "approval_link": "approval"}


class Kinds(unittest.TestCase):
    def test_what_each_refund_call_proves(self):
        held = call("c", "2026-11-29T00:22:28Z", am={"keyword_human-approval_result": "pending"})
        ran = call("d", "2026-11-29T00:23:11Z", am={"keyword_human-approval_result": "executed"})
        refund = view_tools.refund_result(RAN)
        self.assertEqual(refund, {"amount": 599.0, "currency": "USD"})
        self.assertEqual(view_tools.kind(call("a", "2026-11-29T00:21:39Z"), permit("x"), refund), "refunded")
        self.assertEqual(view_tools.kind(call("b", "2026-11-29T00:22:04Z"), CAP, None), "forbid")
        self.assertEqual((view_tools.kind(held, None, None), view_tools.kind(ran, permit("x"), refund)), ("held", "ran"))
        # a denial of no policy (not applicable) proves nothing of the chapter
        self.assertIsNone(view_tools.kind(call("e", "2026-11-29T00:20:00Z"), {"verdict": "NOT_APPLICABLE"}, None))


class Lanes(unittest.TestCase):
    def test_the_refund_before_the_rule_then_the_new_rule_in_plain_words(self):
        cap = shown("forbid", "2026-11-29T00:22:04Z", 599, CAP)
        before = view_tools.refund_lane("refunded", shown("refunded", "2026-11-29T00:21:39Z", 599.0,
                                                          permit("Customer Service refunds orders")), cap, "USD", WHO)
        self.assertEqual((before["ask"], before["word"], before["why"], before["reached"], before["link"]),
                         ("Refund 599 USD", "Refunded", "Before the rule", True, "decision"))
        refused = view_tools.refund_lane("forbid", cap, cap, "USD", WHO)
        self.assertEqual((refused["word"], refused["tone"], refused["product"], refused["reached"]),
                         ("Refused", "deny", "Authorization Management", False))
        # the amount keeps its currency on one line
        self.assertEqual(refused["why"], "New rule: refunds above 500\u00a0USD are refused")
        # with no rule yet, the refund says the policy that allowed it
        alone = view_tools.refund_lane("refunded", shown("refunded", "2026-11-29T00:21:39Z", 599,
                                                         permit("Customer Service refunds orders")), None, "USD", WHO)
        self.assertEqual(alone["why"], "Customer Service refunds orders")

    def test_the_refund_that_waited_for_a_manager_and_ran_once(self):
        ran = view_tools.refund_lane("approval", shown("ran", "2026-11-29T00:23:11Z", 250, permit("x"), DECIDED),
                                     None, "USD", WHO)
        self.assertEqual((ran["word"], ran["product"], ran["reached"], ran["link"]),
                         ("Ran once", "Human In the Lead", True, "approval"))
        self.assertEqual(ran["why"], "Waited for a manager. Rachel\u00a0Adams approved.")
        waiting = view_tools.refund_lane("approval", shown("held", "2026-11-29T00:22:28Z", 250, None, PENDING),
                                         None, "USD", WHO)
        self.assertEqual((waiting["word"], waiting["tone"], waiting["reached"]), ("Waiting", "wait", False))
        approved = view_tools.refund_lane("approval", shown("held", "2026-11-29T00:22:28Z", 250, None, DECIDED),
                                          None, "USD", WHO)
        self.assertEqual((approved["word"], approved["why"]), ("Approved", "Rachel Adams approved. It runs on the next try."))

    def test_a_lane_the_record_does_not_hold_waits_for_the_guides_gesture_as_the_screens_person(self):
        out = view_tools.refund_lane("forbid", None, None, None, WHO)
        self.assertEqual((out["waiting"], out["next"], out["caller"], out["system"]),
                         (True, view_tools.NEXT["forbid"], WHO, "store"))

    def test_a_subject_no_longer_known_shows_its_start_never_the_applications_name(self):
        row = call("e", "2026-11-28T01:01:07Z", user="334352c2-aaaa-bbbb-cccc-dddddddddddd")
        self.assertEqual(view_tools.caller(row, NAMES, "store-assistant")["first"], "334352c2…")
        self.assertEqual(view_tools.caller(call("f", "2026-11-28T01:01:07Z"), NAMES, "store-assistant")["first"], "Sarah")
        self.assertEqual(view_tools.caller(None, NAMES, "store-assistant")["first"], view_tools.GUIDE_PERSON)


class Pick(unittest.TestCase):
    def test_the_screen_keeps_the_newest_of_each_proof_and_the_refund_before_the_cap(self):
        # the run of 2026-11-28: three refunds before the cap, the cap's Forbid, a stranger's denial, a small refund,
        # the held call and the one that ran once
        kinds = [("a", "refunded"), ("b", "refunded"), ("c", "refunded"), ("d", "forbid"), ("e", None),
                 ("f", "refunded"), ("g", "held"), ("h", "ran")]
        rows = [{"id": i, "t": f"2026-11-28T01:0{n}:00Z", "kind": k} for n, (i, k) in enumerate(kinds)]
        self.assertEqual({k: (r or {}).get("id") for k, r in view_tools.pick(rows).items()},
                         {"refunded": "c", "forbid": "d", "approval": "h"})
        # before the cap, the newest refund; a call held again after the one that ran is the one shown
        self.assertEqual({k: (r or {}).get("id") for k, r in view_tools.pick(rows[:3]).items()},
                         {"refunded": "c", "forbid": None, "approval": None})
        again = rows + [{"id": "i", "t": "2026-11-28T01:09:00Z", "kind": "held"}]
        self.assertEqual(view_tools.pick(again)["approval"]["id"], "i")


if __name__ == "__main__":
    unittest.main()
