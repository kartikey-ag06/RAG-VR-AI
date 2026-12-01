// VR Safety Simulator - step mode for Meta Ray-Ban Display glasses (no 3D on a 600 x 600 lens).
// The trainee sees the current step and chooses objects of the room from a list; the server scores every choice
// exactly as in VR or on the desktop (same endpoints, same rules, same hidden answer key).
//
// Sign in once: open /safety-simulator/glasses#key=<practice key>. The part after "#" is never sent to a server
// (no access logs); the key is then kept on the glasses so the wearer never types it. "Sign out" forgets it.
// Navigation: arrows move focus, Enter / pinch selects, Escape goes back. Meta AI can drive it by voice (WebMCP).
const API = "/api/v1/packs/safety_simulator";
const STORE = "vr-sim-practice-key";

// ------------------------------------------------------------------ key
let key = "";
try {
  const fromLink = new URLSearchParams(location.hash.slice(1)).get("key");
  if (fromLink) {
    localStorage.setItem(STORE, fromLink.trim());
    history.replaceState(null, "", location.pathname);   // remove the key from the address bar / history
  }
  key = localStorage.getItem(STORE) || "";
} catch { /* storage blocked: the key stays only for this page load */ }

// a new sign-in link opened while the page is already open only changes the "#" part: reload to use it
addEventListener("hashchange", () => { if (location.hash.includes("key=")) location.reload(); });

const state = { view: "rooms", session: null, list: [], item: null, verdict: null, busy: false, error: "", hint: "" };

// ------------------------------------------------------------------ server
async function api(path, method = "GET", body) {
  let r;
  try {
    r = await fetch(API + path, { method, cache: "no-store",
      headers: { Authorization: "Bearer " + key, ...(body ? { "Content-Type": "application/json" } : {}) },
      body: body ? JSON.stringify(body) : undefined });
  } catch {
    throw new Error("No connection. Try again.");
  }
  const j = await r.json().catch(() => ({}));
  if (!r.ok) {
    const e = new Error(j.error || (typeof j.detail === "string" ? j.detail : "") || "Error " + r.status);
    e.status = r.status;
    throw e;
  }
  return j;
}

function uuid() {
  if (crypto.randomUUID) return crypto.randomUUID();
  const b = crypto.getRandomValues(new Uint8Array(16));
  b[6] = (b[6] & 15) | 64; b[8] = (b[8] & 63) | 128;
  const h = [...b].map((x) => x.toString(16).padStart(2, "0")).join("");
  return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`;
}

// ------------------------------------------------------------------ actions (shared by the D-pad UI and the voice tools)
async function loadRooms() {
  state.list = (await api("/assignments")).assignments
    .sort((a, b) => Number(!!a.completed_at) - Number(!!b.completed_at) || (b.assigned_at || "").localeCompare(a.assigned_at || ""));
  state.view = "rooms";
}

async function openRoom(id) {
  state.item = await api("/assignments/" + id);
  state.verdict = null; state.hint = "";
  state.view = state.item.completed_at ? "result" : "room";
}

async function start() {
  state.item = await api(`/assignments/${state.item.id}/start`, "POST", { revision: state.item.revision });
  state.view = "room";
}

async function choose(objectId) {
  if (state.busy) return null;
  state.busy = true;
  try {
    const before = state.item.events.length;
    state.item = await api(`/assignments/${state.item.id}/actions`, "PUT",
      { id: uuid(), revision: state.item.revision, object_id: objectId });
    const event = state.item.events.length > before ? state.item.events[state.item.events.length - 1] : null;
    state.hint = "";
    state.verdict = event ? { correct: event.correct, label: event.object_label, text: event.feedback } : null;
    state.view = state.item.completed_at ? "result" : (event ? "verdict" : "room");
    return event;
  } catch (e) {
    if (e.status === 409) { await openRoom(state.item.id); state.error = "Updated on another device."; return null; }
    throw e;
  } finally { state.busy = false; }
}

async function hint() {
  const r = await api(`/assignments/${state.item.id}/hint`, "POST", { revision: state.item.revision });
  state.item = r.assignment;
  state.hint = r.hint;
  return r.hint;
}

// ------------------------------------------------------------------ screen
const $main = document.getElementById("main"), $foot = document.getElementById("foot"), $status = document.getElementById("status");

function el(tag, attrs, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) k.startsWith("on") ? e.addEventListener(k.slice(2), v) : e.setAttribute(k, v);
  for (const k of kids) e.append(k);
  return e;
}

function act(fn) {                                       // run an action from a button, then redraw
  return async () => {
    state.error = "";
    try { await fn(); } catch (e) { state.error = e.message; }
    render();
  };
}

function objectsOf(item) {
  return item.room.scene.objects.filter((o) => o.interactive).sort((a, b) => a.label.localeCompare(b.label));
}

function timeLeft(item) {
  const limit = item.room.scoring.time_limit_s;
  if (!limit || !item.started_at) return null;
  return Math.max(0, Math.round(limit - (Date.now() - new Date(item.started_at)) / 1000));
}

function mmss(s) { return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`; }

function result(item) {
  if (item.timed_out) return ["Time ran out", "bad"];
  return item.passed ? ["Passed", "good"] : ["Not passed", "bad"];
}

let lastView = null;
function render() {
  const items = () => [...document.querySelectorAll("#app button")];
  const keep = state.view === lastView ? items().indexOf(document.activeElement) : -1;
  lastView = state.view;
  $main.replaceChildren(); $foot.replaceChildren();
  $status.textContent = state.session ? state.session.actor.name : "";
  const it = state.item;

  if (!key) {
    $main.append(el("p", { class: "msg" }, "Open this app from the link your trainer gave you (it signs you in)."));
  } else if (state.view === "rooms") {
    if (!state.list.length) $main.append(el("p", { class: "msg" }, "No training room assigned to you yet."));
    for (const a of state.list) {
      const label = a.completed_at ? result(a)[0] + " · " + a.score : (a.started_at ? "In progress" : "New");
      $main.append(el("button", { class: "item", onclick: act(() => openRoom(a.id)) }, a.room_title, el("small", {}, label)));
    }
    $foot.append(el("button", { onclick: act(loadRooms) }, "Refresh"), el("button", { onclick: () => signOut() }, "Sign out"));
  } else if (state.view === "room" && it) {
    const steps = it.room.steps, n = Math.min(it.progress + 1, steps.length), current = steps[it.progress];
    const left = timeLeft(it);
    $main.append(el("div", { class: "step" }, `${it.room.title} · step ${n} of ${steps.length}`));
    $main.append(el("div", { class: "instruction" },
      !it.started_at ? "Start when you are ready." : (current?.instruction || "Do the next step of the procedure.")));
    $main.append(el("div", { class: "facts" },
      el("span", {}, "Score ", el("strong", {}, String(it.score))),
      el("span", {}, "Mistakes ", el("strong", {}, String(it.mistakes))),
      ...(left !== null ? [el("span", {}, "Time ", el("strong", {}, mmss(left)))] : [])));
    if (state.hint) $main.append(el("p", { class: "hint" }, "Hint: " + state.hint));
    if (!it.started_at) {
      $foot.append(el("button", { onclick: act(start) }, "Start"));
    } else {
      $main.append(el("div", { class: "hint" }, "Choose the object to use now:"));
      for (const o of objectsOf(it)) $main.append(el("button", { class: "item", onclick: act(() => choose(o.id)) }, o.label));
      if (current?.has_hint) $foot.append(el("button", { onclick: act(hint) }, "Hint"));
    }
    $foot.append(el("button", { onclick: act(loadRooms) }, "My rooms"));
  } else if (state.view === "verdict" && state.verdict) {
    const v = state.verdict;
    $main.append(el("div", { class: "verdict " + (v.correct ? "good" : "bad") }, (v.correct ? "✓ " : "✗ ") + v.label));
    if (v.text) $main.append(el("p", { class: "msg" }, v.text));
    $main.append(el("div", { class: "facts" }, el("span", {}, "Score ", el("strong", {}, String(it.score)))));
    $foot.append(el("button", { onclick: () => { state.view = "room"; render(); } }, v.correct ? "Next step" : "Try again"));
  } else if (state.view === "result" && it) {
    const [text, cls] = result(it);
    $main.append(el("div", { class: "step" }, it.room.title));
    $main.append(el("div", { class: "verdict " + cls }, text));
    $main.append(el("div", { class: "facts" },
      el("span", {}, "Score ", el("strong", {}, `${it.score}/${it.room.scoring.start}`)),
      el("span", {}, "Pass ", el("strong", {}, String(it.room.scoring.pass_mark))),
      el("span", {}, "Mistakes ", el("strong", {}, String(it.mistakes))),
      el("span", {}, "Hints ", el("strong", {}, String(it.hints)))));
    if (state.verdict?.text && state.verdict.correct) $main.append(el("p", { class: "msg" }, state.verdict.text));
    $main.append(el("p", { class: "hint" }, it.review ? "Trainer: " + it.review.note : "Your trainer will review this result."));
    $foot.append(el("button", { onclick: act(loadRooms) }, "My rooms"));
  }
  if (state.error) $main.prepend(el("p", { class: "msg bad", role: "alert" }, state.error));

  const all = items();
  (all[keep] || all[0])?.focus();
}

function signOut() {
  try { localStorage.removeItem(STORE); } catch { /* nothing stored */ }
  key = ""; state.session = null; state.list = []; state.item = null;
  render();
}

// D-pad: arrows move focus, Escape goes back one screen
document.addEventListener("keydown", (e) => {
  const items = [...document.querySelectorAll("#app button")];
  const i = items.indexOf(document.activeElement);
  if (e.key === "ArrowDown" || e.key === "ArrowRight") { e.preventDefault(); (items[i + 1] || items[0])?.focus(); }
  else if (e.key === "ArrowUp" || e.key === "ArrowLeft") { e.preventDefault(); (items[i - 1] || items[items.length - 1])?.focus(); }
  else if (e.key === "Escape") {
    if (state.view === "verdict") { state.view = "room"; render(); }
    else if (state.view === "room" || state.view === "result") act(loadRooms)();
  }
  const f = document.activeElement;
  if (f && $main.contains(f)) f.scrollIntoView({ block: "nearest" });
});

// countdown on screen; when it reaches 0 the server has ended the attempt: fetch the result
setInterval(() => {
  if (state.view === "room" && state.item?.started_at) {
    const left = timeLeft(state.item);
    if (left === 0) act(() => openRoom(state.item.id))();
    else if (left !== null) render();
  }
}, 1000);

// ------------------------------------------------------------------ voice (WebMCP): Meta AI reads the screen and acts on what
// the wearer says. The tools never reveal which object is right - the page itself does not know.
function reply(data) { return JSON.stringify(data); }
function screen() {
  const it = state.item;
  if (state.view === "rooms") return { screen: "my rooms", rooms: state.list.map((a) => ({ title: a.room_title, done: !!a.completed_at })) };
  if (!it) return { screen: state.view };
  const current = it.room.steps[it.progress];
  return { screen: state.view, room: it.room.title, started: !!it.started_at, finished: !!it.completed_at,
    step: `${Math.min(it.progress + 1, it.room.steps.length)} of ${it.room.steps.length}`,
    instruction: it.started_at ? (current?.instruction || null) : null, score: it.score, mistakes: it.mistakes,
    objects: objectsOf(it).map((o) => o.label), last_result: state.verdict };
}
function guard(ctx, tool) {
  try {
    const r = ctx.registerTool(tool);
    if (r && typeof r.then === "function") r.then(undefined, (err) => console.error(tool.name, err));
  } catch (err) { console.error(tool.name + " registration failed", err); }
}
const ctx = document.modelContext;
if (ctx && typeof ctx.registerTool === "function") {
  guard(ctx, {
    name: "vrsim_get_screen",
    description: "What the safety simulator shows: assigned rooms, or the current step, score and the objects the wearer can choose. Call first.",
    inputSchema: { type: "object", properties: {} }, annotations: { readOnlyHint: true },
    execute: async () => reply({ ...screen(), next_action: "Tell the wearer briefly. Never suggest which object is correct. Stop and talk." }),
  });
  guard(ctx, {
    name: "vrsim_open_room",
    description: "Open one of the wearer's assigned training rooms by its title.",
    inputSchema: { type: "object", properties: { title: { type: "string" } }, required: ["title"] },
    execute: async ({ title } = {}) => {
      const t = String(title || "").toLowerCase();
      const a = state.list.find((x) => x.room_title.toLowerCase().includes(t));
      if (!a) return reply({ error: true, message: "No assigned room with that name.", next_action: "Call vrsim_get_screen. Stop and talk." });
      await openRoom(a.id); render();
      return reply({ ...screen(), next_action: "Read the room title and ask if they want to start. Stop and talk." });
    },
  });
  guard(ctx, {
    name: "vrsim_start",
    description: "Start the open training room (starts the clock). Only when the wearer asks to start.",
    inputSchema: { type: "object", properties: {} },
    execute: async () => {
      if (!state.item || state.item.started_at) return reply({ error: true, message: "Nothing to start.", next_action: "Stop and talk." });
      await start(); render();
      return reply({ ...screen(), next_action: "Read the instruction. Stop and talk." });
    },
  });
  guard(ctx, {
    name: "vrsim_choose_object",
    description: "Choose the object the WEARER named, as their answer for the current step. Pass the exact object name from vrsim_get_screen. Never pick one yourself; if unsure, ask the wearer.",
    inputSchema: { type: "object", properties: { object: { type: "string", description: "Exact object name the wearer chose" } }, required: ["object"] },
    execute: async ({ object } = {}) => {
      if (!state.item?.started_at || state.item.completed_at) return reply({ error: true, message: "No step in progress.", next_action: "Stop and talk." });
      const said = String(object || "").toLowerCase().replace(/\s+/g, " ").trim();
      const all = objectsOf(state.item);
      const matches = all.filter((o) => o.label.toLowerCase() === said);
      if (matches.length !== 1) {
        // a wrong choice costs points, so never guess from part of a name: offer the closest names to confirm
        const words = said.split(" ").filter((w) => w.length > 2);
        const close = all.filter((o) => words.some((w) => o.label.toLowerCase().includes(w)));
        return reply({ error: true, message: "Not an exact object name. Nothing was chosen.",
          objects: (close.length ? close : all).map((o) => o.label),
          next_action: "Read these names and ask the wearer which one they mean, then call again with the exact name. Stop and talk." });
      }
      const event = await choose(matches[0].id); render();
      return reply({ correct: event?.correct ?? null, feedback: event?.feedback || "", score: state.item.score,
        finished: !!state.item.completed_at, passed: state.item.passed,
        next_action: "Say the result and the feedback in one sentence. Stop and talk." });
    },
  });
}

// ------------------------------------------------------------------ start
(async () => {
  if (key) {
    try {
      state.session = await api("/session");
      if (!state.session.scopes.includes("safety_simulator:practice")) throw new Error("This key is not a trainee key.");
      await loadRooms();
    } catch (e) {
      // 401/403 = key revoked or wrong; 404 = unknown key (falls into a tenant without this pack)
      const invalid = [401, 403, 404].includes(e.status);
      state.error = invalid ? "This sign-in link is not valid. Ask your trainer for a new one." : e.message;
      if (invalid) { try { localStorage.removeItem(STORE); } catch { /* */ } key = ""; }
    }
  }
  render();
})();
