"""The pages of the Gamma console that hold what a screen shows, as the browser reaches them (GAMMA_URL).

The routes were read in the route code of this platform (gamma-ui 4.14.0-alpha.1, aim 6.0.0-alpha.1, authz 3.22.4).
Policy Studio cannot open a given flow or step: a link to it opens the API's studio. A reader signed out of the console
keeps only the path through the sign-in redirect, not the query.

Every function answers a link pill {"label", "url"}; the page draws it with ui.js `links()`.
"""
from __future__ import annotations

import base64
import json
import os
from typing import Any

BASE = os.environ.get("GAMMA_URL", "http://localhost:8086").rstrip("/") + "/environments/default"


def pill(label: str, url: str) -> dict[str, str]:
    return {"label": label, "url": url}


def q(conditions: list[dict[str, Any]], period: str | tuple[int, int] = "1h") -> str:
    """A filter of the console's observability pages: base64url of its JSON, as the console writes it. `period` is
    one of the console's relative periods ("15m", "1h", "24h"...) or (from, to) in epoch ms, for a past run."""
    t = ({"type": "absolute", "from": int(period[0]), "to": int(period[1])} if isinstance(period, tuple)
         else {"type": "relative", "period": period})
    raw = json.dumps({"c": conditions, "t": t}, separators=(",", ":"))
    return base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")


def kind(api_type: str | None) -> str:
    """The console's section of an API: llm-proxy for an LLM proxy, mcp-proxy for an MCP proxy or a Studio."""
    return "llm-proxy" if (api_type or "").upper().endswith("LLM_PROXY") else "mcp-proxy"


def log(request_id: str, api_id: str) -> dict[str, str]:
    """One call's log."""
    return pill("Log", f"{BASE}/aim/observe/logs/{request_id}?apiId={api_id}")


def trace(api_id: str, trace_id: str) -> dict[str, str]:
    """One call's trace: its flows and steps, in the order the gateway ran them."""
    return pill("Trace", f"{BASE}/aim/observe/tracing/{api_id}/{trace_id}")


def logs(conditions: list[dict[str, Any]], period: str | tuple[int, int] = "15m",
         label: str = "Logs") -> dict[str, str]:
    """The logs filtered, each condition {"field", "operator": "eq" | "in", "value": [...]}; fields: API,
    APPLICATION, PLAN, HTTP_STATUS, ERROR_KEY, REQUEST_ID, MCP_PROXY_TOOL, MCP_PROXY_METHOD, LLM_PROXY_MODEL..."""
    return pill(label, f"{BASE}/aim/observe/logs?q={q(conditions, period)}&v=1")


def policy_studio(api_id: str, api_type: str | None, label: str = "Policy") -> dict[str, str]:
    return pill(label, f"{BASE}/aim/{kind(api_type)}/{api_id}/policy-studio")


def plan(api_id: str, api_type: str | None, plan_id: str, label: str = "Plan") -> dict[str, str]:
    return pill(label, f"{BASE}/aim/{kind(api_type)}/{api_id}/plans/{plan_id}/edit")


def consumers(api_id: str, api_type: str | None, subscription_id: str | None = None,
              label: str = "Consumers") -> dict[str, str]:
    """The API's subscriptions (Pause is there), or one of them."""
    tail = f"/{subscription_id}" if subscription_id else ""
    return pill(label, f"{BASE}/aim/{kind(api_type)}/{api_id}/consumers{tail}")


def audit(api_id: str, api_type: str | None, label: str = "Audit") -> dict[str, str]:
    """The API's Audit Logs: who paused, who changed a flow, and when."""
    return pill(label, f"{BASE}/aim/{kind(api_type)}/{api_id}/audit-logs")


def models(api_id: str, label: str = "Models") -> dict[str, str]:
    """The LLM proxy's models and their aliases (standard, premium...)."""
    return pill(label, f"{BASE}/aim/llm-proxy/{api_id}/models")


def decision(event_id: str, api_id: str, label: str = "Decision") -> dict[str, str]:
    """One authorization decision (a decision's `event-id`)."""
    return pill(label, f"{BASE}/authz/observe/logs/{event_id}?apiId={api_id}")


def decisions_of(request_id: str, label: str = "Decisions") -> dict[str, str]:
    """Every authorization decision of one call."""
    return pill(label, f"{BASE}/authz/observe/logs?q="
                + q([{"field": "REQUEST_ID", "operator": "eq", "value": [request_id]}], "24h") + "&v=1")


def policy(rule_id: str, label: str = "Policy") -> dict[str, str]:
    """One Authorization Management policy, from a decision's `matched-rules[].id` (`<policy id>#<n>`)."""
    return pill(label, f"{BASE}/authz/policies/{rule_id.partition('#')[0]}")


def entity(entity_id: str, label: str = "Entity") -> dict[str, str]:
    """A principal of Authorization Management (a person, an agent identity)."""
    return pill(label, f"{BASE}/authz/entities?entity={entity_id}")


def approval(approval_id: str, label: str = "Approval") -> dict[str, str]:
    """A Human In the Lead decision (a call's `keyword_human-approval_approval-request-id`)."""
    return pill(label, f"{BASE}/aim/govern/hitl/decisions/{approval_id}")


def approval_rule(rule_id: str, label: str = "Rule") -> dict[str, str]:
    """A Human In the Lead rule (a call's `keyword_human-approval_rule-id`)."""
    return pill(label, f"{BASE}/aim/govern/hitl/rules/{rule_id}")


def agent(catalog_id: str, label: str = "Agent") -> dict[str, str]:
    """One agent of the AI catalog: sponsor, risk, connections (`GET .../aim/catalog/agents` `id`)."""
    return pill(label, f"{BASE}/aim/catalog/agents/{catalog_id}")


def agent_identity(am_id: str, label: str = "Identity") -> dict[str, str]:
    """An agent's identity in Agent Identity: persona, credential mode (the Access Management agent's id, an
    AgentIdentity entity's `attributes.sub`)."""
    return pill(label, f"{BASE}/aim/agents/{am_id}")


def agents(label: str = "Agents") -> dict[str, str]:
    """The AI catalog's agents: sponsor, risk, identity."""
    return pill(label, f"{BASE}/aim/catalog/agents")


def dashboard(board: str, label: str = "Dashboard") -> dict[str, str]:
    """A dashboard: ai-spend-and-safety, llm-overview, mcp-overview."""
    return pill(label, f"{BASE}/aim/observe/dashboards/{board}")


def call(row: dict[str, Any], api_type: str | None = None, decision_doc: dict[str, Any] | None = None,
         studio: bool = False) -> list[dict[str, str]]:
    """The pills of one call: its log and trace, its decision when Authorization Management decided it, its
    approval when Human In the Lead held it, the API's Policy Studio when `studio`."""
    rid, api = row.get("request-id"), row.get("api-id")
    out = [log(rid, api)] if rid and api else []
    if row.get("trace-id") and api:
        out.append(trace(api, row["trace-id"]))
    if decision_doc and decision_doc.get("event-id"):
        out.append(decision(decision_doc["event-id"], decision_doc.get("api-id") or api))
    held = (row.get("additional-metrics") or {}).get("keyword_human-approval_approval-request-id")
    if held:
        out.append(approval(held))
    if studio and api:
        out.append(policy_studio(api, api_type))
    return out
