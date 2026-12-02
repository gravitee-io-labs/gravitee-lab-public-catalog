// 02 Models and cost: one endpoint, the right model, its own budget.
// Sarah's call on `standard`, Moved when the tier changed model with no app changed, and her `premium` denied by AI
// Model Policies; Ethan's Claude Code answered by the premium model on Engineering's plan; the Marketing batch stopped
// by the Cost Rate Limit at its own budget (the budget and a thin bar of its pages); then Sarah, answered on her own.
// Data: view_models.py.
import { h, stage } from "../ui.js";

export default {
  id: "models",
  number: "02",
  title: "Models and cost",
  headline: ["One endpoint.", "The right model, its own budget."],
  style: "screens/models.css",
  mount(root) {
    const st = stage(root, { cols: "208fr 166fr 370fr 18fr 170fr" });
    return { update: (data) => st.draw(groups((data.lanes || []).map(lane))) };
  },
};

function caller(c) {
  const line = c.name ? [{ b: c.name }, c.team ? `, ${c.team}` : ""] : null;
  // the batch acts for no one, and its point is its own budget: its name alone, as on 00
  if (c.kind === "batch") return { key: c.key, icon: "batch", name: c.app };
  return { key: c.key, icon: c.kind === "terminal" ? "terminal" : "assistant", name: c.app, as: ["for ", { b: c.first }], line };
}

function lane(l) {
  const base = { key: l.key, caller: caller(l.caller), system: l.system };
  if (l.waiting) return { ...base, next: l.next };
  const out = { ...base, ask: l.ask, tool: l.tool, word: l.word, tone: l.tone, product: l.product, why: l.why,
    link: l.link, reached: l.reached, got: l.got };
  if (l.budget) {
    // the one number of the chapter: the batch's budget, and its pages filling it
    out.budget = l.budget;
    out.extra = budget;
  }
  return out;
}

// consecutive lanes of one caller share one card; Sarah comes back after the batch, as a group of her own. The person
// and team line goes on a card that spans two lanes: on a card of one lane it would make the lane twice as tall (the
// team is then in the why: "On Engineering's plan")
function groups(lanes) {
  const out = [];
  for (const l of lanes) {
    const last = out[out.length - 1];
    if (last && last.caller.key === l.caller.key) last.lanes.push(l);
    else out.push({ key: `${l.caller.key}@${l.key}`, caller: l.caller, lanes: [l] });
  }
  for (const g of out) if (g.lanes.length < 2) g.caller = { ...g.caller, line: null };
  return out;
}

function budget(l) {
  const b = l.budget;
  return h("div", { class: ["budget", b.spent && "spent"] },
    h("span", { class: "value", text: b.limit }),
    h("span", { class: "bar" }, (b.pages || []).map(([from, to]) =>
      h("i", { style: { left: `${from * 100}%`, width: `${Math.max(0, to - from) * 100}%` } }))));
}
