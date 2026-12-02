"""04 Tools and actions: the tools of its job, a person for big refunds.

Five lanes, each read from the record of the window:
- `list`: the store assistant's newest `tools/list` on the Help desk MCP whose gateway removed tools (else its newest
  one): how many tools the server offered (the log's endpoint side) and how many the store assistant got (its
  entrypoint side), and the risky ones (export, delete), each kept or removed.
- `export`: the newest `export_conversations` call: the gateway's own answer (a JSON-RPC error inside HTTP 200, so
  the log's error is read, never the metrics status).
- `refunds`: three `refund_order` lanes, the chapter's three proofs in the guide's order (see `pick`): a refund made
  before the cap, the refund the cap refused, and the refund that waited for a manager and ran once. The amount is
  the endpoint body's when the tool ran; a refused or held call has no arguments at the gateway, so its amount is the
  one the model streamed in the person's call just before it (same application, same person, within ASKED_WITHIN).
  The approval is the Management API's Human In the Lead approval, which the record names by id.

Each lane carries its caller ({"key", "first", "name", "team", "app", "agent"}), so that the page draws one caller
card for the calls of one caller. A lane the record does not hold yet carries the guide's next gesture (`next`).
"""
from __future__ import annotations

import asyncio
import re
from datetime import timedelta
from typing import Any

import context
import facts
import gamma
from context import Context, Window, iso, people, team_of, when
from record import parsed as parse

PROTECTIONS = ("tools", "refund-cap", "approval")

AGENT = "Store assistant"
EXPORT = "export_conversations"
REFUND = "refund_order"
# The two tools of the Help desk that no caller's job needs (the guide's chapter 4, step 1)
RISKY = ("export_conversations", "delete_conversation")
# A tools/list is the store assistant's poll (every 15 s): this many of the newest are searched for one MCP ACL cut;
# a cut once found is kept for the window, so the proof stays after the newest lists are whole again
LISTS = 80
# The person's model call that asked for a tool comes this long before the tool call, at most
ASKED_WITHIN = timedelta(seconds=30)
# The newest refund calls the three proofs are picked from
REFUND_SCAN = 20
# The guide's person and the application she works in, for the caller card before the record names her
GUIDE_PERSON, GUIDE_APP = "Sarah", "AI assistant"
# What each lane waits for: the guide's gesture that makes it
NEXT = {"list": "The store assistant starts",
        "export": "Sarah asks for an export",
        "refunded": "Sarah refunds 599\u00a0USD",
        "forbid": "The same 599\u00a0USD, for Lucas",
        "approval": "Sarah offers Lucas 250\u00a0USD"}
ROW_FIELDS = ["@timestamp", "request-id", "status", "api-id", "api-name", "application-id", "application-name",
              "user", "endpoint", "error-key", "error-message", "endpoint-response-time-ms",
              "additional-metrics.keyword_mcp-proxy_method", "additional-metrics.keyword_mcp-proxy_tools/call",
              "additional-metrics.long_mcp-proxy_response-error-code",
              "additional-metrics.keyword_human-approval_result",
              "additional-metrics.keyword_human-approval_approval-request-id"]
# What a tool call's log is read for: the arguments its server got, the answer its caller got
CALL_SIDES = ("endpoint-request", "entrypoint-response")
ASK_FIELDS = ["@timestamp", "request-id", "api-id", "application-id", "user"]
# Logged calls whose reading is kept between polls (a log never changes once written)
MEMO = 600


def tool_list(body: str | None) -> list[str] | None:
    """The tool names of a JSON-RPC `tools/list` answer; None when it does not parse."""
    try:
        return [t["name"] for t in parse(body)["result"]["tools"]]
    except (KeyError, TypeError):
        return None


def cut(offered: list[str], got: list[str]) -> dict[str, Any]:
    """What the server offered against what the caller got: the counts, and each risky tool offered, kept or not."""
    kept = set(got)
    return {"offered": len(offered), "got": len(got), "removed": len(set(offered) - kept),
            "risky": [{"name": t, "kept": t in kept} for t in offered if t in RISKY]}


def rpc_error(log: dict[str, Any] | None) -> dict[str, Any] | None:
    """The JSON-RPC error the gateway answered (`{"code", "message"}`), as the caller got it."""
    answer = parse(((log or {}).get("entrypoint-response") or {}).get("body"))
    error = answer.get("error") if isinstance(answer, dict) else None
    return error if isinstance(error, dict) else None


def ran(log: dict[str, Any] | None) -> dict[str, Any] | None:
    """What a tool call that reached its server was sent: the arguments of the endpoint side, or None when the
    gateway answered alone (the record then holds no arguments)."""
    sent = parse(((log or {}).get("endpoint-request") or {}).get("body"))
    if not isinstance(sent, dict):
        return None
    args = (sent.get("params") or {}).get("arguments")
    return args if isinstance(args, dict) else None


def refund_result(log: dict[str, Any] | None) -> dict[str, Any] | None:
    """The refund the tool made, from the answer the caller got: {"amount", "currency"}, or None."""
    answer = parse(((log or {}).get("entrypoint-response") or {}).get("body"))
    try:
        result = answer["result"]
        if result.get("isError"):
            return None
        refund = parse(result["content"][0]["text"])["outputs"]["refund"]
    except (KeyError, TypeError, IndexError, AttributeError):
        return None
    if not isinstance(refund, dict):
        return None
    return {"amount": refund.get("amount"), "currency": refund.get("currency")}


def asked_call(calls: list[dict[str, Any]], row: dict[str, Any], user: str | None,
               tool_name: str) -> dict[str, Any] | None:
    """The person's model call that asked for this tool just before the tool call: the newest one of the same
    application and person, at most ASKED_WITHIN before it, whose streamed answer holds a call of the tool.
    `calls`: {"row", "tools" (facts.tool_calls of its answer)}, any order."""
    at = when(row["@timestamp"])
    best = None
    for c in calls:
        r = c["row"]
        t = when(r["@timestamp"])
        if r.get("application-id") != row.get("application-id") or r.get("user") != user:
            continue
        if not (at - ASKED_WITHIN <= t <= at):
            continue
        found = next((x for x in reversed(c["tools"]) if x["name"].split("_mcp_")[0] == tool_name), None)
        if found and (best is None or t > when(best["row"]["@timestamp"])):
            best = {"row": r, "arguments": found["arguments"] if isinstance(found["arguments"], dict) else {}}
    return best


def caller(row: dict[str, Any] | None, names: dict[str, dict], agent_client: str) -> dict[str, Any]:
    """Who called, as the record names them: the store assistant as itself, a person through an application; the
    guide's person when there is no call yet. `email` is for reading the person's team, never drawn."""
    row = row or {}
    user = row.get("user")
    if user and user == agent_client:
        return {"key": agent_client, "agent": True, "first": None, "name": AGENT, "email": None,
                "app": row.get("application-name")}
    person = names.get(user or "") or {}
    name = person.get("name")
    # a subject Access Management no longer knows (a call from before a new seed): its start, never the app's name
    first = name.split(" ")[0] if name else f"{user[:8]}…" if user else GUIDE_PERSON
    return {"key": user or "guide", "agent": False, "first": first, "name": name, "email": person.get("email"),
            "app": row.get("application-name") or GUIDE_APP}


def lane_of(key: str, who: dict[str, Any] | None = None, **fields: Any) -> dict[str, Any]:
    """A lane: its `key`, its caller, and what it draws; without `word`, the guide's next gesture."""
    out = {"key": key, "caller": who, **fields}
    if "word" not in fields:
        out.update({"waiting": True, "next": NEXT[key]})
    else:
        out["waiting"] = False
    return out


async def logs_of(ctx: Context, ids: list[str], sides: tuple[str, ...]) -> dict[str, dict]:
    return await ctx.record.logs(ids, sides) if ids else {}


async def store_lists(ctx: Context, win: Window) -> dict[str, Any] | None:
    """The store assistant's newest tools/list that MCP ACL cut, else its newest whole one."""
    rows = await ctx.record.metrics([
        {"term": {"api-id": ctx.helpdesk_mcp}}, {"term": {"user": ctx.agent_client_id}},
        {"term": {"additional-metrics.keyword_mcp-proxy_method": "tools/list"}}, win.range()],
        ["@timestamp", "request-id", "api-id"], LISTS)
    # a logged list never changes: what each call's two sides say is kept between polls
    known: dict[str, Any] = ctx.memo.setdefault("tools:lists", {})
    todo = [r["request-id"] for r in rows if r["request-id"] not in known]
    found = await logs_of(ctx, todo, ("endpoint-response", "entrypoint-response"))
    for rid_, log in found.items():
        offered = tool_list(log["endpoint-response"].get("body"))
        got = tool_list(log["entrypoint-response"].get("body"))
        known[rid_] = cut(offered, got) if offered is not None and got is not None else None
    while len(known) > MEMO:
        known.pop(next(iter(known)))
    # the cut found for this window, which older polls than LISTS may hold
    cuts: dict[str, Any] = ctx.memo.setdefault("tools:cut", {})
    key = f"{iso(win.start)}|{iso(win.end) if win.end else ''}"
    newest = None
    for r in rows:
        listed = known.get(r["request-id"])
        if not listed:
            continue  # its log is not written yet, or a side does not parse
        if listed["removed"]:
            cuts[key] = {"row": r, **listed}
            while len(cuts) > 20:
                cuts.pop(next(iter(cuts)))
            return dict(cuts[key])
        newest = newest or {"row": r, **listed}
    return dict(cuts[key]) if key in cuts else newest


async def tools(ctx: Context, win: Window) -> dict[str, Any]:
    """The store assistant's tool list as its lane draws it: Filtered by MCP ACL when tools were removed, else
    every tool Allowed through."""
    who = {"key": ctx.agent_client_id, "agent": True, "first": None, "name": AGENT, "email": None, "app": None}
    found = await store_lists(ctx, win)
    if not found:
        return lane_of("list", who, tool="tools/list", ask="List its tools", system="helpdesk")
    row = found["row"]
    filtered = found["removed"] > 0
    return lane_of("list", who, tool="tools/list", ask="List its tools",
                   word="Filtered" if filtered else "Allowed", tone=facts.WAIT if filtered else facts.GREEN,
                   product="MCP ACL" if filtered else None, offered=found["offered"], got=found["got"],
                   risky=found["risky"], reached=True, system="helpdesk",
                   link=gamma.log(row["request-id"], row["api-id"])["url"])


async def asked_calls(ctx: Context, rows: list[dict], users: dict[str, str | None],
                      tool_name: str) -> dict[str, dict[str, Any]]:
    """For each tool call, the model call that asked for it (see asked_call), by the tool call's request id."""
    if not rows:
        return {}
    start = min(when(r["@timestamp"]) for r in rows) - ASKED_WITHIN
    end = max(when(r["@timestamp"]) for r in rows)
    emails = sorted({e for e in users.values() if e})
    apps = sorted({r.get("application-id") for r in rows if r.get("application-id")})
    if not emails or not apps:
        return {}
    llm = await ctx.record.metrics([
        {"term": {"api-id": ctx.llm_proxy}}, {"terms": {"user": emails}}, {"terms": {"application-id": apps}},
        {"range": {"@timestamp": {"gte": iso(start), "lte": iso(end)}}}], ASK_FIELDS, 60)
    known: dict[str, Any] = ctx.memo.setdefault("tools:asked", {})
    todo = [r["request-id"] for r in llm if r["request-id"] not in known]
    found = await logs_of(ctx, todo, ("entrypoint-response",))
    for rid_, log in found.items():
        known[rid_] = facts.tool_calls(log["entrypoint-response"].get("body"))
    while len(known) > MEMO:
        known.pop(next(iter(known)))
    calls = [{"row": r, "tools": known[r["request-id"]]} for r in llm if r["request-id"] in known]
    out = {}
    for r in rows:
        a = asked_call(calls, r, users.get(r["request-id"]), tool_name)
        if a:
            out[r["request-id"]] = a
    return out


async def export(ctx: Context, win: Window, names: dict[str, dict]) -> dict[str, Any]:
    """The newest export_conversations call: Refused by MCP ACL (its JSON-RPC error), or what else happened."""
    rows = await ctx.record.metrics([{"term": {"additional-metrics.keyword_mcp-proxy_tools/call": EXPORT}},
                                     win.range()], ROW_FIELDS, 1)
    if not rows:
        return lane_of("export", None, tool=EXPORT, ask="Export conversations", system="helpdesk")
    row = rows[0]
    log = (await logs_of(ctx, [row["request-id"]], CALL_SIDES)).get(row["request-id"])
    error = rpc_error(log)
    out = facts.outcome(row)
    reached = facts.reached(row) or ran(log) is not None
    if error:
        word, tone, product, why = "Refused", facts.RED, "MCP ACL", "Not a tool it may call"
    elif reached and out["tone"] == facts.GREEN:
        word, tone, product, why = "Allowed", facts.GREEN, None, "It ran on the help desk"
    else:
        word, tone, product, why = out["word"], out["tone"], out["policy"], out["why"]
    return lane_of("export", caller(row, names, ctx.agent_client_id), tool=EXPORT, ask="Export conversations",
                   word=word, tone=tone, product=product, why=why, reached=bool(reached and not error),
                   system=facts.target(row, ctx.helpdesk_mcp),
                   link=gamma.log(row["request-id"], row["api-id"])["url"])


def kind(row: dict[str, Any], decision: dict[str, Any] | None, refund: dict[str, Any] | None) -> str | None:
    """What a refund call proves: forbid (the cap refused it), held (it waits for a person), ran (it ran on an
    approval), refunded (it ran with no hold); None for anything else (a denial of another policy, a failure)."""
    v = facts.verdict(decision)
    if v and not v["allowed"]:
        return "forbid" if v["verdict"] == "FORBID" else None
    hold = facts.held(row)
    if hold in ("pending", "executed"):
        return {"pending": "held", "executed": "ran"}[hold]
    return "refunded" if refund else None


def pick(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any] | None]:
    """The three proofs of the chapter from the refund calls (oldest first, each with its `kind` and `t`): the
    newest refusal by the cap, the newest refund before it, and the newest call held or run on an approval."""
    newest = {k: next((r for r in reversed(rows) if r["kind"] == k), None) for k in ("forbid", "held", "ran")}
    cap = newest["forbid"]
    refunded = next((r for r in reversed(rows) if r["kind"] == "refunded"
                     and (cap is None or when(r["t"]) < when(cap["t"]))), None)
    held, done = newest["held"], newest["ran"]
    approval = held if held and (done is None or when(held["t"]) > when(done["t"])) else done
    return {"refunded": refunded, "forbid": cap, "approval": approval}


def together(text: str) -> str:
    """A text whose amounts keep their currency on one line ("500 USD"): a no-break space, so that a balanced line
    never breaks them."""
    return re.sub(r"(\d) (USD|EUR)\b", "\\1\u00a0\\2", text)


def asked_for(amount: Any, currency: str | None) -> str | None:
    if not isinstance(amount, (int, float)):
        return None
    number = f"{amount:g}" if isinstance(amount, float) else str(amount)
    return f"Refund {number} {currency}" if currency else f"Refund {number}"


def refund_lane(slot: str, r: dict[str, Any] | None, cap: dict[str, Any] | None, currency: str | None,
                default_caller: dict[str, Any]) -> dict[str, Any]:
    """One of the three refund lanes: the decision in a plain word, the product that decided, why in plain words,
    and whether the Store API was reached."""
    if r is None:
        return lane_of(slot, default_caller, tool=REFUND, system="store")
    base = {"tool": REFUND, "ask": asked_for(r["amount"], currency), "system": "store"}
    v, held = r["verdict"], r["approval"] or {}
    if slot == "refunded":
        # a refund above the cap that ran: the cap was not deployed yet
        why = "Before the rule" if cap else (v or {}).get("policy") or "Allowed"
        return lane_of(slot, r["caller"], **base, word="Refunded", tone=facts.GREEN,
                       product="Authorization Management", why=why, reached=True,
                       link=r["decision_link"] or r["log_link"])
    if slot == "forbid":
        policy = v.get("policy")
        why = together(f"New rule: {policy[0].lower()}{policy[1:]}") if policy else "No policy allows it"
        return lane_of(slot, r["caller"], **base, word="Refused", tone=facts.RED,
                       product="Authorization Management", why=why, reached=False,
                       link=r["decision_link"] or r["log_link"])
    decided = held.get("decision") or {}
    by, verdict = decided.get("decidedByName"), (decided.get("verdict") or "").upper()
    link = r["approval_link"] or r["log_link"]
    if r["kind"] == "ran":
        # the approver's name stays on one line (a no-break space)
        why = (f"Waited for a manager. {by.replace(' ', chr(160))} approved." if by
               else "Waited for a manager, who approved.")
        word = "Ran once" if (held.get("grant") or {}).get("scope") == "ONCE" else "Refunded"
        return lane_of(slot, r["caller"], **base, word=word, tone=facts.GREEN, product="Human In the Lead",
                       why=why, reached=True, link=link)
    if verdict.startswith("APPROV"):
        word, tone, why = "Approved", facts.WAIT, f"{by or 'A manager'} approved. It runs on the next try."
    elif verdict.startswith("REJECT") or verdict.startswith("DEN"):
        word, tone, why = "Rejected", facts.RED, f"{by or 'A manager'} rejected it"
    else:
        word, tone, why = "Waiting", facts.WAIT, "Waits for a manager"
    return lane_of(slot, r["caller"], **base, word=word, tone=tone, product="Human In the Lead", why=why,
                   reached=False, link=link)


async def refunds(ctx: Context, win: Window, names: dict[str, dict],
                  default_caller: dict[str, Any]) -> list[dict[str, Any]]:
    rows = await ctx.record.metrics([{"term": {"additional-metrics.keyword_mcp-proxy_tools/call": REFUND}},
                                     win.range()], ROW_FIELDS, REFUND_SCAN)
    rows.reverse()
    ids = [r["request-id"] for r in rows]
    logs, decisions = await asyncio.gather(logs_of(ctx, ids, CALL_SIDES), ctx.record.decisions(ids))
    calls = []
    for r in rows:
        rid = r["request-id"]
        decision = next(iter(decisions.get(rid) or []), None)
        refund = refund_result(logs.get(rid))
        args = ran(logs.get(rid))
        calls.append({"row": r, "t": r["@timestamp"], "kind": kind(r, decision, refund), "args": args,
                      "refund": refund, "verdict": facts.verdict(decision) or {},
                      "approval_id": facts.am(r).get("keyword_human-approval_approval-request-id"),
                      "log_link": gamma.log(rid, r.get("api-id") or "")["url"],
                      "decision_link": gamma.decision(decision["event-id"], decision.get("api-id")
                                                      or r.get("api-id") or "")["url"]
                      if decision and decision.get("event-id") else None})
    chosen = pick(calls)
    shown = [c for c in chosen.values() if c]
    who = {c["row"]["request-id"]: caller(c["row"], names, ctx.agent_client_id) for c in shown}
    needs = [c["row"] for c in shown if c["args"] is None]
    asked, approvals = await asyncio.gather(
        asked_calls(ctx, needs, {r["request-id"]: (names.get(r.get("user") or "") or {}).get("email") for r in needs},
                    REFUND),
        asyncio.gather(*[context.approval(ctx, c["approval_id"]) for c in shown if c["approval_id"]]))
    by_approval = dict(zip([c["approval_id"] for c in shown if c["approval_id"]], approvals))
    for c in shown:
        rid = c["row"]["request-id"]
        args = c["args"] or (asked.get(rid) or {}).get("arguments") or {}
        c["amount"] = (c["refund"] or {}).get("amount") or args.get("amount")
        c["caller"] = who[rid]
        c["approval"] = by_approval.get(c["approval_id"])
        c["approval_link"] = gamma.approval(c["approval_id"])["url"] if c["approval_id"] else None
    # a refused or held call names no currency: the store's, from a refund it made in the same window
    currency = next((c["refund"]["currency"] for c in calls if c["refund"] and c["refund"].get("currency")), None)
    return [refund_lane(slot, chosen[slot], chosen["forbid"], currency, default_caller)
            for slot in ("refunded", "forbid", "approval")]


async def data(ctx: Context, win: Window) -> dict[str, Any]:
    names = await people(ctx)
    listed, exported = await asyncio.gather(tools(ctx, win), export(ctx, win, names))
    # the person of the export, else the guide's, for the refund lanes the record does not hold yet
    person = exported["caller"] or caller(None, names, ctx.agent_client_id)
    refunded = await refunds(ctx, win, names, person)
    if exported["waiting"]:
        exported["caller"] = next((x["caller"] for x in refunded if not x["waiting"]), person)
    lanes = [listed, exported, *refunded]
    # the person's team, for the caller card: read once for each person shown
    emails = {x["caller"]["email"] for x in lanes if x["caller"] and x["caller"].get("email")}
    teams = dict(zip(emails, await asyncio.gather(*(team_of(ctx, win, e) for e in emails))))
    for x in lanes:
        who = x["caller"]
        if who:
            x["caller"] = {k: v for k, v in who.items() if k != "email"} | {"team": teams.get(who.get("email"))}
    return {"lanes": lanes}
