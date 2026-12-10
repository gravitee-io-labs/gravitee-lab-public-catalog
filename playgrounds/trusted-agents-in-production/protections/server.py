"""Protections: switches one control of seed/controls.yaml, one check of studios.yaml, one pause of pauses.yaml or one alias
move of aliases.yaml, in Gravitee, and deploys it, for the guide's terminal and reset-demo.

The seed brings every control to one mode on each run (SEED_PROTECTIONS). A lesson switches one: in the console, or with
`protection NAME on|off` in the terminal, which calls this service. It runs on the seed's image and with the seed's code
(lab_seeder): the controls are read from seed/controls.yaml, the checks of the studios from studios.yaml and the alias
moves from aliases.yaml on every call, and the target is the object the seed made, by the record of .state (created.json),
never another object of the same name. What it does to each target:

    api, mcp-proxy,   the API entity read through the management API v2, the steps or the failover the control names set
    studio            enabled or disabled, the entity written back, then a deployment. Nothing else of the API changes.
                      A studio's steps are a check of studios.yaml, next to this file, as the seed's controls know no
                      studio: the seed makes the studio with its check on and never switches it, a Re-seed included
    policy            the policy of Authorization Management deployed, or taken out of service (the console then shows it
                      Disabled, as the seed leaves it)
    approval-rule     the rule of Human In the Lead enabled or disabled, as its switch in the console does: the gateway
                      holds the calls it covers once its sync has the rule
    subscription      each subscription it names (one, or a list: an agent's access to the model and to its tools)
                      paused (on) or resumed (off), by the management API v2 (_pause, _resume): paused, it lets no call
                      of its application through, and it keeps its key. A subscription of seed/apim/subscriptions or of
                      an MCP proxy or a studio of seed/aim, or of an agent's access, which their modules record
    agent             a stop of pauses.yaml: the agent of the AI catalog stopped (on) or started (off), as its Stop agent
                      and Start agent buttons do (_stop, _start): the platform pauses, then resumes, every subscription
                      of its application
    llm-proxy         an alias move of aliases.yaml, next to this file: the alias given to the model `to` names (on)
                      and taken from the one `from` names (off), or back, in the providers of the LLM proxy as its Models
                      page saves them (Gamma writes the API's endpoints from them), then a deployment. The seed's files
                      give the `from` model, so a Re-seed puts it back

A call that finds the target as asked writes nothing, and deploys only an API that waits for a deployment. With
SEED_WAIT_GATEWAY=1 the answer comes once the gateway has had two synchronizations since the deployment
(GATEWAY_SYNC_SECONDS), so the next request meets the protection. Each answer is one line of text, which says the state
the protection is now in and where:

    guardrails on: Company LLM proxy saved and deployed. The gateway applies it from the next request.

    GET  /health
    GET  /protections                   which controls are on
    POST /protections/<control>/on|off  one control, or `all`
    POST /counters/reset                what the gateway counted for the APIs the seed made, emptied: the budgets and
                                        quotas of their subscriptions, and the answers of their semantic cache

The counters are the gateway's, in the core's Redis: a hash for each budget or quota, whose `subscription` field says whose
it is (as the seed's refills find them), and each answer of a semantic cache under the key prefix of the API's vector
store resource. A budget is a rolling period, so nothing but time gives it back: with its hashes deleted, a subscription
has its whole budget at its next request. Nothing else of Redis is touched.

Settings: APIM_MANAGEMENT_URL, APIM_USERNAME and APIM_PASSWORD (as the seed's), ADMIN_TOKEN (no default: without it every
call but /health is refused), REDIS_URL and REDIS_PASSWORD (for /counters/reset), HTTP_PORT (8000).
"""
import copy
import hmac
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import yaml

from lab_seeder import controls, refills
from lab_seeder.common import SeedError, created, log, setting, waits_for_gateway
from lab_seeder.gamma import CATALOG, LISTS, Gamma

SECTION = "protections"
STATES = {"on": True, "off": False}
# The record of each kind of target: (product, kind) of created.json
RECORDS = {"api": [("apim", "api")], "mcp-proxy": [("aim-proxies", "mcp-proxy")], "policy": [("authz", "policy")],
           "approval-rule": [("aim-governance", "approval-rule")], "studio": [("aim-proxies", "studio")],
           "subscription": [("apim", "subscription"), ("aim-proxies", "subscription"), ("aim-agents", "subscription")],
           "agent": [("aim-catalog", "agent")]}
DEPLOYMENT = {"deploymentLabel": "Guide: protections"}
# What a replace of an approval rule takes, of what reading it gives
RULE_KEYS = ("name", "description", "enabled", "toolPattern", "toolIds", "argumentConditions", "approvers", "ruleAccess",
             "timeToDecideSeconds", "timeToRunSeconds", "priority", "notifications", "version")
ALL = "all"
HERE = os.path.dirname(os.path.abspath(__file__))
CHECKS, PAUSES, MOVES = (os.path.join(HERE, f) for f in ("studios.yaml", "pauses.yaml", "aliases.yaml"))
CHECK_KEYS = {"studio", "flow", "steps"}
MOVE_KEYS = {"llm-proxy", "alias", "from", "to"}
COUNTERS = "ratelimit:*"                 # the keys of the gateway's rate, token and cost limits in Redis
VECTOR_STORE = "ai-vector-store-redis"   # the resource of a semantic cache whose answers are in that Redis

_switching = threading.Lock()   # one switch at a time: two writes of one API entity would undo each other


class Refused(SeedError):
    """A call that names no control, or no state."""


def made(kind, name):
    """The record of the object the seed made for a target: its id, and for a subscription the id of its API."""
    if kind not in RECORDS:
        raise SeedError(f"a {kind} control is switched by Re-seed only")
    found = [x for x in created() if (x["product"], x["kind"]) in RECORDS[kind] and x["name"] == name]
    if not found:
        raise SeedError(f"the seed has not made the {kind} '{name}': start the playground, or Re-seed it")
    return found[0]


class Check:
    """One check of studios.yaml: steps of a flow of an MCP Studio, enabled while it is on, disabled while it is off. It
    is switched like a control of an MCP proxy, by the same functions, under its own kind."""
    kind, failover = "studio", False

    def __init__(self, name, spec):
        where = f"studios.yaml: {name}"
        keys_ok = isinstance(spec, dict) and set(spec) == CHECK_KEYS
        if not (keys_ok and all(isinstance(spec[k], str) and spec[k] for k in ("studio", "flow"))):
            raise SeedError(f"{where} is {{{', '.join(sorted(CHECK_KEYS))}}}: the studio, its flow and the steps of the flow")
        self.id, self.target, self.flow = name, spec["studio"], spec["flow"]
        self.targets = [self.target]
        self.steps = controls.Control.read_steps(where, spec["steps"])

    def at(self, target):
        return self

    def describe(self):
        return f"flow '{self.flow}' of studio '{self.target}'"


class Move:
    """One alias move of aliases.yaml: the alias is on the model `from` names while it is off, on the model `to` names
    while it is on. It is switched like a control, under its own kind."""
    kind = "llm-proxy"

    def __init__(self, name, spec):
        keys_ok = isinstance(spec, dict) and set(spec) == MOVE_KEYS
        if not (keys_ok and all(isinstance(spec[k], str) and spec[k] for k in MOVE_KEYS)):
            raise SeedError(f"aliases.yaml: {name} is {{{', '.join(sorted(MOVE_KEYS))}}}, each a name")
        self.id, self.target, self.alias = name, spec["llm-proxy"], spec["alias"]
        self.targets = [self.target]
        self.models = {True: spec["to"], False: spec["from"]}   # by state: on, off

    def at(self, target):
        return self


class Stop:
    """One stop of pauses.yaml: an agent of the AI catalog stopped while it is on, started while it is off. It is switched
    like a control, under its own kind."""
    kind, failover = "agent", False

    def __init__(self, name, spec):
        if not (isinstance(spec, dict) and set(spec) == {"agent"} and isinstance(spec["agent"], str) and spec["agent"]):
            raise SeedError(f"pauses.yaml: {name} is {{agent}}: the name of an agent of the AI catalog")
        self.id, self.target = name, spec["agent"]
        self.targets = [self.target]

    def at(self, target):
        return self


def local(path, kind):
    """Every entry of a file next to this one, by name, in the order of the file, each made a `kind`; none without the file."""
    if not os.path.isfile(path):
        return []
    with open(path, encoding="utf-8") as f:
        spec = yaml.safe_load(f) or {}
    if not isinstance(spec, dict):
        raise SeedError(f"{os.path.basename(path)}: expected its entries, by name")
    return [kind(str(name), body) for name, body in spec.items()]


def switchable():
    """The checks of the studios, the controls of seed/controls.yaml, the pauses of pauses.yaml, then the alias moves."""
    return local(CHECKS, Check) + controls.declared() + local(PAUSES, Stop) + local(MOVES, Move)


def named(name):
    """The controls a call names, in the order of the files."""
    declared = switchable()
    if name == ALL:   # a pause is a gesture of the demo, not a protection it starts with
        paused = {pause.id for pause in local(PAUSES, Stop)}
        return [control for control in declared if control.id not in paused]
    found = [control for control in declared if control.id == name]
    if not found:
        raise Refused(f"No protection named '{name}': {', '.join(c.id for c in declared)} or {ALL}")
    return found


def by_target(found):
    """The controls grouped by what they are applied to, in the order of the file: one write and one deployment each."""
    groups = {}
    for control in found:
        for target in control.targets:   # a control that names several subscriptions switches each
            groups.setdefault((control.kind, target), []).append(control.at(target))
    return groups.items()


class Protections:
    def __init__(self):
        self.g = Gamma()

    def api(self, kind, name):
        api_id = made(kind, name)["id"]
        return api_id, self.g.v2.get(f"/apis/{api_id}", what=f"API {name}").json()

    def policy(self, name):
        policy_id = made("policy", name)["id"]
        return policy_id, self.g.authz.get(f"/policies/{policy_id}", what=f"Policy '{name}'").json()

    def rule(self, name):
        rule_id = made("approval-rule", name)["id"]
        return rule_id, self.g.aim.get(f"/approval-rules/{rule_id}", what=f"Approval rule '{name}'").json()

    def subscription(self, name):
        x = made("subscription", name)
        path = f"/apis/{x['api']}/subscriptions/{x['id']}"
        return path, self.g.v2.get(path, what=f"Subscription {name}").json()

    # --- Switching ------------------------------------------------------------------------

    def switch(self, name, state):
        if state not in STATES:
            raise Refused(f"Say {' or '.join(STATES)}: protection {name} on")
        enabled, said, deployed = STATES[state], [], False
        found = named(name)
        with _switching:
            for (kind, target), group in by_target(found):
                if kind == "policy":
                    what, done = self.switch_policy(target, enabled)
                elif kind == "approval-rule":
                    what, done = self.switch_rule(target, enabled)
                elif kind == "subscription":
                    what, done = self.switch_subscription(target, enabled)
                elif kind == Move.kind:
                    what, done = self.switch_move(target, group, enabled)
                elif kind == Stop.kind:
                    what, done = self.switch_agent(target, enabled)
                else:
                    what, done = self.switch_api(kind, target, group, enabled)
                said.append(what + (f" ({controls.named(group)})" if name == ALL else ""))
                deployed = deployed or done
            controls.settle()
        line = f"{'All protections' if name == ALL else name} {state}: {'; '.join(said)}."
        if deployed and waits_for_gateway():
            line += f" The gateway applies {'them' if name == ALL else 'it'} from the next request."
        log(SECTION, line)
        return line

    def switch_api(self, kind, name, group, enabled):
        api_id, entity = self.api(kind, name)
        changed = align(entity, group, enabled)
        if changed:
            self.g.v2.put(f"/apis/{api_id}", json=entity, what=f"API {name}")
        waiting = entity.get("deploymentState") != "DEPLOYED"
        if not (changed or waiting):
            return f"{name} already had it {'on' if enabled else 'off'}, nothing changed", False
        self.g.v2.post(f"/apis/{api_id}/deployments", json=DEPLOYMENT, what=f"API {name}", idempotent=True)
        controls.touched()
        return (f"{name} saved and deployed" if changed else f"{name} deployed, as it waited for a deployment"), True

    def switch_policy(self, name, enabled):
        policy_id, policy = self.policy(name)
        deployed = policy.get("status") == "DEPLOYED"
        if enabled == deployed:
            return f"the policy '{name}' was already {'deployed' if enabled else 'out of service'}, nothing changed", False
        self.g.authz.post(f"/policies/{policy_id}/{'deploy' if enabled else 'disable'}", what=f"Policy '{name}'")
        controls.touched()
        return f"the policy '{name}' {'deployed' if enabled else 'taken out of service'}", True

    def switch_rule(self, name, enabled):
        rule_id, rule = self.rule(name)
        if rule.get("enabled") == enabled:
            return f"the approval rule '{name}' was already {'enabled' if enabled else 'disabled'}, nothing changed", False
        written = {key: rule[key] for key in RULE_KEYS if key in rule}   # a replace takes what a rule is, not how it was read
        written["approvers"] = [{"type": a["type"], "id": a["id"]} for a in rule.get("approvers") or []]
        self.g.aim.put(f"/approval-rules/{rule_id}", json={**written, "enabled": enabled}, what=f"Approval rule '{name}'")
        controls.touched()
        return f"the approval rule '{name}' {'enabled' if enabled else 'disabled'}", True

    def switch_subscription(self, name, enabled):
        path, subscription = self.subscription(name)
        status = subscription.get("status")
        if status not in ("ACCEPTED", "PAUSED"):
            raise SeedError(f"the subscription {name} is {str(status).lower()}: only an accepted one is paused")
        if (status == "PAUSED") == enabled:
            return f"the subscription {name} was already {'paused' if enabled else 'active'}, nothing changed", False
        self.g.v2.post(f"{path}/{'_pause' if enabled else '_resume'}", what=f"Subscription {name}")
        controls.touched()
        return f"the subscription {name} {'paused' if enabled else 'resumed'}", True

    def agent(self, name):
        """The agent the seed registered in the AI catalog under this name: its path, and its switch as the platform holds it."""
        path = f"/catalog/agents/{made('agent', name)['id']}"
        return path, self.g.aim.get(f"{path}/switch", what=f"Agent {name}").json()

    def switch_agent(self, name, enabled):
        path, switch = self.agent(name)
        if (switch.get("state") == "STOPPED") == enabled:
            return f"the agent {name} was already {'stopped' if enabled else 'running'}, nothing changed", False
        self.g.aim.post(f"{path}/{'_stop' if enabled else '_start'}", json={}, what=f"Agent {name}")
        controls.touched()
        return f"the agent {name} {'stopped, its access paused' if enabled else 'started, its access resumed'}", True

    def llm_proxy(self, name):
        """The LLM proxy the seed imported under this name: its API's id, and the proxy with its providers."""
        api_id = made("api", name)["id"]
        return api_id, self.g.aim.get(f"/llm-proxies/{api_id}", what=f"LLM proxy {name}").json()

    def catalog_ids(self):
        """The catalog id of each model of the AI catalog, by the entity id of its file in seed/aim/models."""
        rows = self.g.aim.rows("/catalog/models", CATALOG)
        return {row["entityId"].removeprefix("model."): row["id"] for row in rows}

    def switch_move(self, name, group, enabled):
        api_id, proxy = self.llm_proxy(name)
        providers, ids = proxy.get("providers") or [], self.catalog_ids()
        changed = any([move_alias(providers, move, ids, enabled) for move in group])
        if changed:
            self.g.aim.put(f"/llm-proxies/{api_id}/providers", json={"providers": [saved(p) for p in providers]},
                           what=f"LLM proxy {name}")
        waiting = self.g.v2.get(f"/apis/{api_id}", what=f"API {name}").json().get("deploymentState") != "DEPLOYED"
        models = ", ".join(f"{move.alias} on {move.models[enabled]}" for move in group)
        if not (changed or waiting):
            return f"{name} already had {models}, nothing changed", False
        self.g.v2.post(f"/apis/{api_id}/deployments", json=DEPLOYMENT, what=f"API {name}", idempotent=True)
        controls.touched()
        return f"{name} saved with {models}, and deployed", True

    # --- The counters ---------------------------------------------------------------------

    def counters(self):
        """Empties what the gateway counted for the APIs the seed made: the budgets and quotas of their subscriptions, and
        the answers of their semantic cache."""
        apis = [x for x in created() if (x["product"], x["kind"]) in RECORDS["api"]]
        if not apis:
            raise SeedError("the seed has made no API: start the playground, or Re-seed it")
        subscriptions, prefixes, shared = set(), set(), set()
        for api in apis:
            subscriptions |= {sub["id"] for sub in self.g.v2.rows(f"/apis/{api['id']}/subscriptions", LISTS)}
            prefixes |= set(cache_prefixes(self.g.v2.get(f"/apis/{api['id']}", what=f"API {api['name']}").json()))
            shared |= set(shared_keys(self.g.v2.rows(f"/apis/{api['id']}/plans", LISTS)))
        try:
            client = refills.connect()
            spent = [key for subscription in sorted(subscriptions) for key in refills.owned(client, COUNTERS, subscription)]
            # a budget shared by a team's apps is counted under its own key, and keeps the subscription of whoever called
            # first: after a Re-seed, which makes the subscriptions again, only its key finds it
            spent += [key for name in sorted(shared) for key in client.scan_iter(match=f"ratelimit:{name}:*",
                                                                                count=refills.CHUNK) if key not in spent]
            cached = [key for prefix in sorted(prefixes) for key in client.scan_iter(match=f"{prefix}*", count=refills.CHUNK)]
            for keys in (spent, cached):
                if keys:
                    client.delete(*keys)
        except SeedError:
            raise
        except Exception as e:  # noqa: BLE001 - whatever Redis answers is told, without its password
            raise SeedError(f"Redis: {refills.told(e)}")
        line = f"Budgets and quotas started over ({len(spent)} counters emptied)" + (
            f", and the semantic cache emptied ({len(cached)} answers)." if prefixes else ".")
        log(SECTION, line)
        return line

    # --- Reading --------------------------------------------------------------------------

    def states(self):
        """Each control on, off or partly on (some of its steps only), as Gravitee holds it now."""
        said, entities, proxies, ids = [], {}, {}, None
        for control in switchable():
            if control.kind == Move.kind:
                if control.target not in proxies:
                    proxies[control.target] = self.llm_proxy(control.target)[1].get("providers") or []
                ids = ids or self.catalog_ids()
                state = move_state(proxies[control.target], control, ids)
            elif control.kind == "policy":
                state = "on" if self.policy(control.target)[1].get("status") == "DEPLOYED" else "off"
            elif control.kind == "approval-rule":
                state = "on" if self.rule(control.target)[1].get("enabled") else "off"
            elif control.kind == Stop.kind:
                state = "on" if self.agent(control.target)[1].get("state") == "STOPPED" else "off"
            elif control.kind == "subscription":
                paused = [self.subscription(target)[1].get("status") == "PAUSED" for target in control.targets]
                state = "on" if all(paused) else "off" if not any(paused) else "partly on"
            else:
                key = (control.kind, control.target)
                if key not in entities:
                    entities[key] = self.api(*key)[1]
                state = self.state(entities[key], control)
            said.append(f"{control.id} {state}")
        return f"Protections: {', '.join(said)}"

    @staticmethod
    def state(entity, control):
        """Whether the steps (or the failover) of a control are on: what aligning a copy would change says it."""
        if not align(copy.deepcopy(entity), [control], True):
            return "on"
        return "off" if not align(copy.deepcopy(entity), [control], False) else "partly on"


def switches(entity, control):
    """The parts of an API entity a control switches, each with its `enabled`: its failover, or the steps it names."""
    if control.failover:
        if not isinstance(entity.get("failover"), dict):
            raise SeedError(f"{control.id}: {control.target} has no failover")
        entity["failover"].setdefault("enabled", False)
        return [entity["failover"]]
    flow = next((flow for flow in entity.get("flows") or [] if flow.get("name") == control.flow), None)
    if flow is None:
        raise SeedError(f"{control.id}: no flow named '{control.flow}' in {control.kind} '{control.target}'")
    found = []
    for phase, names in control.steps.items():
        for name in names:
            steps = [step for step in flow.get(phase) or [] if step.get("name") == name]
            if not steps:
                raise SeedError(f"{control.id}: no {phase} step named '{name}' in {control.describe()}")
            found += steps
    return found


def align(entity, group, enabled):
    """Switches what the controls name in an API entity on or off, in place. Returns whether any was not so already."""
    parts = [part for control in group for part in switches(entity, control)]
    changed = any(part.get("enabled", True) != enabled for part in parts)
    for part in parts:
        part["enabled"] = enabled
    return changed


def move_alias(providers, move, ids, enabled):
    """Gives the alias to the model of the state and takes it from the other one, in the providers as Gamma gives them
    (changed in place). Returns whether either was not so already."""
    wanted, other = (ids.get(move.models[state]) for state in (enabled, not enabled))
    models = [m for p in providers for m in p.get("models") or []]
    if not any(m.get("catalogId") == wanted for m in models):
        raise SeedError(f"the model {move.models[enabled]} is not a model of {move.target}: Re-seed the playground")
    changed = False
    for m in models:
        aliases = m.setdefault("aliases", [])
        if m.get("catalogId") == wanted and move.alias not in aliases:
            aliases.append(move.alias)
            changed = True
        elif m.get("catalogId") == other and move.alias in aliases:
            aliases.remove(move.alias)
            changed = True
    return changed


def move_state(providers, move, ids):
    """on, off or partly on: where the alias of a move is now."""
    holds = {state: any(m.get("catalogId") == ids.get(move.models[state]) and move.alias in (m.get("aliases") or [])
                        for p in providers for m in p.get("models") or []) for state in (True, False)}
    return "on" if holds[True] and not holds[False] else "off" if holds[False] and not holds[True] else "partly on"


def saved(provider):
    """A provider as PUT /llm-proxies/{id}/providers takes it, from what reading the proxy gives: what the seed sends of
    it (aim_catalog), credentials included, and no routing name, which Gamma derives."""
    keys = ("kind", "catalogSourceId", "credentials", "models", "modelGovernance")
    return {key: provider[key] for key in keys if key in provider}


def shared_keys(plans):
    """The fixed keys of the budgets and quotas the plans count with their key alone (`useKeyOnly`), such as a team's
    budget shared by its apps: a key with an expression is a person's or an app's, which its subscription finds."""
    found = []
    for plan in plans:
        for flow in plan.get("flows") or []:
            for step in flow.get("request") or []:
                configuration = step.get("configuration") or {}
                if isinstance(configuration, str):
                    configuration = json.loads(configuration or "{}")
                rate = configuration.get("rate") or {}
                key = rate.get("key") or ""
                if rate.get("useKeyOnly") and key and "{" not in key:
                    found.append(key)
    return found


def cache_prefixes(entity):
    """The key prefixes of the answers the semantic caches of an API keep in Redis: one for each vector store resource,
    its prefix and a colon, as the store writes its keys."""
    found = []
    for resource in entity.get("resources") or []:
        if resource.get("type") != VECTOR_STORE:
            continue
        configuration = resource.get("configuration") or {}
        if isinstance(configuration, str):
            configuration = json.loads(configuration or "{}")
        prefix = ((configuration.get("redisConfig") or {}).get("prefix") or "").rstrip(":")
        if prefix:
            found.append(prefix + ":")
    return found


class Handler(BaseHTTPRequestHandler):
    protections = None
    token = os.getenv("ADMIN_TOKEN", "")

    def answer(self, status, text):
        body = (text + "\n").encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def allowed(self):
        given = self.headers.get("X-Admin-Token", "")
        if self.token and hmac.compare_digest(given.encode(), self.token.encode()):
            return True
        self.answer(401, "Refused: the admin token is missing or wrong")
        return False

    def run(self, work):
        try:
            self.answer(200, work())
        except Refused as e:
            self.answer(400, str(e))
        except SeedError as e:
            log(SECTION, f"✗ {e}")
            self.answer(502, f"Not done: {e}")

    def do_GET(self):
        if self.path == "/health":
            return self.answer(200, "ok")
        if self.path.rstrip("/") == "/protections":
            return self.allowed() and self.run(self.protections.states)
        self.answer(404, "Not found")

    def do_POST(self):
        parts = self.path.strip("/").split("/")
        if parts == ["counters", "reset"]:
            return self.allowed() and self.run(self.protections.counters)
        if len(parts) in (2, 3) and parts[0] == "protections":
            name, state = parts[1], parts[2] if len(parts) == 3 else ""
            return self.allowed() and self.run(lambda: self.protections.switch(name, state))
        self.answer(404, "Not found")

    def log_message(self, *args):
        pass   # one line per switch is logged, not each call


def main():
    setting("APIM_MANAGEMENT_URL")   # said at start, not at the first click
    Handler.protections = Protections()
    port = int(os.getenv("HTTP_PORT", "8000"))
    log(SECTION, f"Listening on {port}, controls of {controls.FILE}, studios.yaml and aliases.yaml: {controls.named(switchable())}")
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()


if __name__ == "__main__":
    main()
