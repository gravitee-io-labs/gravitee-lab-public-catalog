// 00 Live: every agent call crosses one gateway.
// The map: the callers (dashed until they call), the gateway's three entrypoints in its band with the protections
// that are on, and the systems behind them (dashed until a call reaches them); each call of the record travels as a dot,
// green when it went on to a system, red when the gateway stopped it, amber when it holds it, faint for the store
// assistant's poll. Under it, the newest decision of each of the last callers, one line each. Data: view_live.py.
import { h, svg, stage, icon, product, chip, systemCard, gammaLink, reduced } from "../ui.js";

// at 960 wide: a caller on one line ("Marketing batch"), the request and its tool (`hand_over_to_advisor`), the
// gateway's decision and its product on one row ("Refused", "MCP ACL"; a long product goes under the decision, as
// on 01); the system column lets "On-prem model" take two lines
const COLS = "206fr 218fr 358fr 18fr 132fr";
// which caller reaches which entrypoint, which entrypoint which system (the order of the systems is the API's)
const ROADS_IN = [["people", "llm"], ["people", "mcp"], ["people", "studio"], ["ethan", "llm"], ["batch", "llm"],
  ["agent", "llm"], ["agent", "mcp"], ["agent", "studio"]];
const ROADS_OUT = [["llm", "anthropic"], ["llm", "onprem"], ["mcp", "helpdesk"], ["studio", "helpdesk"], ["studio", "store"]];
const SYS = ["anthropic", "onprem", "helpdesk", "store"];
const COLOR = { ok: "var(--ok)", deny: "var(--deny)", wait: "var(--wait)", faint: "var(--faint)" };
// on the first draw, the calls of this many ms before the window's end play, so that the map opens alive; a batch of
// new calls plays within BATCH_MS, a call at most MAX_GAP after the one before it
const OPENING_MS = 20000;
const BATCH_MS = 2600;
const MAX_GAP = 700;
const MAX_IN_FLIGHT = 24;

export default {
  id: "live",
  number: "00",
  title: "Live",
  headline: ["Every agent call crosses", "one gateway."],
  style: "screens/live.css",
  mount(root) {
    const st = stage(root, { cols: COLS });
    const map = liveMap(st);
    return {
      update(data, answer) {
        map.draw(data, answer);
        st.draw((data.lanes || []).map(group));
        map.play(data);
      },
      leave() { map.stop(); },
    };
  },
};

// a decision of the API as a group of the stage: its caller on one line (the map says whom it acts for), its lane
function group(l) {
  const caller = { key: l.caller.key, icon: l.caller.icon, name: l.caller.name };
  if (l.waiting) return { key: l.key, caller, lanes: [{ key: l.key, next: l.next, system: l.system }] };
  return { key: l.key, caller, lanes: [{ key: l.key, ask: l.ask, tool: l.tool, word: l.word, tone: l.tone,
    product: l.product, system: l.system ?? { name: "", icon: "server" }, reached: l.reached }] };
}

const sig = (x) => JSON.stringify(x);

function liveMap(st) {
  const roads = svg("g", { class: "roads" });
  const dots = svg("g", { class: "dots" });
  const layer = svg("svg", { class: "lv-svg", "aria-hidden": "true" }, roads, dots);
  const callers = h("div", { class: "lv-callers" });
  const entries = h("div", { class: "lv-entries" });
  const systems = h("div", { class: "lv-systems" });
  const label = h("div", { class: "lv-label", text: "Last decisions" });
  const link = h("div", { class: "lv-link" });
  const el = h("div", { class: "lv-map" }, layer, callers, entries, systems, label, link);
  st.el.append(el);

  const nodes = {};       // key -> the node a road starts or ends at
  const paths = {};       // "from>to" -> the road's path
  const seen = new Set(); // the calls already played
  let shown = "";
  let first = true, alive = true, inFlight = 0;
  const timers = [];

  new ResizeObserver(() => requestAnimationFrame(wire)).observe(el);

  function draw(data, answer) {
    const on = protectionsOn(data, answer);
    const spec = { callers: data.callers, entries: data.entries, systems: data.systems, on: [...on], link: data.link };
    const s = sig(spec);
    if (s === shown) return;
    const firstDraw = !shown;
    shown = s;
    callers.replaceChildren(...(data.callers || []).map((c) => (nodes[c.key] = callerNode(c, on.has("kill-switch")))));
    entries.replaceChildren(...(data.entries || []).map((e) => (nodes[e.key] = entryNode(e, on))));
    systems.replaceChildren(...(data.systems || []).map((x) => (nodes[x.key] = systemNode(x))));
    link.replaceChildren(gammaLink(data.link) || "");
    if (firstDraw && !reduced()) for (const n of [callers, entries, systems]) n.classList.add("enter-fade");
    // the map's height is the stage's business too: it fits the lanes under it again
    requestAnimationFrame(() => { st.layout(); requestAnimationFrame(wire); });
  }

  // live: the protections service's state; a replay, or a service that never answered: what the record shows acting
  function protectionsOn(data, answer) {
    const live = answer && answer.window && !answer.window.replay && Array.isArray(answer.protections) && answer.protections.length;
    if (live) return new Set(answer.protections.filter((p) => p.state && p.state !== "off").map((p) => p.name));
    return new Set(data.acted || []);
  }

  // the roads, once the nodes are laid out. In: each caller's curve meets the others at one point on the band's edge,
  // the gateway, which branches to the three entrypoints. Out: from the entrypoints to the gateway's other edge, and an
  // arrow from there to each system
  function wire() {
    if (!el.isConnected) return;
    const box = el.getBoundingClientRect();
    if (!box.width) return;
    const s = unit();
    tracks = [];
    layer.setAttribute("viewBox", `0 0 ${box.width} ${box.height}`);
    const at = (k) => {
      const r = nodes[k]?.getBoundingClientRect();
      return r && { l: r.left - box.left, r: r.right - box.left, y: r.top + r.height / 2 - box.top };
    };
    const head = 8 * s, hh = 5 * s, r = 8 * s;
    const out = [];
    const ends = ["llm", "mcp", "studio"].map(at);
    if (ends.some((e) => !e)) return;
    // the meeting point: left of the band, level with the middle entrypoint
    const mx = ends[0].l - 34 * s, my = ends[1].y;
    const branch = (e) => {
      const x1 = e.l - head;
      if (Math.abs(e.y - my) < 1.5) return `H${x1}`;
      const dir = e.y > my ? 1 : -1, k = mx + 14 * s, rr = Math.min(r, Math.abs(e.y - my) / 2);
      return `H${k - rr} Q${k} ${my} ${k} ${my + dir * rr} V${e.y - dir * rr} Q${k} ${e.y} ${k + rr} ${e.y} H${x1}`;
    };
    const keys = { llm: 0, mcp: 1, studio: 2 };
    const curves = {};
    for (const c of ["people", "ethan", "batch", "agent"]) {
      const a = at(c);
      if (!a) continue;
      const cx = a.r + (mx - a.r) * 0.6;
      curves[c] = `M${a.r} ${a.y} C${cx} ${a.y} ${cx} ${my} ${mx} ${my}`;
      out.push(svg("path", { class: nodes[c].classList.contains("muted") ? "road quiet" : "road", d: curves[c] }));
    }
    for (const i of Object.values(keys)) {
      out.push(svg("path", { class: "road", d: `M${mx} ${my} ${branch(ends[i])}` }));
      out.push(svg("path", { class: "head", d: `M${ends[i].l - head} ${ends[i].y - hh} L${ends[i].l} ${ends[i].y} L${ends[i].l - head} ${ends[i].y + hh} Z` }));
    }
    for (const [from, to] of ROADS_IN) {
      if (curves[from]) paths[`${from}>${to}`] = track(`${curves[from]} ${branch(ends[keys[to]])}`);
    }
    // out: one line from each entrypoint to the gateway's edge, one arrow from there to each system
    const xm = (ends[0].r + (at(SYS[0])?.l ?? ends[0].r)) / 2;
    const sys = Object.fromEntries(SYS.map((k) => [k, at(k)]).filter(([, v]) => v));
    const ys = [...ends.map((e) => e.y), ...Object.values(sys).map((v) => v.y)];
    out.push(svg("path", { class: "road", d: `M${xm} ${Math.min(...ys)} V${Math.max(...ys)}` }));
    for (const e of ends) out.push(svg("path", { class: "road", d: `M${e.r} ${e.y} H${xm}` }));
    for (const [k, v] of Object.entries(sys)) {
      const quiet = nodes[k].classList.contains("idle") ? " quiet" : "";
      out.push(svg("path", { class: `road${quiet}`, d: `M${xm} ${v.y} H${v.l - head}` }));
      out.push(svg("path", { class: `head${quiet}`, d: `M${v.l - head} ${v.y - hh} L${v.l} ${v.y} L${v.l - head} ${v.y + hh} Z` }));
    }
    for (const [from, to] of ROADS_OUT) {
      const e = ends[keys[from]], v = sys[to];
      if (e && v) paths[`${from}>${to}`] = track(`M${e.r} ${e.y} H${xm} V${v.y} H${v.l}`);
    }
    roads.replaceChildren(...out, ...tracks);
  }

  // the paths the dots follow, not drawn: made again with the roads
  let tracks = [];
  function track(d) {
    const p = svg("path", { class: "track", d });
    tracks.push(p);
    return p;
  }

  // --s in px: the stage's probe is 100 units wide
  function unit() {
    return (st.el.querySelector(".unit-probe")?.getBoundingClientRect().width || 100) / 100;
  }

  // --- the calls, as dots ---
  function play(data) {
    const fresh = (data.pulses || []).filter((p) => !seen.has(p.id));
    fresh.forEach((p) => seen.add(p.id));
    if (seen.size > 4000) { const keep = [...seen].slice(-1500); seen.clear(); keep.forEach((k) => seen.add(k)); }
    let todo = fresh;
    if (first) { todo = fresh.filter((p) => p.t >= (data.edge || Date.now()) - OPENING_MS); first = false; }
    if (!todo.length || reduced()) return;
    todo.sort((a, b) => a.t - b.t);
    if (todo.length > MAX_IN_FLIGHT) {
      // the poll thins out first: the room follows the calls that matter
      const strong = todo.filter((p) => !p.faint), weak = todo.filter((p) => p.faint);
      const every = Math.ceil(weak.length / Math.max(1, MAX_IN_FLIGHT - strong.length));
      todo = strong.concat(weak.filter((_, i) => i % every === 0)).sort((a, b) => a.t - b.t);
    }
    const t0 = todo[0].t, span = Math.max(1, todo[todo.length - 1].t - t0);
    const k = Math.min(1, BATCH_MS / span);
    let at = 0, prev = t0;
    for (const p of todo) {
      at += Math.min(MAX_GAP, (p.t - prev) * k);
      prev = p.t;
      timers.push(setTimeout(() => fire(p), at));
    }
    while (timers.length > 200) timers.shift();
  }

  function fire(p) {
    if (!alive || inFlight > MAX_IN_FLIGHT) return;
    const into = paths[`${p.caller}>${p.lane}`];
    if (!into) return;
    const onward = p.system ? paths[`${p.lane}>${p.system}`] : null;
    const color = p.faint ? COLOR.faint : onward ? COLOR.ok : p.tone === "deny" ? COLOR.deny : COLOR.wait;
    const s = unit();
    const dot = svg("circle", { r: (p.faint ? 3 : 5) * s, class: p.faint ? "dot faint" : "dot" });
    dot.style.fill = color;
    dots.append(dot);
    inFlight++;
    travel(dot, into, p.faint ? 1100 : 850, () => {
      if (!p.faint && p.policy) popChip(p.lane, p.policy);
      if (onward) travel(dot, onward, p.faint ? 600 : 500, () => done(dot));
      else stopAt(dot, !p.faint && p.tone === "deny");
    });
  }

  function travel(dot, path, ms, then) {
    const length = path.getTotalLength();
    const start = performance.now();
    const step = (now) => {
      if (!alive) return;
      const k = Math.min(1, (now - start) / ms);
      const e = k < .5 ? 2 * k * k : 1 - Math.pow(-2 * k + 2, 2) / 2;
      const pt = path.getPointAtLength(e * length);
      dot.setAttribute("cx", pt.x); dot.setAttribute("cy", pt.y);
      if (k < 1) requestAnimationFrame(step); else then();
    };
    requestAnimationFrame(step);
  }

  // a call the gateway stopped: the dot rests at the entrypoint, a ring marks the stop, both fade
  function stopAt(dot, refused) {
    if (refused) dot.classList.add("stopped");
    dot.classList.add("fade");
    setTimeout(() => done(dot), 700);
  }
  function done(dot) { dot.remove(); inFlight--; }

  function popChip(lane, policy) {
    const pill = nodes[lane] && [...nodes[lane].querySelectorAll(".product")].find((x) => x.textContent === policy);
    if (!pill) return;
    pill.classList.remove("pop");
    void pill.offsetWidth;
    pill.classList.add("pop");
  }

  function stop() {
    alive = false;
    timers.forEach(clearTimeout);
  }

  return { draw, play, stop };
}

// a caller on the map, on one line: "AI assistant for Sarah", "Store assistant as itself"; dashed while it has not
// called in the window; the store assistant says when its access is paused
function callerNode(c, paused) {
  const as = c.for ? ["for ", h("b", { text: c.for })] : c.itself ? ["as ", h("b", { text: "itself" })] : null;
  return h("div", { class: ["card", "lv-caller", !c.active && "muted"], data: { key: c.key } },
    h("span", { class: "avatar" }, icon(c.icon)),
    h("span", { class: "name", text: c.name }),
    as ? h("span", { class: "as" }, as) : null,
    paused && c.key === "agent" ? chip("Paused", "deny") : null);
}

// an entrypoint of the gateway, with the protections that are on there and the products that decided a lane under
// the map (each pill once)
function entryNode(e, on) {
  const labels = [...new Set([...(e.protections || []).filter((p) => on.has(p.name)).map((p) => p.label), ...(e.products || [])])];
  const pills = labels.map(product);
  return h("div", { class: "card lv-entry", data: { key: e.key } },
    h("div", { class: "names" }, (e.names || []).map((n, i) => h("span", { class: i ? "more" : "name", text: n }))),
    pills.length ? h("div", { class: "pills" }, pills) : null);
}

// a system behind the gateway: lit when a call reached it in the window
function systemNode(x) {
  const card = systemCard(x.reached ? { system: x.key, reached: true } : { system: x.key, next: true });
  card.dataset.key = x.key;
  return card;
}
