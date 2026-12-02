// VR Safety Simulator - trainer and trainee screens.
//   Trainer: Rooms (3D preview, assign) · Trainees (progress per person) · Assignments (filter, open, cancel)
//            -> scorecard -> review, export, assign again.
//   Trainee: my rooms (one lockout tag per assignment) -> Start -> select objects in the 3D room (or in VR) -> result.
// The access key lives only in this page's memory (never in storage); every text is set with textContent.
import { createPlayer } from "./player.js";

const $ = (id) => document.getElementById(id);
const work = $("work");
const apiRoot = "/api/v1/packs/safety_simulator";
let key, session, player, timer, viewRevision = 0;

// ------------------------------------------------------------------ small helpers
function node(tag, text, className) {
  const element = document.createElement(tag);
  if (text !== undefined && text !== null) element.textContent = text;
  if (className) element.className = className;
  return element;
}

function h(tag, className, ...children) {
  const element = node(tag, undefined, className);
  for (const child of children.flat()) if (child !== null && child !== undefined && child !== false)
    element.append(child instanceof Node ? child : document.createTextNode(String(child)));
  return element;
}

function say(text, error = false) {
  $("message").textContent = text;
  $("message").dataset.error = String(error);
}

function uuid() {
  if (crypto.randomUUID) return crypto.randomUUID();
  const b = crypto.getRandomValues(new Uint8Array(16));
  b[6] = (b[6] & 15) | 64; b[8] = (b[8] & 63) | 128;
  const x = [...b].map((v) => v.toString(16).padStart(2, "0")).join("");
  return `${x.slice(0, 8)}-${x.slice(8, 12)}-${x.slice(12, 16)}-${x.slice(16, 20)}-${x.slice(20)}`;
}

class ApiError extends Error {
  constructor(message, status) { super(message); this.status = status; }
}

async function fetchAPI(path, method = "GET", body) {
  let response;
  try {
    response = await fetch(apiRoot + path, {
      method, cache: "no-store",
      headers: { Authorization: "Bearer " + key, ...(body === undefined ? {} : { "Content-Type": "application/json" }) },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new ApiError("Connection lost. Keep this page open and try again.", 0);
  }
  if (!response.ok) {
    const data = await response.json().catch(() => ({}));
    const detail = typeof data.detail === "string" ? data.detail : data.detail?.[0]?.msg;
    throw new ApiError(data.error || detail || "Request failed (" + response.status + ")", response.status);
  }
  return response;
}

const api = async (...args) => (await fetchAPI(...args)).json();

function button(label, action, kind = "") {
  const control = node("button", label, kind);
  control.type = "button";
  control.addEventListener("click", async () => {
    say("");
    control.disabled = true;
    try { await action(); } catch (error) { say(error.message, true); }
    finally { control.disabled = false; }
  });
  return control;
}

// a destructive action asks once more, in place (no browser dialog)
function confirmButton(label, confirmLabel, action) {
  const control = node("button", label, "danger");
  control.type = "button";
  let armed = false;
  control.addEventListener("click", async () => {
    if (!armed) {
      armed = true; control.textContent = confirmLabel;
      setTimeout(() => { if (armed && control.isConnected) { armed = false; control.textContent = label; } }, 4000);
      return;
    }
    control.disabled = true;
    try { await action(); } catch (error) { say(error.message, true); control.disabled = false; }
  });
  return control;
}

function field(label, input, help) {
  const wrapper = node("label", label);
  wrapper.append(input);
  if (help) wrapper.append(node("span", help, "muted small"));
  return wrapper;
}

function clear() {
  player?.dispose();
  player = undefined;
  clearInterval(timer);
  work.replaceChildren();
  return ++viewRevision;
}

function panel(title, description, parent = work) {
  const section = h("section", "panel");
  if (title || description) section.append(h("header", "", title ? node("h2", title) : null,
    description ? node("p", description, "muted") : null));
  parent.append(section);
  return section;
}

function empty(title, text) {
  return h("div", "empty", node("b", title), h("p", "", text));
}

function when(iso) {
  return iso ? new Date(iso).toLocaleString([], { dateStyle: "medium", timeStyle: "short" }) : "-";
}

function day(iso) {
  return iso ? new Date(iso).toLocaleDateString([], { day: "numeric", month: "short" }) : "";
}

function clockText(seconds) {
  if (seconds === null || seconds === undefined) return "-";
  const s = Math.max(0, Math.round(seconds));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

function limitText(seconds) {
  return seconds ? `${Math.round(seconds / 60)} min limit` : "No time limit";
}

// one vocabulary for the state of an attempt, everywhere (words + sign colour, never colour alone)
function status(item) {
  if (item.cancelled_at) return ["Cancelled", "s-off"];
  if (!item.started_at) return ["Not started", "s-new"];
  if (!item.completed_at) return ["In progress", "s-run"];
  if (item.timed_out) return ["Time ran out", "s-fail"];
  return item.passed ? ["Passed", "s-pass"] : ["Not passed", "s-fail"];
}

function statusTag(item) {
  const [text, cls] = status(item);
  return node("span", text, "status " + cls);
}

function reviewText(item) {
  if (item.review) return item.review.decision === "repeat_training" ? "Repeat training" : "Ready for supervised practice";
  return item.completed_at ? "To review" : "";
}

function table(headers, rows, rowClass = () => "") {
  const t = node("table");
  t.append(h("tr", "", headers.map((x) => node("th", x))));
  rows.forEach((cells, i) => {
    const tr = h("tr", rowClass(i));
    cells.forEach((c, j) => {
      const td = h("td", "", c instanceof Node ? c : node("span", c));
      if (headers[j]) td.dataset.label = headers[j];             // phone layout: each cell shows its column name
      tr.append(td);
    });
    t.append(tr);
  });
  return h("div", "table", t);
}

// "Asha" - or "Asha (key 3f9a)" when two trainee keys carry the same name (the key id never repeats)
function namer(trainees) {
  const counts = {};
  trainees.forEach((t) => { counts[t.name.toLowerCase()] = (counts[t.name.toLowerCase()] || 0) + 1; });
  const byId = Object.fromEntries(trainees.map((t) => [t.id, t]));
  const name = (id, fallback) => {
    const t = byId[id];
    if (!t) return fallback ? fallback + " (key revoked)" : "Unknown trainee";
    return counts[t.name.toLowerCase()] > 1 ? `${t.name} (key ${t.id.slice(0, 4)}, added ${day(t.created)})` : t.name;
  };
  name.twins = Object.values(counts).some((n) => n > 1);
  return name;
}

function stage(parent, room, options) {
  const box = h("div", "stage");
  const bar = h("div", "row stage-bar");
  box.append(bar);
  parent.append(box);
  player = createPlayer(box, room, {
    headers: { Authorization: "Bearer " + key },
    fileUrl: (path) => `${apiRoot}/rooms/${room.id}/files/${path}`,
    ...options,
  });
  bar.append(button("Reset view", () => player.resetView()));
  player.vrSupported().then((ok) => {
    if (ok) bar.prepend(button("Enter VR", () => player.enterVR(), "primary"));
  });
  player.ready.then(() => {
    if (player?.errors.length) say("Some 3D models could not be loaded: " + player.errors.join("; "), true);
  });
  box.append(node("p", "Drag to look around. W A S D or the arrow keys walk. Click an object to select it.", "hint"));
  return box;
}

// ------------------------------------------------------------------ navigation
function tabs(items, active) {
  const nav = $("views");
  nav.replaceChildren(...items.map(([id, label, action, count]) => {
    const b = button(label, action);
    b.setAttribute("role", "tab");
    b.setAttribute("aria-selected", String(id === active));
    if (count) b.append(node("span", String(count), "count"));
    return b;
  }));
  nav.hidden = items.length < 2;
}

let trainerData = null;              // last lists the trainer loaded (rooms, trainees, assignments)

function navigation(active) {
  const trainer = session.scopes.includes("safety_simulator:train");
  const trainee = session.scopes.includes("safety_simulator:practice");
  const toReview = trainerData ? trainerData.assignments.filter((a) => a.completed_at && !a.review && !a.cancelled_at).length : 0;
  tabs([
    ...(trainer ? [["rooms", "Rooms", () => openTrainer("rooms")], ["trainees", "Trainees", () => openTrainer("trainees")],
      ["assignments", "Assignments", () => openTrainer("assignments"), toReview]] : []),
    ...(trainee ? [["mine", "My rooms", openTrainee]] : []),
  ], active);
}

// ------------------------------------------------------------------ trainer
async function loadTrainer() {
  const [{ rooms }, { trainees }, { assignments }] = await Promise.all([api("/rooms"), api("/trainees"), api("/assignments")]);
  trainerData = { rooms, trainees, assignments, name: namer(trainees) };
  return trainerData;
}

async function openTrainer(tab = "rooms", filter = {}) {
  const view = clear();
  const data = await loadTrainer();
  if (view !== viewRevision) return;
  navigation(tab);
  if (tab === "rooms") roomsTab(data);
  else if (tab === "trainees") traineesTab(data);
  else assignmentsTab(data, filter);
}

function openCount(assignments, roomId) {
  return assignments.filter((a) => a.room_id === roomId && !a.completed_at && !a.cancelled_at).length;
}

function roomsTab({ rooms, assignments, trainees }) {
  const section = panel("Training rooms", "Built for your organisation. Preview a room in 3D, then assign it to a trainee.");
  if (!rooms.length) {
    section.append(empty("No rooms yet", "Your training rooms are built for you. Contact your provider to have the first one set up."));
    return;
  }
  const list = h("div", "rooms");
  for (const room of rooms) {
    const open = openCount(assignments, room.id);
    list.append(h("article", "room",
      h("div", "steps", node("strong", String(room.steps)), node("span", room.steps === 1 ? "step" : "steps")),
      h("div", "", node("h3", room.title), node("p", room.description, "muted"),
        h("div", "facts", node("span", `Pass mark ${room.pass_mark}`), node("span", limitText(room.time_limit_s)),
          node("span", open ? `${open} open now` : "None open"))),
      h("div", "row", button("Preview in 3D", () => previewRoom(room.id)),
        button("Assign", () => assignRoom(room, trainees, assignments), "primary"))));
  }
  section.append(list);
}

function traineesTab({ trainees, assignments, name }) {
  const section = panel("Trainees", "Everyone with a trainee key in your organisation, and how far they are.");
  if (!trainees.length) {
    section.append(empty("No trainees yet", "Ask your administrator to create one trainee key per person in Admin Centre."));
    return;
  }
  if (name.twins) section.append(h("p", "said", "Some names belong to more than one trainee key. If one person has two keys, "
    + "ask your administrator to revoke the one they do not use (Admin Centre, VR Safety Simulator, Access keys)."));
  const live = assignments.filter((a) => !a.cancelled_at);
  section.append(table(["Trainee", "Assigned", "Open", "Passed", "Last result", ""], trainees.map((t) => {
    const mine = live.filter((a) => a.trainee_key_id === t.id);
    const done = mine.filter((a) => a.completed_at).sort((a, b) => b.completed_at.localeCompare(a.completed_at));
    return [name(t.id), String(mine.length), String(mine.filter((a) => !a.completed_at).length),
      String(done.filter((a) => a.passed).length),
      done.length ? h("span", "", statusTag(done[0]), " ", node("span", done[0].room_title, "muted small")) : "-",
      mine.length ? button("Show assignments", () => openTrainer("assignments", { trainee: t.id })) : ""];
  })));
}

const FILTERS = [["all", "All"], ["review", "To review"], ["open", "Not finished"], ["done", "Finished"], ["cancelled", "Cancelled"]];

function assignmentsTab(data, filter) {
  const { assignments, trainees, name } = data;
  const section = panel("Assignments", "Open a finished attempt to see the scorecard and record your review.");
  const who = node("select");
  who.add(new Option("All trainees", ""));
  trainees.forEach((t) => who.add(new Option(name(t.id), t.id)));
  who.value = filter.trainee || "";
  const what = node("select");
  FILTERS.forEach(([v, label]) => what.add(new Option(label, v)));
  what.value = filter.show || (assignments.some((a) => a.completed_at && !a.review && !a.cancelled_at) ? "review" : "all");
  const bar = h("div", "row", field("Trainee", who), field("Show", what));
  bar.style.alignItems = "end";
  section.append(bar);
  const out = h("div", "");
  section.append(out);

  function draw() {
    const match = {
      all: (a) => !a.cancelled_at, review: (a) => a.completed_at && !a.review && !a.cancelled_at,
      open: (a) => !a.completed_at && !a.cancelled_at, done: (a) => a.completed_at && !a.cancelled_at, cancelled: (a) => a.cancelled_at,
    }[what.value];
    const rows = assignments.filter((a) => match(a) && (!who.value || a.trainee_key_id === who.value))
      .sort((a, b) => (b.completed_at || b.assigned_at || "").localeCompare(a.completed_at || a.assigned_at || ""));
    if (!rows.length) {
      out.replaceChildren(empty(assignments.length ? "Nothing matches" : "Nothing assigned yet",
        assignments.length ? "Change the trainee or the filter above." : "Go to Rooms and assign a room to a trainee."));
      return;
    }
    out.replaceChildren(table(["Trainee", "Room", "Assigned", "Status", "Score", "Review", ""], rows.map((a) => [
      name(a.trainee_key_id, a.trainee_name), a.room_title, when(a.assigned_at), statusTag(a),
      a.started_at ? String(a.score) : "-", reviewText(a) || "-",
      h("div", "row", a.cancelled_at ? null : button(a.completed_at ? "Open scorecard" : "Open", () => openScorecard(a.id)),
        !a.started_at && !a.cancelled_at ? confirmButton("Cancel", "Confirm cancel", () => cancelAssignment(a, { trainee: who.value, show: what.value })) : null),
    ]), (i) => (rows[i].cancelled_at ? "off" : "")));
  }
  who.addEventListener("change", draw);
  what.addEventListener("change", draw);
  draw();
}

async function cancelAssignment(a, filter) {
  const item = await api("/assignments/" + a.id);
  await api(`/assignments/${a.id}?revision=${item.revision}`, "DELETE");
  await openTrainer("assignments", filter);
  say(`Cancelled "${a.room_title}" for ${trainerData.name(a.trainee_key_id, a.trainee_name)}.`);
}

async function previewRoom(roomId) {
  const view = clear();
  const room = await api("/rooms/" + roomId);
  if (view !== viewRevision) return;
  navigation("rooms");
  const shown = node("p", "Preview only, nothing is scored. Click an object to see its name.", "muted");
  const layout = h("div", "practice");
  work.append(layout);
  stage(layout, room, { onSelect: (id, label) => { shown.textContent = "Selected: " + label; player.flash(id, true); } });
  const rail = panel("", "", layout);
  rail.classList.add("rail");
  const objects = Object.fromEntries(room.scene.objects.map((o) => [o.id, o.label]));
  rail.append(node("h2", room.title), node("p", room.description, "muted"), shown,
    h("ol", "procedure", room.steps.map((s) => h("li", "", h("span", "", node("b", s.label), h("br"),
      node("span", `${objects[s.target]}. ${s.instruction}`, "muted small"))))),
    h("div", "row", button("Assign this room", () => assignRoom(room, trainerData.trainees, trainerData.assignments), "primary"),
      button("Back to rooms", () => openTrainer("rooms"))));
}

function assignRoom(room, trainees, assignments) {
  clear();
  navigation("rooms");
  const name = namer(trainees);
  const steps = typeof room.steps === "number" ? room.steps : room.steps.length;
  const section = panel("Assign " + room.title,
    `${steps} steps, pass mark ${room.pass_mark ?? room.scoring?.pass_mark}. The trainee gets this exact version of the room; later changes to the room do not change it.`);
  section.classList.add("stack");
  if (!trainees.length) {
    section.append(empty("No trainees yet", "Ask your administrator to create one trainee key per person in Admin Centre."),
      button("Back to rooms", () => openTrainer("rooms")));
    return;
  }
  const busy = new Set(assignments.filter((a) => a.room_id === room.id && !a.completed_at && !a.cancelled_at).map((a) => a.trainee_key_id));
  const form = h("form", "stack");
  const pick = node("select");
  pick.required = true;
  pick.add(new Option("Choose a trainee", ""));
  trainees.forEach((t) => {
    const option = new Option(name(t.id) + (busy.has(t.id) ? " (has this room open)" : ""), t.id);
    option.disabled = busy.has(t.id);
    pick.add(option);
  });
  const save = node("button", "Assign room", "primary");
  const id = uuid();                                       // same id if the click is repeated: no duplicate
  form.append(field("Trainee", pick, busy.size ? "A trainee who has this room open finishes it first, or you cancel it under Assignments." : ""),
    h("div", "row", save, button("Back to rooms", () => openTrainer("rooms"))));
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    save.disabled = true;
    try {
      const revision = room.revision;
      const item = await api("/assignments", "POST", { id, trainee_key_id: pick.value, room_id: room.id, room_revision: revision });
      await openTrainer("assignments", { trainee: item.trainee_key_id, show: "open" });
      say(`Assigned "${room.title}" to ${trainerData.name(item.trainee_key_id, item.trainee_name)}.`);
    } catch (error) { say(error.message, true); }
    finally { save.disabled = false; }
  });
  section.append(form);
}

// ------------------------------------------------------------------ trainee
async function openTrainee() {
  const view = clear();
  const { assignments } = await api("/assignments");
  if (view !== viewRevision) return;
  navigation("mine");
  const section = panel("My training rooms", "Each tag is a room your trainer gave you. Start when you are ready: the clock starts then.");
  if (!assignments.length) { section.append(empty("Nothing assigned yet", "Your trainer has not given you a room yet. Check again later.")); return; }
  const sorted = [...assignments].sort((a, b) => Number(!!a.completed_at) - Number(!!b.completed_at)
    || (b.assigned_at || "").localeCompare(a.assigned_at || ""));
  const remaining = sorted.filter(a => !a.completed_at && !a.cancelled_at).length;
  section.append(node("p", remaining + " open · " + sorted.filter(a => a.completed_at).length + " completed", "muted"));
  section.append(h("div", "tags", sorted.map((a) => {
    const [text, cls] = status(a);
    return h("article", "tag " + cls, node("span", text, "state"), node("h3", a.room_title),
      node("p", "Assigned " + when(a.assigned_at), "muted small"),
      a.started_at ? node("p", "Score " + a.score, "small") : null,
      a.review ? node("p", "Trainer: " + reviewText(a), "small") : null,
      h("div", "grow"),
      a.completed_at ? button("See my result", () => openScorecard(a.id))
        : button(a.started_at ? "Continue" : "Open room", () => practise(a.id), "primary"));
  })));
}

async function practise(assignmentId) {
  const view = clear();
  let item = await api("/assignments/" + assignmentId);
  if (view !== viewRevision) return;
  navigation("mine");
  if (item.completed_at) return scorecard(item);
  const room = item.room;                                  // the scene to draw (does not change)
  const total = room.steps.length;
  const sc = room.scoring;
  // The steps DO change: the server only reveals a step's instruction / hint once the trainee reaches it, so always
  // read them from the latest reply (item.room.steps), never from the copy taken when the page opened.
  let busy = false, feedback = null;

  const layout = h("div", "practice");
  work.append(layout);
  stage(layout, room, { onSelect: select, onVRChange: vrChanged });
  const rail = panel("", "", layout);
  rail.classList.add("rail");
  const meters = h("div", "meters");
  const now = h("div", "now");
  const said = h("p", "said");
  const controls = h("div", "row");
  const procedure = h("ol", "procedure");
  rail.append(node("h2", room.title), meters, now, said, controls, procedure);

  function render() {
    const step = item.room.steps[item.progress];
    const left = sc.time_limit_s && item.started_at
      ? sc.time_limit_s - (Date.now() - new Date(item.started_at)) / 1000 : null;
    meters.replaceChildren(...[
      ["Score", String(item.score)], ["Mistakes", String(item.mistakes)],
      ["Time left", sc.time_limit_s ? (item.started_at ? clockText(left) : clockText(sc.time_limit_s)) : "-"],
    ].map(([k, v]) => h("div", "", node("small", k), node("strong", v))));
    now.replaceChildren(node("small", item.started_at ? `Step ${Math.min(item.progress + 1, total)} of ${total}` : "Ready?"),
      node("p", !item.started_at ? "Press Start. The clock starts then, and every wrong choice costs " + sc.penalty + " points."
        : (step?.instruction || "You know this procedure: do the next step.")));
    said.textContent = feedback ? feedback.text : "";
    said.style.setProperty("--c", feedback ? (feedback.ok ? "var(--green)" : "var(--red)") : "var(--steel)");
    controls.replaceChildren();
    if (!item.started_at) controls.append(button("Start", start, "primary"));
    else if (step?.has_hint) controls.append(button("Show a hint", hint));
    controls.append(button("Back to my rooms", openTrainee, "quiet"));
    procedure.replaceChildren(...item.room.steps.map((s, i) => node("li",
      s.done ? s.label : (i === item.progress && item.started_at ? "Now" : "Step " + (i + 1)),
      s.done ? "done" : (i === item.progress && item.started_at ? "current" : ""))));
    player?.setHud([`Step ${Math.min(item.progress + 1, total)} of ${total}, score ${item.score}`,
      item.started_at ? (step?.instruction || "") : "Press Start to begin", feedback ? feedback.text : "",
      sc.time_limit_s && item.started_at ? "Time left " + clockText(left) : ""].filter(Boolean));
    if (left !== null && left <= 0) refresh();             // the server ends the attempt; fetch the result
  }

  async function refresh() {
    item = await api("/assignments/" + assignmentId);
    if (item.completed_at) return finished();
    render();
  }

  async function start() {
    item = await api(`/assignments/${assignmentId}/start`, "POST", { revision: item.revision });
    feedback = null;
    render();
  }

  async function hint() {
    const result = await api(`/assignments/${assignmentId}/hint`, "POST", { revision: item.revision });
    item = result.assignment;
    feedback = { ok: true, text: "Hint: " + result.hint };
    render();
  }

  async function finished() {
    clearInterval(timer);
    const result = item.timed_out ? "Time ran out" : (item.passed ? "Passed" : "Not passed");
    if (player?.inVR) {                                    // stay in the headset until the trainee leaves VR
      player.setHud([`${result}, score ${item.score}`, `${item.mistakes} mistake(s), ${item.hints} hint(s)`,
        "Exit VR to see your scorecard"]);
      await new Promise((resolve) => { leftVR = resolve; });
    } else {
      player?.setHud([result, "Score " + item.score]);
      await new Promise((r) => setTimeout(r, 900));        // let the last green flash be seen
    }
    if (view === viewRevision) scorecard(item);
  }

  let leftVR = null;
  async function vrChanged(inVR) {
    if (inVR && !item.started_at) {                        // putting the headset on = ready: start the clock
      try { await start(); } catch (error) { say(error.message, true); }
    }
    if (!inVR && leftVR) { const go = leftVR; leftVR = null; go(); }
  }

  async function select(objectId, label) {
    if (busy || view !== viewRevision) return;
    if (!item.started_at) { feedback = { ok: false, text: "Press Start first." }; return render(); }
    busy = true;
    const before = item.events.length;
    try {
      item = await api(`/assignments/${assignmentId}/actions`, "PUT", { id: uuid(), revision: item.revision, object_id: objectId });
      const event = item.events[item.events.length - 1];
      if (item.events.length > before && event) {
        player.flash(objectId, event.correct);
        feedback = { ok: event.correct, text: event.correct ? (event.feedback || `Right: ${label}`) : `${label}: ${event.feedback}` };
      } else if (item.timed_out) feedback = { ok: false, text: "Time ran out." };
      if (item.completed_at) { render(); return finished(); }
      render();
    } catch (error) {
      if (error.status === 409) { await refresh(); say("The attempt changed on another device. It has been reloaded."); }
      else say(error.message, true);
    } finally { busy = false; }
  }

  render();
  timer = setInterval(() => { if (item.started_at && sc.time_limit_s) render(); }, 1000);

  // list alternative to clicking in 3D (keyboard / screen reader users)
  const details = node("details");
  details.append(node("summary", "Choose an object from a list instead"));
  details.append(h("div", "row", room.scene.objects.filter((o) => o.interactive).sort((a, b) => a.label.localeCompare(b.label))
    .map((o) => button(o.label, () => select(o.id, o.label)))));
  rail.append(details);
}

// ------------------------------------------------------------------ scorecard (trainer and trainee)
async function openScorecard(assignmentId) {
  const view = clear();
  const item = await api("/assignments/" + assignmentId);
  if (view === viewRevision) scorecard(item);
}

function scorecard(item) {
  clear();
  const trainer = session.scopes.includes("safety_simulator:train");
  navigation(trainer ? "assignments" : "mine");
  const path = "/assignments/" + item.id;
  const room = item.room;
  const sc = room.scoring;
  const [text, cls] = status(item);
  const who = trainer && trainerData ? trainerData.name(item.trainee_key_id, item.trainee_name) : item.trainee_name;
  const back = trainer ? () => openTrainer("assignments") : openTrainee;

  const head = panel("", "");
  if (!item.completed_at) {
    head.append(node("h2", room.title), node("p", (trainer ? who + ": " : "") + (item.started_at
      ? "still practising. The scorecard appears here when the attempt ends." : "not started yet."), "muted"),
    h("div", "row", statusTag(item), button(trainer ? "Back to assignments" : "Back to my rooms", back)));
    return;
  }
  const share = Math.max(0, Math.min(100, (item.score / sc.start) * 100));
  head.append(h("div", "result",
    h("div", `tag stamp ${cls}`, node("span", "Result", "muted small"), node("span", text, "verdict"),
      node("span", `${item.score} / ${sc.start}`, "score")),
    h("div", "stack",
      node("h2", trainer ? `${who}, ${room.title}` : room.title),
      h("div", "bar " + cls, (() => { const i = node("i"); i.style.width = share + "%"; return i; })(),
        (() => { const b = node("b"); b.style.left = `${(sc.pass_mark / sc.start) * 100}%`; b.append(node("span", "Pass " + sc.pass_mark)); return b; })()),
      h("div", "numbers", [["Mistakes", item.mistakes], ["Hints used", item.hints], ["Time taken", clockText(item.duration_s)],
        ["Finished", when(item.completed_at)]].map(([k, v]) => h("div", "", node("small", k), node("strong", String(v))))),
      h("div", "row", button(trainer ? "Back to assignments" : "Back to my rooms", back),
        trainer ? button("Export scorecard (JSON)", exportCard) : null,
        trainer ? button("Assign this room again", assignAgain) : null))));
  head.querySelector(".tag").style.setProperty("--c", `var(--${{ "s-pass": "green", "s-fail": "red" }[cls] || "steel"})`);
  head.querySelector(".bar").style.setProperty("--c", `var(--${item.passed ? "green" : "red"})`);

  // per step: how many wrong selections before getting it right
  const objects = Object.fromEntries(room.scene.objects.map((o) => [o.id, o.label]));
  const wrongBy = {};
  item.events.forEach((e) => { if (!e.correct) wrongBy[e.step] = (wrongBy[e.step] || 0) + 1; });
  const steps = panel("The procedure", "Each step, the object it needed, and the wrong choices made before getting it right.");
  steps.append(table(["", "Step", "Correct object", "Wrong choices", ""], room.steps.map((s, i) => [
    String(i + 1), s.label, objects[s.target] || s.target, String(wrongBy[s.id] || 0),
    i < item.progress ? node("span", "Done", "status s-pass") : node("span", "Not reached", "status s-off"),
  ])));
  const log = panel("Every choice, in order");
  log.append(item.events.length ? table(["Time", "Chose", "Result", "Feedback"], item.events.map((e) => [
    new Date(e.at).toLocaleTimeString(), e.object_label,
    node("span", e.correct ? "Right" : "Wrong", "status " + (e.correct ? "s-pass" : "s-fail")), e.feedback || "",
  ])) : node("p", "No objects were chosen.", "muted"));

  if (item.review) {
    const r = panel("Trainer review", `${reviewText(item)}, by ${item.review.by.name} on ${when(item.review.at)}`);
    r.append(node("p", item.review.note));
  }
  if (!trainer || item.review) return;
  const review = panel("Record your review", "Your decision is saved next to the result. It does not change the score.");
  const form = h("form", "stack");
  const decision = node("select");
  decision.required = true;
  decision.add(new Option("Choose a decision", ""));
  decision.add(new Option("Ready for supervised practice", "ready_for_supervised_practice"));
  decision.add(new Option("Repeat training", "repeat_training"));
  const note = node("textarea");
  note.required = true;
  note.maxLength = 500;
  const save = node("button", "Save review", "primary");
  form.append(field("Decision", decision), field("Note for the trainee's record", note), save);
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    save.disabled = true;
    try {
      scorecard(await api(path + "/review", "PUT", { revision: item.revision, decision: decision.value, note: note.value.trim() }));
      say("Review saved.");
    } catch (error) { say(error.message, true); }
    finally { save.disabled = false; }
  });
  review.append(form);

  async function exportCard() {
    const url = URL.createObjectURL(await (await fetchAPI(path + "/export")).blob());
    const link = node("a");
    link.href = url;
    link.download = `room-${item.room_id}-${item.id}.json`;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 30000);
  }

  async function assignAgain() {                           // the room as it is now (it may have a newer version)
    const current = await api("/rooms/" + item.room_id);
    const again = await api("/assignments", "POST",
      { id: uuid(), trainee_key_id: item.trainee_key_id, room_id: item.room_id, room_revision: current.revision });
    await openTrainer("assignments", { trainee: item.trainee_key_id, show: "open" });
    say(`Assigned "${again.room_title}" to ${trainerData.name(again.trainee_key_id, again.trainee_name)} again.`);
  }
}

// ------------------------------------------------------------------ sign in
$("sign-in").addEventListener("submit", async (event) => {
  event.preventDefault();
  const submit = event.currentTarget.querySelector("button");
  submit.disabled = true;
  try {
    key = $("key").value.trim();
    session = await api("/session");
    $("key").value = "";
    $("who-name").textContent = session.actor.name;
    $("identity").textContent = session.scopes.includes("safety_simulator:train") ? "Trainer workspace" : "Your training rooms";
    $("sign-in").hidden = true;
    $("who").hidden = false;
    say("");
    await (session.scopes.includes("safety_simulator:train") ? openTrainer() : openTrainee());
  } catch (error) { key = undefined; say(error.message, true); }
  finally { submit.disabled = false; }
});
$("sign-out").addEventListener("click", () => location.reload());
window.addEventListener("pagehide", () => player?.dispose());
