// 05 Watch and stop: see every call, stop only that agent.
// The store assistant's two lanes under one caller card: its replies to customers, with the duplicates as the one
// number of the chapter and their curve (slowed by its own token quota), then its next call once paused at the
// gateway (401, the help desk not reached). Under it, a person answered in the same minutes. Data: view_stop.py.
import { h, svg, stage, clock } from "../ui.js";

export default {
  id: "stop",
  number: "05",
  title: "Watch and stop",
  headline: ["See every call.", "Stop only that agent."],
  style: "screens/stop.css",
  mount(root) {
    const st = stage(root, { cols: "196fr 204fr 358fr 18fr 156fr" });
    return { update: (data) => st.draw(groups(data)) };
  },
};

// a moment the API names ({at: iso}) in the stage's local time, as the bar's replay window says it: "at 01:25", unbroken
function words(part) {
  if (Array.isArray(part)) return part.map(words);
  if (part && typeof part === "object" && part.at) return { nw: `at ${clock(part.at)}` };
  return part;
}

function lane(l) {
  if (l.waiting) return { key: l.key, next: l.next, system: l.system };
  const out = { key: l.key, ask: l.ask, soft: l.soft, tool: l.tool, word: l.word, tone: l.tone, product: l.product,
    why: words(l.why), link: l.link, system: l.system, reached: l.reached, got: l.got };
  if (l.key === "watch") {
    // the one number of the chapter, beside its curve: climbing, then flat once the agent is stopped
    out.tally = { count: l.count, curve: l.curve };
    out.extra = tally;
  }
  return out;
}

function groups(d) {
  const agent = d.agent || {};
  const person = d.person || {};
  const lanes = Object.fromEntries((d.lanes || []).map((l) => [l.key, lane(l)]));
  return [
    { key: "agent",
      caller: { key: "agent", icon: "agent", name: agent.name || "Store assistant", as: ["as ", { b: "itself" }],
        line: agent.sponsor ? [{ b: agent.sponsor }, " answers for it"] : null },
      lanes: [lanes.watch, lanes.stop].filter(Boolean) },
    { key: "person",
      caller: { key: "person", icon: "assistant", name: person.app || "AI assistant", as: ["for ", { b: person.first || "Sarah" }],
        line: person.name ? [{ b: person.name }, person.team ? `, ${person.team}` : ""] : null },
      lanes: [lanes.meanwhile].filter(Boolean) },
  ];
}

function tally(l) {
  const { count, curve } = l.tally;
  return h("div", { class: "tally" },
    h("div", { class: "count" }, h("span", { class: "n", text: String(count) }),
      h("span", { class: "unit", text: count === 1 ? "duplicate reply" : "duplicate replies" })),
    curve ? spark(curve, count) : null);
}

// the duplicates as they added up, a step at each one, over the curve's minutes: red while they climb, then a quiet
// flat line from the moment the agent was stopped (its first 401), marked by a dashed tick and "Paused", in the
// Paused chip's red
function spark(c, count) {
  const W = 100, H = 40, top = 3;
  const x = (t) => Math.min(W, Math.max(0, ((t - c.start) / Math.max(1, c.end - c.start)) * W)).toFixed(2);
  const y = (n) => (H - (count ? (n / count) * (H - top) : 0)).toFixed(2);
  const stop = c.stop != null ? x(c.stop) : null;
  let d = `M0 ${H}`;
  c.times.forEach((t, i) => { d += ` H${x(t)} V${y(i + 1)}`; });
  const climb = `${d} H${stop ?? W}`;
  const chart = svg("svg", { class: "spark", viewBox: `0 0 ${W} ${H}`, preserveAspectRatio: "none", "aria-hidden": "true" },
    svg("path", { class: "area", d: `${climb} V${H} Z` }),
    svg("path", { class: "base", d: `M0 ${H} H${W}` }),
    stop != null ? svg("path", { class: "stop", d: `M${stop} 0 V${H}` }) : null,
    stop != null ? svg("path", { class: "after", d: `M${stop} ${y(count)} H${W}` }) : null,
    svg("path", { class: "line", d: climb }));
  // the label is HTML beside the tick: the chart stretches, text in it would too
  return h("div", { class: "spark-box" }, chart,
    stop != null ? h("span", { class: ["paused", stop > 70 && "left"], style: { left: `${stop}%` }, text: "Paused" }) : null);
}
