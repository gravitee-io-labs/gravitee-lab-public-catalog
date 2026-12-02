"""What one document of the record says in the stage's words (facts.py), on documents shaped as the gateway writes
them: the verdict and its policy without `#n`, whose call a 401 was, the amount a model streamed, before or after a
protection by the call's own trace, the budget read from each document, the word of each kind of call, and where a
call sits on the live map."""
import json
import unittest

import facts

HELPDESK = "2854bf15-194e-3030-a665-d47ccafcd2fb"


def sse(*chunks: dict) -> str:
    """A streamed chat completion as the LLM proxy logs it: one `data:` line per chunk, then [DONE]."""
    return "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"


def delta(**part) -> dict:
    return {"object": "chat.completion.chunk", "choices": [{"index": 0, "delta": {"tool_calls": [{"index": 0, **part}]}}]}


class Verdict(unittest.TestCase):
    def test_a_permit_names_its_policy_without_its_version(self):
        v = facts.verdict({"verdict": "PERMIT", "outcome": "ALLOW",
                           "reasons": ["Permitted by policy 'Customer Service reads customers and orders#4'"],
                           "matched-rules": [{"id": "c3c1649d#0", "name": "Customer Service reads customers and orders",
                                              "effect": "PERMIT"}]})
        self.assertEqual((v["word"], v["tone"], v["allowed"], v["policy"], v["rule"]),
                         ("Permit", "ok", True, "Customer Service reads customers and orders", "c3c1649d#0"))

    def test_not_applicable_is_read_from_the_verdict_not_the_outcome_and_shown_as_denied(self):
        v = facts.verdict({"verdict": "NOT_APPLICABLE", "outcome": "INDETERMINATE", "enforced": "DENY",
                           "reasons": ["No applicable policy"], "matched-rules": []})
        self.assertEqual((v["word"], v["tone"], v["allowed"], v["policy"], v["reason"]),
                         ("Denied", "deny", False, None, "No applicable policy"))

    def test_a_forbid_names_the_rule_that_forbade_among_those_that_matched(self):
        v = facts.verdict({"verdict": "FORBID", "outcome": "DENY",
                           "reasons": ["Forbidden by policy 'Refunds above 500 USD are refused'"],
                           "matched-rules": [{"id": "172dddc7#0", "name": "Customer Service refunds orders",
                                              "effect": "PERMIT"},
                                             {"id": "34f8f514#0", "name": "Refunds above 500 USD are refused",
                                              "effect": "FORBID"}]})
        self.assertEqual((v["word"], v["policy"], v["rule"]), ("Forbid", "Refunds above 500 USD are refused", "34f8f514#0"))

    def test_a_policy_name_loses_its_quotes_and_its_version(self):
        self.assertEqual(facts.policy_name("Permitted by policy 'The store assistant reads orders and tracking#1'"),
                         "The store assistant reads orders and tracking")
        self.assertEqual(facts.policy_name("Employees use Claude Haiku#12"), "Employees use Claude Haiku")
        self.assertIsNone(facts.policy_name(None))
        self.assertIsNone(facts.verdict(None))


class Unauthorized(unittest.TestCase):
    PAUSED = {"status": 401, "error-key": "GATEWAY_PLAN_UNRESOLVABLE", "application-id": "1",
              "error-message": "Unauthorized (No subscription was found for Client ID: stor***tant (plan: Company accounts))"}

    def test_a_401_is_the_agents_by_the_masked_client_id_of_its_message(self):
        self.assertEqual(facts.masked("store-assistant"), "stor***tant")
        self.assertEqual(facts.refused_client(self.PAUSED), "stor***tant")
        self.assertTrue(facts.is_client(self.PAUSED, "store-assistant"))
        self.assertTrue(facts.is_client({"user": "store-assistant", "status": 200}, "store-assistant"))

    def test_a_401_of_another_client_or_with_no_client_is_not_the_agents(self):
        other = {**self.PAUSED, "error-message": "Unauthorized (No subscription was found for Client ID: ai-a***tant)"}
        self.assertFalse(facts.is_client(other, "store-assistant"))
        self.assertFalse(facts.is_client({"status": 401, "error-message": "Unauthorized"}, "store-assistant"))
        self.assertEqual(facts.outcome(self.PAUSED)["why"], "No subscription found for stor***tant")


class Amount(unittest.TestCase):
    BODY = sse(delta(id="toolu_1", type="function", function={"name": "refund_order_mcp_Customer-service-tools",
                                                                "arguments": ""}),
               delta(function={"arguments": "{\"order"}), delta(function={"arguments": "Id\": \"ORD-5002\""}),
               delta(function={"arguments": ", \"amou"}), delta(function={"arguments": "nt\": 599, \"reason\": \"x\"}"}))

    def test_the_amount_is_rebuilt_from_the_streamed_chunks_of_the_tool_call(self):
        calls = facts.tool_calls(self.BODY)
        self.assertEqual(calls, [{"name": "refund_order_mcp_Customer-service-tools",
                                  "arguments": {"orderId": "ORD-5002", "amount": 599, "reason": "x"}}])
        self.assertEqual(facts.amount_of(self.BODY, "refund_order"), 599.0)

    def test_no_amount_for_another_tool_a_text_answer_or_nothing(self):
        self.assertIsNone(facts.amount_of(self.BODY, "get_tracking"))
        text = sse({"choices": [{"index": 0, "delta": {"content": "Refunded."}}]})
        self.assertIsNone(facts.amount_of(text, "refund_order"))
        self.assertIsNone(facts.amount_of(None, "refund_order"))

    def test_a_whole_chat_completion_is_read_too(self):
        whole = json.dumps({"choices": [{"message": {"tool_calls": [{"function": {
            "name": "refund_order", "arguments": "{\"orderId\": \"ORD-5002\", \"amount\": 250}"}}]}}]})
        self.assertEqual(facts.amount_of(whole, "refund_order"), 250.0)


class BeforeAfter(unittest.TestCase):
    ROOT = {"name": "POST /llm", "span_id": "a"}

    def test_a_protection_that_ran_leaves_its_span(self):
        spans = [self.ROOT, {"name": "REQUEST policy-pii-filtering", "parent_span_id": "f",
                             "attributes": {"gravitee.policy": "pii-filtering", "gravitee.policy.trigger.executed": "true"}}]
        self.assertTrue(facts.policy_ran(spans, "pii-filtering"))

    def test_a_disabled_protection_leaves_none_and_a_trace_without_its_root_says_nothing_yet(self):
        flow = {"name": "REQUEST flow (api-protections)", "parent_span_id": "a", "attributes": {"flow": "api-protections"}}
        self.assertFalse(facts.policy_ran([self.ROOT, flow], "pii-filtering"))
        self.assertIsNone(facts.policy_ran([flow], "pii-filtering"))

    def test_a_step_whose_condition_did_not_hold_did_not_run(self):
        spans = [self.ROOT, {"name": "REQUEST policy-gapl-authz", "parent_span_id": "a",
                             "attributes": {"gravitee.policy": "gapl-authz", "gravitee.policy.trigger.executed": "false"}}]
        self.assertFalse(facts.policy_ran(spans, "gapl-authz"))


class Budget(unittest.TestCase):
    def test_the_budget_is_read_from_each_document_in_usd(self):
        row = {"additional-metrics": {"long_llm-proxy_current-cost-quota": 2086, "long_llm-proxy_max-cost-budget": 2000,
                                      "long_llm-proxy_cost-window-reset": 1795997950551}}
        self.assertEqual(facts.budget(row), {"spent": 0.002086, "limit": 0.002, "reset_at": 1795997950551})
        rehearsal = {"additional-metrics": {"long_llm-proxy_max-cost-budget": 5000}}
        self.assertEqual(facts.budget(rehearsal)["limit"], 0.005)
        self.assertIsNone(facts.budget({"additional-metrics": {}}))

    def test_a_refusal_states_its_limit_in_its_message(self):
        self.assertEqual(facts.limit_in_message(
            "Cost budget exceeded! Limit is $0.002 per 30 days. Current spend: $0.002086."), 0.002)
        self.assertEqual(facts.usd(0.002086), "$0.002086")

    def test_a_calls_cost_adds_input_output_and_cache_not_reasoning(self):
        row = {"additional-metrics": {"double_llm-proxy_sent-cost": 0.068624, "double_llm-proxy_received-cost": 0.00388,
                                      "double_llm-proxy_reasoning-cost": 0.001}}
        self.assertEqual(facts.cost_of(row), 0.072504)


class Outcome(unittest.TestCase):
    def word(self, row, decision=None):
        o = facts.outcome(row, decision)
        return o["word"], o["tone"], o["code"], o["policy"]

    def test_each_kind_of_call_has_its_word(self):
        am = "additional-metrics"
        cases = [
            ({"status": 400, "error-key": "internal_error", am: {"keyword_content_violations": "MALICIOUS",
                                                                 "keyword_action": "request-blocked"}},
             None, ("Blocked", "deny", 400, "AI - Prompt Guard Rails")),
            ({"status": 403, "error-key": "GAPL_AUTHZ", "error-message": "Your team may not use this model"},
             {"verdict": "NOT_APPLICABLE", "reasons": ["No applicable policy"]},
             ("Denied", "deny", 403, "Authorization Management")),
            ({"status": 200, "error-key": "GAPL_AUTHZ", "error-message": "Unknown technical error"},
             {"verdict": "FORBID", "reasons": ["Forbidden by policy 'Refunds above 500 USD are refused'"]},
             ("Forbid", "deny", 403, "Authorization Management")),
            ({"status": 200, am: {"long_mcp-proxy_response-error-code": -32602,
                                  "keyword_mcp-proxy_tools/call": "export_conversations"}},
             None, ("Refused", "deny", -32602, "MCP ACL")),
            ({"status": 429, "error-key": "COST_BUDGET_EXCEEDED"}, None, ("Refused", "deny", 429, "Cost Rate Limit")),
            ({"status": 429, "error-key": "TOKEN_RATE_LIMIT_TOO_MANY_REQUESTS"}, None,
             ("Refused", "deny", 429, "Token Rate Limit")),
            ({"status": 200, am: {"keyword_human-approval_result": "pending"}}, None,
             ("Waiting", "mask", 200, "Human In the Lead")),
            ({"status": 200, am: {"keyword_human-approval_result": "executed"}}, {"verdict": "PERMIT"},
             ("Approved", "mask", 200, "Human In the Lead")),
            ({"status": 200, am: {"long_pii_total": 5}}, None, ("Masked", "mask", 200, "PII Filtering")),
            ({"status": 200}, {"verdict": "PERMIT", "reasons": ["Permitted by policy 'X#1'"]},
             ("Permit", "ok", 200, "Authorization Management")),
            ({"status": 200}, None, ("Allowed", "ok", 200, None)),
        ]
        for row, decision, expected in cases:
            self.assertEqual(self.word(row, decision), expected, row)

    def test_an_authorization_denial_never_shows_the_gateways_unknown_technical_error(self):
        o = facts.outcome({"status": 200, "error-key": "GAPL_AUTHZ", "error-message": "Unknown technical error"},
                          {"verdict": "NOT_APPLICABLE", "reasons": ["No applicable policy"]})
        self.assertEqual(o["why"], "No policy allows it")

    def test_the_mcp_protocols_own_exchanges_are_neither_refused_nor_decisions(self):
        am = "additional-metrics"
        for row in ({"status": 405, "api-name": "Customer service tools", "api-id": "s"},
                    {"status": 400, "api-id": "s", "api-name": "Customer service tools",
                     am: {"keyword_mcp-proxy_method": "server/discover", "long_mcp-proxy_response-error-code": -32022}},
                    {"status": 200, "error-key": "CLIENT_ABORTED_CHANNEL_CLOSED", "api-id": "s"},
                    {"status": 200, "api-id": HELPDESK, "api-name": "Help desk MCP", am: {"keyword_mcp-proxy_method": "tools/list"}}):
            self.assertTrue(facts.protocol(row), row)
            self.assertFalse(facts.refused(row), row)
        self.assertFalse(facts.protocol(Unauthorized.PAUSED))
        self.assertTrue(facts.refused(Unauthorized.PAUSED))


class Map(unittest.TestCase):
    def test_a_call_finds_its_lane_and_what_answered_it(self):
        llm = {"api-name": "Company LLM proxy", "api-id": "x", "endpoint": "http://llm-egress:8000/ollama/v1/chat/completions",
               "endpoint-response-time-ms": 900}
        self.assertEqual((facts.lane(llm, HELPDESK), facts.system(llm, HELPDESK)), ("llm", "onprem"))
        studio = {"api-name": "Customer service tools", "api-id": "s", "endpoint-response-time-ms": 6,
                  "additional-metrics": {"keyword_mcp-proxy_tools/call": "get_order"}}
        self.assertEqual((facts.lane(studio, HELPDESK), facts.system(studio, HELPDESK)), ("studio", "store"))
        article = {**studio, "endpoint": "http://tap-store:8000/helpdesk/mcp"}
        self.assertEqual(facts.system(article, HELPDESK), "helpdesk")
        refused = {"api-name": "Company LLM proxy", "api-id": "x", "status": 403, "endpoint-response-time-ms": 0}
        self.assertIsNone(facts.system(refused, HELPDESK))
        self.assertIsNone(facts.lane({"api-name": "Store API", "api-id": "y"}, HELPDESK))

    def test_a_tool_is_asked_in_the_same_words_on_every_screen(self):
        self.assertEqual([facts.ask(t) for t in ("catalog.update_product_description", "helpdesk.get_article",
                                                 "hand_over_to_advisor", "get_store_hours")],
                         ["Change a product page", "Read a help desk article", "Pass to an advisor",
                          "Get store hours"])

    def test_a_call_the_gateway_stopped_names_the_system_it_was_for(self):
        catalog = {"api-name": "Marketing tools", "api-id": "m", "endpoint-response-time-ms": 0,
                   "additional-metrics": {"keyword_mcp-proxy_tools/call": "catalog.update_product_description"}}
        self.assertEqual((facts.system(catalog, HELPDESK), facts.target(catalog, HELPDESK)), (None, "store"))
        export = {"api-name": "Help desk MCP", "api-id": HELPDESK, "status": 200,
                  "additional-metrics": {"keyword_mcp-proxy_tools/call": "export_conversations"}}
        self.assertEqual(facts.target(export, HELPDESK), "helpdesk")
        refund = {"api-name": "Customer service tools", "api-id": "s", "endpoint-response-time-ms": 0,
                  "additional-metrics": {"keyword_mcp-proxy_tools/call": "refund_order"}}
        self.assertEqual(facts.target(refund, HELPDESK), "store")
        # reached, it is what answered; a model call stopped at the gateway names no model
        article = {**refund, "endpoint": "http://tap-store:8000/helpdesk/mcp", "endpoint-response-time-ms": 5}
        self.assertEqual(facts.target(article, HELPDESK), "helpdesk")
        self.assertIsNone(facts.target({"api-name": "Company LLM proxy", "api-id": "x", "status": 403}, HELPDESK))


if __name__ == "__main__":
    unittest.main()
