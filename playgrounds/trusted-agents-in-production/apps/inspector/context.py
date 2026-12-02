"""What every screen reads with, besides the record: the Management API (GET only, with a short cache), the state of
the protections (the playground's protections service, GET), the window of time a screen shows, and the names the
record does not hold (the people behind an Access Management subject, the current id of an API).

The ids here are those the seed fixes. An object the platform makes at each seed (a Studio, an application, a subject)
is found by its name, never written here.
"""
from __future__ import annotations

import asyncio
import os
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx2

from record import Record, RecordError

LLM_PROXY = "00000000-0000-4000-8000-a9e000000001"
STORE_API = "00000000-0000-4000-8000-a9e000000002"
HELPDESK_MCP = "2854bf15-194e-3030-a665-d47ccafcd2fb"
PLANS = {"employees": "00000000-0000-4000-8000-a9e00000a001", "autonomous": "00000000-0000-4000-8000-a9e00000a002",
         "developer": "00000000-0000-4000-8000-a9e00000a003", "team": "00000000-0000-4000-8000-a9e00000a004"}
# The store assistant's OAuth client in Access Management: its calls carry it as `user`, and a refusal before any plan
# names it masked ("Client ID: stor***tant")
AGENT_CLIENT_ID = "store-assistant"
# The gamma modules of the environment, under the Management API
GAMMA_API = "/gamma/organizations/DEFAULT/environments/DEFAULT"
# How long a Management API answer is reused: a change in the console shows within this many seconds
MANAGEMENT_FOR = 10.0


@dataclass
class Management:
    """GET on the Management API, as admin: the inspector changes nothing there. Answers are reused for `ttl`
    seconds, so that a page polling every 3 s does not cost a GET each time."""
    url: str
    user: str
    password: str
    transport: httpx2.AsyncBaseTransport | None = None
    cache: dict[str, tuple[float, Any]] = field(default_factory=dict)

    async def get(self, path: str, params: dict[str, Any] | None = None, ttl: float = MANAGEMENT_FOR) -> Any:
        key = path + "?" + "&".join(f"{k}={v}" for k, v in sorted((params or {}).items()))
        hit = self.cache.get(key)
        if hit and time.monotonic() - hit[0] < ttl:
            return hit[1]
        try:
            auth = (self.user, self.password)
            async with httpx2.AsyncClient(transport=self.transport, timeout=10, auth=auth) as http:
                answer = await http.get(self.url.rstrip("/") + path, params=params)
        except httpx2.HTTPError as exc:
            raise RecordError(f"The Management API does not answer ({type(exc).__name__})") from exc
        if answer.status_code != 200:
            raise RecordError(f"The Management API answered {answer.status_code}")
        value = answer.json()
        self.cache[key] = (time.monotonic(), value)
        if len(self.cache) > 500:
            self.cache.pop(next(iter(self.cache)))
        return value


# The protections service's names, as the guide's `protection` command says them, with what the stage calls each
PROTECTIONS = {
    "upgrade": "Claude Haiku 5.5 for standard",
    "guardrails": "AI - Prompt Guard Rails",
    "pii": "PII Filtering",
    "tools": "MCP ACL",
    "refund-cap": "Refund cap",
    "approval": "Human In the Lead",
    "kill-switch": "Pause of the store assistant",
}
# The protections service costs about 10 Management API GETs per read: it is read at most this often
PROTECTIONS_FOR = 6.0
STATE = re.compile(r"([a-z-]+) (on|off|partly on)")


@dataclass
class Protections:
    """Which protections are on, from the playground's protections service (`GET /protections`, its admin token).
    A read answers at once with the last state known and refreshes it in the background when it is older than
    PROTECTIONS_FOR; the first read waits for it, up to 3 s."""
    url: str
    token: str
    transport: httpx2.AsyncBaseTransport | None = None
    known: dict[str, str] = field(default_factory=dict)
    read_at: float = 0.0
    reading: asyncio.Task | None = None

    async def _read(self) -> None:
        try:
            async with httpx2.AsyncClient(transport=self.transport, timeout=8) as http:
                answer = await http.get(self.url.rstrip("/") + "/protections", headers={"X-Admin-Token": self.token})
            if answer.status_code == 200:
                self.known = parse_protections(answer.text)
                self.read_at = time.monotonic()
        except httpx2.HTTPError:
            pass

    async def state(self) -> dict[str, str]:
        """{name: "on" | "off" | "partly on"}; empty when the service never answered."""
        if time.monotonic() - self.read_at > PROTECTIONS_FOR and (self.reading is None or self.reading.done()):
            self.reading = asyncio.ensure_future(self._read())
        if not self.known and self.reading is not None:
            try:
                await asyncio.wait_for(asyncio.shield(self.reading), 3)
            except asyncio.TimeoutError:
                pass
        return dict(self.known)


def parse_protections(text: str) -> dict[str, str]:
    """`Protections: guardrails on, pii off, kill-switch partly on` as {name: state}."""
    return {name: state for name, state in STATE.findall(text.partition(":")[2] if ":" in text else text)}


@dataclass
class Window:
    """The calls a screen shows: from the start mark (or `from`) to now (or `to`). A window with `to` is a replay of
    a past run: it never moves, and the protections' state of now does not describe it."""
    start: datetime
    end: datetime | None = None
    from_reset: bool = False

    @property
    def replay(self) -> bool:
        return self.end is not None

    def until(self) -> datetime:
        return self.end or datetime.now(timezone.utc)

    def range(self, start: datetime | None = None) -> dict[str, Any]:
        """The filter of @timestamp for this window, or for its part after `start`."""
        bounds = {"gte": iso(max(start, self.start) if start else self.start)}
        if self.end is not None:
            bounds["lte"] = iso(self.end)
        return {"range": {"@timestamp": bounds}}

    def json(self) -> dict[str, Any]:
        return {"from": iso(self.start), "to": iso(self.end) if self.end else None, "replay": self.replay,
                "from_reset": self.from_reset}


@dataclass
class Context:
    record: Record
    management: Management
    protections: Protections | None = None
    llm_proxy: str = LLM_PROXY
    helpdesk_mcp: str = HELPDESK_MCP
    store_api: str = STORE_API
    plans: dict[str, str] = field(default_factory=lambda: dict(PLANS))
    agent_client_id: str = AGENT_CLIENT_ID
    # When `reset-demo` last put the demo back: a screen shows nothing older, so that a demo never opens on its
    # rehearsal. In memory: a restart of the inspector loses it, and screens then read DEFAULT_MINUTES back
    started: datetime | None = None
    # Small caches of what the record and the Management API answered, for the data layer and the screens
    memo: dict[str, tuple[float, Any]] = field(default_factory=dict)


def from_env() -> Context:
    env = os.environ
    return Context(Record(env.get("ES_URL", "http://elasticsearch:9200")),
                   Management(env.get("MANAGEMENT_URL", "http://apim-management-api:8083"),
                              env.get("MANAGEMENT_USER", "admin"), env.get("MANAGEMENT_PASSWORD", "")),
                   Protections(env.get("PROTECTIONS_URL", "http://tap-protections:8000"), env.get("ADMIN_TOKEN", "")))


# How far back a screen looks when no start mark is known (the inspector restarted): a demo and the time to set it up
DEFAULT_MINUTES = 180
# The longest replay window
MAX_WINDOW = timedelta(days=2)


def moment(value: str | None) -> datetime | None:
    """A moment of the page's address: ISO 8601 (`2026-11-29T00:12:00Z`) or epoch milliseconds; None when absent
    or not one."""
    if not value:
        return None
    value = value.strip()
    try:
        if value.isdigit():
            return datetime.fromtimestamp(int(value) / 1000, timezone.utc)
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (ValueError, OverflowError):
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def window(ctx: Context, params: dict[str, str]) -> Window:
    """The window of `?from=` and `?to=`, each optional: without `from`, the start mark, or the last DEFAULT_MINUTES
    when no mark is known; without `to`, now."""
    now = datetime.now(timezone.utc)
    start, end = moment(params.get("from")), moment(params.get("to"))
    if end is not None and end >= now:
        end = None
    if start is None and end is None and ctx.started is not None:
        return Window(ctx.started, None, True)
    reference = end or now
    if start is None or start >= reference:
        start = reference - timedelta(minutes=DEFAULT_MINUTES)
    return Window(max(start, reference - MAX_WINDOW), end, False)


def iso(value: datetime) -> str:
    """A moment as Elasticsearch's @timestamp writes it, in UTC with milliseconds: the form @timestamp compares as
    text."""
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def when(value: str | None) -> datetime | None:
    """A @timestamp of the record as a moment."""
    return datetime.fromisoformat(value.replace("Z", "+00:00")) if value else None


async def remembered(ctx: Context, key: str, ttl: float, read) -> Any:
    """What `read()` answers, reused for `ttl` seconds; the last answer when a new read fails."""
    hit = ctx.memo.get(key)
    if hit and time.monotonic() - hit[0] < ttl:
        return hit[1]
    try:
        value = await read()
    except RecordError:
        if hit:
            return hit[1]
        raise
    ctx.memo[key] = (time.monotonic(), value)
    return value


async def people(ctx: Context) -> dict[str, dict[str, Any]]:
    """The principals Authorization Management knows (Access Management users and agent identities), by each name
    the record may carry for them: the token's subject (`user` on an MCP API, a decision's `subject-id`), the email
    (`user` on the LLM proxy), the entity id (a decision's `actor-id`), the client id.
    Each: {"name", "email", "kind" (User or AgentIdentity), "entity" (for the console's link)}."""
    async def read():
        answer = await ctx.management.get(f"{GAMMA_API}/modules/authz/entities", {"perPage": 200}, ttl=60)
        out: dict[str, dict[str, Any]] = {}
        for e in answer.get("data") or []:
            if e.get("kind") != "PRINCIPAL" or e.get("entityType") not in ("User", "AgentIdentity"):
                continue
            a = e.get("attributes") or {}
            person = {"name": e.get("displayName") or a.get("displayName") or a.get("email"),
                      "email": a.get("email"), "kind": e.get("entityType"),
                      # the console's Entities page opens the principal whose entityId its `entity` names
                      "entity": e.get("entityId")}
            for key in (a.get("sub"), a.get("email"), e.get("entityId"), a.get("clientId")):
                if key:
                    out[key] = person
        return out
    try:
        return await remembered(ctx, "people", 60, read)
    except RecordError:
        return {}


async def apis(ctx: Context) -> dict[str, dict[str, Any]]:
    """The environment's APIs by name, each {"id", "type" (LLM_PROXY, MCP_PROXY, PROXY)}: a Studio is made again
    at each seed, so its id is read here, by name."""
    async def read():
        answer = await ctx.management.get("/management/v2/environments/DEFAULT/apis", {"perPage": 100}, ttl=60)
        return {a.get("name"): {"id": a.get("id"), "type": a.get("type")} for a in answer.get("data") or []
                if a.get("name")}
    try:
        return await remembered(ctx, "apis", 60, read)
    except RecordError:
        return {}


async def plan_names(ctx: Context, api_id: str) -> dict[str, str]:
    """The names of an API's plans, by id, as the console shows them (Employees, Developer tools, Company accounts)."""
    async def read():
        answer = await ctx.management.get(f"/management/v2/environments/DEFAULT/apis/{api_id}/plans",
                                          {"perPage": 100}, ttl=60)
        return {p["id"]: p.get("name") for p in answer.get("data") or [] if p.get("id")}
    try:
        return await remembered(ctx, f"plans:{api_id}", 60, read)
    except RecordError:
        return {}


async def audits(ctx: Context, api_id: str, events: list[str], win: Window, patch: bool = False) -> list[dict]:
    """An API's audit events in the window, oldest first (SUBSCRIPTION_PAUSED, SUBSCRIPTION_RESUMED, API_UPDATED):
    each {"event", "at" (ISO), "who" (the user's display name), "application" (the name an event about a
    subscription names), and "patch" (the change as the Management API writes it, JSON text) when asked}."""
    params = {"events": ",".join(events), "from": int(win.start.timestamp() * 1000),
              "to": int(win.until().timestamp() * 1000), "perPage": 100}
    try:
        answer = await ctx.management.get(f"/management/v2/environments/DEFAULT/apis/{api_id}/audits", params)
    except RecordError:
        return []
    out = []
    for a in answer.get("data") or []:
        app = next((p.get("name") for p in a.get("properties") or [] if p.get("key") == "APPLICATION"), None)
        item = {"event": a.get("event"), "at": a.get("createdAt"), "who": (a.get("user") or {}).get("displayName"),
                "application": app}
        if patch:
            item["patch"] = a.get("patch")
        out.append(item)
    return sorted(out, key=lambda a: a["at"] or "")


async def approval(ctx: Context, approval_id: str) -> dict[str, Any] | None:
    """A Human In the Lead approval (a call's `keyword_human-approval_approval-request-id`): {"status", "toolName",
    "rule" {name, conditions, approvers}, "decision" {verdict, decidedByName, decidedAt}, "grant" {scope},
    "outcome" {status, recordedAt}, "createdAt"}; None when the Management API does not know it."""
    try:
        return await ctx.management.get(f"{GAMMA_API}/modules/aim/approvals/{approval_id}")
    except RecordError:
        return None


async def team_of(ctx: Context, win: Window, email: str | None) -> str | None:
    """A person's team as the gateway recorded it on their newest model call of the window (`custom.team`): the
    caller card says it ("Sarah Mitchell, Customer Service"), as the policies that decide for them do."""
    if not email:
        return None
    rows = await ctx.record.metrics([win.range(), {"term": {"user": email}}, {"exists": {"field": "custom.team"}}],
                                    ["@timestamp", "custom.team"], 1)
    return ((rows[0].get("custom") or {}).get("team")) if rows else None
