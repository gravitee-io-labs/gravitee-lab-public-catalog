// The frame every screen shares: the bar (the G, the chapters, live or the replay's window), the headline (the
// chapter's answer, dark then orange, on one line), the router (the hash keeps the screen: #live ... #stop; keys 0 to
// 5 and the arrows switch) and the poll: every POLL_MS the screen's API answers what it draws, for the page's own
// ?from= and ?to=.
//
// A screen is a module of screens/ that exports default {id, number, title, headline: [dark, orange], style,
// mount(root, frame) -> {update(data, answer), leave()}}: see foundation.md.
import { h, gmark, fitLine, clock, useStyle } from "./ui.js";
import live from "./screens/live.js";
import identity from "./screens/identity.js";
import models from "./screens/models.js";
import data from "./screens/data.js";
import tools from "./screens/tools.js";
import stop from "./screens/stop.js";

const SCREENS = [live, identity, models, data, tools, stop];
const POLL_MS = 3000;

const tabs = h("nav", { class: "tabs", "aria-label": "Chapters" });
// empty until the first answer says live or replay
const status = h("div", { class: "status", style: { visibility: "hidden" } }, h("i"), h("span"));
const headline = h("h1", { class: "headline" });
const main = h("main");
const notice = h("div", { class: "notice", role: "status" });
document.body.append(h("header", { class: "top" }, h("a", { class: "mark", href: "#live", "aria-label": "Live" }, gmark()),
  tabs, status), headline, main, notice);

for (const s of SCREENS) {
  tabs.append(h("a", { href: `#${s.id}`, data: { id: s.id } }, h("em", { text: s.number }), s.title));
}
fitLine(tabs);

let current = null; // {screen, view, timer, controller, seq}

function screenOf(hash) {
  return SCREENS.find((s) => s.id === hash.replace(/^#/, "")) || SCREENS[0];
}

function show() {
  const screen = screenOf(location.hash);
  if (current && current.screen === screen) return;
  if (current) {
    clearTimeout(current.timer);
    current.controller?.abort();
    current.view?.leave?.();
  }
  for (const a of tabs.children) a.classList.toggle("on", a.dataset.id === screen.id);
  const [dark, orange] = screen.headline || [screen.title];
  headline.replaceChildren(dark, orange ? " " : "", orange ? h("em", { text: orange }) : "");
  fitLine(headline);
  document.title = `${screen.number} ${screen.title}, Gateway inspector`;
  if (screen.style) useStyle(screen.style);
  const root = h("div", { class: `screen screen-${screen.id}` });
  main.replaceChildren(root);
  const view = screen.mount(root, { screen }) || {};
  current = { screen, view, timer: 0, controller: null, seq: 0 };
  poll(current);
}

// LIVE, or the window of a past run in the stage's local time: "Replay 01:12 to 01:32"
function showWindow(win) {
  const replay = !!(win && win.replay);
  status.className = replay ? "status replay" : "status";
  status.style.visibility = "";
  status.lastChild.textContent = replay ? `Replay ${clock(win.from)} to ${clock(win.to)}` : "Live";
}

async function poll(state) {
  const seq = ++state.seq;
  state.controller = new AbortController();
  try {
    const answer = await fetch(`/api/screen/${state.screen.id}${location.search}`,
      { signal: state.controller.signal, headers: { Accept: "application/json" } });
    const body = await answer.json();
    if (state !== current || seq !== state.seq) return;
    if (!answer.ok) throw new Error(body.message || `The inspector answered ${answer.status}`);
    notice.classList.remove("show");
    showWindow(body.window);
    state.view.update?.(body.data || {}, body);
  } catch (err) {
    if (err.name === "AbortError" || state !== current) return;
    notice.textContent = "Reading the record again";
    notice.classList.add("show");
    console.warn(err);
  }
  if (state === current) state.timer = setTimeout(() => poll(state), POLL_MS);
}

function go(delta) {
  const i = SCREENS.indexOf(current ? current.screen : SCREENS[0]);
  location.hash = SCREENS[(i + delta + SCREENS.length) % SCREENS.length].id;
}

window.addEventListener("keydown", (e) => {
  if (e.metaKey || e.ctrlKey || e.altKey || /input|textarea|select/i.test(e.target.tagName)) return;
  if (/^[0-5]$/.test(e.key)) location.hash = SCREENS[Number(e.key)].id;
  else if (e.key === "ArrowRight") go(1);
  else if (e.key === "ArrowLeft") go(-1);
});
window.addEventListener("hashchange", show);
show();
