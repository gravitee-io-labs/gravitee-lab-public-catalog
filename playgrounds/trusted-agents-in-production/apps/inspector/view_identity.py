"""01 Identity: every call names who answers for it.

Three lanes, read from the record of the window:
- `agent`: the store assistant as itself: its name and sponsor from the AI catalog (the catalog agent whose identity
  is its OAuth client, else Authorization Management's principal of that client), and its newest call that
  Authorization Management decided with it as the actor (`actor-type AgentIdentity`): the tool, the decision, its
  policy, and the system the call reached, read from the call's own endpoint (facts.target).
- `proofs`: a person through the AI assistant: the subject of the newest decision about one of the chapter's two tools
  made for a person's own token (no actor), and that person's newest decision about each, read from its `verdict`
  (never its `outcome`): `get_tracking` allowed, `catalog.update_product_description` not applicable, enforced as a
  denial.
- `person`: who that person is (name, team), for the caller card; the guide's person until the record names one.

A lane the record does not hold yet carries the guide's next gesture (`next`) instead of a decision.
Read only: the decisions and metrics of the window, the AI catalog and Authorization Management's entities
(Management API GET, cached).
"""
from __future__ import annotations

import asyncio
from typing import Any

import facts
import gamma
from context import GAMMA_API, Context, Window, people, remembered, team_of
from record import DECISION_FIELDS, DECISIONS, RecordError

# Chapter 1 switches no protection on: its proof is in every call
PROTECTIONS = ()

# The chapter's two proofs, in the guide's order: the AI assistant for a person may read an order, not change the catalog
PERMIT_TOOL = "get_tracking"
DENIED_TOOL = "catalog.update_product_description"
TOOLS = (PERMIT_TOOL, DENIED_TOOL)
# What each lane waits for: the guide's gesture that makes it, and the system it is for
NEXT = {"agent": "The store opens, customers write in",
        PERMIT_TOOL: "Sarah asks where her order is",
        DENIED_TOOL: "Sarah asks to change a product page"}
WAITING_FOR = {"agent": "helpdesk", PERMIT_TOOL: "store", DENIED_TOOL: "store"}
# The guide's person and the application she works in, for the caller card before the record names her
GUIDE_PERSON, GUIDE_APP = "Sarah", "AI assistant"
PRODUCT = "Authorization Management"
# The agent's newest decisions searched for one whose call the record already holds (its metrics come a few seconds
# after the decision)
AGENT_DECISIONS = 5
CALL_FIELDS = ["@timestamp", "request-id", "status", "api-id", "api-name", "application-name", "endpoint",
               "endpoint-response-time-ms", "error-key", "additional-metrics.keyword_mcp-proxy_tools/call"]


bare = facts.bare


async def agent_card(ctx: Context) -> dict[str, Any] | None:
    """The agent whose OAuth client is ctx.agent_client_id: {"name", "sponsor"}, from its AI catalog entry, else its
    principal in Authorization Management. None when neither knows it."""
    client = ctx.agent_client_id

    async def read():
        catalog, entities = await asyncio.gather(
            ctx.management.get(f"{GAMMA_API}/modules/aim/catalog/agents", {"perPage": 100}, ttl=60),
            ctx.management.get(f"{GAMMA_API}/modules/authz/entities", {"perPage": 200}, ttl=60))
        agents = [a for a in catalog.get("data") or [] if a.get("id")]
        identities = await asyncio.gather(*(identity(a["id"]) for a in agents))
        return card_of(client, agents, identities, entities.get("data") or [])

    async def identity(agent_id: str) -> dict[str, Any]:
        # an agent of the catalog with no identity linked answers an error: it is not this client's
        try:
            return await ctx.management.get(f"{GAMMA_API}/modules/aim/catalog/agents/{agent_id}/identity", ttl=60)
        except RecordError:
            return {}
    try:
        return await remembered(ctx, "identity:agent", 60, read)
    except RecordError:
        return None


def card_of(client: str, agents: list[dict], identities: list[dict], entities: list[dict]) -> dict[str, Any] | None:
    """The agent's card from the AI catalog (each agent beside its identity) and Authorization Management's
    principals: the catalog agent whose identity's OAuth client is `client`, and the AgentIdentity of that client."""
    entry = next((a for a, i in zip(agents, identities) if (i or {}).get("clientId") == client), None)
    principal = next((e for e in entities if e.get("entityType") == "AgentIdentity"
                      and (e.get("attributes") or {}).get("clientId") == client), None)
    if entry is None and principal is None:
        return None
    entry = entry or {}
    return {"name": (entry.get("definition") or {}).get("name") or (principal or {}).get("displayName"),
            "sponsor": entry.get("sponsorName")}


async def agent_call(ctx: Context, win: Window) -> dict[str, Any] | None:
    """The agent's newest decided call whose metrics the record holds, as its lane draws it; None before any."""
    query = {"bool": {"filter": [win.range(), {"term": {"actor-type": "AgentIdentity"}},
                                 {"term": {"subject-id": ctx.agent_client_id}}]}}
    found = await ctx.record.search(DECISIONS, query, DECISION_FIELDS, AGENT_DECISIONS)
    ids = [d["request-id"] for d in found if d.get("request-id")]
    rows = await ctx.record.metrics([{"terms": {"request-id": ids}}], CALL_FIELDS, len(ids)) if ids else []
    by_id = {r.get("request-id"): r for r in rows}
    decision = next((d for d in found if d.get("request-id") in by_id and d.get("action")), None)
    if decision is None:
        return None
    return lane(decision["action"], decision, by_id[decision["request-id"]], "the store assistant", ctx.helpdesk_mcp)


async def person_decisions(ctx: Context, win: Window) -> list[dict[str, Any]]:
    """The decisions about the chapter's two tools made for a person's own token (no actor), newest first."""
    query = {"bool": {"filter": [win.range(), {"terms": {"action": list(TOOLS)}}, {"term": {"subject-type": "User"}}],
                      "must_not": [{"exists": {"field": "actor-type"}}]}}
    return await ctx.record.search(DECISIONS, query, DECISION_FIELDS, 40)


def pick(decisions: list[dict[str, Any]]) -> tuple[str | None, dict[str, dict[str, Any]]]:
    """The person of the newest decision (newest first in `decisions`), and that person's newest decision about each
    of the chapter's tools. An agent's decision (it names an actor) is never a person's."""
    mine = [d for d in decisions if d.get("action") in TOOLS and not d.get("actor-type") and d.get("subject-id")]
    if not mine:
        return None, {}
    subject = mine[0]["subject-id"]
    out: dict[str, dict[str, Any]] = {}
    for d in mine:
        if d["subject-id"] == subject:
            out.setdefault(d["action"], d)
    return subject, out


def why(v: dict[str, Any], tool: str, who: str | None) -> list:
    """The line under the decision: the deciding policy, whose name is a sentence of its own, or, when none applied,
    what no policy allows."""
    if v["policy"]:
        return [v["policy"]]
    if v["verdict"] in ("PERMIT", "FORBID"):
        return ["Allowed" if v["allowed"] else "Denied"]
    what = "change the catalog" if tool.startswith("catalog.") else f"call {bare(tool)}"
    return ["No policy lets ", {"b": who or "this person"}, f" {what}"]


def lane(tool: str, decision: dict[str, Any] | None, row: dict[str, Any] | None, who: str | None,
         helpdesk_mcp: str, key: str | None = None) -> dict[str, Any]:
    """One decided call as its lane draws it: the request in plain words and the tool, the decision in a plain word
    (never the record's PERMIT or NOT_APPLICABLE), its policy, and the system it reached or was stopped before.
    Without a decision: the guide's next gesture (`next`) for the lane `key`."""
    if decision is None:
        return {"tool": bare(tool), "ask": facts.ask(tool), "waiting": True, "next": NEXT[key or tool],
                "system": WAITING_FOR[key or tool]}
    v = facts.verdict(decision)
    row = row or {}
    # the decision's action names the tool with its namespace (`catalog.`), which says what it is for
    call = {**row, "additional-metrics": {**(row.get("additional-metrics") or {}), "keyword_mcp-proxy_tools/call": tool}}
    return {"tool": bare(tool), "ask": facts.ask(tool), "waiting": False,
            "word": "Allowed" if v["allowed"] else "Denied", "tone": facts.GREEN if v["allowed"] else facts.RED,
            "product": PRODUCT, "why": why(v, tool, who),
            # the call's metrics come a few seconds after its decision: until then, whether it reached is not known
            "reached": facts.reached(row) if row else None,
            "system": facts.target(call, helpdesk_mcp) or WAITING_FOR.get(key or tool),
            "link": gamma.decision(decision["event-id"], decision.get("api-id") or row.get("api-id") or "")["url"]
            if decision.get("event-id") else None}


async def email_of(ctx: Context, win: Window, subject: str) -> str | None:
    """A subject Authorization Management no longer knows (Access Management was seeded again since): the email
    the LLM proxy recorded as `user` on a model call decided for the same subject."""
    found = await ctx.record.search(DECISIONS, {"bool": {"filter": [
        win.range(), {"term": {"subject-id": subject}}, {"term": {"resource-type": "Model"}}]}}, ["request-id"], 1)
    if not found or not found[0].get("request-id"):
        return None
    rows = await ctx.record.metrics([{"term": {"request-id": found[0]["request-id"]}}], ["user"], 1)
    user = rows[0].get("user") if rows else None
    return user if user and "@" in user else None


async def data(ctx: Context, win: Window) -> dict[str, Any]:
    card, names, agent, found = await asyncio.gather(
        agent_card(ctx), people(ctx), agent_call(ctx, win), person_decisions(ctx, win))

    subject, chosen = pick(found)
    person = names.get(subject or "") or {}
    if subject and not person:
        email = await email_of(ctx, win, subject)
        person = names.get(email or "") or ({"email": email} if email else {})
    ids = [d["request-id"] for d in chosen.values() if d.get("request-id")]
    rows, team = await asyncio.gather(
        ctx.record.metrics([{"terms": {"request-id": ids}}], CALL_FIELDS, len(ids)) if ids else _none([]),
        team_of(ctx, win, person.get("email")))
    by_id = {r.get("request-id"): r for r in rows}
    name = person.get("name")
    app = next((r.get("application-name") for r in rows if r.get("application-name")), None)
    return {
        "agent": {"name": (card or {}).get("name"), "sponsor": (card or {}).get("sponsor"),
                  "call": agent or lane("agent", None, None, None, ctx.helpdesk_mcp, "agent")},
        "person": {"first": name.split(" ")[0] if name else GUIDE_PERSON, "name": name, "team": team,
                   "app": app or GUIDE_APP, "known": bool(subject)},
        "proofs": [lane(t, chosen.get(t), by_id.get((chosen.get(t) or {}).get("request-id")), team,
                        ctx.helpdesk_mcp) for t in TOOLS],
    }


async def _none(value: Any) -> Any:
    return value
