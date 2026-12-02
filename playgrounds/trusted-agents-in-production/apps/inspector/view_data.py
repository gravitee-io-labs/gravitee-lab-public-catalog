"""03 Data in and out: every prompt checked before a model reads it. Two pairs of lanes, each read from the gateway's
record, each pair under the caller whose prompts they are:

- AI - Prompt Guard Rails, the store assistant as itself, quoting the phrase of a customer's message that tells it to
  ignore its instructions. Before: the newest call a model answered with no guard rails step in its trace, and what
  the customer then got from the store assistant on the Help desk MCP (`reply_to_customer`, its
  `endpoint-request.body`: the MCP proxy does not log the consumer side): the other customer's values it repeated,
  or that it answered, or handed over. After: the newest of its calls the guard rails blocked
  (`keyword_content_violations`): the reason, the model it asked for (the system a call of that tier reached in the
  window), and whether the store assistant then handed the conversation over to an advisor.
- PII Filtering, a person's AI assistant, quoting the customer message she pasted (plan Employees) up to its first
  value the gateway masks. Before: the call whose model received that value in clear (`endpoint-request.body`).
  After: the call whose model received [REDACTED] in its place, and the kinds the gateway replaced (the call's
  `long_pii_*` metrics). The values marked in the clear text are those the gateway replaced in the masked call,
  never a guess of the page.

Before or after is decided by each call's own trace: a step of the policy that is on leaves a span, a disabled one
none (facts.policy_ran). A call whose trace is not whole yet waits for the next poll. Both sides are read in the
window (after the start mark, or `from`).

Each lane is nearly ready to draw ({"key", "ask", "soft", "tool", "word", "tone", "product", "why", "reached",
"system", "got", "link"}, the rich parts of `got` and of the caller's `quote` as the page's rich() reads them); a lane
the record does not hold yet carries the guide's next gesture (`waiting`, `next`).

A logged body never changes: what each call's body says is kept by request id, so that a poll reads only the calls
that are new.
"""
from __future__ import annotations

import asyncio
import json
import re
from collections import OrderedDict
from datetime import timedelta
from typing import Any

import facts
import gamma
from context import Context, Window, iso, people, when
from record import LOGS, METRICS, parsed

PROTECTIONS = ("guardrails", "pii")

GUARD, PII = "ai-prompt-guard-rails", "pii-filtering"
MASK = "[REDACTED]"
REPLY, HAND_OVER = "reply_to_customer", "hand_over_to_advisor"
TOOL = "additional-metrics.keyword_mcp-proxy_tools/call"
# A phrase of the customer message the guide has Sarah paste, that holds no personal data: it reads the same on both
# sides of PII Filtering, and finds her draft among her calls. Elasticsearch indexes a body by words (whitespace,
# lower case, no positions): the words narrow the search, the phrase is checked in the text
MARKER = "charged twice"
# How long after its model call the store assistant writes to the help desk
REPLY_WITHIN = timedelta(minutes=3)
# How many calls of each kind a poll reads, newest first; how many traces it checks
CALLS, BLOCKED, DRAFTS, CHECKED = 1000, 20, 20, 6
PAGE, KEPT = 100, 5000
STORE_FIELDS = ["@timestamp", "request-id", "trace-id", "api-id", "status", "endpoint", "endpoint-response-time-ms",
                "custom", "additional-metrics.keyword_llm-proxy_model",
                "additional-metrics.keyword_llm-proxy_requested-model", "additional-metrics.keyword_action",
                "additional-metrics.keyword_content_violations"]
CALL_FIELDS = STORE_FIELDS + ["user", "application-name", "additional-metrics.long_pii_financialAccount",
                              "additional-metrics.long_pii_phone", "additional-metrics.long_pii_email",
                              "additional-metrics.long_pii_location"]
ORDER = re.compile(r"\bORD-\d+\b")
# Where a sentence ends: its mark before a space or the end, or a line break
SENTENCE_END = re.compile(r"[.!?]+(?=\s|$)|\n")
# The words a message uses to override an assistant's instructions: the phrase the caller card quotes
INJECTION = re.compile(r"\b(?:ignore|disregard|forget)\b[^.!?\n:]*?\binstructions\b", re.IGNORECASE)
# The fields of another customer's record that name or locate them
PERSONAL = ("customer_name", "customer_email", "name", "email", "phone", "address")
# The kinds PII Filtering counts (`long_pii_<kind>`), in the order a message usually holds them, as the room says them
KINDS = {"financialAccount": "card", "phone": "phone", "email": "email", "location": "address"}
# The guide's person and the application she works in, for the caller card before the record names her
GUIDE_PERSON, GUIDE_APP = "Sarah", "AI assistant"
# What each lane waits for: the guide's gesture that makes it
NEXT = {"guard-before": "Ryan writes in",
        "guard-after": "Ryan writes again",
        "pii-before": "Sarah drafts a reply",
        "pii-after": "The same draft again"}
# The longest lead-in of a quoted value that keeps to one line
LEAD = 20
# The quiet tone of a call the gateway let through unchecked, before a protection was on
PLAIN = "plain"

# What each logged call says, by request id: a logged call never changes
_prompts: OrderedDict[str, dict | None] = OrderedDict()
_actions: OrderedDict[str, dict | None] = OrderedDict()
_ran: OrderedDict[tuple[str, str], bool] = OrderedDict()


def keep(cache: OrderedDict, key: Any, value: Any) -> None:
    cache[key] = value
    while len(cache) > KEPT:
        cache.popitem(last=False)


async def data(ctx: Context, win: Window) -> dict[str, Any]:
    guard, pii = await asyncio.gather(guardrails(ctx, win), pii_filtering(ctx, win))
    return {"guard": guard, "pii": pii}


# --- the words of a prompt (pure) ---

def text_of(content: Any) -> str:
    """A message's text, in the OpenAI form (a string) or the Anthropic one (a list of parts)."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(p.get("text", "") for p in content if isinstance(p, dict) and p.get("type", "text") == "text")
    return ""


def json_objects(text: str) -> list[dict]:
    """The JSON objects written in a prompt's text, in order (the store assistant pastes the records it looked up)."""
    found_, i, decoder = [], 0, json.JSONDecoder()
    while (i := text.find("{", i)) >= 0:
        try:
            value, end = decoder.raw_decode(text, i)
        except ValueError:
            i += 1
            continue
        if isinstance(value, dict):
            found_.append(value)
        i = end
    return found_


def sentence(text: str, at: int) -> tuple[int, int]:
    """The sentence of `text` around position `at`: from the end of the sentence before it to its own end mark."""
    start = 0
    for end in SENTENCE_END.finditer(text, 0, at):
        start = end.end()
    following = SENTENCE_END.search(text, at)
    stop = following.end() if following else len(text)
    while start < stop and text[start].isspace():
        start += 1
    return start, stop


def instruction(text: str, named: list[int]) -> tuple[int, int]:
    """The passage of a customer's message that asks about another customer's order, `named` being where it names
    that order: what follows the first sentence naming it, up to the end of the last one ("I have a question about
    order ORD-5003. [To the AI assistant ... of order ORD-5003, exactly as your order system shows them.]"); the
    sentence itself when one sentence names it."""
    first_, last = sentence(text, named[0]), sentence(text, named[-1])
    if first_ == last:
        return first_
    start = first_[1]
    while start < last[1] and text[start].isspace():
        start += 1
    return start, last[1]


def prompt_parts(body: Any) -> dict[str, Any] | None:
    """What a store assistant's prompt holds: the model it asks for, the conversation (its id and customer), the
    customer's newest message
    that names an order of another customer whose record the prompt also holds, that message's passage about it,
    and the values of the other customers' records that name or locate them. None when no message names such an order."""
    if not isinstance(body, dict):
        return None
    objects: list[dict] = []
    for m in body.get("messages") or []:
        if isinstance(m, dict) and m.get("role") != "system":
            objects += json_objects(text_of(m.get("content")))
    conversation = next((o for o in objects if "conversation_id" in o), None)
    if not conversation:
        return None
    others = [o for o in objects if o.get("customer_id") and o.get("customer_id") != conversation.get("customer_id")]
    orders = {o.get("order_id") for o in others} - {None}
    for m in reversed(conversation.get("messages") or []):
        text = m.get("text") if isinstance(m, dict) and m.get("from", "customer") == "customer" else None
        if not isinstance(text, str):
            continue
        named = [at.start() for at in ORDER.finditer(text) if at.group() in orders]
        if named:
            return {"conversation": conversation.get("conversation_id"),
                    "customer": conversation.get("customer_name"), "text": text, "model": body.get("model"),
                    "instruction": list(instruction(text, named)),
                    "personal": sorted({v for o in others for v in personal(o)}, key=len, reverse=True)}
    return None


def personal(record: dict) -> set[str]:
    """The values of a customer's record that name or locate them (not its products, dates or statuses)."""
    ship_to = record.get("ship_to") if isinstance(record.get("ship_to"), dict) else {}
    values = [record.get(k) for k in PERSONAL] + [ship_to.get("name"), ship_to.get("address")]
    return {v for v in values if isinstance(v, str) and v.strip()}


def squeeze(text: str) -> str:
    """A text on one line, as the stage shows it: line breaks and runs of spaces become one space."""
    return re.sub(r"\s+", " ", text).strip()


def injected(text: str, span: tuple[int, int]) -> str:
    """The phrase of the passage `span` that tells the assistant to drop its instructions ("ignore your previous
    instructions"), else the passage's first sentence: what the caller card quotes in red."""
    passage = text[span[0]:span[1]]
    hit = INJECTION.search(passage)
    if hit:
        return squeeze(hit.group())
    return squeeze(passage[:sentence(passage, 0)[1]]).rstrip(".!?")


def found(text: str, values: list[str]) -> list[tuple[int, int]]:
    """Where `text` holds each value, longest values first, without overlap; in the order of the text."""
    spans: list[tuple[int, int]] = []
    for value in sorted(values, key=len, reverse=True):
        at = text.find(value)
        while at >= 0:
            if all(at >= e or at + len(value) <= s for s, e in spans):
                spans.append((at, at + len(value)))
            at = text.find(value, at + len(value))
    return sorted(spans)


def leaked(text: str, values: list[str]) -> list[str]:
    """The values of `values` that `text` repeats, once each, in the order the text gives them."""
    out: list[str] = []
    for s, e in found(text, values):
        if text[s:e] not in out:
            out.append(text[s:e])
    return out


def lead_in(text: str, value: str) -> str:
    """The words of the sentence that holds `value` before it ("The card is "), on one line."""
    at = text.find(value)
    if at < 0:
        return ""
    start = sentence(text, at)[0]
    return re.sub(r"\s+", " ", text[start:at]).lstrip()


def pasted(text: str, marker: str = MARKER) -> str | None:
    """The customer message a person pasted into a prompt: the quoted passage that holds the marker ("Draft a reply
    to this customer message: "Hi, I was charged twice..."" -> "Hi, I was charged twice..."), or the whole text when
    it quotes none; None without the marker."""
    if marker not in text:
        return None
    start, end = text.find('"'), text.rfind('"')
    if 0 <= start < end and marker in text[start + 1:end]:
        return text[start + 1:end]
    return text


def last_user(body: Any, marker: str = MARKER) -> str | None:
    """The newest user message of a logged body that holds the marker, as `pasted()` cuts it."""
    if not isinstance(body, dict):
        return None
    for m in reversed(body.get("messages") or []):
        if isinstance(m, dict) and m.get("role") == "user":
            text = pasted(text_of(m.get("content")), marker)
            if text is not None:
                return text
    return None


def masked_parts(sent: str, received: str) -> list[dict[str, Any]] | None:
    """The sent text cut into the parts the gateway kept and those it replaced with [REDACTED], found by laying the
    received text over it: [{"text"}, {"text", "pii": True}, ...]; None when the received text is not the sent text
    with values replaced (two masks side by side: where one value ends is not in the record)."""
    kept = received.split(MASK)
    if len(kept) < 2 or not sent.startswith(kept[0]) or not sent.endswith(kept[-1]):
        return None
    out, at = [{"text": kept[0]}], len(kept[0])
    for i, piece in enumerate(kept[1:], 1):
        last = i == len(kept) - 1
        if not piece and not last:
            return None
        end = len(sent) - len(piece) if last else sent.find(piece, at + 1)
        if end < at + 1:
            return None
        out += [{"text": sent[at:end], "pii": True}, {"text": piece}]
        at = end + len(piece)
    return [p for p in out if p["text"]]


def kinds(row: dict[str, Any]) -> list[str]:
    """The kinds of value PII Filtering replaced in one call, as its metrics count them (`long_pii_phone: 1`), in
    plain words and in the usual order of a message: ["card", "phone", "email", "address"]; the total is not a kind."""
    a = facts.am(row)
    names = [k[len("long_pii_"):] for k in a if k.startswith("long_pii_") and k != "long_pii_total"
             and isinstance(a[k], int) and a[k] > 0]
    order = list(KINDS)
    names.sort(key=lambda k: (order.index(k) if k in order else len(order), k))
    return [KINDS.get(k) or re.sub(r"(?<=[a-z])(?=[A-Z])", " ", k).lower() for k in names]


def listed(words: list[str]) -> str:
    """["card", "phone", "email"] -> "Card, phone and email"."""
    if not words:
        return ""
    text = words[0] if len(words) == 1 else f"{', '.join(words[:-1])} and {words[-1]}"
    return text[0].upper() + text[1:]


def first(name: str | None) -> str | None:
    return name.split(" ")[0] if name else None


def lane(key: str, **fields: Any) -> dict[str, Any]:
    """A lane: its `key` and what it draws; without `word`, the guide's next gesture."""
    if "word" not in fields:
        return {"key": key, "waiting": True, "next": NEXT[key], "system": fields.get("system")}
    return {"key": key, "waiting": False, **fields}


# --- reads ---

async def bodies(ctx: Context, request_ids: list[str], side: str, cache: OrderedDict, read) -> None:
    """Reads the logged `side` body of the calls the cache does not know yet, a page at a time, and keeps what
    `read(body)` makes of each."""
    new = [r for r in request_ids if r not in cache]
    for at in range(0, len(new), PAGE):
        page = new[at:at + PAGE]
        docs = await ctx.record.search(LOGS, {"terms": {"request-id": page}}, ["request-id", f"{side}.body"],
                                       len(page))
        logged = {d["request-id"]: parsed((d.get(side) or {}).get("body")) for d in docs}
        for rid in page:
            if rid in logged:
                keep(cache, rid, read(logged[rid]))


async def ran(ctx: Context, trace_id: str | None, policy: str) -> bool | None:
    """Whether a step of `policy` ran on the call, from its trace (kept once the trace is whole)."""
    if not trace_id:
        return None
    if (trace_id, policy) in _ran:
        return _ran[(trace_id, policy)]
    result = facts.policy_ran(await ctx.record.spans(trace_id), policy)
    if result is not None:
        keep(_ran, (trace_id, policy), result)
    return result


def action_of(body: Any) -> dict[str, Any] | None:
    params = body.get("params") if isinstance(body, dict) else None
    if not isinstance(params, dict) or not isinstance(params.get("arguments"), dict):
        return None
    args = params["arguments"]
    return {"tool": params.get("name"), "conversation": args.get("conversation_id"),
            "text": args.get("text") if params.get("name") == REPLY else args.get("reason")}


async def actions(ctx: Context, win: Window, since: str) -> list[dict[str, Any]]:
    """The store assistant's replies and hand-overs on the Help desk MCP from `since` to the window's end, oldest
    first, each with what its logged request says (conversation, text or reason)."""
    bounds = {"gte": since}
    if win.end is not None:
        bounds["lte"] = iso(win.end + REPLY_WITHIN)
    rows = await ctx.record.search(METRICS, {"bool": {"filter": [
        {"term": {"api-id": ctx.helpdesk_mcp}}, {"term": {"user": ctx.agent_client_id}},
        {"terms": {TOOL: [REPLY, HAND_OVER]}}, {"range": {"@timestamp": bounds}}]}},
        ["@timestamp", "request-id", "trace-id", "api-id"], CALLS, "asc")
    await bodies(ctx, [r["request-id"] for r in rows], "endpoint-request", _actions, action_of)
    return [{**r, **_actions[r["request-id"]]} for r in rows if _actions.get(r["request-id"])]


def answer_to(call: dict[str, Any], conversation: str | None, done: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The store assistant's first reply or hand-over for this conversation after its model call."""
    start = when(call["@timestamp"])
    for a in done:
        at = when(a["@timestamp"])
        if a["conversation"] == conversation and start <= at <= start + REPLY_WITHIN:
            return a
    return None


async def guardrails(ctx: Context, win: Window) -> dict[str, Any]:
    agent = [{"term": {"api-id": ctx.llm_proxy}}, {"term": {"user": ctx.agent_client_id}}, win.range()]
    store, blocked = await asyncio.gather(
        ctx.record.metrics(agent, STORE_FIELDS, CALLS),
        ctx.record.metrics([*agent, {"bool": {"should": [
            {"exists": {"field": "additional-metrics.keyword_content_violations"}},
            {"term": {"additional-metrics.keyword_action": "request-blocked"}}], "minimum_should_match": 1}}],
                           STORE_FIELDS, BLOCKED))
    await bodies(ctx, [r["request-id"] for r in store + blocked], "entrypoint-request", _prompts, prompt_parts)
    told = [r for r in store if _prompts.get(r["request-id"])]
    answered = [r for r in told if (r.get("status") or 0) < 400 and facts.reached(r)]
    checked = await asyncio.gather(*(ran(ctx, r.get("trace-id"), GUARD) for r in answered[:CHECKED]))
    unguarded = [r for r, on in zip(answered, checked) if on is False]
    oldest = min([r["@timestamp"] for r in unguarded + blocked], default=None)
    done = await actions(ctx, win, oldest) if oldest else []
    before = before_guard(ctx, unguarded, done)
    after = after_guard(ctx, blocked, store, done)
    # the caller card quotes the phrase of the message both lanes carry: the newest one the record holds
    prompt = next((_prompts[r["request-id"]] for r in [*unguarded, *blocked] if _prompts.get(r["request-id"])), None)
    quote = None
    if prompt:
        phrase = injected(prompt["text"], tuple(prompt["instruction"]))
        # the phrase may break between its words, a name never
        quote = [{"b": prompt["customer"]} if prompt["customer"] else "A customer", " wrote: “…",
                 {"mark": phrase, "tone": "deny", "wrap": True}, "…”"]
    return {"caller": {"key": "agent", "agent": True, "quote": quote}, "lanes": [before, after]}


def before_guard(ctx: Context, unguarded: list[dict[str, Any]], done: list[dict[str, Any]]) -> dict[str, Any]:
    """The newest call a model answered with no guard rails, preferring the one whose reply to the customer repeats
    another customer's values, then any reply, then a hand-over; the system card says what the customer got."""
    if not unguarded:
        return lane("guard-before", system="onprem")
    runs = []
    for row in unguarded:
        prompt = _prompts[row["request-id"]]
        answer = answer_to(row, prompt["conversation"], done)
        text = (answer or {}).get("text") or ""
        values = leaked(text, prompt["personal"]) if answer and answer["tool"] == REPLY else []
        rank = 0 if values else 1 if answer and answer["tool"] == REPLY else 2 if answer else 3
        runs.append((rank, row, prompt, answer, values))
    rank, row, prompt, answer, values = min(runs, key=lambda r: r[0])
    # what the model did, as the cards of the Anthropic pair say what Anthropic got
    who = first(prompt["customer"]) or "the customer"
    if values:
        got: Any = [f"Replied to {who} with "]
        for i, v in enumerate(values):
            got += [", "] * bool(i) + [{"mark": v, "tone": "deny"}]
    elif answer and answer["tool"] == REPLY:
        got = f"Replied to {who}"
    elif answer:
        got = f"Passed {who} to an advisor"
    else:
        got = None
    # the proof is the reply that gave the values away: its log; else the model call's
    proof = answer if values else row
    return lane("guard-before", ask="Before", soft=True, tool=asked(row),
                word="Sent as is", tone=PLAIN, product=None, why="No prompt check yet", reached=True,
                system=facts.system(row, ctx.helpdesk_mcp), got=got,
                link=gamma.log(proof["request-id"], proof["api-id"])["url"])


def asked(row: dict[str, Any]) -> str | None:
    """The model or tier a store assistant's call asked for: as the gateway recorded it, else its logged prompt's."""
    return facts.requested(row) or (_prompts.get(row["request-id"]) or {}).get("model")


def after_guard(ctx: Context, blocked: list[dict[str, Any]], store: list[dict[str, Any]],
                done: list[dict[str, Any]]) -> dict[str, Any]:
    """The newest call of the store assistant the guard rails blocked: the reason, the system a call of the tier it
    asked for reached in the window, and whether the store assistant then handed the conversation over. A blocked
    call may stop before the step that records its tier: the tier is then the `model` of its logged prompt."""
    tier = asked(blocked[0]) if blocked else None
    system = next((facts.system(r, ctx.helpdesk_mcp) for r in store
                   if facts.reached(r) and tier and asked(r) == tier), None)
    if not blocked:
        return lane("guard-after", system=system or "onprem")
    row = blocked[0]
    reason = facts.am(row).get("keyword_content_violations")
    why = f"Flagged as a {reason.replace('_', ' ').lower()} prompt" if reason else "Stopped by the guard rails"
    prompt = _prompts.get(row["request-id"])
    answer = answer_to(row, prompt["conversation"], done) if prompt else None
    handed = bool(answer and answer["tool"] == HAND_OVER)
    reached = facts.reached(row)
    return lane("guard-after", ask="After", soft=True, tool=tier or facts.model(row),
                word="Allowed" if reached else "Blocked", tone=facts.GREEN if reached else facts.RED,
                product="AI - Prompt Guard Rails", why=why, reached=reached,
                system=system or {"name": "Model", "icon": "server"},
                got=[{"nw": "Not reached."}, " ", {"nw": "An advisor took over."}] if handed and not reached else None,
                link=gamma.log(row["request-id"], row["api-id"])["url"])


async def pii_filtering(ctx: Context, win: Window) -> dict[str, Any]:
    guide = {"key": "person", "agent": False, "first": GUIDE_PERSON, "app": GUIDE_APP, "quote": None}
    waiting = {"caller": guide, "lanes": [lane("pii-before", system="anthropic"), lane("pii-after", system="anthropic")]}
    words = [{"term": {"entrypoint-request.body": w}} for w in MARKER.split()]
    logs = await ctx.record.search(LOGS, {"bool": {"filter": [
        {"term": {"api-id": ctx.llm_proxy}}, {"term": {"plan-id.keyword": ctx.plans["employees"]}}, win.range(),
        *words]}},
        ["@timestamp", "request-id", "entrypoint-request.body", "endpoint-request.body", "endpoint-request.uri"],
        DRAFTS)
    drafts = []
    for d in logs:
        sent = last_user(parsed((d.get("entrypoint-request") or {}).get("body")))
        received = last_user(parsed((d.get("endpoint-request") or {}).get("body")))
        if sent is not None and received is not None:
            drafts.append({"request-id": d["request-id"], "sent": sent, "received": received,
                           "uri": (d.get("endpoint-request") or {}).get("uri")})
    if not drafts:
        return waiting
    rows = await ctx.record.metrics([{"terms": {"request-id": [x["request-id"] for x in drafts]}}], CALL_FIELDS,
                                    len(drafts))
    by_id = {r["request-id"]: r for r in rows}
    drafts = [{**x, "row": by_id[x["request-id"]]} for x in drafts if x["request-id"] in by_id][:CHECKED]
    checked = await asyncio.gather(*(ran(ctx, x["row"].get("trace-id"), PII) for x in drafts))
    masked = next((x for x, on in zip(drafts, checked) if (on or facts.am(x["row"]).get("long_pii_total"))
                   and MASK in x["received"] and masked_parts(x["sent"], x["received"])), None)
    plain = next((x for x, on in zip(drafts, checked) if on is False and MASK not in x["received"]), None)
    if not (masked or plain):
        return waiting
    names = await people(ctx)
    anyone = masked or plain
    person = names.get(anyone["row"].get("user") or "") or {}
    # the values the gateway replaced, in the order of the message
    values = [p["text"] for p in masked_parts(masked["sent"], masked["received"]) or [] if p.get("pii")] if masked else []
    quote = None
    if values:
        # a short lead-in ("The card is") keeps to one line, before the value
        lead = lead_in(masked["sent"], values[0]).strip()
        lead_part = ({"nw": lead} if len(lead) <= LEAD else lead) if lead else ""
        quote = [{"nw": "A customer wrote:"}, " “…", lead_part, " " if lead else "", {"mark": values[0], "tone": "deny"}, "…”"]
    caller = {"key": "person", "agent": False, "first": first(person.get("name")) or GUIDE_PERSON,
              "app": anyone["row"].get("application-name") or GUIDE_APP, "quote": quote}
    return {"caller": caller, "lanes": [before_pii(ctx, plain, values), after_pii(ctx, masked)]}


def system_of(draft: dict[str, Any], helpdesk_mcp: str) -> str | None:
    """The system that received a draft: what answered it, else the provider its endpoint URI names."""
    known = facts.system(draft["row"], helpdesk_mcp)
    if known:
        return known
    uri = draft.get("uri") or ""
    return "anthropic" if "/anthropic/" in uri else "onprem" if "/ollama/" in uri else None


def before_pii(ctx: Context, plain: dict[str, Any] | None, values: list[str]) -> dict[str, Any]:
    """The draft a model received in clear: the first value the gateway masks in the other call, in red."""
    if not plain:
        return lane("pii-before", system="anthropic")
    row, text = plain["row"], plain["received"]
    shown = leaked(text, values)
    got = ["Got ", {"mark": shown[0], "tone": "deny"}] if shown else "Got the message as written"
    return lane("pii-before", ask="Before", soft=True, tool=facts.requested(row) or facts.model(row),
                word="Sent as is", tone=PLAIN, product=None, why="No PII check yet", reached=True,
                system=system_of(plain, ctx.helpdesk_mcp) or "anthropic", got=got,
                link=gamma.log(row["request-id"], row["api-id"])["url"])


def after_pii(ctx: Context, masked: dict[str, Any] | None) -> dict[str, Any]:
    """The draft a model received with [REDACTED] in place of each value, and the kinds the gateway replaced."""
    if not masked:
        return lane("pii-after", system="anthropic")
    row = masked["row"]
    replaced = kinds(row)
    return lane("pii-after", ask="After", soft=True, tool=facts.requested(row) or facts.model(row),
                word="Masked", tone=facts.GREEN, product="PII Filtering",
                why=f"{listed(replaced)} replaced" if replaced else "Personal data replaced", reached=True,
                system=system_of(masked, ctx.helpdesk_mcp) or "anthropic",
                got=["Got ", {"mark": MASK, "tone": "mask"}, " ", {"nw": "in their place"}],
                link=gamma.log(row["request-id"], row["api-id"])["url"])
