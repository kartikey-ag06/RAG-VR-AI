"use strict";
const endpoint = "/api/v1/packs/cold_chain";
const $ = (id) => document.getElementById(id);
const work = $("work");
const labels = { pending: "Pending", accepted: "Accepted", hold: "Quarantine hold", released: "Released by QA", rejected: "Rejected by QA" };
let key = "";
let view;
let stream;
let previewVideo;
let unsaved;
let pendingReview;
const imageURLs = new Set();

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function say(text, error = false) {
  $("message").textContent = text;
  $("message").dataset.error = String(error);
}

async function api(path, method = "GET", body) {
  let reply;
  try {
    reply = await fetch(endpoint + path, {
      method, cache: "no-store", headers: {
        Authorization: "Bearer " + key, ...(body === undefined ? {} : { "Content-Type": "application/json" }),
      }, body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new Error("Connection lost. Keep this page open and retry after reconnecting.");
  }
  if (!reply.ok) {
    const data = await reply.json().catch(() => ({}));
    const detail = typeof data.detail === "string" ? data.detail : data.detail?.[0]?.msg;
    throw new Error(data.error === "not found" ? detail || "Not found" : data.error || detail || "Request failed (" + reply.status + ")");
  }
  return reply;
}

async function json(...args) {
  return (await api(...args)).json();
}

function button(text, fn, primary = false) {
  const control = element("button", text, primary ? "primary" : "");
  control.type = "button";
  control.addEventListener("click", async () => {
    control.disabled = true;
    say("");
    try { await fn(); } catch (error) { say(error.message, true); }
    finally { control.disabled = false; }
  });
  return control;
}

function field(label, control) {
  control.setAttribute("aria-label", label);
  const wrapper = element("label", label);
  wrapper.append(control);
  return wrapper;
}

function input(type = "text", value = "", required = true, max = 80) {
  const control = element("input");
  control.type = type;
  control.value = value;
  control.required = required;
  if (type === "text") control.maxLength = max;
  if (type === "number") control.step = "any";
  return control;
}

function status(value) {
  return element("span", labels[value], "pill " + value);
}

function stopCamera() {
  stream?.getTracks().forEach((track) => track.stop());
  stream = undefined;
  if (previewVideo) previewVideo.srcObject = null;
  previewVideo = undefined;
}

function clear() {
  stopCamera();
  for (const url of imageURLs) URL.revokeObjectURL(url);
  imageURLs.clear();
  work.replaceChildren();
}

function panel(title, description) {
  const section = element("section", undefined, "stack");
  section.append(element("h2", title));
  if (description) section.append(element("p", description, "muted"));
  work.append(section);
  return section;
}

function attachForm(panel, label, submit) {
  const form = element("form", undefined, "stack");
  const save = element("button", label, "primary");
  save.type = "submit";
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    save.disabled = true;
    say("");
    try { await submit(); } catch (error) { say(error.message, true); }
    finally { save.disabled = false; }
  });
  panel.append(form);
  return { form, save };
}

async function open(next) {
  view = next;
  clear();
  if (next === "publish") return showRules(await json("/rules"));
  const heading = panel(next === "review" ? "QA quarantine queue" : "Purchase orders");
  const result = await json("/orders" + (next === "review" ? "?holds_only=true" : ""));
  if (view !== next || !heading.isConnected) return;
  if (next === "receive") heading.append(button("Import purchase order", showImport, true));
  if (next === "review") {
    heading.append(button("Show all purchase orders", async () => {
      const all = await json("/orders");
      heading.replaceChildren(element("h2", "All purchase orders"),
        button("Back to quarantine queue", () => open("review")));
      appendOrders(heading, all.orders);
    }));
  }
  appendOrders(heading, result.orders);
}

function appendOrders(section, orders) {
  if (!orders.length) section.append(element("p", view === "review" ? "No matching purchase orders." : "No purchase orders have been imported.", "muted"));
  for (const order of orders) {
    const row = element("div", undefined, "summary");
    const details = element("div", undefined, "wrap");
    details.append(element("strong", order.number + " · " + order.site),
      element("p", order.counts.pending + " pending · " + order.counts.hold + " on hold", "muted"));
    row.append(details, button("Open " + order.number, async () => showOrder(await json("/orders/" + order.id))));
    section.append(row);
  }
}

function showImport() {
  clear();
  const section = panel("Import purchase order", "Upload a CSV with pallet_id, sku and optional expected_lot columns. Each SKU needs a published rule.");
  const number = input();
  const site = input("text", "", true, 120);
  const file = input("file");
  file.accept = ".csv,text/csv";
  const { form, save } = attachForm(section, "Import pallets", async () => {
    if (file.files[0].size > 80_000) throw new Error("Choose a CSV file up to 80 KB.");
    showOrder(await json("/orders", "POST", { number: number.value, site: site.value, csv_text: await file.files[0].text() }));
    say("Purchase order is ready for receiving.");
  });
  form.append(field("Purchase order number", number), field("Receiving site", site), field("Pallet CSV", file), save);
  section.append(button("Back to purchase orders", () => open("receive")));
}

function showRules(data) {
  if (view !== "publish") return;
  clear();
  const list = panel("Published SKU rules", "New purchase orders use the current rules. Imported orders retain the versions they started with.");
  list.append(button("Add SKU rule", () => editRule(), true));
  for (const rule of data.rules) {
    const row = element("div", undefined, "summary");
    row.append(element("span", rule.sku + " · " + rule.min_c + " to " + rule.max_c + " °C · " + rule.shelf_days + " shelf-life days"),
      button("Edit " + rule.sku, () => editRule(rule)));
    list.append(row);
  }
}

function editRule(rule) {
  clear();
  const section = panel(rule ? "Publish a new version" : "Publish SKU rule", "Use the approved receiving SOP for this SKU.");
  const sku = input("text", rule?.sku || "");
  sku.readOnly = Boolean(rule);
  const source = input("text", rule?.source || "", true, 240);
  const min = input("number", rule?.min_c ?? "");
  const max = input("number", rule?.max_c ?? "");
  const life = input("number", rule?.shelf_days ?? "");
  life.step = "1";
  life.min = "0";
  const { form, save } = attachForm(section, "Publish rule", async () => {
    await json("/rules", "PUT", {
      sku: sku.value, source: source.value, min_c: min.valueAsNumber, max_c: max.valueAsNumber,
      shelf_days: life.valueAsNumber, expected_version: rule?.version || null,
    });
    await open("publish");
    say("Receiving rule published.");
  });
  const settings = element("div", undefined, "grid");
  settings.append(field("Minimum temperature (°C)", min), field("Maximum temperature (°C)", max), field("Minimum shelf-life days", life));
  form.append(field("SKU", sku), field("Approved SOP reference", source), settings, save);
  section.append(button("Back to SKU rules", () => open("publish")));
}

function showOrder(order) {
  clear();
  const base = "/orders/" + order.id;
  const section = panel(order.number + " · " + order.site, view === "review" ? "Pallet results and QA dispositions" : "Inspect the expected pallets and review their status.");
  const actions = element("div", undefined, "actions");
  actions.append(button("Back to list", () => open(view)), button("Refresh order", async () => showOrder(await json(base))));
  if (view === "review") actions.append(button("Export order and evidence", async () => {
    const response = await api(base + "/export");
    const url = URL.createObjectURL(await response.blob());
    const link = element("a");
    link.href = url;
    link.download = "cold-chain-" + order.id + ".zip";
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 30000);
  }));
  section.append(actions);
  const filter = input("search", "", false);
  section.append(field("Find pallet ID or SKU", filter));
  const list = element("div");
  const pallets = Object.values(order.pallets);
  function renderPallets() {
    list.replaceChildren();
    const query = filter.value.trim().toUpperCase();
    for (const pallet of pallets) {
      if (query && !pallet.id.includes(query) && !pallet.sku.includes(query)) continue;
      list.append(palletCard(order, pallet));
    }
    if (!list.children.length) list.append(element("p", "No pallets match this search."));
  }
  filter.addEventListener("input", renderPallets);
  renderPallets();
  work.append(list);
}

function palletCard(order, pallet, allowActions = true) {
  const card = element("article", undefined, "stack");
  const summary = element("div", undefined, "summary");
  summary.append(element("h3", pallet.id + " · " + pallet.sku, "wrap"), status(pallet.status));
  const rule = order.rules[pallet.sku];
  card.append(summary, element("p", rule.min_c + " to " + rule.max_c + " °C · minimum " + rule.shelf_days + " shelf-life days", "muted"));
  if (pallet.expected_lot) card.append(element("p", "Expected lot " + pallet.expected_lot));
  if (pallet.inspection) {
    const inspection = pallet.inspection;
    const temp = inspection.temperature_c == null ? "unverified" : inspection.temperature_c + " °C";
    card.append(element("p", "Recorded lot " + (inspection.lot || "unverified") + " · expiry " + (inspection.expires_on || "unverified") +
      " · temperature " + temp + " · indicator " + inspection.indicator),
      element("small", "Inspected by " + inspection.by.name + " · " + new Date(inspection.at).toLocaleString() + " · SOP " + rule.source, "wrap"));
    if (inspection.note) card.append(element("p", inspection.note));
    if (inspection.hold_reasons.length) {
      const reasons = element("ul");
      for (const reason of inspection.hold_reasons) reasons.append(element("li", reason));
      card.append(reasons);
    }
    const image = element("img", undefined, "evidence");
    image.alt = "Photo evidence for " + pallet.id;
    image.hidden = true;
    card.append(button("View evidence", async () => {
      const response = await api("/orders/" + order.id + "/evidence/" + inspection.evidence);
      if (!card.isConnected) return;
      const blob = await response.blob();
      if (!card.isConnected) return;
      if (image.src) {
        URL.revokeObjectURL(image.src);
        imageURLs.delete(image.src);
      }
      const url = URL.createObjectURL(blob);
      imageURLs.add(url);
      image.src = url;
      image.hidden = false;
    }), image);
  }
  if (pallet.disposition) {
    card.append(element("p", "QA decision by " + pallet.disposition.by.name + " · " + pallet.disposition.reason, "wrap"));
  }
  if (allowActions && view === "receive" && pallet.status === "pending") card.append(button("Inspect " + pallet.id, () => inspect(order, pallet), true));
  if (allowActions && view === "review" && pallet.status === "hold") card.append(button("Review " + pallet.id, () => review(order, pallet), true));
  return card;
}

function attachCapture(form, initial) {
  const video = element("video");
  video.muted = true;
  video.autoplay = true;
  video.playsInline = true;
  video.hidden = true;
  const photo = element("img", undefined, "evidence");
  photo.alt = "Pallet evidence preview";
  photo.hidden = !initial;
  let jpeg = initial || "";
  if (jpeg) photo.src = "data:image/jpeg;base64," + jpeg;
  const take = button("Take photo", () => {
    if (!stream || !video.videoWidth) throw new Error("Wait for the camera preview.");
    const scale = Math.min(1, 1100 / Math.max(video.videoWidth, video.videoHeight));
    const canvas = element("canvas");
    canvas.width = Math.round(video.videoWidth * scale);
    canvas.height = Math.round(video.videoHeight * scale);
    canvas.getContext("2d").drawImage(video, 0, 0, canvas.width, canvas.height);
    let uri = canvas.toDataURL("image/jpeg", .72);
    if (uri.length > 700000) uri = canvas.toDataURL("image/jpeg", .5);
    if (uri.length > 700000) throw new Error("Move closer to the label and retake the photo.");
    jpeg = uri.split(",")[1];
    photo.src = uri;
    photo.hidden = false;
    video.hidden = true;
    stopCamera();
  });
  take.disabled = true;
  const openCamera = button("Open camera", async () => {
    if (!navigator.mediaDevices?.getUserMedia) throw new Error("Open this page over HTTPS to use the camera.");
    stopCamera();
    take.disabled = true;
    const camera = await navigator.mediaDevices.getUserMedia({video: {facingMode: {ideal: "environment"}}, audio: false});
    if (!video.isConnected) {
      camera.getTracks().forEach((track) => track.stop());
      return;
    }
    stream = camera;
    previewVideo = video;
    video.hidden = false;
    video.srcObject = camera;
    take.disabled = false;
    video.play().catch((error) => {
      if (stream === camera && video.isConnected) say("Camera preview could not start. Reopen the camera. " + error.message, true);
    });
  });
  const controls = element("div", undefined, "actions");
  controls.append(openCamera, take);
  form.append(controls, video, photo);
  return () => jpeg;
}

function palletPath(order, pallet) {
  return "/orders/" + order.id + "/pallets/" + encodeURIComponent(pallet.id);
}

function inspect(order, pallet) {
  clear();
  const path = palletPath(order, pallet) + "/inspect";
  const saved = unsaved?.path === path ? unsaved.body : {};
  const section = panel("Inspect " + pallet.id, "Capture the pallet label or temperature evidence. Leave unreadable values blank to send this pallet to QA.");
  const lot = input("text", saved.lot || "", false);
  const expiry = input("date", saved.expires_on || "", false);
  const temperature = input("number", saved.temperature_c ?? "", false);
  const indicator = element("select");
  indicator.required = true;
  indicator.add(new Option("Select indicator result", ""));
  indicator.add(new Option("Clear", "clear"));
  indicator.add(new Option("Excursion shown", "tripped"));
  indicator.add(new Option("Missing or unreadable", "unreadable"));
  indicator.value = saved.indicator || "";
  const note = element("textarea");
  note.value = saved.note || "";
  note.maxLength = 500;
  const { form, save } = attachForm(section, "Save inspection", async () => {
    const jpeg = getJpeg();
    if (!jpeg) throw new Error("Take a photo before saving.");
    const body = { lot: lot.value.trim() || null, expires_on: expiry.value || null,
      temperature_c: temperature.value ? temperature.valueAsNumber : null, indicator: indicator.value,
      note: note.value.trim(), jpeg, revision: order.revision };
    const prior = unsaved?.path === path ? unsaved.body : null;
    body.id = prior && Object.keys(body).every((key) => key === "revision" || body[key] === prior[key]) ? prior.id : crypto.randomUUID();
    unsaved = { path, body };
    const updated = await json(path, "PUT", body);
    unsaved = undefined;
    showOrder(updated);
    say(updated.pallets[pallet.id].status === "hold" ? "Pallet placed on quarantine hold for QA." : "Pallet accepted.");
  });
  const inputs = element("div", undefined, "grid");
  inputs.append(field("Observed lot", lot), field("Expiry date", expiry), field("Observed temperature (°C)", temperature), field("Temperature indicator", indicator));
  form.append(inputs, field("Notes (optional)", note));
  const getJpeg = attachCapture(form, saved.jpeg);
  form.append(save);
  section.append(button("Back to order", () => showOrder(order)));
}

function review(order, pallet) {
  clear();
  work.append(palletCard(order, pallet, false));
  const path = palletPath(order, pallet) + "/review";
  const previous = pendingReview?.path === path ? pendingReview.body : {};
  const section = panel("QA disposition for " + pallet.id, "Use the approved SOP to decide whether the held pallet can be released.");
  const decision = element("select");
  decision.required = true;
  decision.add(new Option("Select disposition", ""));
  decision.add(new Option("Reject pallet", "reject"));
  decision.add(new Option("Release under QA authority", "release"));
  decision.value = previous.decision || "";
  const reason = element("textarea");
  reason.required = true;
  reason.maxLength = 500;
  reason.value = previous.reason || "";
  const { form, save } = attachForm(section, "Record disposition", async () => {
    const comment = reason.value.trim();
    if (!comment) throw new Error("Enter the reason for this disposition.");
    const prior = pendingReview?.path === path ? pendingReview.body : null;
    const id = prior?.decision === decision.value && prior.reason === comment ? prior.id : crypto.randomUUID();
    pendingReview = { path, body: { id, revision: order.revision, decision: decision.value, reason: comment } };
    showOrder(await json(path, "PUT", pendingReview.body));
    pendingReview = undefined;
    say("QA disposition recorded.");
  });
  form.append(field("Disposition", decision), field("QA reason", reason), save);
  section.append(button("Back to order", () => showOrder(order)));
}

$("sign-in").addEventListener("submit", async (event) => {
  event.preventDefault();
  const submit = $("sign-in").querySelector("button");
  submit.disabled = true;
  try {
    key = $("key").value.trim();
    const session = await json("/session");
    $("identity").textContent = session.actor.name;
    $("key").value = "";
    $("sign-in").hidden = true;
    $("sign-out").hidden = false;
    $("views").hidden = false;
    const choices = [["receive", "Receiving"], ["review", "QA quarantine"], ["publish", "SKU rules"]]
      .filter(([scope]) => session.scopes.includes("cold_chain:" + scope));
    for (const [scope, label] of choices) $("views").append(button(label, () => open(scope)));
    say("");
    await open(choices[0][0]);
  } catch (error) { say(error.message, true); }
  finally { submit.disabled = false; }
});
$("sign-out").addEventListener("click", () => location.reload());
window.addEventListener("pagehide", stopCamera);
