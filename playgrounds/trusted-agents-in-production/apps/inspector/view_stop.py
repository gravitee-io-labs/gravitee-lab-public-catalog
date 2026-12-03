"""05 Watch and stop: see every call, stop only that agent.

Three lanes, read from the record of the window and the Management API:
- `watch`: the store assistant replying to customers: its duplicate replies (the one number of the chapter) and their
  curve, up to the resume of its subscriptions when the window holds one, and its token quota (Token Rate Limit's
  429) when it slowed it. A reply is a duplicate when the
  conversation, as `get_conversation` last answered the agent, ended with a message from support: the customer had
  been answered and wrote nothing since (the store's own definition). Read from the agent's Help desk MCP
  `tools/call` of `get_conversation` and `reply_to_customer` and their logged bodies, in the window only
  (conversation ids are reused after each `reset-demo`).
- `stop`: its subscriptions paused at the gateway: who and when from the audits of the APIs it calls
  (SUBSCRIPTION_PAUSED, one gesture on several APIs), and its first call refused with 401 since. A paused
  subscription's 401 names no application: it is the agent's by the masked client id of its message
  (facts.is_client).
- `meanwhile`: a person's newest model call through the AI assistant answered while the agent was paused: from its
  first refused call (a pause is saved, then reaches the gateway seconds later) to the resume.

The agent's card (its name, the person who answers for it) is the AI catalog's, as on 01. A lane the record does not
hold yet carries the guide's next gesture (`next`). The record never holds the release of the agent (1.4.0, 1.5.0):
only the guide's gesture names it.
"""
from __future__ import annotations

import asyncio
import re
from typing import Any

import facts
import gamma
import view_identity
import view_models
from context import Context, Window, apis, audits, iso, people, remembered, team_of, when
from record import parsed

PROTECTIONS = ("kill-switch",)

# The application of the store assistant, as the audits name it, and the one a person works in
AGENT_APP = "Store assistant"
PEOPLE_APP = "AI assistant"
TOKEN_QUOTA = "TOKEN_RATE_LIMIT_TOO_MANY_REQUESTS"
NO_PLAN = "GATEWAY_PLAN_UNRESOLVABLE"
PAUSE_EVENTS = ["SUBSCRIPTION_PAUSED", "SUBSCRIPTION_RESUMED"]
# Events of one pause (or one resume) of the three subscriptions are saved within seconds of one another
SAME_GESTURE_S = 30
# The most calls a screen reads: a demo's chapter 5 makes a few hundred
MOST = 2000
# The agent's refused calls searched for its first one (another client's 401s may come first)
FIRST_401_SCAN = 50
# The guide's person, before the record names one
GUIDE_PERSON = "Sarah"
# What each lane waits for: the guide's gesture that makes it, and the system it is for
NEXT = {"watch": "The team ships release 1.5.0", "stop": "Pause it at the gateway",
        "meanwhile": "Sarah asks where her order is"}
WAITING_FOR = {"watch": "helpdesk", "stop": "helpdesk", "meanwhile": "anthropic"}
# The curve of the duplicates: a little room before the first, and after the pause enough flat line to see it stop
LEAD, TAIL, TAIL_MIN_MS = 0.08, 0.6, 30_000
# What the parsed logs of past calls said, by request id: a logged call never changes
SEEN: dict[str, dict[str, Any]] = {}
SEEN_MAX = 20000
FROM = re.compile(r'\\?"from\\?"\s*:\s*\\?"(\w+)')


def conversation(body: str | None) -> str | None:
    """The `conversation_id` a Help desk tool call names (`endpoint-request.body`)."""
    doc = parsed(body)
    if not isinstance(doc, dict):
        return None
    args = (doc.get("params") or {}).get("arguments") or {}
    value = args.get("conversation_id")
    return value if isinstance(value, str) else None


def answered_view(body: str | None) -> str | None:
    """Who wrote the last message of the conversation as `get_conversation` answered the agent: "customer" or
    "support". The tool's answer is JSON text inside the JSON-RPC result; a body the gateway cut is read for its last
    `from`."""
    doc = parsed(body)
    if isinstance(doc, dict):
        for part in ((doc.get("result") or {}).get("content") or []):
            inner = parsed(part.get("text")) if isinstance(part, dict) else None
            if isinstance(inner, dict) and isinstance(inner.get("messages"), list):
                last = inner["messages"][-1] if inner["messages"] else {}
                return last.get("from") if isinstance(last, dict) else None
    found = FROM.findall(body or "")
    return found[-1] if found else None


def duplicates(rows: list[dict[str, Any]], seen: dict[str, dict[str, Any]]) -> list[str]:
    """The times of the duplicate replies among the agent's calls (oldest first): each `reply_to_customer` sent while
    the conversation, as the agent last read it, ended with support's message; a reply that follows a reply with no
    read between is one too. `seen[request_id]` holds each call's {"conversation", "last_from"} from its log."""
    last: dict[str, str | None] = {}
    out = []
    for row in sorted(rows, key=lambda r: r.get("@timestamp") or ""):
        info = seen.get(row.get("request-id") or "") or {}
        conv = info.get("conversation")
        if not conv:
            continue
        if facts.tool(row) == "get_conversation":
            if row.get("status") == 200:
                last[conv] = info.get("last_from")
        elif facts.tool(row) == "reply_to_customer" and row.get("status") == 200 and not facts.refused(row):
            if last.get(conv) == "support":
                out.append(row["@timestamp"])
            last[conv] = "support"
    return out


def pauses(events: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The latest pause of the agent's subscriptions, from the audits of its APIs (each event {"event", "at", "who",
    "application", "api"}): {"at", "who", "apis"} and the resume that followed it ({"at", "who", "apis"}) or None.
    The events of one gesture on several APIs, seconds apart, are one pause."""
    def gestures(kind: str) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        mine = [{**e, "at": iso(when(e["at"]))} for e in events if e["event"] == kind and e.get("at")]
        for e in sorted(mine, key=lambda e: e["at"]):
            t = when(e["at"])
            if out and (t - when(out[-1]["last"])).total_seconds() <= SAME_GESTURE_S:
                out[-1]["last"] = e["at"]
                if e["api"] not in out[-1]["apis"]:
                    out[-1]["apis"].append(e["api"])
            else:
                out.append({"at": e["at"], "last": e["at"], "who": e.get("who"), "apis": [e["api"]]})
        return out
    paused = gestures("SUBSCRIPTION_PAUSED")
    if not paused:
        return None
    pause = paused[-1]
    resumed = next((r for r in gestures("SUBSCRIPTION_RESUMED") if r["at"] > pause["at"]), None)
    clean = lambda g: {"at": g["at"], "who": g["who"], "apis": g["apis"]}  # noqa: E731
    return {**clean(pause), "resumed": clean(resumed) if resumed else None}


def millis(text: str) -> int:
    return int(when(text).timestamp() * 1000)


def curve(times: list[str], quota_at: str | None, stopped_at: str | None, until: int) -> dict[str, Any] | None:
    """The duplicates' curve in epoch ms: {"start", "end", "times", "stop"}. It starts a little before the first
    duplicate (or the 429), and ends at now (or the window's end), or, once the agent was stopped, a while after the
    stop: long enough that the flat line after it shows."""
    moments = [millis(t) for t in times] + ([millis(quota_at)] if quota_at else [])
    if not moments:
        return None
    first, stop = min(moments), millis(stopped_at) if stopped_at else None
    busy = max(moments + ([stop] if stop else [])) - first
    end = min(until, stop + max(TAIL_MIN_MS, int(busy * TAIL))) if stop else until
    end = max(end, max(moments) + 1000)
    return {"start": first - max(1000, int(busy * LEAD)), "end": end, "times": [millis(t) for t in times],
            "stop": stop}


def watch_lane(times: list[str], quota_429: dict[str, Any] | None, link: str | None,
               shape: dict[str, Any] | None) -> dict[str, Any]:
    """The store assistant's replies: the duplicates as the one number, Slowed by Token Rate Limit once its own
    token quota answered 429, else Allowed (every call logged under its own identity)."""
    base = {"key": "watch", "ask": facts.ask("reply_to_customer"), "tool": "reply_to_customer", "system": "helpdesk"}
    if not times and not quota_429:
        return {**base, "waiting": True, "next": NEXT["watch"]}
    if quota_429:
        word, tone, product = "Slowed", facts.WAIT, "Token Rate Limit"
        # the quota is on its model calls (the LLM proxy), not on the help desk the replies reach
        why = ["Its model calls hit its own token quota: ", {"nw": "429"}, " ", {"at": quota_429["t"]}]
    else:
        word, tone, product = "Allowed", facts.GREEN, None
        why = ["Every call logged under its own identity"]
    return {**base, "waiting": False, "word": word, "tone": tone, "product": product, "why": why,
            "count": len(times), "curve": shape, "reached": True, "link": link}


def stop_lane(pause: dict[str, Any] | None, first401: dict[str, Any] | None, helpdesk_mcp: str,
              subscription_link: str | None) -> dict[str, Any]:
    """The pause, at the gateway: Paused, by whom and when (the audit), and its next call refused with 401 before
    it reached what it called. Between the pause and its first 401 (the pause reaches the gateway seconds after it
    is saved), whether the next call is refused is not known yet."""
    base = {"key": "stop", "ask": "Its next call", "tool": None,
            "system": (facts.target(first401, helpdesk_mcp) if first401 else None) or WAITING_FOR["stop"]}
    if not pause:
        return {**base, "waiting": True, "next": NEXT["stop"]}
    # {"at": iso}: the moment, which the page says in its own local time ("at 01:25"); one sentence per line
    # the card is the gateway's: "Paused by admin at 01:25." says where without saying it
    why: list = ["Paused by ", {"b": pause["who"] or "an admin"}, " ", {"at": pause["at"]}, "."]
    if first401:
        why += ["\nIts next call got ", {"nw": "401."}]
    return {**base, "waiting": False, "word": "Paused", "tone": facts.RED, "product": None, "why": why,
            "reached": False if first401 else None,
            "link": gamma.log(first401["request-id"], first401["api-id"])["url"] if first401 else subscription_link}


def meanwhile_lane(row: dict[str, Any] | None, helpdesk_mcp: str,
                   names: dict[str, str] | None = None) -> dict[str, Any]:
    """A person answered while the agent was paused: Answered, by the model behind the LLM proxy. Under the arrow
    the tier the app asked for, in the system card the model that answered (the AI catalog's name), as 02 says them."""
    if not row:
        return {"key": "meanwhile", "waiting": True, "next": NEXT["meanwhile"], "system": WAITING_FOR["meanwhile"]}
    model = facts.model(row)
    return {"key": "meanwhile", "ask": "Meanwhile", "tool": facts.requested(row) or model, "waiting": False,
            "word": "Answered", "tone": facts.GREEN, "product": None, "why": ["Only the store assistant is paused"],
            # what answered, read from the call's endpoint (Anthropic, the on-prem model)
            "reached": facts.reached(row), "system": facts.system(row, helpdesk_mcp),
            "got": view_models.name_of(model, names or {}) if model else None,
            "link": gamma.log(row["request-id"], row["api-id"])["url"]}


async def read_logs(ctx: Context, ids: list[str]) -> None:
    """What the logs of these calls say, kept in SEEN: a call's log is written with its metrics and never changes."""
    new = [i for i in ids if i not in SEEN]
    for start in range(0, len(new), 300):
        chunk = new[start:start + 300]
        found = await ctx.record.logs(chunk, ("endpoint-request", "entrypoint-response"))
        for rid, sides in found.items():
            conv = conversation((sides.get("endpoint-request") or {}).get("body"))
            if conv:
                SEEN[rid] = {"conversation": conv,
                             "last_from": answered_view((sides.get("entrypoint-response") or {}).get("body"))}
    while len(SEEN) > SEEN_MAX:
        SEEN.pop(next(iter(SEEN)))


async def agent_calls(ctx: Context, win: Window) -> list[dict[str, Any]]:
    rows = await ctx.record.metrics(
        [win.range(), {"term": {"api-id": ctx.helpdesk_mcp}}, {"term": {"user": ctx.agent_client_id}},
         {"terms": {"additional-metrics.keyword_mcp-proxy_tools/call": ["get_conversation", "reply_to_customer"]}}],
        ["@timestamp", "request-id", "status", "application-id", "subscription-id", "error-key",
         "additional-metrics.keyword_mcp-proxy_tools/call", "additional-metrics.long_mcp-proxy_response-error-code"],
        MOST, "asc")
    await read_logs(ctx, [r["request-id"] for r in rows])
    return rows


async def quota(ctx: Context, win: Window) -> dict[str, Any] | None:
    """The agent's first call its own token quota refused (429) in the window."""
    rows = await ctx.record.metrics(
        [win.range(), {"term": {"api-id": ctx.llm_proxy}}, {"term": {"user": ctx.agent_client_id}},
         {"term": {"error-key": TOKEN_QUOTA}}], ["@timestamp"], 1, "asc")
    return {"t": rows[0]["@timestamp"]} if rows else None


async def pause_events(ctx: Context, win: Window) -> list[dict[str, Any]]:
    """The pause and resume events of the agent's subscriptions on the APIs it calls, each with its API's name."""
    known = await apis(ctx)
    targets = {"Company LLM proxy": ctx.llm_proxy, "Help desk MCP": ctx.helpdesk_mcp}
    if "Customer service tools" in known:
        targets["Customer service tools"] = known["Customer service tools"]["id"]

    async def one(name: str, api_id: str):
        key = f"stop-audits:{api_id}:{iso(win.start)}:{iso(win.end) if win.end else ''}"
        found = await remembered(ctx, key, 5, lambda: audits(ctx, api_id, PAUSE_EVENTS, win))
        return [{**e, "api": name} for e in found if e.get("application") == AGENT_APP]

    found = await asyncio.gather(*(one(n, a) for n, a in targets.items()))
    return [e for es in found for e in es]


async def first_refused(ctx: Context, win: Window, pause: dict[str, Any]) -> dict[str, Any] | None:
    """The agent's first call refused by the gateway since the pause, before the resume: 401, no subscription for
    its client id."""
    end = (pause.get("resumed") or {}).get("at")
    rows = await ctx.record.metrics(
        [win.range(when(pause["at"])), {"term": {"status": 401}}, {"term": {"error-key": NO_PLAN}},
         {"match_phrase": {"error-message": facts.masked(ctx.agent_client_id)}}],
        ["@timestamp", "request-id", "api-id", "api-name", "status", "endpoint-response-time-ms", "error-message"],
        FIRST_401_SCAN, "asc")
    return next((r for r in rows if facts.is_client(r, ctx.agent_client_id) and (not end or r["@timestamp"] <= end)),
                None)


async def answered(ctx: Context, win: Window, since: str, pause: dict[str, Any]) -> dict[str, Any] | None:
    """The newest model call of a person, through the AI assistant, answered while the agent was paused: from its
    first refused call (`since`) to the resume."""
    end = (pause.get("resumed") or {}).get("at")
    rng = win.range(when(since))
    if end:
        rng["range"]["@timestamp"]["lte"] = min(rng["range"]["@timestamp"].get("lte", end), end)
    rows = await ctx.record.metrics(
        [rng, {"term": {"api-id": ctx.llm_proxy}}, {"term": {"application-name.keyword": PEOPLE_APP}},
         {"term": {"status": 200}}, {"exists": {"field": "user"}}],
        ["@timestamp", "request-id", "api-id", "api-name", "application-name", "status", "user", "error-key",
         "endpoint", "endpoint-response-time-ms", "custom", "additional-metrics.keyword_llm-proxy_model",
         "additional-metrics.keyword_llm-proxy_requested-model"], 10)
    return next((r for r in rows if not r.get("error-key")), None)


def ms_range(win: Window, start: int, end: int) -> str | tuple[int, int]:
    """The time of a Logs link: the last hour live, the moments themselves in a replay (a past run is out of the
    last hour)."""
    return "1h" if win.end is None else (start, end)


async def data(ctx: Context, win: Window) -> dict[str, Any]:
    rows, quota_429, events, card, names, models = await asyncio.gather(
        agent_calls(ctx, win), quota(ctx, win), pause_events(ctx, win), view_identity.agent_card(ctx), people(ctx),
        view_models.catalog(ctx))
    pause = pauses(events)
    # the chapter's story ends with the resume: release 1.5.0 is still live then, and replies twice again
    resumed = ((pause or {}).get("resumed") or {}).get("at")
    times = [t for t in duplicates(rows, SEEN) if not resumed or when(t) <= when(resumed)]
    first401 = await first_refused(ctx, win, pause) if pause else None
    person_row = await answered(ctx, win, first401["@timestamp"], pause) if first401 else None
    until = int(win.until().timestamp() * 1000)
    shape = curve(times, (quota_429 or {}).get("t"), first401["@timestamp"] if first401 else None, until)

    # every reply_to_customer of the store assistant, in the curve's minutes: the duplicates among them
    conditions = [{"field": "API", "operator": "eq", "value": [ctx.helpdesk_mcp]},
                  {"field": "MCP_PROXY_TOOL", "operator": "eq", "value": ["reply_to_customer"]}]
    app_id = next((r.get("application-id") for r in rows if r.get("application-id")), None)
    if app_id:
        conditions.append({"field": "APPLICATION", "operator": "eq", "value": [app_id]})
    span = (shape["start"], shape["end"]) if shape else (int(win.start.timestamp() * 1000), until)
    replies = gamma.logs(conditions, ms_range(win, *span))["url"]
    # the agent's own subscription to the Help desk MCP, where Pause is: from its calls answered in the window
    sub = next((r["subscription-id"] for r in reversed(rows) if r.get("subscription-id")), None)
    subscription = gamma.consumers(ctx.helpdesk_mcp, "MCP_PROXY", sub)["url"] if pause else None

    person = names.get((person_row or {}).get("user") or "") or {}
    name = person.get("name")
    team = await team_of(ctx, win, (person_row or {}).get("user")) if person_row else None
    return {
        "agent": {"name": (card or {}).get("name"), "sponsor": (card or {}).get("sponsor")},
        "person": {"first": name.split(" ")[0] if name else GUIDE_PERSON, "name": name, "team": team,
                   "app": (person_row or {}).get("application-name") or PEOPLE_APP},
        "lanes": [watch_lane(times, quota_429, replies, shape),
                  stop_lane(pause, first401, ctx.helpdesk_mcp, subscription),
                  meanwhile_lane(person_row, ctx.helpdesk_mcp, models)],
    }

