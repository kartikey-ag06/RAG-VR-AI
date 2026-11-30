"use strict";
const prefix = "/api/v1/packs/qsr_opening";
const $ = (id) => document.getElementById(id);
const work = $("work");
const messages = $("message");
let key = "";
let session;
let activeView;
let stream;
let imageURL;
let pendingStart;
let pendingCapture;

function node(tag, text, className) {
  const element = document.createElement(tag);
  if (text !== undefined) element.textContent = text;
  if (className) element.className = className;
  return element;
}

function tell(message, error = false) {
  messages.textContent = message;
  messages.dataset.error = String(error);
}

async function api(path, method = "GET", body) {
  let response;
  try {
    response = await fetch(prefix + path, {
      method, cache: "no-store",
      headers: { Authorization: "Bearer " + key, "X-VR-Token": key, ...(body ? { "Content-Type": "application/json" } : {}) },
      body: body ? JSON.stringify(body) : undefined,
    });
  } catch {
    throw new Error("Connection lost. Keep this page open and retry when you are online.");
  }
  if (!response.ok) {
    const payload = await response.json().catch(() => ({}));
    const detail = typeof payload.detail === "string" ? payload.detail : payload.detail?.[0]?.msg;
    throw new Error(payload.error === "not found" ? detail : payload.error || detail || "Request failed (" + response.status + ")");
  }
  return response;
}

async function json(...args) {
  return (await api(...args)).json();
}

function action(label, run, primary = false) {
  const button = node("button", label, primary ? "primary" : "");
  button.type = "button";
  button.addEventListener("click", async () => {
    button.disabled = true;
    tell("");
    try { await run(); } catch (error) { tell(error.message, true); }
    finally { if (button.isConnected) button.disabled = false; }
  });
  return button;
}

function field(label, input) {
  const wrapper = node("label", label);
  wrapper.append(input);
  return wrapper;
}

function resetWork() {
  stream?.getTracks().forEach((track) => track.stop());
  stream = undefined;
  if (imageURL) URL.revokeObjectURL(imageURL);
  imageURL = undefined;
  work.replaceChildren();
}

function panel(title, subtitle) {
  const box = node("section", undefined, "stack");
  box.append(node("h2", title));
  if (subtitle) box.append(node("p", subtitle, "muted"));
  work.append(box);
  return box;
}

function dateText(value) {
  return new Date(value).toLocaleString();
}

async function openView(view) {
  activeView = view;
  resetWork();
  if (view === "publish") return showPublisher();
  const isHQ = view === "review";
  const list = panel(isHQ ? "HQ audit inbox" : "Opening checklist");
  const data = await json("/audits");
  if (activeView !== view) return;
  if (!isHQ && session.checklist) {
    list.append(node("p", session.checklist.site),
      action("Start five-station audit", async () => {
        pendingStart ||= { id: crypto.randomUUID(), rule_version: session.checklist.version };
        const audit = await json("/audits", "POST", pendingStart);
        pendingStart = undefined;
        showAudit(audit);
      }, true));
  } else if (!isHQ) {
    list.append(node("p", "Ask your checklist publisher to publish this store’s opening rules.", "muted"));
  }
  list.append(node("h3", isHQ ? "Submitted audits" : "Your audits"));
  if (!data.audits.length) list.append(node("p", "No audits yet.", "muted"));
  for (const audit of data.audits) {
    const line = node("div", undefined, "summary");
    line.append(node("span", audit.site + " · " + audit.operator.name + " · " + dateText(audit.started_at)),
      action(audit.status === "draft" ? "Resume draft" : "View · " + audit.failed + " failed",
        async () => showAudit(await json("/audits/" + audit.id))));
    list.append(line);
  }
}

function showPublisher() {
  const current = session.checklist;
  const box = panel("Publish opening checklist", current
    ? "Current version published " + dateText(current.published_at) + " by " + current.published_by.name
    : "Set the opening checks for this pilot store.");
  const form = node("form", undefined, "stack");
  function input(value, maxLength, type = "text") {
    const element = node("input");
    element.type = type;
    element.value = value;
    element.required = true;
    if (type === "number") element.step = "any";
    else element.maxLength = maxLength;
    return element;
  }
  const site = input(current?.site || "", 100);
  const source = input(current?.source || "", 240);
  const chiller = current?.stations.find((station) => station.kind === "temperature");
  const min = input(chiller?.min_c ?? "", 0, "number");
  const max = input(chiller?.max_c ?? "", 0, "number");
  form.append(field("Pilot store name", site), field("Approved SOP or rule reference", source));
  const ranges = node("div", undefined, "grid");
  ranges.append(field("Chiller minimum (°C)", min), field("Chiller maximum (°C)", max));
  form.append(ranges);
  const notes = new Map();
  const stations = node("div", undefined, "grid");
  for (const station of session.stations) {
    const note = node("textarea");
    note.required = true;
    note.maxLength = 300;
    note.value = current?.stations.find((item) => item.id === station.id)?.prompt || station.prompt;
    notes.set(station.id, note);
    stations.append(field(station.name, note));
  }
  const publish = node("button", "Publish checklist", "primary");
  form.append(stations, publish);
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    publish.disabled = true;
    try {
      session.checklist = await json("/checklist", "PUT", {
        site: site.value, source: source.value, min_c: min.valueAsNumber, max_c: max.valueAsNumber,
        notes: Object.fromEntries([...notes].map(([id, note]) => [id, note.value])),
        expected_version: current?.version || null,
      });
      resetWork();
      showPublisher();
      tell("Checklist published. New audits will use this version.");
    } catch (error) { tell(error.message, true); }
    finally { publish.disabled = false; }
  });
  box.append(form);
}

function showAudit(audit) {
  resetWork();
  const inHQ = activeView === "review";
  const base = "/audits/" + audit.id;
  const stations = audit.checklist.stations;
  const count = Object.keys(audit.observations).length;
  const box = panel(audit.checklist.site + " opening audit", "Rule source · " + audit.checklist.source);
  box.append(action(inHQ ? "Back to inbox" : "Back to checklist", () => openView(activeView)),
    node("small", "Rule version " + audit.checklist.version),
    node("p", audit.status === "draft" ? count + " of 5 stations captured" : "Submitted " + dateText(audit.submitted_at)));
  const bar = node("progress");
  bar.max = 5;
  bar.value = count;
  bar.setAttribute("aria-label", "Stations captured");
  box.append(bar);
  if (inHQ && audit.status === "submitted") {
    box.append(action("Export audit and evidence", async () => {
      const url = URL.createObjectURL(await (await api(base + "/export")).blob());
      const link = node("a");
      link.href = url;
      link.download = "qsr-" + audit.id + ".zip";
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 30000);
    }, true));
  }
  for (const station of stations) {
    const card = node("article", undefined, "stack");
    const attempts = audit.observations[station.id] || [];
    const latest = attempts.at(-1);
    const reviews = audit.reviews[station.id] || [];
    card.append(node("h3", station.name), node("p", station.prompt),
      node("p", latest ? (latest.result === "passed" ? "Passed" : "Failed") + " · " +
        (station.kind === "temperature" ? latest.observation + " °C" : latest.observation ? "Confirmed" : "Issue reported")
        : "Evidence pending", "status " + (latest?.result || "pending")));
    if (latest?.note) card.append(node("p", latest.note, "muted"));
    for (const [index, attempt] of attempts.entries()) {
      const view = action("View capture " + (index + 1) + " · " + attempt.result, async () => {
        if (imageURL) URL.revokeObjectURL(imageURL);
        work.querySelector("img.evidence")?.remove();
        imageURL = URL.createObjectURL(await (await api(base + "/evidence/" + attempt.evidence)).blob());
        const image = node("img", undefined, "evidence");
        image.src = imageURL;
        image.alt = station.name + " inspection evidence";
        view.after(image);
      });
      card.append(view);
    }
    for (const review of reviews) {
      card.append(node("p", (review.status === "resolved" ? "Resolved" : "Follow-up required") +
        " · " + review.reviewer.name + " · " + review.note, "muted"));
    }
    if (audit.status === "draft" && !inHQ) {
      card.append(action(latest ? "Retake evidence" : "Capture evidence", () => capturePanel(audit, station), !latest));
    }
    if (inHQ && audit.status === "submitted" && latest?.result === "failed") {
      const reviewNote = node("textarea");
      reviewNote.maxLength = 500;
      const state = node("select");
      state.add(new Option("Follow-up required", "follow_up"));
      state.add(new Option("Resolved", "resolved"));
      card.append(field("Review outcome", state), field("Review note", reviewNote),
        action("Save review", async () => {
          if (!reviewNote.value.trim()) throw new Error("Enter a review note.");
          showAudit(await json(base + "/reviews/" + station.id, "PUT", {
            revision: audit.revision, status: state.value, note: reviewNote.value,
          }));
          tell("Review saved.");
        }));
    }
    work.append(card);
  }
  if (!inHQ && audit.status === "draft") {
    const submit = action("Submit to HQ", async () => {
      showAudit(await json(base + "/submit", "POST", { revision: audit.revision }));
      tell("Audit submitted to HQ.");
    }, true);
    submit.disabled = count < stations.length;
    work.append(submit);
  }
}

function capturePanel(audit, station) {
  resetWork();
  const box = panel(station.name, station.prompt);
  const video = node("video");
  video.autoplay = true;
  video.muted = true;
  video.playsInline = true;
  video.hidden = true;
  const preview = node("img", undefined, "evidence");
  preview.alt = "Captured " + station.name;
  preview.hidden = true;
  let jpeg = "";
  const observation = node(station.kind === "temperature" ? "input" : "select");
  if (station.kind === "temperature") {
    observation.type = "number";
    observation.step = "any";
    observation.inputMode = "decimal";
  } else {
    observation.add(new Option("Choose an observation", ""));
    observation.add(new Option("Meets the check", "yes"));
    observation.add(new Option("Issue found", "no"));
  }
  const note = node("textarea");
  note.maxLength = 300;
  const capture = action("Take photo", () => {
    if (!video.videoWidth || !video.videoHeight) throw new Error("Wait for the camera preview.");
    if (!stream) throw new Error("Open the camera to take a new photo.");
    const canvas = node("canvas");
    const scale = Math.min(1, 1100 / Math.max(video.videoWidth, video.videoHeight));
    canvas.width = Math.round(video.videoWidth * scale);
    canvas.height = Math.round(video.videoHeight * scale);
    canvas.getContext("2d").drawImage(video, 0, 0, canvas.width, canvas.height);
    let data = canvas.toDataURL("image/jpeg", .73);
    if (data.length > 700000) data = canvas.toDataURL("image/jpeg", .5);
    jpeg = data.split(",")[1];
    preview.src = data;
    preview.hidden = false;
    video.hidden = true;
    stream?.getTracks().forEach((track) => track.stop());
    stream = undefined;
  }, true);
  capture.disabled = true;
  const camera = action("Open camera", async () => {
    if (!navigator.mediaDevices?.getUserMedia) throw new Error("Open this page over HTTPS to use the camera.");
    stream?.getTracks().forEach((track) => track.stop());
    const incoming = await navigator.mediaDevices.getUserMedia({ video: { facingMode: { ideal: "environment" } }, audio: false });
    if (!video.isConnected) {
      incoming.getTracks().forEach((track) => track.stop());
      return;
    }
    stream = incoming;
    video.srcObject = stream;
    video.hidden = false;
    preview.hidden = true;
    await video.play();
    capture.disabled = false;
  });
  const path = "/audits/" + audit.id + "/stations/" + station.id;
  if (pendingCapture?.path === path) {
    const saved = pendingCapture.body;
    jpeg = saved.jpeg;
    preview.src = "data:image/jpeg;base64," + jpeg;
    preview.hidden = false;
    observation.value = station.kind === "temperature" ? saved.observation : saved.observation ? "yes" : "no";
    note.value = saved.note;
  }
  box.append(action("Back to audit", () => showAudit(audit)), camera, capture, video, preview,
    field(station.kind === "temperature" ? "Observed temperature (°C)" : "Observation", observation),
    field("Notes (optional)", note), action("Save evidence", async () => {
      if (!jpeg) throw new Error("Take a photo before saving.");
      if (!observation.value) throw new Error("Enter the observed result before saving.");
      const value = station.kind === "temperature" ? observation.valueAsNumber : observation.value === "yes";
      const previous = pendingCapture?.path === path ? pendingCapture.body : null;
      const id = previous && previous.jpeg === jpeg && previous.observation === value && previous.note === note.value
        ? previous.id : crypto.randomUUID();
      pendingCapture = { path, body: { id, jpeg, observation: value, note: note.value, revision: audit.revision } };
      const updated = await json(path, "PUT", pendingCapture.body);
      pendingCapture = undefined;
      showAudit(updated);
      tell("Evidence saved.");
    }, true));
}

$("sign-in").addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = $("sign-in").querySelector("button");
  button.disabled = true;
  try {
    key = $("key").value.trim();
    session = await json("/session");
    $("key").value = "";
    $("identity").textContent = session.actor.name + (session.checklist ? " · " + session.checklist.site : "");
    $("sign-in").hidden = true;
    $("sign-out").hidden = false;
    $("views").hidden = false;
    const choices = [["operate", "Store checklist"], ["review", "HQ inbox"], ["publish", "Publish rules"]]
      .filter(([scope]) => session.scopes.includes("qsr_opening:" + scope));
    for (const [scope, label] of choices) $("views").append(action(label, () => openView(scope)));
    tell("");
    await openView(choices[0][0]);
  } catch (error) { tell(error.message, true); }
  finally { button.disabled = false; }
});

$("sign-out").addEventListener("click", () => location.reload());
window.addEventListener("pagehide", () => stream?.getTracks().forEach((track) => track.stop()));
