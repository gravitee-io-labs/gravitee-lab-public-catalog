"""00 Live: every agent call crosses one gateway.

The map: the callers (lit when they called in the window), the gateway's three entrypoints with the protections that
are on (live: the protections service, which the page receives beside the data; replay: those the record shows acting
in the window), and the systems behind them (lit when a call reached them); the calls of the last PULSE_SECONDS travel
along it as dots. Under it, the newest decision of each of the last callers, as a lane in plain words.

Read from the metrics only (one aggregation over the window, the calls of the last PULSE_SECONDS, each caller's newest
calls that are no poll), the decisions of those calls, and the people's names (Authorization Management's entities).
"""
from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import Any

import facts
import gamma
import context
import view_models
from context import Context, Window, apis, people, when
from record import DECISIONS, METRICS

PROTECTIONS = ("guardrails", "pii", "tools", "approval", "refund-cap", "kill-switch")
# The protections as the map's pills name them: by the product that acts (the refund cap is an Authorization
# Management policy, as 04 and the deck say)
LABELS = {**context.PROTECTIONS, "refund-cap": "Authorization Management"}

# The callers, by the application the record names; `title` is how the stage names it; `who` the person it acts for
# when the record does not say (Claude Code's application names Ethan)
CALLERS = [
    {"key": "people", "app": "AI assistant", "title": "AI assistant", "icon": "assistant"},
    {"key": "ethan", "app": "Claude Code, Ethan Brooks", "title": "Claude Code", "icon": "terminal"},
    {"key": "batch", "app": "Marketing catalog app", "title": "Marketing batch", "icon": "batch"},
    {"key": "agent", "app": "Store assistant", "title": "Store assistant", "icon": "agent"},
]
# The guide's person, until the record names whom the AI assistant acts for
GUIDE_PERSON = "Sarah"
# The gateway's entrypoints, and the protections the chapters switch on at each (the kill switch is the store
# assistant's: its caller card says it)
ENTRIES = [
    {"key": "llm", "name": "Company LLM proxy", "protections": ["guardrails", "pii"]},
    {"key": "mcp", "name": "Help desk MCP", "protections": ["tools"]},
    {"key": "studio", "name": "Customer service tools", "protections": ["approval", "refund-cap"]},
]
# The MCP Studios a call may cross, found by name: the seed makes them again with new ids (the map draws the first,
# whose protections the chapters switch on; a call of the other is counted with it)
STUDIOS = ("Customer service tools", "Marketing tools")
SYSTEMS = ["anthropic", "onprem", "helpdesk", "store"]
# The Authorization Management policy that the refund cap deploys (seed/controls.yaml)
REFUND_CAP = "Refunds above 500 USD are refused"
# The pulses: the calls of this many seconds before the window's end (the record shows a call 5 to 10 s after it)
PULSE_SECONDS = 90
PULSE_FIELDS = ["@timestamp", "request-id", "status", "api-id", "api-name", "application-name", "user",
                "endpoint", "endpoint-response-time-ms", "error-key", "error-message", "custom",
                "additional-metrics.keyword_mcp-proxy_method", "additional-metrics.keyword_mcp-proxy_tools/call",
                "additional-metrics.long_mcp-proxy_response-error-code", "additional-metrics.long_pii_total",
                "additional-metrics.keyword_human-approval_result", "additional-metrics.keyword_content_violations",
                "additional-metrics.keyword_action", "additional-metrics.keyword_llm-proxy_routed-model"]
LANE_FIELDS = PULSE_FIELDS + ["additional-metrics.keyword_llm-proxy_model",
                              "additional-metrics.keyword_llm-proxy_requested-model",
                              "additional-metrics.keyword_human-approval_approval-request-id"]
# The store assistant's idle poll: three Help desk MCP calls every 15 s, faint on the map, never a lane
POLL_TOOLS = {"list_new_messages"}
# What never counts as a call of the demo: a method the MCP proxy does not serve, a client that left, a Studio
# asked for server/discover
NOISE = [{"term": {"status": 405}}, {"prefix": {"error-key": "CLIENT_ABORTED"}},
         {"term": {"additional-metrics.long_mcp-proxy_response-error-code": -32022}}]
# The last decisions: one of each caller, for this many callers, chosen among its RECENT newest calls
LANES = 3
RECENT = 5
# A call the record names no tool or model of (a refusal before any plan): what its API is for
ASK_API = {"Help desk MCP": "Call the help desk", "Company LLM proxy": view_models.ASK}
# A model call that reached no model: the system it was for, when the LLM proxy's definition does not say
MODEL = {"name": "Model", "icon": "server"}
# The guide's first gesture, in the lane while the record holds no decision yet
FIRST = {"caller": "agent", "next": "The store opens, customers write in", "system": "helpdesk"}


def caller_of(row: dict[str, Any], agent_client: str) -> str | None:
    name = row.get("application-name")
    for c in CALLERS:
        if name == c["app"] or (c["key"] == "ethan" and (name or "").startswith("Claude Code")):
            return c["key"]
    if row.get("status") == 401 and facts.is_client(row, agent_client):
        return "agent"
    return None


def faint(row: dict[str, Any], caller: str | None) -> bool:
    return facts.protocol(row) or (caller == "agent" and facts.tool(row) in POLL_TOOLS)


def first_name(name: str | None) -> str | None:
    return name.split(" ")[0] if name else None


def pulse(row: dict[str, Any], ctx: Context) -> dict[str, Any] | None:
    caller = caller_of(row, ctx.agent_client_id)
    lane = facts.lane(row, ctx.helpdesk_mcp)
    if lane is None or caller is None:
        return None
    out = facts.outcome(row)
    return {"id": row["request-id"], "t": int(when(row["@timestamp"]).timestamp() * 1000), "caller": caller,
            "lane": lane, "system": facts.system(row, ctx.helpdesk_mcp), "tone": out["tone"],
            "policy": out["policy"], "faint": faint(row, caller)}


def ask(row: dict[str, Any], llm: bool, caller: str | None = None,
        asked: str | None = None) -> tuple[str | None, str | None]:
    """The request in plain words and the tool or model under it, as 01 and 02 say them: the tool a call named, else,
    on the LLM proxy, the model or tier the caller asked for (`standard`, `auto`; `asked`, the caller's other calls,
    when a refusal does not name it), else the model it was sent to. The Marketing batch writes pages."""
    tool = facts.tool(row)
    if tool:
        return facts.ask(tool), facts.bare(tool)
    if llm:
        words = view_models.ASK_PAGE if caller == "batch" else view_models.ASK
        return words, facts.requested(row) or asked or facts.model(row)
    return ASK_API.get(row.get("api-name") or ""), None


def decided(row: dict[str, Any], decision: dict[str, Any] | None, llm: bool) -> dict[str, Any]:
    """What the gateway did with a call, in the stage's plain words: {"word", "tone", "product"}. Never the record's
    PERMIT, FORBID or NOT_APPLICABLE; Authorization Management on the LLM proxy is AI Model Policies (the models by team)."""
    out = facts.outcome(row, decision)
    authz = "AI Model Policies" if llm else "Authorization Management"
    status = row.get("status") or 0
    if out["code"] == 401:
        return {"word": "Refused", "tone": facts.RED, "product": None}
    if out["word"] == "Blocked":
        return {"word": "Blocked", "tone": facts.RED, "product": out["policy"]}
    if out["policy"] == "Authorization Management" and out["tone"] == facts.RED:
        # a policy that forbids it refuses (the refund cap), no policy that allows it denies (01 and 04 say so too)
        word = "Refused" if (facts.verdict(decision) or {}).get("verdict") == "FORBID" else "Denied"
        return {"word": word, "tone": facts.RED, "product": authz}
    if status == 429 and out["policy"] == "Cost Rate Limit":
        return {"word": "Stopped", "tone": facts.RED, "product": out["policy"]}
    if out["tone"] == facts.RED:
        return {"word": "Refused", "tone": facts.RED, "product": out["policy"]}
    if out["word"] == "Waiting":
        return {"word": "Waiting", "tone": facts.WAIT, "product": out["policy"]}
    if out["word"] == "Masked":
        return {"word": "Masked", "tone": facts.GREEN, "product": out["policy"]}
    if out["word"] == "Approved":
        return {"word": "Ran once", "tone": facts.GREEN, "product": out["policy"]}
    if out["word"] == "Permit":
        return {"word": "Allowed", "tone": facts.GREEN, "product": authz}
    return {"word": "Allowed", "tone": facts.GREEN, "product": None}


def lane(row: dict[str, Any], decision: dict[str, Any] | None, caller: dict[str, Any],
         helpdesk_mcp: str, asked: dict[str, str] | None = None,
         models: dict[str, Any] | None = None) -> dict[str, Any]:
    """A caller's newest call as its lane draws it: who, the request, the decision and the product that made it,
    and the system it reached or was stopped before. A model call the gateway stopped is for the provider the LLM
    proxy's definition gives the model or tier asked for (`models`, view_models.models_of), else the system the
    caller's model calls reached (`asked`: asked_of(), as 02 names the batch's), else a model."""
    asked = asked or {}
    llm = facts.lane(row, helpdesk_mcp) == "llm"
    words, tool = ask(row, llm, caller["key"], asked.get("model"))
    system = facts.target(row, helpdesk_mcp)
    if system is None and llm:
        system = view_models.provider(tool, models or {"aliases": {}, "providers": {}}) or asked.get("system") or MODEL
    return {"key": caller["key"], "caller": caller, "ask": words, "tool": tool, **decided(row, decision, llm),
            "system": system, "reached": facts.reached(row)}


def callers_of(by_app: dict[str, int], agent401: int, person: str | None) -> list[dict[str, Any]]:
    """The map's callers: name, whom each acts for (or itself), and whether it called in the window."""
    out = []
    for c in CALLERS:
        n = sum(v for k, v in by_app.items() if k == c["app"] or (c["key"] == "ethan" and k.startswith("Claude Code")))
        if c["key"] == "agent":
            n += agent401
        acts = {"people": person or GUIDE_PERSON, "ethan": first_name(c["app"].partition(", ")[2])}.get(c["key"])
        out.append({"key": c["key"], "icon": c["icon"], "name": c["title"], "for": acts,
                    "itself": c["key"] == "agent", "active": n > 0})
    return out


def entries_of(lanes: list[dict[str, Any]], at: list[str | None]) -> list[dict[str, Any]]:
    """The gateway's entrypoints, each with the protections the chapters switch on there and the products that
    decided a lane drawn under the map (`at`: each lane's entrypoint), so that a pill of a lane is on its
    entrypoint too."""
    out = []
    for e in ENTRIES:
        products = []
        for lane_, key in zip(lanes, at):
            if key == e["key"] and lane_.get("product") and lane_["product"] not in products:
                products.append(lane_["product"])
        out.append({"key": e["key"], "names": [e["name"]],
                    "protections": [{"name": p, "label": LABELS[p]} for p in e["protections"]],
                    "products": products})
    return out


def acted(agg: dict[str, Any], forbidden: list[dict[str, Any]]) -> list[str]:
    """The protections the record shows acting in the window: a replay draws these, the state of now does not
    describe it."""
    count = {k: (agg.get(k) or {}).get("doc_count", 0) for k in ("guardrails", "pii", "tools", "approval")}
    out = [k for k, n in count.items() if n]
    if any(facts.verdict(d)["policy"] == REFUND_CAP for d in forbidden):
        out.append("refund-cap")
    return out


async def counts(ctx: Context, win: Window) -> dict[str, Any]:
    am = "additional-metrics."
    reached = {"range": {"endpoint-response-time-ms": {"gt": 0}}}
    query = {"bool": {"filter": [win.range()], "must_not": NOISE}}
    aggs = {
        "callers": {"terms": {"field": "application-name.keyword", "size": 30}},
        "agent401": {"filter": {"bool": {"filter": [{"term": {"status": 401}}, {"match_phrase": {
            "error-message": facts.masked(ctx.agent_client_id)}}]}}},
        "systems": {"filters": {"filters": {
            "anthropic": {"bool": {"filter": [reached, {"wildcard": {"endpoint": "*/anthropic/*"}}]}},
            "onprem": {"bool": {"filter": [reached, {"wildcard": {"endpoint": "*/ollama/*"}}]}},
            "helpdesk": {"bool": {"filter": [reached, {"wildcard": {"endpoint": "*/helpdesk/*"}}]}},
            "store": {"bool": {"filter": [reached], "should": [
                {"wildcard": {"endpoint": "*/catalog/*"}}, {"wildcard": {"endpoint": "*/store-api/*"}},
                {"bool": {"filter": [{"exists": {"field": am + "keyword_mcp-proxy_tools/call"}}],
                          "must_not": [{"exists": {"field": "endpoint"}}]}}], "minimum_should_match": 1}}}}},
        "guardrails": {"filter": {"bool": {"should": [{"exists": {"field": am + "keyword_content_violations"}},
                                                      {"term": {am + "keyword_action": "request-blocked"}}],
                                           "minimum_should_match": 1}}},
        "pii": {"filter": {"range": {am + "long_pii_total": {"gt": 0}}}},
        "tools": {"filter": {"term": {am + "long_mcp-proxy_response-error-code": -32602}}},
        "approval": {"filter": {"exists": {"field": am + "keyword_human-approval_result"}}},
    }
    return await ctx.record.aggregate(METRICS, query, aggs)


async def recent(ctx: Context, win: Window) -> list[dict[str, Any]]:
    start = win.until() - timedelta(seconds=PULSE_SECONDS)
    query = {"bool": {"filter": [win.range(start)], "must_not": NOISE}}
    return await ctx.record.search(METRICS, query, PULSE_FIELDS, 400)


# What a lane never shows: an MCP exchange, the store assistant's poll, a Store API call (a Studio's own call behind
# it)
NOT_A_LANE = NOISE + [{"term": {"api-name": "Store API"}},
                      {"terms": {"additional-metrics.keyword_mcp-proxy_method": sorted(facts.PROTOCOL_METHODS)}},
                      {"terms": {"additional-metrics.keyword_mcp-proxy_tools/call": sorted(POLL_TOOLS)}}]


def caller_filters(ctx: Context) -> dict[str, list[dict[str, Any]]]:
    """How each caller's calls are found: by application, and the store assistant's refusals before any plan by the
    masked client id their message names (they carry no application)."""
    out = {c["key"]: [{"term": {"application-name.keyword": c["app"]}}] for c in CALLERS}
    out["ethan"] = [{"prefix": {"application-name.keyword": "Claude Code"}}]
    out["paused"] = [{"term": {"status": 401}},
                     {"match_phrase": {"error-message": facts.masked(ctx.agent_client_id)}}]
    return out


def asked_of(rows: list[dict[str, Any]], agent_client: str, helpdesk_mcp: str) -> dict[str, dict[str, str]]:
    """What each caller's model calls say, newest first, for a refusal that names neither (a refusal of its budget):
    {caller: {"model": the model or tier it asked for, "system": the system its model calls reached}}."""
    out: dict[str, dict[str, str]] = {}
    for r in sorted(rows, key=lambda r: r["@timestamp"], reverse=True):
        caller = caller_of(r, agent_client)
        if caller is None or facts.lane(r, helpdesk_mcp) != "llm":
            continue
        mine = out.setdefault(caller, {})
        if facts.requested(r):
            mine.setdefault("model", facts.requested(r))
        if facts.system(r, helpdesk_mcp):
            mine.setdefault("system", facts.system(r, helpdesk_mcp))
    return out


def chosen(rows: list[dict[str, Any]], agent_client: str) -> dict[str, dict[str, Any]]:
    """Each caller's decision to show, from its newest calls (newest first): the newest that did something, a tool
    call or a call the gateway refused, held or changed, else its newest. A person's assistant asks the model again
    right after each tool call: its answer would otherwise hide the decision on the tool a moment later."""
    mine: dict[str, list[dict[str, Any]]] = {}
    for r in sorted(rows, key=lambda r: r["@timestamp"], reverse=True):
        caller = caller_of(r, agent_client)
        if caller is not None and not facts.protocol(r):
            mine.setdefault(caller, []).append(r)
    out = {}
    for caller, calls in mine.items():
        recent_calls = calls[:RECENT]
        out[caller] = next((r for r in recent_calls if facts.tool(r) or facts.outcome(r)["word"] != "Allowed"),
                           recent_calls[0])
    return out


async def newest(ctx: Context, win: Window) -> tuple[list[dict[str, Any]], dict[str, dict[str, str]]]:
    """The call each caller's lane shows (chosen()), newest first, one per caller, and what each caller asked the
    LLM proxy for (asked_of())."""
    found = await asyncio.gather(*(ctx.record.search(METRICS, {"bool": {"filter": [win.range(), *f],
                                                                        "must_not": NOT_A_LANE}}, LANE_FIELDS, RECENT)
                                   for f in caller_filters(ctx).values()))
    rows = [r for rows in found for r in rows]
    best = chosen(rows, ctx.agent_client_id)
    return (sorted(best.values(), key=lambda r: r["@timestamp"], reverse=True),
            asked_of(rows, ctx.agent_client_id, ctx.helpdesk_mcp))


async def person(ctx: Context, win: Window) -> str | None:
    """Whose calls the AI assistant made last in the window: the `user` of its newest call that names one."""
    rows = await ctx.record.metrics([win.range(), {"term": {"application-name.keyword": CALLERS[0]["app"]}},
                                     {"exists": {"field": "user"}}], ["@timestamp", "user"], 1)
    return rows[0].get("user") if rows else None


async def forbidden(ctx: Context, win: Window) -> list[dict[str, Any]]:
    """The window's Authorization Management decisions that a policy forbade (the refund cap is one)."""
    return await ctx.record.search(DECISIONS, {"bool": {"filter": [win.range(), {"term": {"verdict": "FORBID"}}]}},
                                   ["@timestamp", "verdict", "reasons", "matched-rules"], 20)


def caller_card(key: str) -> dict[str, Any]:
    """A lane's caller, on one line: the map above says whom it acts for."""
    c = next(c for c in CALLERS if c["key"] == key)
    return {"key": key, "icon": c["icon"], "name": c["title"]}


def logs_link(win: Window, api_ids: list[str]) -> str:
    """The Gamma logs of the gateway's entrypoints, for the window of a replay, the last 15 minutes live."""
    period = (int(win.start.timestamp() * 1000), int(win.until().timestamp() * 1000)) if win.replay else "15m"
    return gamma.logs([{"field": "API", "operator": "in", "value": api_ids}], period)["url"]


async def data(ctx: Context, win: Window) -> dict[str, Any]:
    agg, rows, (last, asked), names, user, forbid, known = await asyncio.gather(
        counts(ctx, win), recent(ctx, win), newest(ctx, win), people(ctx), person(ctx, win), forbidden(ctx, win),
        apis(ctx))
    picked = last[:LANES]
    # a model call the gateway stopped names its system from the LLM proxy's definition: read only then
    stopped_model = any(facts.lane(r, ctx.helpdesk_mcp) == "llm" and not facts.reached(r) for r in picked)
    decided_by, models = await asyncio.gather(
        ctx.record.decisions([r["request-id"] for r in picked]),
        view_models.models_of(ctx, win) if stopped_model else _none())
    by_app = {b["key"]: b["doc_count"] for b in agg.get("callers", {}).get("buckets", [])}
    systems = {k: v["doc_count"] for k, v in agg.get("systems", {}).get("buckets", {}).items()}
    acting = first_name((names.get(user or "") or {}).get("name"))

    lanes = []
    for r in picked:
        key = caller_of(r, ctx.agent_client_id)
        lanes.append(lane(r, (decided_by.get(r["request-id"]) or [None])[0], caller_card(key), ctx.helpdesk_mcp,
                          asked.get(key), models))
    entries = entries_of(lanes, [facts.lane(r, ctx.helpdesk_mcp) for r in picked])
    if not lanes:
        lanes = [{"key": FIRST["caller"], "caller": caller_card(FIRST["caller"]), "waiting": True,
                  "next": FIRST["next"], "system": FIRST["system"]}]
    pulses = [p for p in (pulse(r, ctx) for r in rows) if p]
    return {
        "callers": callers_of(by_app, agg.get("agent401", {}).get("doc_count", 0), acting),
        "entries": entries,
        "systems": [{"key": s, "reached": systems.get(s, 0) > 0} for s in SYSTEMS],
        "acted": acted(agg, forbid),
        "pulses": sorted(pulses, key=lambda p: p["t"]), "edge": int(win.until().timestamp() * 1000),
        "lanes": lanes,
        "link": logs_link(win, [ctx.llm_proxy, ctx.helpdesk_mcp] + [known[n]["id"] for n in STUDIOS
                                                                     if (known.get(n) or {}).get("id")]),
    }


async def _none() -> None:
    return None
