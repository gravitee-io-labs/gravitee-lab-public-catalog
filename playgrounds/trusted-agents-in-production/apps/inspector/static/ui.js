// The components of the stage: every screen builds with these, so that the six screens read as one.
//
// A proof is a lane, left to right: the caller card, an arrow carrying the request (plain words above, the tool in
// mono under it), the gateway card (the G, the decision on a soft chip, the product that decided, why, one quiet
// "Open in Gamma"), a short arrow, and the system card (lit when the call reached it, dashed when the gateway stopped
// it). The lanes of one caller share one caller card, their arrows branching from it. stage() draws them all from
// plain objects (see the spec in stage()), keyed, so that a poll every 3 s changes only what changed.

const NS = "http://www.w3.org/2000/svg";
export const reduced = () => matchMedia("(prefers-reduced-motion: reduce)").matches;

// h("div", {class: "card", text: "Hi", style: {left: "4px"}, data: {k: "v"}, onclick: fn}, child, "text", [kids])
export function h(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v == null || v === false) continue;
    if (k === "class") node.className = Array.isArray(v) ? v.filter(Boolean).join(" ") : v;
    else if (k === "text") node.textContent = v;
    else if (k === "style") Object.assign(node.style, v);
    else if (k === "data") Object.assign(node.dataset, v);
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else node.setAttribute(k, v === true ? "" : v);
  }
  append(node, children);
  return node;
}

// svg("path", {d: "M0 0", class: "wire"})
export function svg(tag, attrs = {}, ...children) {
  const node = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) if (v != null && v !== false) node.setAttribute(k, v === true ? "" : v);
  append(node, children);
  return node;
}

function append(node, children) {
  for (const c of children.flat(Infinity)) {
    if (c == null || c === false) continue;
    node.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
}

// rich("text") or rich(["No policy lets ", {b: "Customer Service"}, " change it"]) -> nodes. Parts: {b} bold (a name
// or a team, never broken),
// {mono} a tool or a model, {mark, tone: "deny" | "mask"} a value in red or masked, {strike} removed, {nw} no wrap.
export function rich(part) {
  if (part == null) return "";
  if (part instanceof Node) return part;
  if (Array.isArray(part)) return h("span", {}, part.map(rich));
  if (typeof part === "object") {
    if (part.b != null) return h("b", { class: "nw", text: part.b });
    if (part.mono != null) return h("span", { class: "mono nw", text: part.mono });
    if (part.mark != null) return h("span", { class: part.tone === "mask" ? "mark-mask nw" : "mark-deny nw", text: part.mark });
    if (part.strike != null) return h("span", { class: "strike mono nw", text: part.strike });
    if (part.nw != null) return h("span", { class: "nw", text: part.nw });
  }
  return String(part);
}

// a moment of the record in the stage's local time: 01:12
const pad = (n) => String(n).padStart(2, "0");
export function clock(iso, seconds = false) {
  if (!iso) return "";
  const d = new Date(iso);
  return `${pad(d.getHours())}:${pad(d.getMinutes())}${seconds ? `:${pad(d.getSeconds())}` : ""}`;
}

// fitLine(el) -> a line that never wraps shrinks until it fits its box, and again when the box changes
const fitted = new ResizeObserver((entries) => entries.forEach((e) => fitNow(e.target)));
export function fitLine(el) {
  if (!el._fit) { el._fit = true; fitted.observe(el); }
  fitNow(el);
  document.fonts?.ready.then(() => fitNow(el));
}
function fitNow(el) {
  if (!el.isConnected) return;
  el.style.removeProperty("font-size");
  const room = el.clientWidth, need = el.scrollWidth;
  if (room > 0 && need > room) {
    el.style.fontSize = `${(parseFloat(getComputedStyle(el).fontSize) * room / need * 0.985).toFixed(2)}px`;
  }
}

// useStyle("screens/identity.css") -> links a stylesheet of static/ once
export function useStyle(path) {
  const href = `/static/${path}`;
  if (!document.querySelector(`link[href="${href}"]`)) document.head.append(h("link", { rel: "stylesheet", href }));
}

// --- marks and icons ---

// gmark() -> Gravitee's G, in the brand gradient
let gids = 0;
export function gmark() {
  const id = `g${gids++}`;
  return svg("svg", { viewBox: "0 0 491 469", "aria-hidden": "true" },
    svg("defs", {}, svg("linearGradient", { id, x1: 0, y1: 0, x2: 1, y2: 1 },
      svg("stop", { "stop-color": "#FF171A" }), svg("stop", { offset: 1, "stop-color": "#FF8B00" }))),
    svg("path", { fill: `url(#${id})`, d: "M234.539 0C105.007.002.001 104.99 0 234.499 0 364.01 105.005 469 234.54 469h107.04V354.155H491L378.608 222.981H228.447l112.282 131.048H234.54c-66.026 0-119.547-53.514-119.549-119.528 0-66.013 53.524-119.528 119.549-119.53 32.81.001 62.514 13.199 84.129 34.605l9.479 9.387 80.287-82.37-9.386-9.236C356.729 25.716 298.623.001 234.539 0" }));
}

const STROKES = {
  agent: "M12 3.5v3M7 7.5h10a2 2 0 0 1 2 2v7a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2v-7a2 2 0 0 1 2-2zM9.5 12.5v1.5M14.5 12.5v1.5M2.5 12.5v3M21.5 12.5v3",
  assistant: "M5 4.5h14a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2h-6.5L8 20v-3.5H5a2 2 0 0 1-2-2v-8a2 2 0 0 1 2-2zM9 9.5h.01M15 9.5h.01M9.5 12.5a3.5 3.5 0 0 0 5 0",
  terminal: "M4 5h16a1 1 0 0 1 1 1v12a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1zM7 10l3 2.5L7 15M12.5 15H17",
  batch: "M12 3.5 3 8l9 4.5L21 8l-9-4.5zM3 12.2l9 4.5 9-4.5M3 16.2l9 4.5 9-4.5",
  person: "M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM4.5 20c.8-3.6 3.9-6 7.5-6s6.7 2.4 7.5 6",
  helpdesk: "M4 14v-2a8 8 0 0 1 16 0v2M4 14h3v5H5a1 1 0 0 1-1-1zM20 14h-3v5h2a1 1 0 0 0 1-1zM17 19c0 1.4-2 2-4.5 2",
  catalog: "M3.5 12.5V4.5a1 1 0 0 1 1-1h8l8.5 8.5-9 9zM8 8h.01",
  server: "M4 4.5h16v6H4zM4 13.5h16v6H4zM8 7.5h.01M8 16.5h.01",
  out: "M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5",
};
// icon("agent") -> a line icon in currentColor: agent, assistant, terminal, batch, person, helpdesk, catalog, server,
// out; and the marks api and anthropic
export function icon(name) {
  if (name === "api") {
    return svg("svg", { viewBox: "0 0 24 24", "aria-hidden": "true" }, svg("text", { x: 12, y: 16.5, "text-anchor": "middle",
      "font-family": "Manrope, sans-serif", "font-weight": 800, "font-size": 11.5, "letter-spacing": -0.3, fill: "currentColor" }, "API"));
  }
  if (name === "anthropic") {
    return svg("svg", { viewBox: "0 0 24 24", "aria-hidden": "true" }, svg("path", { fill: "#191919", d: "M17.3041 3.541h-3.6718l6.696 16.918H24Zm-10.6082 0L0 20.459h3.7442l1.3693-3.5527h7.0052l1.3693 3.5528h3.7442L10.5363 3.5409Zm-.3712 10.2232 2.2914-5.9456 2.2914 5.9456Z" }));
  }
  return svg("svg", { viewBox: "0 0 24 24", fill: "none", stroke: "currentColor", "stroke-width": 1.8,
    "stroke-linecap": "round", "stroke-linejoin": "round", "aria-hidden": "true" }, svg("path", { d: STROKES[name] || STROKES.server }));
}

// The systems behind the gateway, by the key the API gives (facts.system and facts.target)
export const SYSTEMS = {
  helpdesk: { name: "Help desk", icon: "helpdesk" },
  store: { name: "Store API", icon: "api" },
  anthropic: { name: "Anthropic", icon: "anthropic" },
  onprem: { name: "On-prem model", icon: "server" },
};

// --- the pieces of a lane ---

// chip("Allowed", "ok" | "deny" | "wait") -> the decision, one plain word on a soft chip
export function chip(word, tone = "ok") {
  return h("span", { class: ["chip", tone === "mask" ? "wait" : tone], text: word });
}
// product("MCP ACL") -> the product that decided, as the deck's orange pills
export function product(name) {
  return name ? h("span", { class: "product", text: name }) : null;
}
// notYet() -> the dotted chip of a decision the record does not hold yet
export function notYet() {
  return h("span", { class: "chip notyet", text: "Not yet" });
}
// gammaLink(url) -> the one quiet way into the Gamma console of a proof, in a new tab
export function gammaLink(url) {
  return url ? h("a", { class: "gamma", href: url, target: "_blank", rel: "noopener noreferrer" }, "Open in Gamma", icon("out")) : null;
}

// callerCard({icon, name, as, line, quote, muted}) -> who called: "Store assistant" "as itself", then the person who
// matters (rich): "Rachel Adams answers for it", "Sarah Mitchell, Customer Service"; muted when none of its lanes
// happened yet
export function callerCard(c) {
  return h("div", { class: ["card", "caller", c.muted && "muted"] },
    h("div", { class: "who" }, h("span", { class: "avatar" }, icon(c.icon || "person")),
      h("div", {}, h("div", { class: "name", text: c.name }), c.as ? h("div", { class: "as" }, rich(c.as)) : null)),
    c.line ? h("div", { class: "line" }, rich(c.line)) : null,
    c.quote ? h("div", { class: "quote" }, rich(c.quote)) : null);
}

// gatewayCard(lane) -> the decision of the gateway; extra (a node, or a function of the lane that makes one) goes
// between the decision and why, which may be a function too
export function gatewayCard(l) {
  if (l.next) return h("div", { class: "card gate pending" }, h("div", { class: "head" }, notYet()));
  const extra = typeof l.extra === "function" ? l.extra(l) : l.extra;
  const why = typeof l.why === "function" ? l.why(l) : l.why;
  const link = gammaLink(l.link);
  return h("div", { class: ["card", "gate", l.tone === "mask" ? "wait" : l.tone] },
    h("div", { class: "head" }, gmark(), chip(l.word, l.tone), product(l.product)),
    extra ? h("div", { class: "extra-row" }, extra) : null,
    // the link closes why: beside its last line, else on the extra's row, else under why (stage() placeLink)
    why != null ? h("div", { class: ["why", link && "linked"] }, h("span", { class: "text" }, rich(why)), link)
      : link ? h("div", { class: "why linked" }, link) : null);
}

// systemCard(lane) -> lit when the call reached the system (with what it got), dashed with "not reached" when the
// gateway stopped it, dashed and quiet when nothing happened yet or the record does not say yet
export function systemCard(l) {
  const s = typeof l.system === "object" && l.system ? l.system : SYSTEMS[l.system] || { name: l.system || "", icon: "server" };
  const state = l.next ? "idle" : l.reached === true ? "" : l.reached === false ? "off" : "unknown";
  const got = l.next ? null : l.reached === false ? (l.got ?? "not reached") : l.got;
  return h("div", { class: ["card", "sys", state] },
    s.name ? h("div", { class: "head" }, h("span", { class: "ico" }, icon(s.icon)), h("span", { class: "name", text: s.name })) : null,
    got ? h("div", { class: "got" }, rich(got)) : null);
}

// askCell(lane) -> the request above the arrow and the tool under it; a lane that waits shows the guide's gesture
function askCell(l) {
  if (l.next) return h("div", { class: "ask next" }, h("div", { class: "lbl", text: l.next }));
  const label = h("div", { class: ["lbl", l.soft && "soft"] }, l.ask ? rich(l.ask) : null);
  const tool = l.tool ? h("div", { class: "tool", text: l.tool }) : null;
  // one line each, so that the arrow stays at the middle of the lane: a long one shrinks a little instead
  requestAnimationFrame(() => { fitLine(label); if (tool) fitLine(tool); });
  return h("div", { class: "ask" }, label, h("div", { class: "gap" }), tool);
}

// byCaller(lanes) -> groups of consecutive lanes with the same caller key: [{key, caller, lanes}]
export function byCaller(lanes) {
  const out = [];
  for (const l of lanes) {
    const last = out[out.length - 1];
    if (last && last.key === l.caller.key) last.lanes.push(l);
    else out.push({ key: l.caller.key, caller: l.caller, lanes: [l] });
  }
  return out;
}

// how much a stage with room to spare grows its type: a little, the same on every screen
const GROW = 1.06;

const sig = (x) => JSON.stringify(x, (k, v) => (typeof v === "function" || v instanceof Node ? undefined : v));

// stage(root, {cols, label}) -> {draw(groups), el}. Draws the groups of lanes on the five columns of the stage:
//   groups: [{key, caller: {key, icon, name, as, line, quote}, lanes: [lane]}]
//   lane:   {key, ask, soft, tool, word, tone, product, why, extra, link, system, reached, got} or, while the record
//           does not hold it, {key, next, system} (next: the guide's gesture, in muted text)
// A lane keeps its nodes while its spec does not change; a new lane slides in and its chip pops; a lane whose word
// changes pops its chip. The first draw brings every lane in within 600 ms.
export function stage(root, { cols = null, label = "Gravitee gateway" } = {}) {
  const el = h("div", { class: "stage" });
  if (cols) el.style.setProperty("--cols", cols);
  // the band shows with the first lanes
  const band = h("div", { class: "band", style: { display: "none" } });
  const bandLabel = h("div", { class: "band-label", style: { display: "none" } }, label);
  const probe = h("i", { class: "unit-probe" });
  el.append(band, bandLabel, probe);
  root.append(el);
  const groups = new Map();
  let drawn = false;
  let shape = "";

  function draw(specs) {
    const first = !drawn;
    const seen = new Set();
    const order = [];
    let n = 0;
    const total = specs.reduce((a, g) => a + g.lanes.length, 0);
    const step = total > 1 ? Math.min(70, 280 / (total - 1)) : 0;
    for (const g of specs) {
      seen.add(g.key);
      let group = groups.get(g.key);
      if (!group) {
        group = { el: h("div", { class: "group" }), lanes: new Map(), callerSig: null, caller: null,
          branch: h("div", { class: "branch" }, svg("svg", {})) };
        group.el.append(group.branch);
        // a lane that changes height (a font, a link that moves under why) moves the lines: draw them again
        const made = group;
        new ResizeObserver(() => branches(made)).observe(group.el);
        groups.set(g.key, group);
      }
      const muted = g.lanes.every((l) => l.next);
      const callerSpec = { ...g.caller, muted: g.caller.muted ?? muted };
      const cs = sig(callerSpec);
      if (cs !== group.callerSig) {
        const card = callerCard(callerSpec);
        if (group.caller) group.caller.replaceWith(card); else group.el.append(card);
        if (!group.callerSig) animate(card, "enter-fade", 0);
        group.caller = card;
        group.callerSig = cs;
      }
      const keep = new Set();
      g.lanes.forEach((l, i) => {
        keep.add(l.key);
        const s = sig(l);
        let lane = group.lanes.get(l.key);
        const delay = first ? Math.round(n * step) : 0;
        n++;
        if (!lane || lane.sig !== s) {
          const nodes = [askCell(l), gatewayCard(l), h("div", { class: ["onward", l.next ? "cut" : l.reached === false ? "cut" : l.reached == null ? "unknown" : ""] }), systemCard(l)];
          const fresh = !lane;
          const popped = fresh || lane.word !== (l.next ? null : l.word);
          if (lane) lane.nodes.forEach((x, k) => x.replaceWith(nodes[k])); else group.el.append(...nodes);
          if (fresh) nodes.forEach((x) => animate(x, "enter", delay));
          const c = nodes[1].querySelector(".chip");
          if (c && popped && !l.next) animate(c, "pop", delay + 180);
          lane = { nodes, sig: s, word: l.next ? null : l.word, next: !!l.next };
          group.lanes.set(l.key, lane);
        }
        lane.nodes.forEach((x) => { x.style.gridRow = String(i + 1); });
        lane.row = i;
      });
      for (const [k, lane] of group.lanes) {
        if (!keep.has(k)) { lane.nodes.forEach((x) => x.remove()); group.lanes.delete(k); }
      }
      group.order = g.lanes.map((l) => l.key);
      group.caller.style.gridRow = `1 / ${g.lanes.length + 1}`;
      order.push(group);
    }
    for (const [k, group] of groups) if (!seen.has(k)) { group.el.remove(); groups.delete(k); }
    // the rows: the band's label, each group with an elastic gap after it, then what is left
    const rows = ["auto"];
    order.forEach((group, i) => {
      rows.push("auto");
      if (i < order.length - 1) rows.push("var(--group-gap)");
      group.el.style.gridRow = String(2 + 2 * i);
      if (group.el.parentNode !== el) el.append(group.el);
    });
    rows.push("minmax(0, 1fr)");
    el.style.gridTemplateRows = rows.join(" ");
    band.style.gridRow = `1 / ${2 + 2 * (order.length - 1) + 1}`;
    band.style.display = bandLabel.style.display = order.length ? "" : "none";
    drawn = true;
    const now = sig(specs);
    const reshape = now !== shape;
    shape = now;
    layout(reshape);
  }

  function animate(node, cls, delay) {
    if (reduced()) return;
    node.style.setProperty("--d", `${delay}ms`);
    node.classList.add(cls);
    node.addEventListener("animationend", () => node.classList.remove(cls), { once: true });
  }

  // after layout: the stage is a slide. It shrinks when it would overflow (a long name, a narrow frame), down to 0.85;
  // with room to spare, it grows (larger type for the room), up to GROW, so that the type barely changes from one
  // screen to the next at one frame size; what is left is shared between the lanes and
  // the groups, up to a calm maximum, the rest below. Then the links take their place and the branches are drawn.
  function layout(refit = true) {
    requestAnimationFrame(() => {
      if (!el.isConnected) return;
      if (refit) {
        for (const p of ["--fit", "--lane-gap", "--group-gap"]) el.style.removeProperty(p);
        let fit = 1;
        const set = (f) => { fit = Math.round(f * 100) / 100; el.style.setProperty("--fit", String(fit)); };
        while (!fits() && fit > 0.85) set(fit - 0.03);
        if (fit === 1) {
          while (fit + 0.03 <= GROW + 0.001) {
            set(fit + 0.03);
            if (!fits(true)) { set(fit - 0.03); break; }
          }
          // a size can wrap a line so that its link goes under it: settle at a size that fits as it is drawn
          while (!fits(fit > 1) && fit > 1) set(fit - 0.03);
        }
        for (const x of el.querySelectorAll(".ask .lbl, .ask .tool")) fitLine(x);
        spread();
      }
      for (const why of el.querySelectorAll(".why.linked")) placeLink(why);
      for (const group of groups.values()) branches(group);
    });
  }

  // the lowest of the last lane and the band, which reaches a little below it
  function lowest() {
    const list = [...groups.values()];
    if (!list.length) return 0;
    const shown = band.style.display !== "none" ? band.getBoundingClientRect().bottom : 0;
    return Math.max(list[list.length - 1].el.getBoundingClientRect().bottom, shown);
  }

  // the stage holds its lanes and its band: nothing below its bottom (with a margin of 6 units when growing), no name
  // wider than its card
  function fits(margin = false) {
    for (const why of el.querySelectorAll(".why.linked")) placeLink(why);
    const unit = probe.getBoundingClientRect().width / 100;
    const bottom = el.getBoundingClientRect().top + el.clientHeight - (margin ? 6 * unit : 0);
    if (lowest() > bottom + 0.5) return false;
    return ![...el.querySelectorAll(".caller .who, .sys, .gate .head")].some((x) => x.scrollWidth > x.clientWidth + 1);
  }

  function spread() {
    const list = [...groups.values()];
    if (!list.length) return;
    const unit = probe.getBoundingClientRect().width / 100;
    const spare = el.getBoundingClientRect().top + el.clientHeight - lowest();
    const laneGaps = list.reduce((a, g) => a + Math.max(0, g.order.length - 1), 0);
    const groupGaps = list.length - 1;
    // a group gap takes twice a lane gap's share; a quarter of the spare height stays below
    const share = Math.min(spare * 0.75 / Math.max(1, laneGaps + 2 * groupGaps), 12 * unit);
    if (share <= 0) return;
    const css = getComputedStyle(el);
    const base = (name, n) => (parseFloat(css.getPropertyValue(name)) || n) * unit;
    el.style.setProperty("--lane-gap", `${base("--lane-gap-n", 8) + share}px`);
    el.style.setProperty("--group-gap", `${base("--group-gap-n", 18) + 2 * share}px`);
  }

  // "Open in Gamma" beside why's last line when that line leaves it room; else at the end of the extra's row (the
  // budget, the tally) when the card has one, so that the card keeps its height; else under why
  function placeLink(why) {
    const text = why.querySelector(".text");
    const row = why.parentNode?.querySelector(".extra-row");
    const link = why.querySelector(".gamma") || row?.querySelector(".gamma");
    if (!text || !link) return;
    if (link.parentNode !== why) why.append(link);
    why.classList.remove("below");
    const range = document.createRange();
    range.selectNodeContents(text);
    const lines = range.getClientRects();
    const last = lines[lines.length - 1];
    if (!last) return;
    const gap = probe.getBoundingClientRect().width / 100 * 12;
    if (why.getBoundingClientRect().right - last.right >= link.offsetWidth + gap) return;
    if (row) row.append(link); else why.classList.add("below");
  }

  function branches(group) {
    const box = group.branch.getBoundingClientRect();
    const svgEl = group.branch.firstChild;
    if (!box.width || !group.caller) return;
    // --s in px: a calc() resolves only on a length, so the probe is 100 units wide
    const s = probe.getBoundingClientRect().width / 100 || 1;
    const cr = group.caller.getBoundingClientRect();
    const yc = cr.top + cr.height / 2 - box.top;
    const k = 13 * s, r = 8 * s, head = 9 * s, hh = 5.5 * s;
    const x1 = box.width;
    const paths = [];
    for (const key of group.order || []) {
      const lane = group.lanes.get(key);
      if (!lane) continue;
      const ar = lane.nodes[0].getBoundingClientRect();
      const y = ar.top + ar.height / 2 - box.top;
      const quiet = lane.next ? " quiet" : "";
      const end = x1 - head;
      let d;
      if (Math.abs(y - yc) < 1.5) d = `M0 ${yc} H${end}`;
      else {
        const dir = y > yc ? 1 : -1;
        const rr = Math.min(r, Math.abs(y - yc) / 2);
        d = `M0 ${yc} H${k - rr} Q${k} ${yc} ${k} ${yc + dir * rr} V${y - dir * rr} Q${k} ${y} ${k + rr} ${y} H${end}`;
      }
      paths.push(svg("path", { class: `wire${quiet}`, d }));
      paths.push(svg("path", { class: `head${quiet}`, d: `M${end} ${y - hh} L${x1} ${y} L${end} ${y + hh} Z` }));
    }
    svgEl.replaceChildren(...paths);
  }

  const ro = new ResizeObserver(() => layout(true));
  ro.observe(el);
  // the fonts change every measure: lay out again once they are there
  document.fonts?.ready.then(() => layout(true));
  return { el, draw, layout };
}
