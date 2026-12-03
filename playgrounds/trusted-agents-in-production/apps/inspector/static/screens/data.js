// 03 Data in and out: checked before a model sees it.
// Two before/after pairs. The store assistant as itself, quoting the phrase of Ryan's message that tells it to ignore
// its instructions: before, the on-prem model answered and Ryan got another customer's name and address; after
// AI - Prompt Guard Rails, the call is blocked and an advisor took over. the AI assistant for Sarah, quoting the card number
// of the customer message she pasted: before, Anthropic got it; after PII Filtering, [REDACTED] in its place.
// Data: view_data.py.
import { h, rich, stage } from "../ui.js";

export default {
  id: "data",
  number: "03",
  title: "Data in and out",
  headline: ["Checked", "before a model sees it."],
  style: "screens/data.css",
  mount(root) {
    const st = stage(root, { cols: "200fr 150fr 350fr 18fr 214fr" });
    return { update: (data) => st.draw(groups(data)) };
  },
};

function caller(c) {
  const quote = words(c?.quote);
  if (!c || c.agent) return { key: "agent", icon: "agent", name: "Store assistant", as: ["as ", { b: "itself" }], quote };
  return { key: "person", icon: "assistant", name: c.app || "AI assistant", as: ["for ", { b: c.first || "Sarah" }], quote };
}

// a marked phrase that may wrap ({mark, wrap}) is drawn word by word, each word marked; the quotation marks around
// it stay with its first and last words (a line never starts or ends on a lone “… or …”)
function words(parts) {
  if (!Array.isArray(parts)) return parts;
  parts = [...parts];
  const out = [];
  parts.forEach((p, k) => {
    if (!(p && p.mark && p.wrap)) { out.push(p); return; }
    const list = p.mark.split(" ");
    const before = typeof out[out.length - 1] === "string" ? out.pop() : "";
    const open = before.match(/\S*$/)[0];
    if (before.length > open.length) out.push(before.slice(0, before.length - open.length));
    const after = typeof parts[k + 1] === "string" ? parts[k + 1] : "";
    const close = after.match(/^\S*/)[0];
    if (close) parts[k + 1] = after.slice(close.length);
    list.forEach((w, i) => {
      if (i) out.push(" ");
      const mark = rich({ mark: w, tone: p.tone });
      const glued = [i === 0 && open, mark, i === list.length - 1 && close].filter(Boolean);
      out.push(glued.length > 1 ? h("span", { class: "nw" }, glued) : mark);
    });
  });
  return out.filter((x) => x !== "");
}

// a lane of the API as the stage draws it: a decision, or the guide's next gesture while the record holds none
function lane(l) {
  if (l.waiting) return { key: l.key, next: l.next, system: l.system };
  return { key: l.key, ask: l.ask, soft: l.soft, tool: l.tool, word: l.word, tone: l.tone, product: l.product,
    why: l.why, link: l.link, system: l.system, reached: l.reached, got: got(l.got) };
}

// a long value (an address) may break after its commas, never inside a part
function got(parts) {
  if (!Array.isArray(parts)) return parts;
  return parts.flatMap((p) => (p && p.mark && p.tone !== "mask" && p.mark.includes(", ")
    ? p.mark.split(/(?<=,) /).flatMap((m, i) => (i ? [" ", { mark: m, tone: p.tone }] : [{ mark: m, tone: p.tone }]))
    : [p]));
}

function groups(d) {
  return ["guard", "pii"].filter((k) => d[k]).map((k) => ({ key: k, caller: caller(d[k].caller), lanes: d[k].lanes.map(lane) }));
}
