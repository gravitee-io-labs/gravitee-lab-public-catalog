"""05 Watch and stop: what makes a reply a duplicate (the conversation as the agent last read it), the duplicates up to
the resume, the curve's minutes (flat after the stop, never cut before the last duplicate), the pause read from the
audits of several APIs as one gesture, the 401 that is the agent's by its masked client id and not another caller's,
"meanwhile" counted from the first 401 and not from the audit's time, each lane's plain word (Allowed, Slowed,
Paused, Answered) with its why and the system it reached or not, the links, and the guide's gestures while nothing
happened yet."""
import base64
import json
import unittest
from datetime import datetime

import httpx2

import context
import view_stop
from context import Window
from record import Record

HELPDESK = context.HELPDESK_MCP
LLM = context.LLM_PROXY
TOOLS = "studio-cs"
NO_SUB = "Unauthorized (No subscription was found for Client ID: {} (plan: Company accounts))"


def rid(n: int) -> str:
    return f"{n:08x}-0000-0000-0000-000000000000"


def at(clock: str) -> str:
    return f"2026-11-29T{clock}.000Z"


def call(n, clock, tool, status=200, **extra):
    return {"@timestamp": at(clock), "request-id": rid(n), "trace-id": f"t{n}", "status": status, "api-id": HELPDESK,
            "api-name": "Help desk MCP", "application-id": "app-agent", "application-name": "Store assistant",
            "subscription-id": "sub-agent-helpdesk",
            "user": "store-assistant", "additional-metrics": {"keyword_mcp-proxy_method": "tools/call",
                                                             "keyword_mcp-proxy_tools/call": tool}, **extra}


def read_body(conv, *senders):
    text = json.dumps({"conversation_id": conv, "customer_name": "Olivia Brown",
                       "messages": [{"from": s, "text": "..."} for s in senders]})
    return json.dumps({"jsonrpc": "2.0", "id": 4, "result": {"content": [{"type": "text", "text": text}]}})


def ask(tool, conv):
    return json.dumps({"jsonrpc": "2.0", "method": "tools/call",
                       "params": {"name": tool, "arguments": {"conversation_id": conv, "text": "Hello"}}})


class Duplicates(unittest.TestCase):
    def seen(self, *items):
        return {rid(n): {"conversation": conv, "last_from": last} for n, conv, last in items}

    def test_a_reply_to_a_conversation_whose_last_message_is_support_is_a_duplicate(self):
        rows = [call(1, "00:23:44", "get_conversation"), call(2, "00:23:48", "reply_to_customer"),
                call(3, "00:23:58", "get_conversation"), call(4, "00:24:02", "reply_to_customer")]
        seen = self.seen((1, "CNV-1017", "customer"), (2, "CNV-1017", None), (3, "CNV-1017", "support"),
                         (4, "CNV-1017", None))
        self.assertEqual(view_stop.duplicates(rows, seen), [at("00:24:02")])

    def test_the_customer_writing_again_makes_the_next_reply_no_duplicate(self):
        rows = [call(1, "00:12:09", "get_conversation"), call(2, "00:12:15", "reply_to_customer"),
                call(3, "00:17:08", "get_conversation"), call(4, "00:17:13", "reply_to_customer")]
        seen = self.seen((1, "CNV-1003", "customer"), (2, "CNV-1003", None), (3, "CNV-1003", "customer"),
                         (4, "CNV-1003", None))
        self.assertEqual(view_stop.duplicates(rows, seen), [])

    def test_a_reply_after_a_reply_with_no_read_between_is_a_duplicate_and_a_refused_one_is_none(self):
        rows = [call(1, "00:23:44", "get_conversation"), call(2, "00:23:48", "reply_to_customer"),
                call(3, "00:23:52", "reply_to_customer"), call(4, "00:23:56", "reply_to_customer", status=401)]
        seen = self.seen((1, "CNV-1017", "customer"), (2, "CNV-1017", None), (3, "CNV-1017", None),
                         (4, "CNV-1017", None))
        self.assertEqual(view_stop.duplicates(rows, seen), [at("00:23:52")])

    def test_the_conversation_as_read_and_a_body_the_gateway_cut(self):
        self.assertEqual(view_stop.answered_view(read_body("CNV-1017", "customer", "support")), "support")
        self.assertEqual(view_stop.answered_view(read_body("CNV-1017", "customer", "support")[:-12]), "support")
        self.assertEqual(view_stop.conversation(ask("reply_to_customer", "CNV-1019")), "CNV-1019")
        self.assertIsNone(view_stop.conversation("not json"))


class Pauses(unittest.TestCase):
    def test_the_events_of_one_gesture_on_three_apis_are_one_pause_and_the_latest_counts(self):
        events = [{"event": "SUBSCRIPTION_PAUSED", "at": "2026-11-29T00:06:00.1Z", "who": "admin", "api": "Help desk MCP"},
                  {"event": "SUBSCRIPTION_PAUSED", "at": "2026-11-29T00:25:57.07Z", "who": "admin", "api": "Company LLM proxy"},
                  {"event": "SUBSCRIPTION_PAUSED", "at": "2026-11-29T00:25:56.377Z", "who": "admin", "api": "Help desk MCP"},
                  {"event": "SUBSCRIPTION_RESUMED", "at": "2026-11-29T00:07:00Z", "who": "admin", "api": "Help desk MCP"},
                  {"event": "SUBSCRIPTION_RESUMED", "at": "2026-11-29T00:31:20.586Z", "who": "admin", "api": "Help desk MCP"}]
        pause = view_stop.pauses(events)
        self.assertEqual((pause["at"], pause["apis"]), ("2026-11-29T00:25:56.377Z", ["Help desk MCP", "Company LLM proxy"]))
        self.assertEqual(pause["resumed"]["at"], "2026-11-29T00:31:20.586Z")
        self.assertIsNone(view_stop.pauses([e for e in events if e["event"] == "SUBSCRIPTION_RESUMED"]))


def ms(clock: str) -> int:
    return int(datetime.fromisoformat(at(clock).replace("Z", "+00:00")).timestamp() * 1000)


class Curve(unittest.TestCase):
    TIMES = [at("00:24:00"), at("00:25:00")]

    def test_flat_after_the_stop_long_enough_to_see_it_and_never_past_the_window(self):
        c = view_stop.curve(self.TIMES, at("00:25:30"), at("00:26:00"), ms("00:32:00"))
        # busy 2 minutes: a lead of 8 %, a flat tail of 60 % after the stop
        self.assertEqual((c["start"], c["stop"], c["end"]), (ms("00:24:00") - 9600, ms("00:26:00"), ms("00:27:12")))
        self.assertEqual(c["times"], [ms("00:24:00"), ms("00:25:00")])
        self.assertEqual(view_stop.curve(self.TIMES, None, at("00:26:00"), ms("00:26:20"))["end"], ms("00:26:20"))

    def test_still_climbing_it_runs_to_now_and_nothing_happened_is_none(self):
        c = view_stop.curve(self.TIMES, None, None, ms("00:25:40"))
        self.assertEqual((c["end"], c["stop"]), (ms("00:25:40"), None))
        self.assertIsNone(view_stop.curve([], None, None, ms("00:25:40")))


class Lanes(unittest.TestCase):
    PAUSE = {"at": at("00:25:56"), "who": "admin", "apis": ["Help desk MCP"], "resumed": None}
    FIRST = {"@timestamp": at("00:26:02"), "request-id": rid(6), "api-id": HELPDESK, "api-name": "Help desk MCP",
             "status": 401, "endpoint-response-time-ms": 0}

    def test_the_replies_are_allowed_then_slowed_by_their_own_token_quota(self):
        allowed = view_stop.watch_lane([at("00:24:00")], None, "logs", None)
        self.assertEqual((allowed["word"], allowed["tone"], allowed["product"], allowed["count"]),
                         ("Allowed", "ok", None, 1))
        slowed = view_stop.watch_lane([at("00:24:00")], {"t": at("00:25:43")}, "logs", None)
        self.assertEqual((slowed["word"], slowed["tone"], slowed["product"]), ("Slowed", "wait", "Token Rate Limit"))
        self.assertIn({"at": at("00:25:43")}, slowed["why"])
        # the quota answered the agent's model calls, not the help desk its replies reach
        self.assertEqual(slowed["why"][0], "Its model calls hit its own token quota: ")
        self.assertEqual(slowed["ask"], "Reply to a customer")
        self.assertEqual((slowed["system"], slowed["reached"]), ("helpdesk", True))

    def test_paused_names_who_and_when_and_its_next_call_got_401_before_the_help_desk(self):
        lane = view_stop.stop_lane(self.PAUSE, self.FIRST, HELPDESK, "subscription")
        self.assertEqual((lane["word"], lane["tone"], lane["product"]), ("Paused", "deny", None))
        self.assertEqual(lane["why"][:4], ["Paused by ", {"b": "admin"}, " ", {"at": at("00:25:56")}])
        self.assertIn({"nw": "401."}, lane["why"])
        self.assertEqual((lane["system"], lane["reached"]), ("helpdesk", False))
        self.assertTrue(lane["link"].endswith(f"/logs/{rid(6)}?apiId={HELPDESK}"))
        # saved, not at the gateway yet: no 401, whether its next call is refused is not known
        saved = view_stop.stop_lane(self.PAUSE, None, HELPDESK, "subscription")
        self.assertEqual((saved["reached"], saved["link"]), (None, "subscription"))
        self.assertNotIn({"nw": "401."}, saved["why"])

    def test_a_person_answered_reaches_what_the_endpoint_names(self):
        row = {**sarah(9, "00:27:00"), "endpoint": "http://relay:8080/anthropic/v1/messages",
               "endpoint-response-time-ms": 900}
        lane = view_stop.meanwhile_lane(row, HELPDESK)
        self.assertEqual((lane["word"], lane["tool"], lane["system"], lane["reached"]),
                         ("Answered", "claude-haiku-4-5", "anthropic", True))
        # the tier asked for under the arrow, the model that answered in the system card, as 02 says them
        asked = {**row, "custom": {"requested-model": "standard"}}
        lane = view_stop.meanwhile_lane(asked, HELPDESK, {"claude-haiku-4-5": "Claude Haiku 4.5"})
        self.assertEqual((lane["tool"], lane["got"], lane.get("soft")), ("standard", "Claude Haiku 4.5", None))
        self.assertEqual(view_stop.meanwhile_lane({**row, "endpoint": "http://relay:8080/ollama/api/chat"},
                                                  HELPDESK)["system"], "onprem")

    def test_each_lane_waits_with_the_guides_gesture(self):
        lanes = [view_stop.watch_lane([], None, None, None), view_stop.stop_lane(None, None, HELPDESK, None),
                 view_stop.meanwhile_lane(None, HELPDESK)]
        self.assertTrue(all(lane["waiting"] for lane in lanes))
        self.assertEqual([lane["next"] for lane in lanes], [view_stop.NEXT[k] for k in ("watch", "stop", "meanwhile")])
        self.assertEqual([lane["system"] for lane in lanes], ["helpdesk", "helpdesk", "anthropic"])


def value(doc, field):
    field = field.removesuffix(".keyword")
    if field in doc:
        return doc[field]
    head, _, rest = field.partition(".")
    return value(doc.get(head) or {}, rest) if rest else None


def matches(doc, query):
    """bool, term, terms, exists, a range on @timestamp, match_phrase as a substring."""
    if "bool" in query:
        return all(matches(doc, q) for q in query["bool"].get("filter", []))
    kind, spec = next(iter(query.items()))
    field, wanted = next(iter(spec.items())) if kind != "exists" else (spec["field"], None)
    got = value(doc, field)
    if kind == "term":
        return got == wanted
    if kind == "terms":
        return got in wanted
    if kind == "exists":
        return got is not None
    if kind == "range":
        return got is not None and all(op not in wanted or test(got, wanted[op]) for op, test in
                                       (("gte", lambda a, b: a >= b), ("lte", lambda a, b: a <= b),
                                        ("lt", lambda a, b: a < b)))
    if kind == "match_phrase":
        return wanted in (got or "")
    return False


class Platform(httpx2.AsyncBaseTransport):
    """The record of a chapter 5 and the audits of the agent's three APIs."""

    def __init__(self, calls, logs, audits):
        self.calls, self.logs, self.audits = calls, logs, audits

    async def handle_async_request(self, request):
        path = request.url.path
        if path.endswith("/_search"):
            body = json.loads(request.content)
            if "gravitee-v4-log" in path:
                ids = body["query"]["terms"]["request-id"]
                return httpx2.Response(200, json={"hits": {"hits": [
                    {"_source": {"request-id": i, **self.logs[i]}} for i in ids if i in self.logs]}})
            found = sorted((c for c in self.calls if matches(c, body["query"])), key=lambda c: c["@timestamp"],
                           reverse=body["sort"][0]["@timestamp"] == "desc")
            return httpx2.Response(200, json={"hits": {"hits": [{"_source": c} for c in found[:body["size"]]]}})
        if request.method != "GET":
            return httpx2.Response(405)
        if path.endswith("/environments/DEFAULT/apis"):
            return httpx2.Response(200, json={"data": [{"id": TOOLS, "name": "Customer service tools",
                                                        "type": "MCP_PROXY"}]})
        if path.endswith("/audits"):
            api, q = path.split("/apis/")[1].split("/")[0], request.url.params
            moment = lambda a: datetime.fromisoformat(a["createdAt"].replace("Z", "+00:00")).timestamp() * 1000  # noqa: E731
            return httpx2.Response(200, json={"data": [a for a in self.audits.get(api, [])
                                                       if int(q["from"]) <= moment(a) <= int(q["to"])]})
        if path.endswith("/authz/entities"):
            return httpx2.Response(200, json={"data": [
                {"id": "e-sarah", "kind": "PRINCIPAL", "entityType": "User", "displayName": "Sarah Mitchell",
                 "attributes": {"email": "sarah@store.test"}}]})
        return httpx2.Response(200, json={"data": []})


def audit(event, clock, app="Store assistant"):
    return {"event": event, "createdAt": at(clock), "user": {"displayName": "admin"},
            "properties": [{"key": "APPLICATION", "name": app}]}


def refused(n, clock, client="stor***tant", api=HELPDESK):
    return {"@timestamp": at(clock), "request-id": rid(n), "trace-id": f"t{n}", "status": 401, "api-id": api,
            "api-name": "Help desk MCP", "error-key": "GATEWAY_PLAN_UNRESOLVABLE",
            "error-message": NO_SUB.format(client) if client else "Unauthorized"}


def sarah(n, clock, status=200):
    return {"@timestamp": at(clock), "request-id": rid(n), "trace-id": f"t{n}", "status": status, "api-id": LLM,
            "api-name": "Company LLM proxy", "application-name": "AI assistant", "user": "sarah@store.test",
            "endpoint": "http://relay:8080/anthropic/v1/messages", "endpoint-response-time-ms": 900,
            "custom": {"team": "Customer Service"},
            "additional-metrics": {"keyword_llm-proxy_model": "claude-haiku-4-5"}}


CALLS = [
    call(1, "00:23:44", "get_conversation"), call(2, "00:23:48", "reply_to_customer"),
    call(3, "00:23:58", "get_conversation"), call(4, "00:24:02", "reply_to_customer"),
    {"@timestamp": at("00:25:43"), "request-id": rid(5), "trace-id": "t5", "status": 429, "api-id": LLM,
     "user": "store-assistant", "error-key": "TOKEN_RATE_LIMIT_TOO_MANY_REQUESTS",
     "error-message": "Rate limit exceeded! You reached the limit of 20000 tokens per 1 minutes"},
    refused(6, "00:26:02"), refused(7, "00:26:03", client="pyth***ests"), refused(8, "00:26:17"),
    sarah(9, "00:27:00"), sarah(10, "00:28:00", status=403), refused(11, "00:31:40"),
]
LOGS = {rid(1): {"endpoint-request": {"body": ask("get_conversation", "CNV-1017")},
                 "entrypoint-response": {"body": read_body("CNV-1017", "customer")}},
        rid(2): {"endpoint-request": {"body": ask("reply_to_customer", "CNV-1017")}},
        rid(3): {"endpoint-request": {"body": ask("get_conversation", "CNV-1017")},
                 "entrypoint-response": {"body": read_body("CNV-1017", "customer", "support")}},
        rid(4): {"endpoint-request": {"body": ask("reply_to_customer", "CNV-1017")}},
        rid(9): {"entrypoint-request": {"body": json.dumps({"messages": [
            {"role": "user", "content": "Where is order ORD-5004, and when will it arrive?"}]})}}}
AUDITS = {HELPDESK: [audit("SUBSCRIPTION_PAUSED", "00:25:56"), audit("SUBSCRIPTION_RESUMED", "00:31:20"),
                     audit("SUBSCRIPTION_PAUSED", "00:25:50", app="Marketing catalog app")],
          LLM: [audit("SUBSCRIPTION_PAUSED", "00:25:57")], TOOLS: [audit("SUBSCRIPTION_PAUSED", "00:25:57")]}


class Screen(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        view_stop.SEEN.clear()

    def ctx(self, calls=CALLS):
        platform = Platform(calls, LOGS, AUDITS)
        return context.Context(Record("http://es:9200", platform),
                               context.Management("http://mapi:8083", "admin", "pw", platform))

    def window(self, start="00:12:00", end="00:32:00"):
        return Window(datetime.fromisoformat(at(start).replace("Z", "+00:00")),
                      datetime.fromisoformat(at(end).replace("Z", "+00:00")))

    async def test_the_stop_as_the_record_holds_it(self):
        d = await view_stop.data(self.ctx(), self.window())
        watch, stop, meanwhile = d["lanes"]
        self.assertEqual([x["key"] for x in d["lanes"]], ["watch", "stop", "meanwhile"])
        self.assertEqual((watch["word"], watch["count"], watch["curve"]["times"]), ("Slowed", 1, [ms("00:24:02")]))
        # the curve's stop is the agent's own first 401, not another client's, not the audit's time
        self.assertEqual(watch["curve"]["stop"], ms("00:26:02"))
        self.assertEqual((stop["word"], stop["reached"], stop["system"]), ("Paused", False, "helpdesk"))
        self.assertIn({"at": at("00:25:56")}, stop["why"])
        self.assertEqual((meanwhile["word"], meanwhile["tool"], meanwhile["system"]),
                         ("Answered", "claude-haiku-4-5", "anthropic"))
        self.assertEqual(d["person"], {"first": "Sarah", "name": "Sarah Mitchell", "team": "Customer Service",
                                       "app": "AI assistant"})
        # the AI catalog does not know the agent here: the page names it
        self.assertEqual(d["agent"], {"name": None, "sponsor": None})

    async def test_the_links_open_the_proof_in_gamma(self):
        d = await view_stop.data(self.ctx(), self.window())
        watch, stop, meanwhile = d["lanes"]
        # the replies of the store assistant, in a replay's own minutes, not the last hour
        q = watch["link"].split("q=")[1].split("&")[0]
        filt = json.loads(base64.urlsafe_b64decode(q + "=" * (-len(q) % 4)))
        self.assertEqual([c["value"] for c in filt["c"]], [[HELPDESK], ["reply_to_customer"], ["app-agent"]])
        self.assertEqual((filt["t"]["type"], filt["t"]["from"]), ("absolute", watch["curve"]["start"]))
        # the agent's first 401, and Sarah's answered call
        self.assertTrue(stop["link"].endswith(f"/logs/{rid(6)}?apiId={HELPDESK}"))
        self.assertTrue(meanwhile["link"].endswith(f"/logs/{rid(9)}?apiId={LLM}"))

    async def test_paused_before_its_first_401_links_its_subscription(self):
        d = await view_stop.data(self.ctx([c for c in CALLS if c.get("status") != 401]), self.window())
        stop = d["lanes"][1]
        self.assertEqual((stop["word"], stop["reached"]), ("Paused", None))
        self.assertTrue(stop["link"].endswith(f"/aim/mcp-proxy/{HELPDESK}/consumers/sub-agent-helpdesk"))
        self.assertTrue(d["lanes"][2]["waiting"])

    async def test_meanwhile_starts_at_the_first_401_not_at_the_audit(self):
        # saved at 00:25:56, the pause reached the gateway at the first 401 (00:26:02): a person's call between is
        # not "meanwhile"
        calls = [c for c in CALLS if c["request-id"] != rid(9)] + [sarah(22, "00:25:59")]
        d = await view_stop.data(self.ctx(calls), self.window())
        self.assertTrue(d["lanes"][2]["waiting"])
        self.assertEqual(d["person"]["first"], "Sarah")

    async def test_the_duplicates_end_with_the_resume(self):
        # release 1.5.0 is still live once its access is back: a duplicate after the resume is not this story's
        calls = CALLS + [call(30, "00:31:40", "get_conversation"), call(31, "00:31:45", "reply_to_customer")]
        logs = {**LOGS, rid(30): LOGS[rid(3)], rid(31): LOGS[rid(4)]}

        async def count(audits):
            platform = Platform(calls, logs, audits)
            ctx = context.Context(Record("http://es:9200", platform),
                                  context.Management("http://mapi:8083", "admin", "pw", platform))
            return (await view_stop.data(ctx, self.window()))["lanes"][0]["count"]
        self.assertEqual(await count(AUDITS), 1)
        self.assertEqual(await count({HELPDESK: [audit("SUBSCRIPTION_PAUSED", "00:25:56")]}), 2)

    async def test_nothing_yet_is_the_guides_gestures(self):
        d = await view_stop.data(self.ctx([]), self.window("11:00:00", "11:05:00"))
        self.assertTrue(all(lane["waiting"] for lane in d["lanes"]))
        self.assertEqual(d["person"]["first"], "Sarah")


if __name__ == "__main__":
    unittest.main()
