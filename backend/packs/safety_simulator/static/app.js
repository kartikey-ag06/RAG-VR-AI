import { setupRoom } from "./room.js";

const $ = (id) => document.getElementById(id);
const work = $("work");
const apiRoot = "/api/v1/packs/safety_simulator";
const displayOrder = ["lock", "finish", "brief", "verify", "stop"];
let key, session, room, pendingAssignment, pendingAction, viewRevision = 0;

function node(tag, text, className) {
  const element = document.createElement(tag);
  if (text !== undefined) element.textContent = text;
  if (className) element.className = className;
  return element;
}

function say(text, error = false) {
  $("message").textContent = text;
  $("message").dataset.error = String(error);
}

async function fetchAPI(path, method = "GET", body) {
  let response;
  try {
    response = await fetch(apiRoot + path, {
      method, cache: "no-store",
      headers: { Authorization: "Bearer " + key, "X-VR-Token": key,
        ...(body === undefined || body instanceof FormData ? {} : { "Content-Type": "application/json" }) },
      body: body === undefined || body instanceof FormData ? body : JSON.stringify(body),
    });
  } catch {
    throw new Error("Connection lost. Keep this page open and try again.");
  }
  if (!response.ok) {
    const data = await response.json().catch(() => ({}));
    const detail = typeof data.detail === "string" ? data.detail : data.detail?.[0]?.msg;
    throw new Error(data.error === "not found" ? detail || "Not found" : data.error || detail || "Request failed (" + response.status + ")");
  }
  return response;
}

async function api(...args) {
  return (await fetchAPI(...args)).json();
}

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

function formFor(section, label, submit) {
  const form = node("form", undefined, "stack");
  const save = node("button", label, "primary");
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    say("");
    save.disabled = true;
    try { await submit(); } catch (error) { say(error.message, true); }
    finally { save.disabled = false; }
  });
  section.append(form);
  return { form, save };
}

function field(label, input) {
  input.setAttribute("aria-label", label);
  const wrapper = node("label", label);
  wrapper.append(input);
  return wrapper;
}

function input(type = "text", value = "") {
  const control = node("input");
  control.type = type;
  control.value = value;
  control.required = true;
  return control;
}

function clear() {
  room?.close();
  room = undefined;
  work.replaceChildren();
  return ++viewRevision;
}

function panel(title, description) {
  const section = node("section", undefined, "stack");
  section.append(node("h2", title));
  if (description) section.append(node("p", description, "muted"));
  work.append(section);
  return section;
}

function actionLabel(id) {
  return session.actions.find((action) => action.id === id).label;
}

async function openTrainer() {
  const token = clear();
  const [{ scenario }, { assignments }, { trainees }] = await Promise.all([
    api("/scenario"), api("/assignments"), api("/trainees"),
  ]);
  if (token !== viewRevision) return;
  const section = panel("Trainer workspace", "Publish an approved SOP-backed version, assign it to an enrolled trainee, and review the scorecard.");
  section.append(node("p", scenario ? "Published " + scenario.doc_title + " · " + scenario.version : "No scenario is published.", "wrap"),
    button(scenario ? "Edit published scenario" : "Set up LOTO scenario", () => editScenario(scenario), true));
  if (scenario) assignForm(scenario, trainees);
  listAssignments(panel("Assignments"), assignments, scorecard);
}

async function editScenario(current) {
  const token = clear();
  const { documents } = await api("/documents");
  if (token !== viewRevision) return;
  const section = panel("Publish LOTO scenario", "Choose an indexed SOP. Verify an excerpt and write simulation feedback for each action before approving publication.");
  const source = node("select");
  source.required = true;
  function fillDocuments(entries, selected = source.value) {
    source.replaceChildren(new Option("Choose an indexed SOP", ""));
    for (const doc of entries) source.add(new Option(doc.title + " (" + doc.pages + " pages)", doc.uid));
    if (entries.some((doc) => doc.uid === selected)) source.value = selected;
  }
  fillDocuments(documents, current?.doc_uid);
  const file = input("file");
  file.accept = ".pdf,.docx,.txt";
  const upload = formFor(section, "Upload SOP", async () => {
    if (file.files[0].size > 20 * 1024 * 1024) throw new Error("Choose an SOP file up to 20 MB.");
    const data = new FormData();
    data.append("file", file.files[0]);
    await api("/documents", "POST", data);
    file.value = "";
    say("SOP queued for indexing. Refresh the document list when it is ready.");
  });
  upload.form.append(field("SOP file", file), upload.save);
  section.append(button("Refresh document list", async () => {
    const result = await api("/documents");
    fillDocuments(result.documents);
    say(result.documents.length ? "Indexed document list refreshed." : "Indexing is still pending or no readable SOP is available.");
  }));
  const excerpts = new Map();
  const approve = input("checkbox");
  const { form, save } = formFor(section, "Publish approved scenario", async () => {
    const rules = Object.fromEntries([...excerpts].map(([id, controls]) => [id, {
      page: controls.page.valueAsNumber, quote: controls.quote.value.trim(), feedback: controls.feedback.value.trim(),
    }]));
    await api("/scenario", "PUT", { doc_uid: source.value, rules, approved: approve.checked, expected_version: current?.version || null });
    await openTrainer();
    say("Scenario published.");
  });
  form.append(field("Indexed SOP", source));
  for (const action of session.actions) {
    const reference = current?.rules[action.id];
    const group = node("article", undefined, "stack");
    const page = input("number", reference?.page || "");
    page.min = "1";
    const quote = node("textarea");
    quote.required = true;
    quote.maxLength = 320;
    quote.value = reference?.quote || "";
    const feedback = node("textarea");
    feedback.required = true;
    feedback.maxLength = 240;
    feedback.value = reference?.feedback || "";
    const result = node("pre");
    result.hidden = true;
    const load = button("Preview SOP page", async () => {
      if (!source.value || !page.valueAsNumber) throw new Error("Choose a document and page number first.");
      const response = await api("/documents/" + source.value + "/pages/" + page.valueAsNumber);
      result.textContent = response.text;
      result.hidden = false;
    });
    group.append(node("h3", action.label), field("Source page for " + action.label, page), load, result,
      field("Approved excerpt for " + action.label, quote), field("Feedback for " + action.label, feedback));
    excerpts.set(action.id, {page, quote, feedback});
    form.append(group);
  }
  source.addEventListener("change", () => {
    approve.checked = false;
    for (const preview of form.querySelectorAll("pre")) { preview.hidden = true; preview.textContent = ""; }
  });
  form.append(field("I approve these excerpts and feedback for assigned trainees.", approve), save);
  section.append(button("Back to trainer workspace", openTrainer));
}

function assignForm(scenario, trainees) {
  const section = panel("Assign a trainee");
  if (!trainees.length) {
    section.append(node("p", "Create a trainee key in Admin Centre, then refresh this workspace.", "muted"));
    return;
  }
  const trainee = node("select");
  trainee.required = true;
  trainee.add(new Option("Choose a trainee", ""));
  for (const entry of trainees) trainee.add(new Option(entry.name + " · " + entry.id, entry.id));
  const { form, save } = formFor(section, "Assign LOTO scenario", async () => {
    const proposal = { trainee_key_id: trainee.value, scenario_version: scenario.version };
    proposal.id = pendingAssignment && Object.entries(proposal).every(([field, value]) => pendingAssignment[field] === value)
      ? pendingAssignment.id : crypto.randomUUID();
    pendingAssignment = proposal;
    await api("/assignments", "POST", proposal);
    pendingAssignment = undefined;
    await openTrainer();
    say("Scenario assigned.");
  });
  form.append(field("Trainee", trainee), save);
}

function listAssignments(section, assignments, open) {
  if (!assignments.length) section.append(node("p", "No assignments yet.", "muted"));
  for (const item of assignments) {
    const row = node("div", undefined, "row");
    const state = item.completed_at ? "Completed · " + item.score + "/100" : "In progress";
    row.append(node("p", item.trainee_name + " · " + state), button(item.completed_at ? "View scorecard" : "Open assignment", async () => {
      await open(await api("/assignments/" + item.id));
    }));
    section.append(row);
  }
}

async function openTrainee() {
  const token = clear();
  const { assignments } = await api("/assignments");
  if (token !== viewRevision) return;
  listAssignments(panel("Your training assignments"), assignments, (item) => item.completed_at ? scorecard(item) : practice(item));
}

function citation(source, page, excerpt) {
  const quote = node("blockquote", excerpt);
  quote.append(node("p", source + " · page " + page, "muted"));
  return quote;
}

function practice(initial) {
  clear();
  let item = initial, busy = false;
  const section = panel("Virtual machine isolation", "Simulation only. Follow your site's approved procedure during real work.");
  const progress = node("p");
  const canvas = node("canvas");
  canvas.width = 960;
  canvas.height = 492;
  canvas.setAttribute("aria-label", "Virtual LOTO training wall");
  const roomActions = node("div", undefined, "grid");
  const feedback = node("div", undefined, "stack");
  const path = "/assignments/" + item.id;
  const controls = new Map();
  const done = button("View scorecard", () => scorecard(item), true);
  done.hidden = true;

  function render(cue) {
    const completed = item.events.filter((event) => event.passed).map((event) => event.action);
    progress.textContent = item.progress + " of 5 actions complete · score " + item.score + "/100";
    for (const [id, control] of controls) control.disabled = Boolean(item.completed_at) || completed.includes(id);
    done.hidden = !item.completed_at;
    const last = item.events.at(-1);
    feedback.replaceChildren();
    if (last) {
      feedback.append(node("h3", last.passed ? "Action accepted" : "Action out of order", last.passed ? "" : "error"),
        node("p", last.feedback), citation(item.scenario.doc_title, last.page, last.quote));
    }
    room?.update(completed, cue || (last ? (last.passed ? "Accepted. " : "Out of order. ") + last.feedback +
      " • p. " + last.page : "Select an action to start"), Boolean(item.completed_at));
  }

  async function perform(action) {
    if (busy || item.completed_at || item.events.some((event) => event.passed && event.action === action)) return;
    busy = true;
    const token = viewRevision;
    try {
      const prior = pendingAction?.path === path && pendingAction.body.action === action ? pendingAction.body : null;
      const body = { id: prior?.id || crypto.randomUUID(), revision: item.revision, action };
      pendingAction = { path, body };
      item = await api(path + "/actions", "PUT", body);
      pendingAction = undefined;
      if (token === viewRevision) render();
    } catch (error) {
      if (token === viewRevision) {
        say(error.message, true);
        room?.update(item.events.filter((entry) => entry.passed).map((entry) => entry.action), error.message, false);
      }
    } finally { busy = false; }
  }
  for (const id of displayOrder) {
    const control = button(actionLabel(id), () => perform(id));
    controls.set(id, control);
    roomActions.append(control);
  }
  const toolbar = node("div", undefined, "row");
  toolbar.append(button("Back to assignments", openTrainee),
    button("Refresh progress", async () => practice(await api(path))));
  try { room = setupRoom(canvas, perform, say); } catch { canvas.hidden = true; }
  if (!room) canvas.hidden = true;
  const headset = button("Enter VR", async () => room?.enter(), true);
  headset.hidden = true;
  navigator.xr?.isSessionSupported("immersive-vr").then((supported) => {
    headset.hidden = !supported || !room;
  }).catch(() => {});
  toolbar.append(headset);
  section.append(toolbar, progress, canvas, roomActions, feedback, done);
  render();

  const coach = panel("Ask the approved SOP", "Search the excerpts approved for this training assignment.");
  const query = input();
  query.maxLength = 250;
  const passages = node("div", undefined, "stack");
  const { form, save } = formFor(coach, "Find cited guidance", async () => {
    const result = await api(path + "/coach", "POST", {query: query.value.trim()});
    passages.replaceChildren(...result.passages.map((entry) => citation(result.source, entry.page, entry.quote)));
    if (!result.passages.length) passages.append(node("p", "No matching approved excerpt. Ask your trainer.", "muted"));
  });
  form.append(field("SOP question", query), save, passages);
}

function scorecard(item) {
  clear();
  const trainer = session.scopes.includes("safety_simulator:train");
  const path = "/assignments/" + item.id;
  const section = panel(item.completed_at ? "LOTO scorecard" : "Assignment progress", "Training readiness only. Supervisor approval for real work remains separate.");
  section.append(button("Back to assignments", trainer ? openTrainer : openTrainee),
    node("p", item.trainee_name + " · " + item.progress + " of 5 actions complete · score " + item.score + "/100"),
    node("small", item.scenario.doc_title + " · version " + item.scenario.version, "wrap"));
  for (const entry of item.events) {
    const log = node("article", undefined, "stack");
    log.append(node("h3", actionLabel(entry.action) + (entry.passed ? " · accepted" : " · out of order")),
      node("p", entry.feedback), citation(item.scenario.doc_title, entry.page, entry.quote));
    work.append(log);
  }
  if (item.review) {
    panel("Trainer review", (item.review.decision === "repeat_training" ? "Repeat training" : "Ready for supervised practice") +
      " · " + item.review.by.name).append(node("p", item.review.note));
  }
  if (!trainer || !item.completed_at) return;
  section.append(button("Export scorecard", async () => {
    const url = URL.createObjectURL(await (await fetchAPI(path + "/export")).blob());
    const link = node("a");
    link.href = url;
    link.download = "loto-" + item.id + ".json";
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 30000);
  }));
  if (!item.review) {
    const review = panel("Record trainer review");
    const decision = node("select");
    decision.required = true;
    decision.add(new Option("Choose a decision", ""));
    decision.add(new Option("Ready for supervised practice", "ready_for_supervised_practice"));
    decision.add(new Option("Repeat training", "repeat_training"));
    const note = node("textarea");
    note.required = true;
    note.maxLength = 500;
    const { form, save } = formFor(review, "Save trainer review", async () => {
      scorecard(await api(path + "/review", "PUT", {revision: item.revision, decision: decision.value, note: note.value.trim()}));
      say("Trainer review saved.");
    });
    form.append(field("Readiness decision", decision), field("Trainer note", note), save);
  }
}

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
    if (trainee) nav.append(button("Trainee assignments", openTrainee));
    say("");
    await (trainer ? openTrainer() : openTrainee());
  } catch (error) { say(error.message, true); }
  finally { submit.disabled = false; }
});
$("sign-out").addEventListener("click", () => location.reload());
window.addEventListener("pagehide", () => room?.close());
