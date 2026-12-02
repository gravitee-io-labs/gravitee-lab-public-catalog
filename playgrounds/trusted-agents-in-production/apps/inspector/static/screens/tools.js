// 04 Tools and actions: the tools of its job, a person for big refunds.
// The store assistant's tool list (10 offered, the 4 of its job kept, export and delete struck), then Sarah's calls
// under one caller card: the export MCP ACL refused, and the three refunds: before the rule, refused by the new rule,
// and the one that waited for a manager and ran once. Data: view_tools.py.
import { h, svg, stage, byCaller } from "../ui.js";

export default {
  id: "tools",
  number: "04",
  title: "Tools and actions",
  headline: ["The tools of its job,", "a person for big refunds."],
  style: "screens/tools.css",
  mount(root) {
    const st = stage(root, { cols: "193fr 208fr 389fr 18fr 124fr" });
    return { update: (data) => st.draw(byCaller((data.lanes || []).map(lane))) };
  },
};

function caller(c) {
  if (!c || c.agent) return { key: c?.key || "agent", icon: "agent", name: c?.name || "Store assistant", as: ["as ", { b: "itself" }] };
  return { key: c.key, icon: "assistant", name: c.app || "AI assistant", as: ["for ", { b: c.first }],
    line: c.name ? [{ b: c.name }, c.team ? `, ${c.team}` : ""] : null };
}

function lane(l) {
  const base = { key: l.key, caller: caller(l.caller), system: l.system };
  if (l.waiting) return { ...base, next: l.next };
  const out = { ...base, ask: l.ask, tool: l.tool, word: l.word, tone: l.tone, product: l.product, why: l.why,
    link: l.link, reached: l.reached, got: l.got };
  if (l.key === "list") {
    // the one number of the chapter: what the server offered, then what the store assistant got; under it, the
    // risky tools, struck once removed
    out.tally = { offered: l.offered, got: l.got, risky: l.risky };
    out.extra = count;
    out.why = risky;
    out.got = null;
  }
  return out;
}

function count(l) {
  const t = l.tally;
  return h("div", { class: "count" },
    t.got < t.offered ? [h("span", { class: "from", text: String(t.offered) }), arrow(), h("span", { class: "to", text: String(t.got) })]
      : h("span", { class: "all", text: String(t.offered) }),
    h("span", { class: "unit", text: "tools" }));
}

function risky(l) {
  return h("div", { class: "risky" }, (l.tally.risky || []).map((r) => h("span", { class: r.kept ? "kept" : "gone", text: r.name })));
}

function arrow() {
  return svg("svg", { class: "to-arrow", viewBox: "0 0 24 12", "aria-hidden": "true" },
    svg("path", { d: "M1 6h19M15 1.5 20.5 6 15 10.5", fill: "none", stroke: "currentColor", "stroke-width": 2,
      "stroke-linecap": "round", "stroke-linejoin": "round" }));
}
