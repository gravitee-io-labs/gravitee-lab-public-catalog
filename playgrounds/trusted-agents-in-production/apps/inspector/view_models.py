"""02 Models and cost: "One endpoint. The right model, its own budget."

Five lanes, in the guide's order, each read per call from the record of the Company LLM proxy:
- `move`: the newest call that asked the tier `standard`. When the model behind the tier changed between two calls of
  one provider, the lane is the call after the change, Moved, with the model before it (a call the on-prem model
  served is its failover, no move).
- `premium`: the newest call of a person that asked `premium`: its decision (AI Model Policies, Authorization
  Management's model decisions) and whether it reached the model.
- `ethan`: the newest answered call on Developer tools sent to the model that carries `premium` (Claude Code sends
  the model's id: the record never says he asked `premium`). No model decision runs on that plan: his plan let it.
- `batch`: the Marketing batch on Team apps: its budget and spend read from its own documents (never a number of
  ours), one segment per page, and the 429 of the Cost Rate Limit that stopped it.
- `after`: the first person answered on Employees after that 429.

Each lane is nearly ready to draw ({"key", "caller", "ask", "tool", "word", "tone", "product", "why", "reached",
"system", "got", "link"}, and the batch's "budget"); a lane the record does not hold yet carries the guide's next
gesture (`next`). The names of the models (Claude Haiku 4.5...) are the AI catalog's; which models carry a tier and
which provider serves each, the LLM proxy's definition: as the newest save of the window left it in a replay (a later
save must not change a past run), as it is now when live.
"""
from __future__ import annotations

import asyncio
import json
import re
from datetime import timedelta
from typing import Any

import facts
import gamma
from context import GAMMA_API, Context, Window, audits, iso, people, remembered
from record import RecordError

PROTECTIONS = ("upgrade",)

AM = "additional-metrics"
FIELDS = ["@timestamp", "request-id", "status", "api-id", "plan-id", "application-name", "user", "uri",
          "endpoint", "endpoint-response-time-ms", "error-key", "error-message", "custom",
          f"{AM}.keyword_llm-proxy_model", f"{AM}.keyword_llm-proxy_requested-model",
          f"{AM}.long_llm-proxy_current-cost-quota", f"{AM}.long_llm-proxy_max-cost-budget",
          f"{AM}.long_llm-proxy_cost-window-reset"]
TIER = "standard"
PREMIUM = "premium"
# The refusal of the Cost Rate Limit; another error of the batch (a provider's 502) is not its budget
COST_REFUSED = "COST_BUDGET_EXCEEDED"
# "Limit is $0.002 per 30 days." -> "30 days"
PERIOD = re.compile(r"Limit is \$[0-9.]+ per ([^.!]+)")
# How many calls of each kind a search reads: a demo makes a few
MANY = 200
# How far before the window the LLM proxy's saves are read: the newest save before the window holds its aliases
SAVES_BEFORE = timedelta(hours=6)
# The Team apps plan's budget is the Marketing batch's ("Marketing batch budget: 0.002 USD per 30 days")
BATCH = "Marketing batch"
# What a person or an app asks of the gateway, in plain words
ASK, ASK_PAGE = "Ask a question", "Write a page"
# The guide's people and apps, for the caller card before the record names them
GUIDE = {"person": {"key": "guide", "kind": "person", "app": "AI assistant", "first": "Sarah", "name": None, "team": None},
         "ethan": {"key": "ethan", "kind": "terminal", "app": "Claude Code", "first": "Ethan", "name": None, "team": None},
         "batch": {"key": "batch", "kind": "batch", "app": BATCH, "first": None, "name": None, "team": None}}
# What each lane waits for: the guide's gesture that makes it
NEXT = {"move": "Sarah asks on standard",
        "premium": "Sarah asks for premium",
        "ethan": "Ethan asks Opus",
        "batch": "The batch runs",
        "after": "Sarah asks again"}
# The providers of the LLM proxy's endpoints, by a part of their target (as facts.system reads a call's endpoint)
PROVIDERS = (("/anthropic", "anthropic"), ("/ollama", "onprem"))


# ---------- pure: what one answer or one document says ----------

def model_names(catalog: dict[str, Any] | None) -> dict[str, str]:
    """The AI catalog's names of its models, by the name a call carries: {"claude-haiku-4-5": "Claude Haiku 4.5",
    "gemma4:e4b-mlx": "On-prem model"}."""
    out = {}
    for m in (catalog or {}).get("data") or []:
        d = m.get("definition") or {}
        if d.get("queryName") and d.get("name"):
            out[d["queryName"]] = d["name"]
    return out


def name_of(model: str | None, names: dict[str, str]) -> str | None:
    """A model's catalog name; the record may write the on-prem model without its family (`e4b-mlx` for
    `gemma4:e4b-mlx`)."""
    if not model:
        return None
    return names.get(model) or next((n for q, n in names.items() if q.split(":")[-1] == model), None)


def _endpoints(definition: dict[str, Any] | str | None):
    """Each endpoint's configuration of an LLM proxy's definition (the API, or an audit's patch value)."""
    if isinstance(definition, str):
        try:
            definition = json.loads(definition)
        except ValueError:
            return
    for group in (definition or {}).get("endpointGroups") or []:
        for endpoint in group.get("endpoints") or []:
            config = endpoint.get("configuration")
            if isinstance(config, str):
                try:
                    config = json.loads(config)
                except ValueError:
                    continue
            yield config or {}


def aliases(definition: dict[str, Any] | str | None) -> dict[str, list[str]]:
    """The models that carry each alias in an LLM proxy's definition: {"standard": ["claude-haiku-4-5",
    "gemma4:e4b-mlx"], "premium": ["claude-opus-5-5"]}. Only names and aliases are read."""
    out: dict[str, list[str]] = {}
    for config in _endpoints(definition):
        for m in config.get("models") or []:
            for alias in m.get("aliases") or []:
                out.setdefault(alias, []).append(m.get("name"))
    return out


def providers(definition: dict[str, Any] | str | None) -> dict[str, str]:
    """The system that serves each model of an LLM proxy's definition, by its endpoint's target:
    {"claude-opus-5-5": "anthropic", "gemma4:e4b-mlx": "onprem"}. Only names and targets are read."""
    out: dict[str, str] = {}
    for config in _endpoints(definition):
        system = next((s for part, s in PROVIDERS if part in (config.get("target") or "")), None)
        for m in config.get("models") or []:
            if system and m.get("name"):
                out[m["name"]] = system
    return out


def patch_definition(patch: str | None) -> dict[str, Any] | None:
    """The definition an API_UPDATED audit saved: its patch replaces `/definition` with the whole of it, as text."""
    try:
        ops = json.loads(patch or "")
    except ValueError:
        return None
    for op in ops if isinstance(ops, list) else []:
        if op.get("path") == "/definition" and op.get("value"):
            try:
                return json.loads(op["value"]) if isinstance(op["value"], str) else op["value"]
            except ValueError:
                return None
    return None


def saved_definition(saves: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The definition the newest save that holds one left; None when no save holds one."""
    for save in reversed(saves):
        definition = patch_definition(save.get("patch"))
        if definition is not None:
            return definition
    return None


def tiers(definition: dict[str, Any] | None) -> dict[str, Any]:
    """What this screen keeps of a definition: the aliases and the providers (never the providers' keys)."""
    return {"aliases": aliases(definition), "providers": providers(definition)}


def provider(asked: str | None, models: dict[str, Any]) -> str | None:
    """The system that serves a model or a tier asked for (`claude-opus-5-5`, `standard`): its provider, else the
    provider of the first model that carries the tier. None when the definition does not know it."""
    if not asked:
        return None
    found = models["providers"].get(asked)
    return found or next((models["providers"][m] for m in models["aliases"].get(asked) or []
                          if m in models["providers"]), None)


def caller_key(row: dict[str, Any]) -> tuple:
    return (row.get("application-name"), row.get("user"))


def move(calls: list[dict[str, Any]], helpdesk: str) -> tuple[dict, dict] | None:
    """The newest move of a tier, from its calls oldest first: the first call sent to another model than the one
    before it, by the same provider (the on-prem model also carries `standard`, as Anthropic's failover: a call it
    served is no move). The pair is that call and, before it, the newest call of the same caller to the old model,
    else the newest call to the old model. None when every call went to one model."""
    served = [c for c in calls if facts.model(c) and facts.system(c, helpdesk)]
    found = None
    for i in range(1, len(served)):
        before, after = served[i - 1], served[i]
        if facts.system(before, helpdesk) == facts.system(after, helpdesk) and facts.model(before) != facts.model(after):
            found = i
    if found is None:
        return None
    after = served[found]
    old = facts.model(served[found - 1])
    same = [c for c in served[:found] if facts.model(c) == old and caller_key(c) == caller_key(after)
            and facts.system(c, helpdesk) == facts.system(after, helpdesk)]
    return (same[-1] if same else served[found - 1]), after


def same_app(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """Two calls of one application, asking one tier at one address: nothing changed on the app's side."""
    return a.get("application-name") == b.get("application-name") and facts.requested(a) == facts.requested(b) \
        and (a.get("uri") or "").split("?")[0] == (b.get("uri") or "").split("?")[0]


def period(message: str | None) -> str | None:
    found = PERIOD.search(message or "")
    return found.group(1).strip() if found else None


def budget_window(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The calls of the newest counting window of a consumer (oldest first in, oldest first out), from the newest
    change of its budget: a call before a change was counted against another budget."""
    window = next((facts.am(r).get("long_llm-proxy_cost-window-reset") for r in reversed(rows)
                   if facts.am(r).get("long_llm-proxy_cost-window-reset") is not None), None)
    if window is None:
        return []
    same = [r for r in rows if facts.am(r).get("long_llm-proxy_cost-window-reset") == window]
    limit = facts.am(same[-1]).get("long_llm-proxy_max-cost-budget")
    start = max((i + 1 for i, r in enumerate(same) if facts.am(r).get("long_llm-proxy_max-cost-budget") != limit),
                default=0)
    return same[start:]


def bar(rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The batch's bar from the calls of its window: its budget in USD from its newest document (else the 429's
    message), each page a segment from the counter the page before left to its own, as parts of the budget (an
    overspend ends at the bar's end), the newest answered page, and the call the Cost Rate Limit refused. None
    before any page."""
    if not rows:
        return None
    spans, refused, last, previous = [], None, None, 0
    for r in rows:
        spent = facts.am(r).get("long_llm-proxy_current-cost-quota")
        if r.get("status") == 200 and facts.model(r) and isinstance(spent, int):
            spans.append((previous, spent))
            last = r
        if r.get("error-key") == COST_REFUSED and refused is None:
            refused = r
        if isinstance(spent, int):
            previous = spent
    money = facts.budget(rows[-1]) or {}
    limit = money.get("limit") if money.get("limit") is not None else facts.limit_in_message(
        (refused or {}).get("error-message"))
    if not limit or (not spans and refused is None):
        return None
    cap = limit * 1e6
    return {"limit": limit, "period": period((refused or {}).get("error-message")),
            "pages": [[round(min(a / cap, 1), 4), round(min(b / cap, 1), 4)] for a, b in spans],
            "last": last, "refused": refused}


def money(value: float) -> str:
    """0.002 -> "0.002 USD", with a no-break space"""
    return f"{value:g} USD"


def caller(row: dict[str, Any] | None, who: dict[str, dict], kind: str) -> dict[str, Any]:
    """Who called, as the record names them: a person through an application (the LLM proxy's `user` is the email),
    Claude Code for the developer its application names ("Claude Code, Ethan Brooks"), the Marketing batch; the
    guide's when there is no call yet."""
    if row is None:
        return dict(GUIDE[kind])
    team = (row.get("custom") or {}).get("team")
    app = row.get("application-name") or ""
    if kind == "ethan":
        title, _, name = app.partition(", ")
        return {"key": f"app:{app}", "kind": "terminal", "app": title or app, "first": name.split(" ")[0] or None,
                "name": name or None, "team": team}
    if kind == "batch":
        return {"key": f"app:{app}", "kind": "batch", "app": BATCH, "first": None, "name": None, "team": team}
    name = (who.get(row.get("user") or "") or {}).get("name")
    return {"key": row.get("user") or f"app:{app}", "kind": "person", "app": app or "AI assistant",
            "first": name.split(" ")[0] if name else None, "name": name, "team": team}


def lane_of(key: str, who: dict[str, Any], system: str | None, **fields: Any) -> dict[str, Any]:
    """A lane: its `key`, its caller and its system, and what it draws; without `word`, the guide's next gesture."""
    out = {"key": key, "caller": who, "system": system, **fields}
    out["waiting"] = "word" not in fields
    if out["waiting"]:
        out["next"] = NEXT[key]
    return out


def log_of(row: dict[str, Any]) -> str:
    return gamma.log(row["request-id"], row.get("api-id") or "")["url"]


# ---------- the lanes ----------

def move_lane(rows: list[dict], names: dict[str, str], who: dict[str, dict], helpdesk: str) -> dict[str, Any]:
    if not rows:
        return lane_of("move", caller(None, who, "person"), "anthropic")
    pair = move(rows, helpdesk)
    row = pair[1] if pair else rows[-1]
    base = {"ask": ASK, "tool": facts.requested(row), "link": log_of(row)}
    system = facts.system(row, helpdesk) or "anthropic"
    if not facts.reached(row):
        o = facts.outcome(row)
        return lane_of("move", caller(row, who, "person"), system, **base, word=o["word"], tone=o["tone"],
                       product=o["policy"], why=o["why"], reached=False)
    got = name_of(facts.model(row), names) or facts.model(row)
    if pair:
        before = name_of(facts.model(pair[0]), names) or facts.model(pair[0])
        # one break only, after the model before: "From Claude Haiku 4.5." / "No app changed."
        why = ["From\u00a0", {"b": before}, ". No\u00a0app\u00a0changed." if same_app(*pair) else "."]
        return lane_of("move", caller(row, who, "person"), system, **base, word="Moved", tone=facts.WAIT,
                       product="LLM Proxy models", why=why, reached=True, got=got)
    # the tier is a name the gateway resolves: which model it is, the gateway decides
    why = [{"mono": base["tool"]}, " is ", {"b": got}] if base["tool"] and got else "Picked by the gateway"
    return lane_of("move", caller(row, who, "person"), system, **base, word="Answered", tone=facts.GREEN,
                   product="LLM Proxy models", why=why, reached=True, got=got)


def premium_lane(row: dict | None, decision: dict | None, models: dict[str, Any], names: dict[str, str],
                 who: dict[str, dict], helpdesk: str) -> dict[str, Any]:
    system = provider(PREMIUM, models)
    if row is None:
        return lane_of("premium", caller(None, who, "person"), system or "anthropic")
    o = facts.outcome(row, decision)
    v = facts.verdict(decision)
    # AI Model Policies are Authorization Management's decisions on a Model
    product = "AI Model Policies" if (decision or {}).get("resource-type") == "Model" else o["policy"]
    base = {"ask": ASK, "tool": facts.requested(row), "product": product,
            "link": gamma.decision(decision["event-id"], decision.get("api-id") or row.get("api-id") or "")["url"]
            if decision and decision.get("event-id") else log_of(row)}
    if facts.reached(row):
        return lane_of("premium", caller(row, who, "person"), facts.system(row, helpdesk) or system, **base,
                       word="Allowed", tone=facts.GREEN, why=(v or {}).get("policy") or "Allowed", reached=True,
                       got=name_of(facts.model(row), names) or facts.model(row))
    # the gateway's answer ("Your team may not use this model") with the team the record names
    team = (row.get("custom") or {}).get("team")
    why = f"Not for {team}" if team and product == "AI Model Policies" else o["why"]
    return lane_of("premium", caller(row, who, "person"), system, **base, word="Denied", tone=facts.RED,
                   why=why, reached=False)


def ethan_lane(row: dict | None, names: dict[str, str], who: dict[str, dict], helpdesk: str) -> dict[str, Any]:
    if row is None:
        return lane_of("ethan", caller(None, who, "ethan"), "anthropic")
    team = (row.get("custom") or {}).get("team")
    return lane_of("ethan", caller(row, who, "ethan"), facts.system(row, helpdesk), ask=ASK,
                   tool=facts.requested(row), word="Allowed", tone=facts.GREEN, product=None,
                   why=f"On {team}'s plan" if team else "On its own plan", reached=True,
                   got=name_of(facts.model(row), names) or facts.model(row), link=log_of(row))


def batch_lane(found: dict | None, names: dict[str, str], who: dict[str, dict], helpdesk: str) -> dict[str, Any]:
    if found is None:
        return lane_of("batch", caller(None, who, "batch"), "anthropic")
    last, refused = found["last"], found["refused"]
    row = refused or last
    budget = {"limit": money(found["limit"]), "period": found["period"], "pages": found["pages"],
              "spent": refused is not None}
    # a refused call names no model: the batch's pages went to the system its last page reached
    system = facts.system(last, helpdesk) if last else "anthropic"
    base = {"ask": ASK_PAGE, "tool": facts.requested(row) or (facts.requested(last) if last else None),
            "product": "Cost Rate Limit", "budget": budget, "link": log_of(row)}
    if refused is not None:
        return lane_of("batch", caller(row, who, "batch"), system, **base, word="Stopped", tone=facts.RED,
                       # short enough to keep "Open in Gamma" beside it: the card names the batch, the budget is its own
                       why="Its own budget is spent", reached=False)
    return lane_of("batch", caller(row, who, "batch"), system, **base, word="Answered", tone=facts.GREEN,
                   why="Within its own budget",
                   reached=True, got=name_of(facts.model(last), names) or facts.model(last))


def after_lane(row: dict | None, names: dict[str, str], who: dict[str, dict], helpdesk: str) -> dict[str, Any]:
    if row is None:
        return lane_of("after", caller(None, who, "person"), "anthropic")
    return lane_of("after", caller(row, who, "person"), facts.system(row, helpdesk), ask=ASK,
                   tool=facts.requested(row), word="Answered", tone=facts.GREEN, product="Cost Rate Limit",
                   why=f"{first}'s own budget" if (first := caller(row, who, "person")["first"]) else "Their own budget",
                   reached=True,
                   got=name_of(facts.model(row), names) or facts.model(row), link=log_of(row))


# ---------- reads ----------

async def calls(ctx: Context, win: Window, filters: list[dict], size: int = MANY, sort: str = "asc") -> list[dict]:
    return await ctx.record.metrics([{"term": {"api-id": ctx.llm_proxy}}, win.range(), *filters], FIELDS, size, sort)


async def catalog(ctx: Context) -> dict[str, str]:
    async def read():
        return model_names(await ctx.management.get(f"{GAMMA_API}/modules/aim/catalog/models", {"perPage": 100},
                                                    ttl=60))
    try:
        return await remembered(ctx, "models:names", 60, read)
    except RecordError:
        return {}


async def current(ctx: Context) -> dict[str, Any]:
    """The LLM proxy's aliases and providers now (the definition holds the providers' keys: only names, aliases
    and targets are kept)."""
    async def read():
        return tiers(await ctx.management.get(f"/management/v2/environments/DEFAULT/apis/{ctx.llm_proxy}", ttl=30))
    try:
        return await remembered(ctx, "models:tiers", 30, read)
    except RecordError:
        return {"aliases": {}, "providers": {}}


async def models_of(ctx: Context, win: Window) -> dict[str, Any]:
    """The LLM proxy's aliases and providers for the window: a replay reads the definition its newest save left, from
    the window and the hours before it (a later save must not change a past run); live, or with no save, as now."""
    saves = await audits(ctx, ctx.llm_proxy, ["API_UPDATED"], Window(win.start - SAVES_BEFORE, win.end),
                         patch=True) if win.replay else None
    saved = saved_definition(saves or [])
    return tiers(saved) if saved is not None else await current(ctx)


async def after_429(ctx: Context, win: Window, refused: dict | None) -> dict | None:
    """The first person answered on plan Employees after the batch's 429."""
    if refused is None:
        return None
    found = await ctx.record.metrics([
        {"term": {"api-id": ctx.llm_proxy}}, {"term": {"plan-id": ctx.plans["employees"]}}, {"term": {"status": 200}},
        {"exists": {"field": "user"}},
        {"range": {"@timestamp": {"gt": refused["@timestamp"], **({"lte": iso(win.end)} if win.end else {})}}}],
        FIELDS, 1, "asc")
    return found[0] if found else None


async def data(ctx: Context, win: Window) -> dict[str, Any]:
    tier_rows, premium_rows, dev_rows, team_rows, names, models, who = await asyncio.gather(
        calls(ctx, win, [{"term": {"custom.requested-model": TIER}}]),
        calls(ctx, win, [{"term": {"custom.requested-model": PREMIUM}}, {"exists": {"field": "user"}}], 1, "desc"),
        calls(ctx, win, [{"term": {"plan-id": ctx.plans["developer"]}}, {"term": {"status": 200}}], 50, "desc"),
        calls(ctx, win, [{"term": {"plan-id": ctx.plans["team"]}}]),
        catalog(ctx),
        models_of(ctx, win),
        people(ctx))
    targets = set(models["aliases"].get(PREMIUM) or [])
    ethan = next((r for r in dev_rows if facts.model(r) in targets), None)
    premium = premium_rows[0] if premium_rows else None
    found = bar(budget_window(team_rows))
    decisions, after = await asyncio.gather(
        ctx.record.decisions([premium["request-id"]]) if premium else _empty(),
        after_429(ctx, win, (found or {}).get("refused")))
    decision = next(iter(decisions.get(premium["request-id"]) or []), None) if premium else None
    helpdesk = ctx.helpdesk_mcp
    lanes = [move_lane(tier_rows, names, who, helpdesk),
             premium_lane(premium, decision, models, names, who, helpdesk),
             ethan_lane(ethan, names, who, helpdesk),
             batch_lane(found, names, who, helpdesk),
             after_lane(after, names, who, helpdesk)]
    # a person's lane the record does not hold yet keeps the person the record names in another lane
    person = next((x["caller"] for x in lanes if not x["waiting"] and x["caller"]["kind"] == "person"), None)
    for x in lanes:
        if x["waiting"] and x["caller"]["kind"] == "person" and person:
            x["caller"] = person
    return {"lanes": lanes}


async def _empty():
    return {}
