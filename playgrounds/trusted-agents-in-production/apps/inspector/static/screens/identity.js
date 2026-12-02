// 01 Identity: every call names who answers for it.
// Lane 1: the store assistant as itself, with the person who answers for it (its sponsor), and its newest decided
// call. Lanes 2 and 3: the AI assistant for Sarah, with her rights: reading an order is allowed, changing the catalog is
// denied. One caller card for Sarah's two calls. Data: view_identity.py.
import { stage } from "../ui.js";

export default {
  id: "identity",
  number: "01",
  title: "Identity",
  headline: ["Every call names", "who answers for it."],
  style: "screens/identity.css",
  mount(root) {
    const st = stage(root, { cols: "200fr 250fr 340fr 18fr 124fr" });
    return { update: (data) => st.draw(groups(data)) };
  },
};

// a lane of the API as the stage draws it: a decision, or the guide's next gesture while the record holds none
function lane(key, l) {
  if (!l || l.waiting) return { key, next: l?.next, system: l?.system };
  return { key, ask: l.ask, tool: l.tool, word: l.word, tone: l.tone, product: l.product, why: l.why,
    link: l.link, system: l.system, reached: l.reached };
}

function groups(d) {
  const agent = d.agent || {};
  const person = d.person || {};
  const line = person.name ? [{ b: person.name }, person.team ? `, ${person.team}` : ""] : null;
  return [
    { key: "agent",
      caller: { key: "agent", icon: "agent", name: agent.name || "Store assistant", as: ["as ", { b: "itself" }],
        line: agent.sponsor ? [{ b: agent.sponsor }, " answers for it"] : null },
      lanes: [lane("agent", agent.call)] },
    { key: "person",
      caller: { key: "person", icon: "assistant", name: person.app || "AI assistant", as: ["for ", { b: person.first || "Sarah" }], line },
      lanes: (d.proofs || []).map((p, i) => lane(`proof-${i}`, p)) },
  ];
}
