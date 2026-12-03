"""The gateway's own record, read from Elasticsearch, where the API Management gateway reports each call.

- `gravitee-v4-metrics-*`, one document per call (status, API, plan, application, user, `custom.*`,
  `additional-metrics.*`), joined by `request-id` and `trace-id`.
- `gravitee-v4-log-*`, per call whose API logs payloads: the four sides, each `method`, `uri`, `status`, `body`.
- `.ds-traces-apim.otel-*`, one span per flow and policy step and per call behind the API, joined by `trace_id`.
- `gravitee-decisions*`, one Authorization Management decision, joined by `request-id`.

Every search names the fields it reads (`_source`): never `security-token`, never `headers`. The gateway's own logs
(`.ds-logs-*`) hold tokens: no search reads them.
"""
from __future__ import annotations

import json
import re
from typing import Any

import httpx2

METRICS = "gravitee-v4-metrics-*"
LOGS = "gravitee-v4-log-*"
TRACES = ".ds-traces-apim.otel-default-*"
DECISIONS = "gravitee-decisions*"
# What a screen may read of a call's metrics: never a token, a client address or a user agent
METRIC_FIELDS = ["@timestamp", "request-id", "trace-id", "status", "api-id", "api-name", "plan-id", "application-id",
                 "application-name", "user", "uri", "endpoint", "error-key", "error-message",
                 "gateway-response-time-ms", "gateway-latency-ms", "endpoint-response-time-ms", "custom",
                 "additional-metrics"]
SIDES = ("entrypoint-request", "endpoint-request", "endpoint-response", "entrypoint-response")
SIDE_FIELDS = ("method", "uri", "status", "body")
# What a screen may read of a span: never its other attributes (client address, user agent)
SPAN_FIELDS = ["@timestamp", "name", "span_id", "parent_span_id", "duration", "status", "attributes.flow",
               "attributes.Security", "attributes.Invoker", "attributes.gravitee.policy",
               "attributes.gravitee.policy.description", "attributes.gravitee.policy.trigger.executed",
               "attributes.gravitee.policy.action", "attributes.gravitee.execution.phase",
               "attributes.gravitee.execution-failure.key", "attributes.gravitee.execution-failure.status-code",
               "attributes.http.url", "attributes.http.status_code", "attributes.gen_ai.request.model",
               "attributes.gen_ai.response.model", "attributes.gen_ai.tool.name", "attributes.mcp.method.name",
               "resource.attributes.gravitee.api.type"]
DECISION_FIELDS = ["@timestamp", "event-id", "request-id", "trace-id", "api-id", "app-id", "plan-id", "subject-type",
                   "subject-id", "actor-type", "actor-id", "action", "resource-type", "resource-id", "outcome",
                   "enforced", "verdict", "reasons", "matched-rules", "decision-point-version"]
# Fields no search may ask for, whatever list a screen writes
NEVER = re.compile(r"(^|\.)(security-token|headers|client-identifier|remote-address|user-agent)(\.|$)")
# A request id as the gateway writes it
REQUEST_ID = re.compile(r"^[0-9a-f-]{36}$")


class RecordError(Exception):
    """Elasticsearch or the Management API does not answer, or answers with an error: the page says so and tries
    again."""


class Record:
    def __init__(self, url: str, transport: httpx2.AsyncBaseTransport | None = None):
        self.url = url.rstrip("/")
        self.transport = transport

    async def _post(self, index: str, body: dict[str, Any]) -> dict[str, Any]:
        if index.startswith(".ds-logs"):
            raise RecordError("The gateway's own logs are not read")
        fields = body.get("_source")
        if fields is not False and (not isinstance(fields, list) or any(NEVER.search(f) for f in fields)):
            raise RecordError("A search names the fields it reads, and never a header or a token")
        try:
            async with httpx2.AsyncClient(transport=self.transport, timeout=10) as http:
                answer = await http.post(f"{self.url}/{index}/_search", json=body,
                                         params={"ignore_unavailable": "true", "allow_no_indices": "true"})
        except httpx2.HTTPError as exc:
            raise RecordError(f"Elasticsearch does not answer ({type(exc).__name__})") from exc
        if answer.status_code != 200:
            raise RecordError(f"Elasticsearch answered {answer.status_code}")
        return answer.json()

    async def search(self, index: str, query: dict, fields: list[str], size: int = 10,
                     sort: str | list = "desc") -> list[dict[str, Any]]:
        """The documents that match, newest first by default (`sort="asc"`, or a sort list of Elasticsearch)."""
        order = [{"@timestamp": sort}] if isinstance(sort, str) else sort
        found = await self._post(index, {"size": size, "sort": order, "query": query, "_source": fields})
        return [hit["_source"] for hit in found.get("hits", {}).get("hits", [])]

    async def aggregate(self, index: str, query: dict, aggs: dict) -> dict[str, Any]:
        """Counts only: {"total": n, **aggregations}; no document is read."""
        found = await self._post(index, {"size": 0, "track_total_hits": True, "query": query, "aggs": aggs,
                                         "_source": False})
        return {"total": found.get("hits", {}).get("total", {}).get("value", 0), **found.get("aggregations", {})}

    async def metrics(self, filters: list[dict], fields: list[str] = METRIC_FIELDS, size: int = 10,
                      sort: str = "desc") -> list[dict[str, Any]]:
        """The calls that match every filter (a term, a range, a bool of Elasticsearch)."""
        return await self.search(METRICS, {"bool": {"filter": filters}}, fields, size, sort)

    async def logs(self, request_ids: list[str], sides: tuple[str, ...] = SIDES) -> dict[str, dict[str, dict]]:
        """The logged sides of these calls, by request id: {side: {method, uri, status, body}}. A call the gateway
        logged no payload for is absent."""
        if not request_ids:
            return {}
        fields = ["request-id", *[f"{side}.{f}" for side in sides for f in SIDE_FIELDS]]
        found = await self.search(LOGS, {"terms": {"request-id": list(request_ids)}}, fields, len(request_ids))
        return {doc["request-id"]: {side: {f: (doc.get(side) or {}).get(f) for f in SIDE_FIELDS} for side in sides}
                for doc in found}

    async def decisions(self, request_ids: list[str]) -> dict[str, list[dict[str, Any]]]:
        """The authorization decisions of these calls, by request id (Human In the Lead is not there)."""
        if not request_ids:
            return {}
        found = await self.search(DECISIONS, {"terms": {"request-id": list(request_ids)}}, DECISION_FIELDS,
                                  4 * len(request_ids))
        out: dict[str, list[dict[str, Any]]] = {}
        for doc in found:
            out.setdefault(doc.get("request-id"), []).append(doc)
        return out

    async def spans(self, trace_id: str) -> list[dict[str, Any]]:
        """The spans of one call, oldest first. The trace is written a few seconds after the call."""
        return await self.search(TRACES, {"term": {"trace_id": trace_id}}, SPAN_FIELDS, 200, "asc")

    async def call(self, request_id: str) -> dict[str, Any] | None:
        """One call: its metrics and its logged sides (`log`), or None until the gateway has written it."""
        rows = await self.metrics([{"term": {"request-id": request_id}}], size=1)
        if not rows:
            return None
        log = (await self.logs([request_id])).get(request_id)
        return {**rows[0], "log": log}


def parsed(body: str | None) -> Any:
    """A logged body as JSON, or the text itself when it is none (a streamed answer, a body cut by the gateway)."""
    if not body:
        return None
    try:
        return json.loads(body)
    except ValueError:
        return body
