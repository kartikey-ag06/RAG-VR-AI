// VR Safety Simulator - trainer and trainee screens.
//   Trainer: rooms of this organisation (3D preview) -> assign a room to a trainee -> scorecards -> review, export.
//   Trainee: my assignments -> Start -> select objects in the 3D room (or in VR) -> result.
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

function say(text, error = false) {
  $("message").textContent = text;
  $("message").dataset.error = String(error);
}

function uuid() {
  if (crypto.randomUUID) return crypto.randomUUID();
  const b = crypto.getRandomValues(new Uint8Array(16));
  b[6] = (b[6] & 15) | 64; b[8] = (b[8] & 63) | 128;
  const h = [...b].map((x) => x.toString(16).padStart(2, "0")).join("");
  return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`;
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

function button(label, action, primary = false) {
  const control = node("button", label, primary ? "primary" : "");
  control.type = "button";
  control.addEventListener("click", async () => {
    say("");
    control.disabled = true;
    try { await action(); } catch (error) { say(error.message, true); }
    finally { control.disabled = false; }
  });
  return control;
}

function field(label, input) {
  const wrapper = node("label", label);
  wrapper.append(input);
  return wrapper;
}

function clear() {
  player?.dispose();
  player = undefined;
  clearInterval(timer);
  work.replaceChildren();
  return ++viewRevision;
}

function panel(title, description) {
  const section = node("section", undefined, "stack");
  if (title) section.append(node("h2", title));
  if (description) section.append(node("p", description, "muted"));
  work.append(section);
  return section;
}

function when(iso) {
  return iso ? new Date(iso).toLocaleString([], { dateStyle: "medium", timeStyle: "short" }) : "-";
}

function minutes(seconds) {
  if (seconds === null || seconds === undefined) return "-";
  const s = Math.max(0, Math.round(seconds));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

function status(item) {
  if (!item.started_at) return ["Not started", "todo"];
  if (!item.completed_at) return ["In progress", "todo"];
  if (item.timed_out) return ["Time ran out", "bad"];
  return item.passed ? ["Passed", "good"] : ["Not passed", "bad"];
}

function badge(item) {
  const [text, kind] = status(item);
  return node("span", text, "badge " + kind);
}

function table(headers, rows) {
  const t = node("table");
  const head = node("tr");
  headers.forEach((h) => head.append(node("th", h)));
  t.append(head);
  rows.forEach((cells) => {
    const tr = node("tr");
    cells.forEach((c) => { const td = node("td"); td.append(c instanceof Node ? c : node("span", c)); tr.append(td); });
    t.append(tr);
  });
  const wrap = node("div", undefined, "table");
  wrap.append(t);
  return wrap;
}

function stage(room, options) {
  const box = node("div", undefined, "stage");
  const bar = node("div", undefined, "row stage-bar");
  box.append(bar);
  work.append(box);
  player = createPlayer(box, room, {
    headers: { Authorization: "Bearer " + key },
    fileUrl: (path) => `${apiRoot}/rooms/${room.id}/files/${path}`,
    ...options,
  });
  bar.append(button("Reset view", () => player.resetView()));
  player.vrSupported().then((ok) => {
    if (ok) bar.prepend(button("Enter VR", () => player.enterVR(), true));
  });
  player.ready.then(() => {
    if (player?.errors.length) say("Some 3D models could not be loaded: " + player.errors.join("; "), true);
  });
  const help = node("p", "Drag to look around · W A S D or arrow keys to walk · click an object to select it", "muted hint");
  box.append(help);
  return box;
}

// ------------------------------------------------------------------ trainer
async function openTrainer() {
  const view = clear();
  const [{ rooms }, { trainees }, { assignments }] = await Promise.all([
    api("/rooms"), api("/trainees"), api("/assignments")]);
  if (view !== viewRevision) return;

  const list = panel("Training rooms", rooms.length ? "Rooms built for your organisation. Preview one, then assign it to a trainee."
    : "No rooms are available for your organisation yet. Contact us to have your training rooms built.");
  const grid = node("div", undefined, "grid");
  list.append(grid);
  for (const room of rooms) {
    const card = node("article", undefined, "stack");
    const facts = [`${room.steps} steps`, `pass mark ${room.pass_mark}`,
      room.time_limit_s ? `${minutes(room.time_limit_s)} min limit` : "no time limit"].join(" · ");
    card.append(node("h3", room.title), node("p", room.description, "muted"), node("p", facts, "muted small"),
      node("div", undefined, "row"));
    card.lastChild.append(button("Preview in 3D", () => previewRoom(room.id)), button("Assign", () => assignRoom(room, trainees), true));
    grid.append(card);
  }

  const done = assignments.filter((a) => a.completed_at && !a.review).length;
  const cards = panel("Assignments", done ? `${done} finished scorecard(s) waiting for your review.` : "");
  if (!assignments.length) cards.append(node("p", "Nothing assigned yet.", "muted"));
  else {
    const sorted = [...assignments].sort((a, b) => (b.assigned_at || "").localeCompare(a.assigned_at || ""));
    cards.append(table(["Trainee", "Room", "Assigned", "Status", "Score", "Review", ""], sorted.map((a) => [
      a.trainee_name, a.room_title, when(a.assigned_at), badge(a), a.started_at ? String(a.score) : "-",
      a.review ? (a.review.decision === "repeat_training" ? "Repeat training" : "Ready") : (a.completed_at ? "To review" : "-"),
      button("Open", () => openScorecard(a.id)),
    ])));
  }
}

async function previewRoom(roomId) {
  const view = clear();
  const room = await api("/rooms/" + roomId);
  if (view !== viewRevision) return;
  const head = panel(room.title, room.description);
  head.append(node("p", "Preview only: nothing is scored. Click an object to see its name.", "muted"));
  head.append(button("Back to rooms", openTrainer));
  const shown = node("p", "", "muted");
  head.append(shown);
  stage(room, { onSelect: (id, label) => { shown.textContent = "Selected: " + label; player.flash(id, true); } });
  const steps = panel("Steps the trainee must do, in order");
  const objects = Object.fromEntries(room.scene.objects.map((o) => [o.id, o.label]));
  steps.append(table(["#", "Step", "Object", "Instruction"],
    room.steps.map((s, i) => [String(i + 1), s.label, objects[s.target], s.instruction])));
}

function assignRoom(room, trainees) {
  clear();
  const section = panel("Assign: " + room.title, "The trainee gets this exact version of the room. Later changes to the room do not change it.");
  if (!trainees.length) {
    section.append(node("p", "No trainee keys in this organisation yet. Ask your administrator to create practice keys.", "muted"),
      button("Back", openTrainer));
    return;
  }
  const form = node("form", undefined, "stack");
  const pick = node("select");
  pick.required = true;
  pick.add(new Option("Choose a trainee", ""));
  trainees.forEach((t) => pick.add(new Option(t.name, t.id)));
  const save = node("button", "Assign room", "primary");
  const id = uuid();                                       // same id if the click is repeated: no duplicate
  form.append(field("Trainee", pick), node("div", undefined, "row"));
  form.lastChild.append(save, button("Cancel", openTrainer));
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    save.disabled = true;
    try {
      const item = await api("/assignments", "POST", { id, trainee_key_id: pick.value, room_id: room.id, room_revision: room.revision });
      await openTrainer();
      say(`Assigned "${room.title}" to ${item.trainee_name}.`);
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
  const section = panel("My training rooms");
  if (!assignments.length) { section.append(node("p", "Your trainer has not assigned a room to you yet.", "muted")); return; }
  const sorted = [...assignments].sort((a, b) => Number(!!a.completed_at) - Number(!!b.completed_at)
    || (b.assigned_at || "").localeCompare(a.assigned_at || ""));
  section.append(table(["Room", "Assigned", "Status", "Score", ""], sorted.map((a) => [
    a.room_title, when(a.assigned_at), badge(a), a.started_at ? String(a.score) : "-",
    a.completed_at ? button("See result", () => openScorecard(a.id))
      : button(a.started_at ? "Continue" : "Open", () => practise(a.id), true),
  ])));
}

async function practise(assignmentId) {
  const view = clear();
  let item = await api("/assignments/" + assignmentId);
  if (view !== viewRevision) return;
  if (item.completed_at) return scorecard(item);
  const room = item.room;                                  // the scene to draw (does not change)
  const total = room.steps.length;
  const sc = room.scoring;
  // The steps DO change: the server only reveals a step's instruction / hint once the trainee reaches it, so always
  // read them from the latest reply (item.room.steps), never from the copy taken when the page opened.
  let busy = false, feedback = "";

  const head = panel(room.title, room.description);
  const facts = node("div", undefined, "facts");
  const current = node("p", "", "current");
  const said = node("p", "", "feedback");
  const controls = node("div", undefined, "row");
  head.append(facts, current, said, controls);

  function render() {
    const step = item.room.steps[item.progress];
    const left = sc.time_limit_s && item.started_at
      ? sc.time_limit_s - (Date.now() - new Date(item.started_at)) / 1000 : null;
    facts.replaceChildren(...[
      ["Step", `${Math.min(item.progress + 1, total)} of ${total}`], ["Score", String(item.score)],
      ["Mistakes", String(item.mistakes)], ["Pass mark", String(sc.pass_mark)],
      ["Time left", sc.time_limit_s ? (item.started_at ? minutes(left) : minutes(sc.time_limit_s)) : "no limit"],
    ].map(([k, v]) => { const d = node("div"); d.append(node("small", k), node("strong", v)); return d; }));
    const instruction = !item.started_at ? "Press Start when you are ready. The clock starts then."
      : (step?.instruction || "Do the next step of the procedure.");
    current.textContent = instruction;
    said.textContent = feedback;
    controls.replaceChildren();
    if (!item.started_at) controls.append(button("Start", start, true));
    else if (step?.has_hint) controls.append(button("Hint", hint));
    controls.append(button("Back to my rooms", openTrainee));
    player?.setHud([`Step ${Math.min(item.progress + 1, total)} of ${total} · score ${item.score}`,
      item.started_at ? (step?.instruction || "") : "Press Start to begin", feedback,
      sc.time_limit_s && item.started_at ? "Time left " + minutes(left) : ""].filter(Boolean));
    if (left !== null && left <= 0) refresh();             // the server ends the attempt; fetch the result
  }

  async function refresh() {
    item = await api("/assignments/" + assignmentId);
    if (item.completed_at) return finished();
    render();
  }

  async function start() {
    item = await api(`/assignments/${assignmentId}/start`, "POST", { revision: item.revision });
    feedback = "";
    render();
  }

  async function hint() {
    const result = await api(`/assignments/${assignmentId}/hint`, "POST", { revision: item.revision });
    item = result.assignment;
    feedback = "Hint: " + result.hint;
    render();
  }

  async function finished() {
    clearInterval(timer);
    const result = item.timed_out ? "Time ran out" : (item.passed ? "Passed" : "Not passed");
    if (player?.inVR) {                                    // stay in the headset until the trainee leaves VR
      player.setHud([result + " · score " + item.score, `${item.mistakes} mistake(s) · ${item.hints} hint(s)`,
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
    if (!item.started_at) { feedback = "Press Start first."; return render(); }
    busy = true;
    const before = item.events.length;
    try {
      item = await api(`/assignments/${assignmentId}/actions`, "PUT", { id: uuid(), revision: item.revision, object_id: objectId });
      const event = item.events[item.events.length - 1];
      if (item.events.length > before && event) {
        player.flash(objectId, event.correct);
        feedback = event.correct ? (event.feedback || `Correct: ${label}`) : `${label}: ${event.feedback}`;
      } else if (item.timed_out) feedback = "Time ran out.";
      if (item.completed_at) { render(); return finished(); }
      render();
    } catch (error) {
      if (error.status === 409) { await refresh(); say("The attempt changed on another device. It has been reloaded."); }
      else say(error.message, true);
    } finally { busy = false; }
  }

  stage(room, { onSelect: select, onVRChange: vrChanged });
  render();
  timer = setInterval(() => { if (item.started_at && sc.time_limit_s) render(); }, 1000);

  // list alternative to clicking in 3D (keyboard / screen reader users)
  const alt = panel("", "");
  const details = node("details");
  details.append(node("summary", "Select an object from a list instead"));
  const pickList = node("div", undefined, "row");
  room.scene.objects.filter((o) => o.interactive).sort((a, b) => a.label.localeCompare(b.label))
    .forEach((o) => pickList.append(button(o.label, () => select(o.id, o.label))));
  details.append(pickList);
  alt.append(details);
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
  const path = "/assignments/" + item.id;
  const room = item.room;
  const head = panel(room.title, trainer ? "Trainee: " + item.trainee_name : "");
  head.firstChild.after(badge(item));
  const facts = node("div", undefined, "facts");
  facts.append(...[
    ["Score", item.started_at ? `${item.score} / ${room.scoring.start}` : "-"], ["Pass mark", String(room.scoring.pass_mark)],
    ["Mistakes", String(item.mistakes)], ["Hints used", String(item.hints)],
    ["Time taken", minutes(item.duration_s)], ["Finished", when(item.completed_at)],
  ].map(([k, v]) => { const d = node("div"); d.append(node("small", k), node("strong", v)); return d; }));
  head.append(facts);
  const actions = node("div", undefined, "row");
  head.append(actions);
  actions.append(button(trainer ? "Back to workspace" : "Back to my rooms", trainer ? openTrainer : openTrainee));

  if (!item.completed_at) {
    head.append(node("p", item.started_at ? "The trainee is still practising." : "The trainee has not started yet.", "muted"));
    return;
  }

  // per step: how many wrong selections before getting it right
  const objects = Object.fromEntries(room.scene.objects.map((o) => [o.id, o.label]));
  const wrongBy = {};
  item.events.forEach((e) => { if (!e.correct) wrongBy[e.step] = (wrongBy[e.step] || 0) + 1; });
  const steps = panel("Steps");
  steps.append(table(["#", "Step", "Correct object", "Wrong picks", "Done"], room.steps.map((s, i) => [
    String(i + 1), s.label, objects[s.target] || s.target, String(wrongBy[s.id] || 0), i < item.progress ? "Yes" : "No",
  ])));
  const log = panel("Everything the trainee selected");
  log.append(table(["Time", "Selected", "Result", "Feedback"], item.events.map((e) => [
    new Date(e.at).toLocaleTimeString(), e.object_label, e.correct ? "Right" : "Wrong", e.feedback || "",
  ])));

  if (item.review) {
    panel("Trainer review", (item.review.decision === "repeat_training" ? "Repeat training" : "Ready for supervised practice")
      + " · " + item.review.by.name + " · " + when(item.review.at)).append(node("p", item.review.note));
  }
  if (!trainer) return;
  actions.append(button("Export scorecard (JSON)", async () => {
    const url = URL.createObjectURL(await (await fetchAPI(path + "/export")).blob());
    const link = node("a");
    link.href = url;
    link.download = `room-${item.room_id}-${item.id}.json`;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 30000);
  }));
  if (item.review) return;
  const review = panel("Record your review", "Your decision is saved next to the simulator result; it does not change the score.");
  const form = node("form", undefined, "stack");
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
    $("identity").textContent = session.actor.name;
    $("sign-in").hidden = true;
    $("sign-out").hidden = false;
    const nav = $("views");
    nav.hidden = false;
    const trainer = session.scopes.includes("safety_simulator:train");
    const trainee = session.scopes.includes("safety_simulator:practice");
    if (trainer) nav.append(button("Trainer workspace", openTrainer));
    if (trainee) nav.append(button("My training rooms", openTrainee));
    say("");
    await (trainer ? openTrainer() : openTrainee());
  } catch (error) { key = undefined; say(error.message, true); }
  finally { submit.disabled = false; }
});
$("sign-out").addEventListener("click", () => location.reload());
window.addEventListener("pagehide", () => player?.dispose());
