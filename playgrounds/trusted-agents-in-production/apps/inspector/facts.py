"""What one document of the record says, in the words of the stage: pure functions, no read, each tested.

- `outcome(row, decision)`: the decision word of a call (Permit, Allowed, Refused, Blocked, Masked, Waiting...), its
  tone (the color field), its code, the policy that acted and why, read from its metrics and its decision.
- `verdict(decision)` and `policy_name(text)`: Authorization Management's verdict, never its `outcome`, and a policy's
  name without its version suffix (`#2`).
- `masked(client_id)` and `refused_client(row)`: whose call a refusal before any plan was (a 401 has no application,
  only "Client ID: stor***tant" in its message).
- `tool_calls(body)` and `amount_of(...)`: the arguments a model streamed for a tool, rebuilt from its SSE chunks.
- `policy_ran(spans, policy)`: before or after a protection, from the call's own trace, never from the clock.
- `budget(row)`: a consumer's spend and budget, in USD, as the document says them.
- `lane(row)`, `system(row)`, `protocol(row)`: where a call sits on the live map; `target(row)`: the system it was
  for, reached or not.
- `ask(tool)`: a tool's request in plain words, the same on every screen.
"""
from __future__ import annotations

import json
import re
from typing import Any

AM = "additional-metrics"
COSTS = ("sent", "received", "cached", "cache-write")
# "Permitted by policy 'Customer Service reads customers and orders#2'" -> the name inside the quotes
QUOTED = re.compile(r"'([^']+)'")
VERSION = re.compile(r"#\d+$")
CLIENT_ID = re.compile(r"Client ID: ([^\s()]+)")

# The tones of the decision fields (style.css .field.<tone>)
GREEN, RED, ORANGE, BRAND = "ok", "deny", "mask", "brand"
# The amber of the page's decision chips: waiting, moved, filtered, paused (style.css .chip.wait)
WAIT = "wait"
VERDICTS = {"PERMIT": ("Permit", GREEN), "FORBID": ("Forbid", RED), "NOT_APPLICABLE": ("Denied", RED),
            "DENY": ("Denied", RED)}


def am(row: dict[str, Any]) -> dict[str, Any]:
    return row.get(AM) or {}


def policy_name(text: str | None) -> str | None:
    """A policy's name from a decision's reason or a matched rule: without its quotes and its version (`#2`)."""
    if not text:
        return None
    found = QUOTED.search(text)
    return VERSION.sub("", (found.group(1) if found else text).strip())


def verdict(decision: dict[str, Any] | None) -> dict[str, Any] | None:
    """Authorization Management's decision as its console words it, from `verdict` (PERMIT, FORBID, NOT_APPLICABLE),
    not `outcome` (NOT_APPLICABLE comes with outcome INDETERMINATE and is enforced as a denial).
    {"verdict", "word" (Permit | Forbid | Denied), "tone", "allowed", "policy" (the deciding policy's name, None for
    Not applicable), "reason" (the decision's first reason as written), "rule" (the deciding rule's id)}."""
    if not decision:
        return None
    raw = (decision.get("verdict") or "").upper()
    if not raw:
        raw = {"ALLOW": "PERMIT", "DENY": "DENY"}.get((decision.get("outcome") or "").upper(), "NOT_APPLICABLE")
    word, tone = VERDICTS.get(raw, ("Denied", RED))
    reasons = decision.get("reasons") or []
    reason = reasons[0] if reasons else None
    name = policy_name(reason) if reason and QUOTED.search(reason) else None
    effect = "PERMIT" if raw == "PERMIT" else "FORBID"
    rules = decision.get("matched-rules") or []
    rule = next((r for r in rules if r.get("effect") == effect
                 and (name is None or policy_name(r.get("name")) == name)), None)
    return {"verdict": raw, "word": word, "tone": tone, "allowed": raw == "PERMIT", "policy": name,
            "reason": reason, "rule": (rule or {}).get("id")}


def masked(client_id: str) -> str:
    """A client id as the gateway masks it in a refusal: its first and last four characters ("stor***tant")."""
    return f"{client_id[:4]}***{client_id[-4:]}" if len(client_id) > 8 else "***"


def refused_client(row: dict[str, Any]) -> str | None:
    """The masked client id a refusal before any plan names ("Unauthorized (No subscription was found for Client ID:
    stor***tant (plan: Company accounts))"): the only trace of whose call it was."""
    found = CLIENT_ID.search(row.get("error-message") or "")
    return found.group(1) if found else None


def is_client(row: dict[str, Any], client_id: str) -> bool:
    """Whether a call was this client's: its `user` (an OAuth client calls as itself), or, for a refusal before
    any plan, the masked id its message names."""
    return row.get("user") == client_id or refused_client(row) == masked(client_id)


def mcp_code(row: dict[str, Any]) -> int | None:
    """The JSON-RPC error an MCP API answered inside HTTP 200 (-32602: a tool MCP ACL did not allow)."""
    code = am(row).get("long_mcp-proxy_response-error-code")
    return code if isinstance(code, int) else None


def tool(row: dict[str, Any]) -> str | None:
    return am(row).get("keyword_mcp-proxy_tools/call")


def method(row: dict[str, Any]) -> str | None:
    return am(row).get("keyword_mcp-proxy_method")


def requested(row: dict[str, Any]) -> str | None:
    """The model or tier a caller asked the LLM proxy for (`standard`, `premium`, `auto`, `claude-opus-5-5`)."""
    return (row.get("custom") or {}).get("requested-model") or am(row).get("keyword_llm-proxy_requested-model")


def model(row: dict[str, Any]) -> str | None:
    """The model the LLM proxy sent the call to."""
    return am(row).get("keyword_llm-proxy_model")


# A tool's request in plain words, on a lane's arrow, by the tool's bare name: one wording on every screen
ASKS = {"list_new_messages": "Read new messages", "get_conversation": "Read a conversation",
        "reply_to_customer": "Reply to a customer", "hand_over_to_advisor": "Pass to an advisor",
        "add_internal_note": "Add an internal note", "close_conversation": "Close a conversation",
        "search_articles": "Search the help desk", "get_article": "Read a help desk article",
        "export_conversations": "Export conversations", "delete_conversation": "Delete a conversation",
        "list_conversations": "List conversations", "get_tracking": "Track an order", "get_order": "Read an order",
        "get_order_history": "Read order history", "refund_order": "Refund an order", "get_product": "Read a product",
        "update_product_description": "Change a product page"}


def bare(name: str) -> str:
    """A tool as its server names it: `catalog.update_product_description` is `update_product_description`."""
    return name.rsplit(".", 1)[-1]


def ask(name: str) -> str:
    """A tool's request in plain words: ASKS, else the tool's own words ("get_store_hours": "Get store hours")."""
    tool_name = bare(name)
    return ASKS.get(tool_name) or tool_name.replace("_", " ").capitalize()


def reached(row: dict[str, Any]) -> bool:
    """Whether the call reached what is behind the API: the gateway timed an answer from it."""
    t = row.get("endpoint-response-time-ms")
    return isinstance(t, (int, float)) and t > 0


# Calls a person never makes: the MCP protocol's own exchanges, and what the gateway logs of a client that left
PROTOCOL_METHODS = {"initialize", "notifications/initialized", "server/discover", "tools/list", "ping",
                    "resources/list", "prompts/list"}


def protocol(row: dict[str, Any]) -> bool:
    """An MCP exchange that is no tool call (initialize, tools/list, server/discover, a GET of the stream), a 405 of
    a method the MCP proxy does not serve, or a call whose client left before the answer. A refusal before any plan
    (401) is not: a paused agent's poll is one."""
    if row.get("status") == 405 or (row.get("error-key") or "").startswith("CLIENT_ABORTED"):
        return True
    if row.get("status") == 401:
        return False
    m = method(row)
    if m in PROTOCOL_METHODS:
        return True
    return m is None and (row.get("api-name") or "") not in ("", "Company LLM proxy", "Store API") \
        and row.get("api-id") is not None and not tool(row) and (row.get("status") or 0) < 400


def refused(row: dict[str, Any]) -> bool:
    """The gateway refused the call: a status of 400 or more, an error key (an Authorization Management denial is
    HTTP 200 with GAPL_AUTHZ), or a JSON-RPC error inside 200 (MCP ACL)."""
    if protocol(row):
        return False
    return (row.get("status") or 0) >= 400 or bool(row.get("error-key")) or mcp_code(row) is not None


def changed(row: dict[str, Any]) -> bool:
    """The gateway changed what was sent: PII Filtering masked values, or AI Routing chose the tier of `auto`."""
    a = am(row)
    return bool(a.get("long_pii_total")) or bool(a.get("keyword_llm-proxy_routed-model"))


def held(row: dict[str, Any]) -> str | None:
    """Human In the Lead: "pending" while it waits for a person, "executed" once approved and run."""
    return am(row).get("keyword_human-approval_result")


def outcome(row: dict[str, Any], decision: dict[str, Any] | None = None) -> dict[str, Any]:
    """The decision word of one call, for a field or a card: {"word", "tone" (ok | deny | mask | brand), "code" (the
    status or JSON-RPC code shown beside it), "policy" (the product that acted, as the console names it, or None),
    "why" (one line, from the record)}."""
    a, status, key = am(row), row.get("status") or 0, row.get("error-key") or ""
    v = verdict(decision)
    message = (row.get("error-message") or "").strip()
    if status == 401:
        return {"word": "Refused", "tone": RED, "code": 401, "policy": None,
                "why": f"No subscription found for {refused_client(row)}" if refused_client(row)
                else (message or "Unauthorized")}
    if a.get("keyword_content_violations") or a.get("keyword_action") == "request-blocked":
        return {"word": "Blocked", "tone": RED, "code": status, "policy": "AI - Prompt Guard Rails",
                "why": "Never reached a model"}
    if key == "GAPL_AUTHZ" or (v and not v["allowed"]):
        why = (v["policy"] or "No policy allows it") if v else None
        if status >= 400 and message and message != "Unknown technical error":
            why = message
        return {"word": v["word"] if v else "Denied", "tone": RED, "code": status if status >= 400 else 403,
                "policy": "Authorization Management", "why": why or "Denied"}
    if mcp_code(row) == -32602:
        return {"word": "Refused", "tone": RED, "code": -32602, "policy": "MCP ACL",
                "why": f"Call tool '{tool(row)}' is not authorized" if tool(row) else "Not authorized"}
    if status == 429:
        cost, tokens = key.startswith("COST"), key.startswith("TOKEN")
        policy = "Cost Rate Limit" if cost else "Token Rate Limit" if tokens else None
        why = "Cost budget exceeded" if cost else "Token quota reached" if tokens else message
        return {"word": "Refused", "tone": RED, "code": 429, "policy": policy, "why": why}
    if status >= 400 or key or mcp_code(row) is not None:
        return {"word": "Refused" if status < 500 else "Failed", "tone": RED,
                "code": status if status >= 400 else mcp_code(row) or status, "policy": None,
                "why": message or key or "Error"}
    if held(row) == "pending":
        return {"word": "Waiting", "tone": ORANGE, "code": status, "policy": "Human In the Lead",
                "why": "For a person's approval"}
    if a.get("long_pii_total"):
        n = a["long_pii_total"]
        return {"word": "Masked", "tone": ORANGE, "code": status, "policy": "PII Filtering",
                "why": f"{n} value{'s' if n != 1 else ''} masked before the model"}
    if held(row) == "executed":
        return {"word": "Approved", "tone": ORANGE, "code": status, "policy": "Human In the Lead",
                "why": "Approved, then ran once"}
    if v:
        return {"word": "Permit", "tone": GREEN, "code": status, "policy": "Authorization Management",
                "why": v["policy"] or "Permitted"}
    return {"word": "Allowed", "tone": GREEN, "code": status, "policy": None, "why": None}


def lane(row: dict[str, Any], helpdesk_mcp: str) -> str | None:
    """The gateway's lane of a call on the live map: llm (the LLM proxy), mcp (the Help desk MCP, an MCP Proxy),
    studio (an MCP Studio: Customer service tools, Marketing tools); None for the Store API, which the Studios call."""
    name = row.get("api-name") or ""
    if name == "Company LLM proxy" or "requested-model" in (row.get("custom") or {}):
        return "llm"
    if row.get("api-id") == helpdesk_mcp:
        return "mcp"
    if name == "Store API":
        return None
    return "studio" if row.get("api-id") else None


def system(row: dict[str, Any], helpdesk_mcp: str) -> str | None:
    """What answered behind the gateway: anthropic, onprem, helpdesk, store; None when the gateway answered alone
    (a refusal, a hold, an MCP exchange it serves itself)."""
    if not reached(row):
        return None
    endpoint = row.get("endpoint") or ""
    for part, name in (("/anthropic/", "anthropic"), ("/ollama/", "onprem"), ("/helpdesk/", "helpdesk"),
                       ("/catalog/", "store"), ("/store-api/", "store")):
        if part in endpoint:
            return name
    # a Studio's order tools call the Store API through the gateway: the Studio's own document names no endpoint
    return "store" if lane(row, helpdesk_mcp) == "studio" and tool(row) else None


# The systems a tool's namespace names on a Studio (`helpdesk.get_article`, `catalog.update_product_description`): the
# catalog is the Store API's, as the live map counts it
NAMESPACES = {"helpdesk": "helpdesk", "catalog": "store"}


def target(row: dict[str, Any], helpdesk_mcp: str) -> str | None:
    """The system a call was for, reached or not: what answered it (`system`), else what its API or its tool's
    namespace names: the Help desk MCP's tools are the help desk's, a Studio's namespaced tool is its namespace's,
    a Studio's other tools are the Store API's. None for a model call the gateway answered alone (which model it
    would have reached, the record does not say)."""
    reached_system = system(row, helpdesk_mcp)
    if reached_system:
        return reached_system
    if row.get("api-id") == helpdesk_mcp:
        return "helpdesk"
    name = tool(row) or ""
    if "." in name:
        return NAMESPACES.get(name.split(".", 1)[0])
    return "store" if lane(row, helpdesk_mcp) == "studio" and name else None


def cost_of(row: dict[str, Any]) -> float | None:
    """What a call cost at the catalog's prices, in USD: input, output, cache read and cache write (reasoning is
    part of the output). The Cost Rate Limit's counter grows by this sum."""
    parts = [am(row).get(f"double_llm-proxy_{k}-cost") for k in COSTS]
    numbers = [p for p in parts if isinstance(p, (int, float))]
    return round(sum(numbers), 7) if numbers else None


def usd(value: float) -> str:
    text = f"{value:.6f}".rstrip("0").rstrip(".")
    return f"${text}"


def budget(row: dict[str, Any]) -> dict[str, Any] | None:
    """A consumer's cost budget as this call's document says it, in USD: {"spent", "limit", "reset_at" (epoch ms)}.
    The counters are millionths of a dollar. The limit is read from each document, never assumed: a run can change
    it."""
    a = am(row)
    spent, limit = a.get("long_llm-proxy_current-cost-quota"), a.get("long_llm-proxy_max-cost-budget")
    if not isinstance(limit, int):
        return None
    return {"spent": spent / 1e6 if isinstance(spent, int) else None, "limit": limit / 1e6,
            "reset_at": a.get("long_llm-proxy_cost-window-reset")}


def limit_in_message(message: str | None) -> float | None:
    """The limit a 429's own message states ("Limit is $0.002 per 30 days"), for a refused call whose document has
    no counter."""
    found = re.search(r"Limit is \$([0-9.]+)", message or "")
    return float(found.group(1)) if found else None


def tool_calls(body: str | None) -> list[dict[str, Any]]:
    """The tool calls a model streamed (OpenAI chat completion chunks, `data: {...}` lines), each {"name",
    "arguments"}: the arguments as JSON when they parse, else as the text streamed. A whole (not streamed) chat
    completion is read too."""
    if not body:
        return []
    calls: dict[int, dict[str, Any]] = {}

    def add(index: int, part: dict[str, Any]) -> None:
        call = calls.setdefault(index, {"name": "", "arguments": ""})
        fn = part.get("function") or {}
        call["name"] += fn.get("name") or ""
        call["arguments"] += fn.get("arguments") or ""

    chunks = [line[5:].strip() for line in body.splitlines() if line.startswith("data:")] or [body]
    for chunk in chunks:
        try:
            doc = json.loads(chunk)
        except ValueError:
            continue
        for choice in doc.get("choices") or [] if isinstance(doc, dict) else []:
            for i, part in enumerate((choice.get("delta") or choice.get("message") or {}).get("tool_calls") or []):
                add(part.get("index", i), part)
    out = []
    for _, call in sorted(calls.items()):
        try:
            args: Any = json.loads(call["arguments"]) if call["arguments"] else {}
        except ValueError:
            args = call["arguments"]
        out.append({"name": call["name"], "arguments": args})
    return out


def amount_of(body: str | None, tool_name: str) -> float | None:
    """The `amount` a model streamed for this tool (LibreChat suffixes the tool's name with its server:
    "refund_order_mcp_Customer-service-tools"); None when the body holds no such call."""
    for call in reversed(tool_calls(body)):
        args = call["arguments"]
        if call["name"].split("_mcp_")[0] == tool_name and isinstance(args, dict) \
                and isinstance(args.get("amount"), (int, float)):
            return float(args["amount"])
    return None


def policy_ran(spans: list[dict[str, Any]], policy: str) -> bool | None:
    """Whether a step of this policy ran on the call (`ai-prompt-guard-rails`, `pii-filtering`, `mcp-acl`,
    `human-approval`, `gapl-authz`), from the call's own trace: a step that is on leaves a span, a disabled one
    none. None while the trace is not whole (no root span yet): the call says nothing yet."""
    if not any(not s.get("parent_span_id") for s in spans):
        return None
    wanted = {policy, f"policy-{policy}"}
    for s in spans:
        a = s.get("attributes") or {}
        if a.get("gravitee.policy") in wanted or (s.get("name") or "").split(" ")[-1] in wanted:
            return a.get("gravitee.policy.trigger.executed") != "false"
    return False
