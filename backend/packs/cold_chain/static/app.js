"use strict";
const endpoint = "/api/v1/packs/cold_chain";
const $ = (id) => document.getElementById(id);
const work = $("work");
const workspacePage = location.pathname.split("/")[2];
if (workspacePage === "capture") $("page-title").textContent = "Cold-Chain Phone Capture";
if (workspacePage === "admin") $("page-title").textContent = "Cold-Chain QA & Setup";
const labels = { pending: "Pending", accepted: "Accepted", hold: "Quarantine hold", released: "Released by QA", rejected: "Rejected by QA" };
let key = "";
let sopAuthoring = false;
let voiceFallback = false;
let cancelVoice;
let view;
let stream;
let previewVideo;
let unsaved;
let pendingReview;
let workspaceKey, workspace, syncTask, syncError, shellReady, displayedOrderId;
let syncBlocked = false;
let connectionLost = false;
let audioEnabled = false;
let stopAuditRefresh;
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
      method, cache: "no-store", signal: AbortSignal.timeout(25000), headers: {
        Authorization: "Bearer " + key, "X-VR-Token": key,
        ...(body === undefined || body instanceof FormData ? {} : { "Content-Type": "application/json" }),
      }, body: body === undefined || body instanceof FormData ? body : JSON.stringify(body),
    });
  } catch {
    connectionLost = true;
    throw Object.assign(new Error("Connection lost. Retry after reconnecting."), { network: true });
  }
  if (!reply.ok) {
    const data = await reply.json().catch(() => ({}));
    const detail = typeof data.detail === "string" ? data.detail : data.detail?.[0]?.msg;
    const error = new Error(data.error === "not found" ? detail || "Not found" : data.error || detail || "Request failed (" + reply.status + ")");
    error.status = reply.status;
    if ([502, 503, 504].includes(reply.status) && path.startsWith("/orders") && !path.endsWith("/voice")) {
      connectionLost = true;
      error.network = true;
    }
    throw error;
  }
  connectionLost = false;
  return reply;
}

async function json(...args) {
  return (await api(...args)).json();
}

function connected() {
  return navigator.onLine && !connectionLost;
}

function feedback(verification) {
  if (!verification?.hud) return;
  const cue = verification.hud;
  const display = $("hud");
  display.hidden = false;
  display.textContent = cue.headline;
  display.dataset.tone = cue.tone;
  if (!audioEnabled || !window.speechSynthesis || typeof SpeechSynthesisUtterance === "undefined") return;
  const voice = speechSynthesis.getVoices().find((item) => item.localService && /^en\b/i.test(item.lang));
  if (!connected() && !voice) return;
  const prompt = new SpeechSynthesisUtterance(cue.speech);
  if (voice) prompt.voice = voice;
  prompt.lang = "en";
  speechSynthesis.cancel();
  speechSynthesis.speak(prompt);
}

function queueStatus() {
  const count = workspace?.queue.length || 0;
  $("sync-state").textContent = syncError ? count + " queued · " + syncError
    : count ? count + " queued on this device" + (syncTask ? " · Syncing" : "")
      : workspace?.order ? (shellReady ? "Ready for offline receiving" : "Session saved on this device")
        : "Open a receiving session to prepare it for offline use.";
  $("sync-now").disabled = Boolean(syncTask) || !count;
}

async function rememberOrder(order) {
  if (!workspaceKey || view !== "receive" || !order.session_summary) return order;
  workspace = await ColdOffline.workspace(workspaceKey, (current) => {
    if (current.queue.length || (current.order?.id === order.id && current.order.revision > order.revision)) return current;
    return { ...current, order };
  });
  queueStatus();
  return workspace.order?.id === order.id ? ColdOffline.project(workspace) : order;
}

function syncQueue(force = false) {
  if (!workspaceKey || !navigator.onLine || (!force && !connected())) return Promise.resolve();
  if (syncTask) return syncTask;
  syncError = undefined;
  syncTask = (async () => {
    workspace = await ColdOffline.workspace(workspaceKey);
    if (!workspace?.queue.length) return;
    const id = workspace.order.id;
    const path = "/orders/" + id;
    let revision = (await json(path)).revision;
    while (workspace?.order?.id === id && workspace.queue.length) {
      const entry = workspace.queue[0];
      const reply = await json(path + "/pallets/" + encodeURIComponent(entry.palletId) + "/sync", "PUT",
        { ...entry.body, revision });
      revision = reply.order.revision;
      workspace = await ColdOffline.workspace(workspaceKey, (current) => {
        if (current.order?.id !== id || current.queue[0]?.body.id !== entry.body.id) return current;
        return { ...current, order: reply.order, queue: current.queue.slice(1) };
      });
    }
    syncBlocked = false;
  })().catch((error) => {
    syncBlocked = !error.network && error.status !== 429;
    syncError = error.network ? "Waiting for connection" : error.status === 429 ? "Waiting to retry sync" : error.message;
  }).finally(() => {
    syncTask = undefined;
    queueStatus();
    if (view === "receive" && displayedOrderId && workspace?.order?.id === displayedOrderId) {
      showOrder(ColdOffline.project(workspace));
    }
  });
  queueStatus();
  return syncTask;
}

async function queueInspection(order, pallet, body) {
  if (syncBlocked) throw new Error("Resolve the queued sync conflict before recording more pallets.");
  const capturedAt = new Date().toISOString();
  const payload = { ...body, captured_at: capturedAt };
  const verification = ColdOffline.preview(payload, pallet, order.rules[pallet.sku]);
  payload.expected_verdict = verification.verdict;
  workspace = await ColdOffline.workspace(workspaceKey, (current) => {
    const active = ColdOffline.project(current)?.session_summary;
    if (active?.id !== body.session_id || active.active_pallet_id !== pallet.id) {
      throw new Error("The offline session changed. Return to Receiving to reopen the active pallet.");
    }
    if (current.queue.length >= 64 || current.queue.filter((item) => item.palletId === pallet.id).length >= 32) {
      throw new Error("The offline queue is full. Reconnect and sync before adding captures.");
    }
    return { ...current, queue: [...current.queue, { palletId: pallet.id, body: payload, verification }] };
  });
  queueStatus();
  if (connected()) await syncQueue();
  const queued = workspace.queue.some((entry) => entry.body.id === body.id);
  const updated = ColdOffline.project(workspace);
  const recorded = updated.pallets[pallet.id].queue_receipts?.[body.id]?.verification;
  return { order: updated, verification: recorded || verification, queued };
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
  work.classList.remove("qa-review");
  displayedOrderId = undefined;
  stopCamera();
  cancelVoice?.();
  cancelVoice = undefined;
  ColdCompanion.cancel();
  stopAuditRefresh?.();
  stopAuditRefresh = undefined;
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
  $("receiving-controls").hidden = next !== "receive";
  $("hud").hidden = true;
  clear();
  if (next === "publish") return showRules(await json("/rules"));
  if (next === "receive" && workspace?.order && (!connected() || workspace.queue.length)) {
    return showOrder(ColdOffline.project(workspace));
  }
  const showAllFirst = next === "review" && workspacePage === "admin";
  const heading = panel(next === "review" ? (showAllFirst ? "Receiving orders" : "QA quarantine queue") : "Expected deliveries");
  const result = await json("/orders" + (next === "review" && !showAllFirst ? "?holds_only=true" : ""));
  if (view !== next || !heading.isConnected) return;
  if (next === "receive") heading.append(button("Import purchase order", showImport, true));
  if (next === "review") {
    heading.append(button(showAllFirst ? "Show quarantine queue" : "Show all purchase orders", async () => {
      const selected = await json("/orders" + (showAllFirst ? "?holds_only=true" : ""));
      if (!heading.isConnected) return;
      heading.replaceChildren(element("h2", showAllFirst ? "QA quarantine queue" : "All purchase orders"),
        button(showAllFirst ? "Show all purchase orders" : "Back to quarantine queue", () => open("review")));
      appendOrders(heading, selected.orders);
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
    row.append(details, button("Open " + order.number, async () => showOrder(await rememberOrder(await json("/orders/" + order.id)))));
    section.append(row);
  }
}

function showImport() {
  clear();
  const section = panel("Import purchase order", "Upload a CSV or JSON pallet list with pallet_id, sku and optional expected_lot. Each SKU needs a published rule.");
  const number = input();
  const site = input("text", "", true, 120);
  const file = input("file");
  file.accept = ".csv,.json,text/csv,application/json";
  const preview = element("div", undefined, "stack");
  async function manifestBody() {
    const selected = file.files[0];
    if (!selected) throw new Error("Choose a CSV or JSON pallet manifest.");
    if (!number.value.trim() || !site.value.trim()) throw new Error("Enter the PO number and receiving site.");
    if (selected.size > 80_000) throw new Error("Choose a manifest file up to 80 KB.");
    const text = await selected.text();
    const manifest = selected.name.toLowerCase().endsWith(".json") ? { pallets: JSON.parse(text) } : { csv_text: text };
    return { number: number.value, site: site.value, ...manifest };
  }
  const { form, save } = attachForm(section, "Import pallets", async () => {
    showOrder(await json("/orders", "POST", await manifestBody()));
    say("Purchase order is ready for receiving.");
  });
  form.addEventListener("input", () => preview.replaceChildren());
  form.append(field("Purchase order number", number), field("Receiving site", site), field("Pallet manifest", file),
    button("Preview manifest", async () => {
      const result = await json("/orders/preview", "POST", await manifestBody());
      const items = element("ul");
      for (const pallet of result.pallets.slice(0, 20)) {
        items.append(element("li", pallet.id + " · " + pallet.sku + (pallet.expected_lot ? " · lot " + pallet.expected_lot : "")));
      }
      preview.replaceChildren(element("p", result.pallets.length + " pallets" +
        (result.pallets.length > 20 ? " · showing first 20" : "")), items);
      if (result.missing_rules.length) preview.append(element("p", "Publish rules for " + result.missing_rules.join(", ") + "."));
    }), preview, save);
  section.append(button("Back to purchase orders", () => open("receive")));
}

function showRules(data) {
  if (view !== "publish") return;
  clear();
  const list = panel("Published SKU rules", "New purchase orders use the current rules. Imported orders retain the versions they started with.");
  list.append(button("Add SKU rule", () => editRule(undefined, sopAuthoring), true));
  for (const rule of data.rules) {
    const row = element("div", undefined, "summary");
    row.append(element("span", rule.sku + " · " + rule.min_c + " to " + rule.max_c + " °C · " + rule.shelf_days + " shelf-life days"),
      button("Edit " + rule.sku, () => editRule(rule, Boolean(rule.sop_uid))));
    if (sopAuthoring && !rule.sop_uid) row.append(button("Link SOP for " + rule.sku, () => editRule(rule, true)));
    list.append(row);
  }
}

function editRule(rule, linked) {
  clear();
  const section = panel(rule ? "Publish a new version" : "Publish SKU rule", "Use the approved receiving SOP for this SKU.");
  if (linked && !sopAuthoring) {
    section.append(element("p", "Use a Cold-Chain publisher key with SOP access from Admin Centre."),
      button("Back to SKU rules", () => open("publish")));
    return;
  }
  const sku = input("text", rule?.sku || "");
  sku.readOnly = Boolean(rule);
  const source = input("text", rule?.source || "", true, 240);
  const min = input("number", rule?.min_c ?? "");
  const max = input("number", rule?.max_c ?? "");
  const life = input("number", rule?.shelf_days ?? "");
  life.step = "1";
  life.min = "0";
  const { form, save } = attachForm(section, "Publish rule", async () => {
    await json(linked ? "/sop/rules" : "/rules", "PUT", {
      sku: sku.value, source: source.value, min_c: min.valueAsNumber, max_c: max.valueAsNumber,
      shelf_days: life.valueAsNumber, expected_version: rule?.version || null, ...citation(),
    });
    await open("publish");
    say("Receiving rule published.");
  });
  const settings = element("div", undefined, "grid");
  settings.append(field("Minimum temperature (°C)", min), field("Maximum temperature (°C)", max), field("Minimum shelf-life days", life));
  form.append(field("SKU", sku), field("Approved SOP reference", source), settings);
  const citation = linked ? sopFields(section, form, rule, {sku, source, min_c: min, max_c: max, shelf_days: life}) : () => ({});
  form.append(save);
  section.append(button("Back to SKU rules", () => open("publish")));
}

function sopFields(section, form, rule, controls) {
  const pdf = input("file");
  pdf.accept = ".pdf,application/pdf";
  const documentList = element("select");
  documentList.required = true;
  documentList.add(new Option("Load indexed SOP PDFs", ""));
  const page = input("number", rule?.sop_page ?? "");
  page.min = "1";
  page.step = "1";
  const excerpt = element("textarea");
  excerpt.required = true;
  excerpt.maxLength = 360;
  excerpt.value = rule?.sop_excerpt || "";
  const clause = input("text", rule?.sop_clause_id || "");
  const product = input("text", rule?.product_name || "", true, 120);
  const gtin = input("text", rule?.gtin || "", false, 14);
  gtin.inputMode = "numeric";
  const bay = input("text", rule?.assigned_bay || "", true, 32);
  const quarantine = input("text", rule?.quarantine_zone || "", true, 32);
  const strip = element("select");
  for (const value of ["WHITE", "GREEN", "INTACT"]) strip.add(new Option(value, value));
  strip.value = rule?.strip_pass_state || "WHITE";
  const preview = element("pre", undefined, "wrap");
  const drafts = element("div", undefined, "stack");
  preview.style.whiteSpace = "pre-wrap";
  preview.hidden = true;
  const upload = attachForm(section, "Upload SOP PDF", async () => {
    const data = new FormData();
    data.append("file", pdf.files[0]);
    await json("/sop/documents", "POST", data);
    pdf.value = "";
    say("SOP queued for indexing. Refresh the indexed PDF list when it is ready.");
  });
  upload.form.append(field("SOP PDF", pdf), upload.save);
  section.insertBefore(upload.form, form);
  const refresh = button("Refresh indexed PDFs", async () => {
    const selected = documentList.value || rule?.sop_uid;
    const { documents } = await json("/sop/documents");
    documentList.replaceChildren(new Option("Choose an indexed SOP PDF", ""));
    for (const doc of documents) documentList.add(new Option(doc.title, doc.uid));
    if (documents.some((doc) => doc.uid === selected)) documentList.value = selected;
  });
  if (rule?.sop_uid) documentList.add(new Option(rule.sop_title, rule.sop_uid, true, true));
  for (const control of [documentList, page]) control.addEventListener("change", () => {
    preview.hidden = true;
    drafts.replaceChildren();
  });
  form.append(field("Product name", product), field("Barcode GTIN (optional)", gtin),
    field("Indexed SOP PDF", documentList), refresh, field("SOP page", page),
    button("Preview SOP page", async () => {
      if (!documentList.value || !page.valueAsNumber) throw new Error("Choose an indexed PDF and enter its page number.");
      const result = await json("/sop/documents/" + documentList.value + "/pages/" + page.valueAsNumber);
      preview.textContent = result.text || "No indexed text on this page.";
      preview.hidden = false;
      const candidates = (result.drafts || []).filter((draft) => !rule || draft.sku.toUpperCase() === rule.sku);
      drafts.replaceChildren(element("h3", "Rule drafts"), element("p", candidates.length
        ? "Select a draft to review and edit before publishing."
        : "No complete labelled rule was found. Enter the rule from the approved SOP.", "muted"));
      for (const draft of candidates) {
        const summary = draft.sku + " · " + draft.min_c + " to " + draft.max_c + " °C · " + draft.shelf_days
          + " days · " + draft.sop_clause_id;
        drafts.append(button("Review draft for " + summary, () => {
          for (const [name, control] of Object.entries({
            ...controls, product_name: product, gtin, assigned_bay: bay, quarantine_zone: quarantine,
            sop_clause_id: clause, sop_excerpt: excerpt, strip_pass_state: strip,
          })) control.value = draft[name] ?? "";
          say("Draft loaded. Check each field against the SOP before publishing.");
        }));
      }
    }), preview, drafts, field("SOP clause identifier", clause), field("Exact excerpt including the clause identifier", excerpt),
    field("Passing strip state", strip), field("Assigned bay", bay), field("Quarantine zone", quarantine));
  return () => ({
    product_name: product.value, gtin: gtin.value.trim() || null, sop_uid: documentList.value, sop_page: page.valueAsNumber,
    sop_clause_id: clause.value, sop_excerpt: excerpt.value, strip_pass_state: strip.value,
    assigned_bay: bay.value, quarantine_zone: quarantine.value,
  });
}

const zones = { CHILLED_2_TO_8C: "Chilled (2 to 8 °C)", SUBZERO_MINUS_20C: "Sub-zero (−20 °C)" };

function showOrder(order) {
  clear();
  displayedOrderId = order.id;
  const base = "/orders/" + order.id;
  const section = panel(order.number + " · " + order.site, view === "review" ? "Pallet results and QA dispositions" : "Inspect the expected pallets and review their status.");
  const actions = element("div", undefined, "actions");
  actions.append(button("Back to list", () => open(view)), button("Refresh order", async () => {
    if (view === "receive" && workspace?.order?.id === order.id && (!connected() || workspace.queue.length)) {
      await syncQueue(true);
      return showOrder(ColdOffline.project(workspace));
    }
    showOrder(await rememberOrder(await json(base)));
  }));
  async function download(suffix, extension) {
    const response = await api(base + suffix);
    const url = URL.createObjectURL(await response.blob());
    const link = element("a");
    link.href = url;
    link.download = "cold-chain-" + order.id + extension;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 30000);
  }
  if (view === "review") actions.append(
    button("Export order and evidence", () => download("/export", ".zip")),
    button("Export audit CSV", () => download("/audit.csv", ".csv")));
  section.append(actions);
  const session = order.session_summary;
  if (session) {
    section.append(element("h3", session.complete ? "Receiving complete" : "Receiving session"),
      element("p", zones[session.warehouse_zone] + " · " + session.passed + " accepted · "
        + session.quarantined + " quarantined · " + session.pending + " pending · " + session.retries + " retries"));
    if (!session.complete) section.append(element("p", "Active pallet " + session.active_pallet_id
      + " · " + session.pallet_index + " of " + session.total));
  } else if (view === "receive" && Object.values(order.pallets).some((p) => p.status === "pending")) {
    const zone = element("select");
    for (const [id, label] of Object.entries(zones)) zone.add(new Option(label, id));
    section.append(field("Warehouse zone", zone), button("Start receiving session", async () => {
      showOrder(await rememberOrder(await json(base + "/receiving-session", "POST", { warehouse_zone: zone.value })));
    }, true));
  }
  const filter = input("search", "", false);
  section.append(field("Find pallet ID or SKU", filter));
  const list = element("div");
  const pallets = (order.pallet_sequence || Object.keys(order.pallets).sort()).map((id) => order.pallets[id]);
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
  if (view === "review") attachAuditLog(order, section, list);
}

const verdictLabels = { PASS: "PASS", QUARANTINE: "QUARANTINE", RETRY_WIPE_OR_VOICE: "RETRY" };
const auditEventLabels = {
  inspection_synced: "OFFLINE SYNC", inspection_recorded: "INSPECTION",
  inspection_retry: "RETRY", logger_reading_attached: "LOGGER READING", qa_disposition: "QA REVIEW",
};

function auditRecords(order) {
  const rows = [];
  for (const pallet of Object.values(order.pallets)) {
    const seen = new Set();
    for (const event of pallet.audit_events || []) {
      rows.push({ ...event, id: event.capture_id || event.event_id, pallet,
        captured_at: event.captured_at || event.event_at, source: event.evidence_source,
        clause: event.sop_clause, destination: event.verification?.destination });
      if (event.capture_id) seen.add(event.capture_id);
    }
    const inspection = pallet.inspection;
    const receipts = pallet.queue_receipts || {};
    for (const [id, record] of Object.entries(receipts)) {
      if (seen.has(id)) continue;
      const terminal = id === inspection?.id ? inspection : null;
      rows.push({ ...record, id, pallet, lot: record.lot || terminal?.lot,
        source: record.evidence_source || terminal?.evidence_source,
        verdict: record.verification.verdict, clause: record.verification.cited_sop_clause,
        destination: record.verification.destination });
    }
    if (inspection && !receipts[inspection.id] && !seen.has(inspection.id)) {
      rows.push({ ...inspection, pallet, source: inspection.evidence_source, captured_at: inspection.at,
        verdict: inspection.verification?.verdict || (inspection.hold_reasons.length ? "QUARANTINE" : "PASS"),
        clause: inspection.verification?.cited_sop_clause, destination: inspection.verification?.destination });
    }
    const retry = pallet.last_retry;
    if (retry && !receipts[retry.id] && !seen.has(retry.id)) {
      rows.push({ ...retry, pallet, captured_at: retry.at, verdict: retry.verification.verdict,
        clause: retry.verification.cited_sop_clause });
    }
  }
  return rows.sort((a, b) => b.captured_at.localeCompare(a.captured_at));
}

function evidencePreview(order, digest, container, alt, label) {
  const image = element("img", undefined, "evidence");
  image.alt = alt;
  image.hidden = true;
  container.append(button(label, async () => {
    if (!image.hidden) {
      image.hidden = true;
      return;
    }
    if (!image.src) {
      const response = await api("/orders/" + order.id + "/evidence/" + digest);
      const blob = await response.blob();
      if (!container.isConnected) return;
      const url = URL.createObjectURL(blob);
      imageURLs.add(url);
      image.src = url;
    }
    image.hidden = false;
  }), image);
}

function attachAuditLog(initial, section, pallets) {
  let order = initial;
  const audit = panel("Receiving log", "Verified captures and quarantine alerts for this purchase order.");
  audit.hidden = true;
  const controls = element("div", undefined, "grid audit-controls");
  const palletId = input("search", "", false);
  const verdict = element("select");
  verdict.add(new Option("All verdicts", ""));
  for (const [key, label] of [...Object.entries(verdictLabels), ...Object.entries(auditEventLabels)]) {
    verdict.add(new Option(label, key));
  }
  const list = element("div");
  const update = element("p", undefined, "muted");
  const filter = section.querySelector('input[type="search"]').parentElement;
  const tab = button("Open receiving log", () => {
    audit.hidden = !audit.hidden;
    pallets.hidden = filter.hidden = !audit.hidden;
    tab.textContent = audit.hidden ? "Open receiving log" : "Show pallets";
    if (!audit.hidden) return refresh();
  });
  const actions = section.querySelector(".actions");
  actions.append(tab);

  function render() {
    for (const img of list.querySelectorAll("img[src]")) {
      URL.revokeObjectURL(img.src);
      imageURLs.delete(img.src);
    }
    const query = palletId.value.trim().toUpperCase();
    const records = auditRecords(order).filter((row) => (!verdict.value || verdict.value === row.verdict
      || verdict.value === row.event_type)
      && (!query || row.pallet.id.includes(query) || row.pallet.sku.includes(query)));
    list.replaceChildren();
    if (!records.length) list.append(element("p", "No captures match these filters."));
    for (const record of records) {
      const card = element("article", undefined, "stack");
      const heading = element("div", undefined, "summary");
      const label = verdictLabels[record.verdict] || auditEventLabels[record.event_type] || "EVENT";
      heading.append(element("h3", record.pallet.id + " · " + record.pallet.sku),
        element("strong", label, "pill verdict-" + (record.verdict || "EVENT")));
      const captured = new Date(record.captured_at);
      card.append(heading, element("p", (record.event_type === "qa_disposition" ? "Reviewed " : "Captured ")
        + captured.toISOString().replace("T", " ").replace(/\.\d{3}Z$/, " UTC")
        + (record.source ? " · " + captureSource(record.source) : "")
        + (record.actor_id ? " · operator " + record.actor_id : "")
        + (record.lot ? " · Lot " + record.lot : ""), "wrap"));
      if (record.clause || record.destination) card.append(element("p",
        [record.clause && "SOP " + record.clause, record.destination].filter(Boolean).join(" · "), "wrap"));
      for (const reason of record.verification?.reasons || record.hold_reasons || []) card.append(element("p", reason));
      if (record.reason) card.append(element("p", record.reason));
      if (record.verdict === "QUARANTINE" && record.pallet.status === "hold") {
        card.append(button("Review " + record.pallet.id, () => review(order, record.pallet), true));
      }
      if (record.verdict === "QUARANTINE" && record.pallet.disposition) {
        card.append(element("p", "QA " + record.pallet.disposition.decision + " · " + record.pallet.disposition.reason));
      }
      if (record.evidence) evidencePreview(order, record.evidence, card, "Audit photo for " + record.pallet.id, "View audit photo");
      list.append(card);
    }
  }
  let refreshing = false;
  async function refresh() {
    if (refreshing) return;
    refreshing = true;
    try {
      const latest = await json("/orders/" + order.id);
      if (!audit.isConnected) return;
      if (latest.revision !== order.revision) {
        order = latest;
        render();
      }
      update.textContent = "Updated " + new Date().toLocaleTimeString();
    } finally { refreshing = false; }
  }
  controls.append(field("Filter audit by pallet or SKU", palletId), field("Filter by verdict", verdict));
  palletId.addEventListener("input", render);
  verdict.addEventListener("change", render);
  audit.append(controls, button("Refresh receiving log", refresh), update, list);
  render();
  const timer = setInterval(() => {
    if (!audit.hidden && !document.hidden) refresh().catch(() => {
      update.textContent = "Couldn’t refresh. Showing the last loaded captures.";
    });
  }, 15000);
  stopAuditRefresh = () => clearInterval(timer);
}

function palletCard(order, pallet, allowActions = true, separateEvidence = false) {
  const card = element("article", undefined, "stack");
  const summary = element("div", undefined, "summary");
  summary.append(element("h3", pallet.id + " · " + pallet.sku, "wrap"), status(pallet.status));
  const rule = order.rules[pallet.sku];
  card.append(summary, element("p", rule.min_c + " to " + rule.max_c + " °C · minimum " + rule.shelf_days + " shelf-life days", "muted"));
  if (pallet.queued) card.append(element("p", "Saved on this device · awaiting Core sync", "muted"));
  if (pallet.expected_lot) card.append(element("p", "Expected lot " + pallet.expected_lot));
  if (pallet.logger_reading) {
    const reading = pallet.logger_reading;
    card.append(element("p", "Logger " + reading.logger_id + " · max " + reading.max_recorded_c
      + " °C · " + (reading.excursion ? "excursion recorded" : "no excursion reported"), "wrap"));
  }
  if (pallet.inspection) {
    const inspection = pallet.inspection;
    const temp = inspection.temperature_c == null ? "unverified" : inspection.temperature_c + " °C";
    card.append(element("p", "Recorded lot " + (inspection.lot || "unverified") + " · expiry " + (inspection.expires_on || "unverified") +
      " · temperature " + temp + " · indicator " + inspection.indicator),
      element("small", "Inspected by " + inspection.by.name + " · " + new Date(inspection.at).toLocaleString() + " · SOP " + rule.source, "wrap"));
    if (inspection.verification) {
      const { destination, cited_sop_clause } = inspection.verification;
      card.append(element("p", destination + " · " + rule.sop_title + ", page " + rule.sop_page + " · " + cited_sop_clause, "wrap"));
    }
    if (inspection.note) card.append(element("p", inspection.note));
    if (inspection.hold_reasons.length) {
      const reasons = element("ul");
      for (const reason of inspection.hold_reasons) reasons.append(element("li", reason));
      card.append(reasons);
    }
    if (!separateEvidence) evidencePreview(order, inspection.evidence, card, "Photo evidence for " + pallet.id, "View evidence");
  }
  if (pallet.disposition) {
    card.append(element("p", "QA decision by " + pallet.disposition.by.name + " · " + pallet.disposition.reason, "wrap"));
  }
  if (allowActions && view === "receive" && pallet.status === "pending" && (!order.session_summary || !syncBlocked)
      && (!order.session_summary || order.session_summary.active_pallet_id === pallet.id)) {
    card.append(button("Inspect " + pallet.id, () => inspect(order, pallet), true));
  }
  if (allowActions && view === "review" && pallet.status === "hold") card.append(button("Review " + pallet.id, () => review(order, pallet), true));
  return card;
}

function attachCapture(form, initial, onPhoto) {
  const video = element("video");
  video.muted = true;
  video.autoplay = true;
  video.playsInline = true;
  video.hidden = true;
  const photo = element("img", undefined, "evidence");
  photo.alt = "Pallet evidence preview";
  photo.hidden = !initial.jpeg;
  let { jpeg, source } = initial;
  if (jpeg) photo.src = "data:image/jpeg;base64," + jpeg;
  const sourceText = element("p", source ? "Evidence · " + captureSource(source) : "", "muted");
  sourceText.setAttribute("role", "status");
  const file = input("file", "", false);
  file.accept = "image/jpeg,image/png,image/webp";
  let selection = 0;
  let videoSource = "PHONE_CAMERA";
  async function useFrame(frame, width, height, evidenceSource) {
    if (!form.isConnected) return;
    if (!width || !height) throw new Error("The evidence image has no visible frame.");
    const scale = Math.min(1, 1100 / Math.max(width, height));
    const canvas = element("canvas");
    canvas.width = Math.max(1, Math.round(width * scale));
    canvas.height = Math.max(1, Math.round(height * scale));
    canvas.getContext("2d").drawImage(frame, 0, 0, canvas.width, canvas.height);
    let uri = canvas.toDataURL("image/jpeg", .72);
    if (uri.length > 700000) uri = canvas.toDataURL("image/jpeg", .5);
    if (uri.length > 700000) throw new Error("Move closer to the label and retake the photo.");
    jpeg = uri.split(",")[1];
    source = evidenceSource;
    sourceText.textContent = "Evidence · " + captureSource(source);
    file.value = "";
    photo.src = uri;
    photo.hidden = false;
    video.hidden = true;
    take.disabled = true;
    stopCamera();
    await onPhoto?.(jpeg);
  }
  async function useImage(uri, evidenceSource, ticket) {
    const image = new Image();
    image.src = uri;
    try { await image.decode(); }
    catch { throw new Error("This image could not be opened. Choose a JPEG, PNG or WebP photo."); }
    if (ticket === selection) await useFrame(image, image.naturalWidth, image.naturalHeight, evidenceSource);
  }
  const take = button("Take photo", async () => {
    if (!stream || !video.videoWidth) throw new Error("Wait for the camera preview.");
    selection++;
    await useFrame(video, video.videoWidth, video.videoHeight, videoSource);
  });
  take.disabled = true;
  async function openPreview(getStream, evidenceSource) {
    stopCamera();
    const ticket = ++selection;
    take.disabled = true;
    const camera = await getStream();
    if (!video.isConnected || ticket !== selection) {
      camera.getTracks().forEach((track) => track.stop());
      return;
    }
    stream = camera;
    videoSource = evidenceSource;
    previewVideo = video;
    video.hidden = false;
    video.srcObject = camera;
    take.disabled = false;
    video.play().catch((error) => {
      if (stream === camera && video.isConnected) say("Camera preview could not start. Reopen the camera. " + error.message, true);
    });
  }
  const openCamera = button("Open camera", async () => {
    if (!navigator.mediaDevices?.getUserMedia) throw new Error("Open this page over HTTPS to use the camera.");
    await openPreview(() => navigator.mediaDevices.getUserMedia({
      video: {facingMode: {ideal: "environment"}}, audio: false,
    }), "PHONE_CAMERA");
  });
  const controls = element("div", undefined, "actions");
  controls.append(openCamera, take);
  if (onPhoto) {
    controls.append(button("Turn on torch", async () => {
      const track = stream?.getVideoTracks()[0];
      if (!track?.getCapabilities?.().torch) throw new Error("Open a torch-capable rear camera or move to a brighter angle.");
      await track.applyConstraints({ advanced: [{ torch: true }] });
    }));
  }
  const companion = element("details", undefined, "stack");
  companion.append(element("summary", "Glasses companion"), element("p",
    "Request a frame from the connected companion, or choose a photo exported from it.", "muted"),
  button("Request glasses frame", async () => {
    const ticket = ++selection;
    try { await useImage(await ColdCompanion.frame(), "GLASSES_COMPANION", ticket); }
    catch (error) { if (form.isConnected && selection === ticket) throw error; }
  }), field("Import companion photo", file));
  if (ColdCompanion.hasLivePreview()) companion.append(button("Open glasses preview", () =>
    openPreview(ColdCompanion.livePreview, "GLASSES_COMPANION")));
  file.addEventListener("change", async () => {
    const selected = file.files[0];
    if (!selected) return;
    const ticket = ++selection;
    if (selected.size > ColdCompanion.maxImageBytes || !["image/jpeg", "image/png", "image/webp"].includes(selected.type)) {
      file.value = "";
      say("Choose a JPEG, PNG or WebP up to 12 MB.", true);
      return;
    }
    const url = URL.createObjectURL(selected);
    try { await useImage(url, "COMPANION_IMPORT", ticket); }
    catch (error) { if (form.isConnected && selection === ticket) say(error.message, true); }
    finally { URL.revokeObjectURL(url); }
  });
  form.append(controls, video, photo, sourceText, companion);
  return () => ({jpeg, source});
}

function captureSource(source) {
  return { PHONE_CAMERA: "Phone camera", GLASSES_COMPANION: "Glasses companion",
    COMPANION_IMPORT: "Imported companion photo" }[source] || "Source unavailable";
}

function palletPath(order, pallet) {
  return "/orders/" + order.id + "/pallets/" + encodeURIComponent(pallet.id);
}

function pushToTalk(path, onProposal) {
  const hold = element("button", "Hold to talk", "hold-to-talk");
  hold.type = "button";
  const feedback = element("p", "Hold the button or hold Space while it’s focused. Release to transcribe.", "wrap");
  feedback.setAttribute("role", "status");
  let recording;

  function stop(send) {
    if (!recording || recording.stopping) return;
    const capture = recording;
    capture.stopping = true;
    capture.send = send;
    clearTimeout(capture.timer);
    if (capture.recorder) capture.recorder.stop();
    else recording = undefined;
    capture.media?.getTracks().forEach((track) => track.stop());
  }

  async function start(event) {
    event.preventDefault();
    if (recording) return;
    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined") {
      feedback.textContent = "Microphone recording is unavailable. Enter the observed label fields.";
      return;
    }
    const capture = {};
    recording = capture;
    onProposal(null);
    feedback.textContent = "Opening microphone…";
    try {
      capture.media = await navigator.mediaDevices.getUserMedia({ audio: true });
      if (recording !== capture) {
        capture.media.getTracks().forEach((track) => track.stop());
        if (!recording) feedback.textContent = "Hold the button while you speak.";
        return;
      }
      capture.recorder = new MediaRecorder(capture.media);
      const chunks = [];
      capture.recorder.ondataavailable = (event) => chunks.push(event.data);
      capture.recorder.onstop = async () => {
        try {
          if (!capture.send || !hold.isConnected) return;
          const audio = new Blob(chunks, { type: capture.recorder.mimeType.split(";")[0] });
          if (!audio.size) throw new Error("Hold the button while you speak and try again.");
          const data = new FormData();
          data.append("file", audio, "label-audio");
          feedback.textContent = "Transcribing…";
          const proposal = await json(path, "POST", data);
          if (!hold.isConnected || recording !== capture) return;
          feedback.textContent = proposal.transcript ? "Heard: " + proposal.transcript : "No speech detected.";
          onProposal(proposal.observations);
        } catch (error) {
          if (hold.isConnected && recording === capture) feedback.textContent = error.message;
        } finally {
          if (recording === capture) recording = undefined;
        }
      };
      capture.recorder.start();
      capture.timer = setTimeout(() => stop(true), 12000);
      feedback.textContent = "Recording… Release when finished.";
    } catch {
      capture.media?.getTracks().forEach((track) => track.stop());
      if (recording === capture) {
        recording = undefined;
        feedback.textContent = "Couldn’t open the microphone. Check permission or enter the observed label fields.";
      }
    }
  }
  hold.addEventListener("pointerdown", (event) => {
    if (event.button !== 0) return;
    hold.focus();
    hold.setPointerCapture(event.pointerId);
    start(event);
  });
  hold.addEventListener("pointerup", () => stop(true));
  hold.addEventListener("lostpointercapture", () => stop(false));
  hold.addEventListener("pointercancel", () => stop(false));
  hold.addEventListener("keydown", (event) => {
    if (event.code === "Space" && !event.repeat) start(event);
  });
  hold.addEventListener("keyup", (event) => {
    if (event.code === "Space") {
      event.preventDefault();
      stop(true);
    }
  });
  hold.addEventListener("blur", () => stop(false));
  cancelVoice = () => {
    stop(false);
    recording = undefined;
  };
  return [hold, feedback];
}

function inspect(order, pallet) {
  clear();
  $("hud").hidden = true;
  const path = palletPath(order, pallet) + "/inspect";
  const saved = unsaved?.path === path ? unsaved.body : {};
  const linked = Boolean(order.rules[pallet.sku].sop_uid);
  const sessionId = order.session_summary?.id;
  const offlineReady = linked && sessionId && workspace?.order?.id === order.id;
  const localOnly = () => offlineReady && (!connected() || workspace.queue.length > 0);
  const observations = saved.observations || {};
  const section = panel("Verify pallet " + pallet.id, linked
    ? "Capture the label and enter only verified readings. Unclear labels can be retried without closing the inspection."
    : "Capture the pallet label or temperature evidence. Leave unreadable values blank to send this pallet to QA.");
  const sku = input("text", observations.sku || "", false);
  const lot = input("text", observations.lot_number || saved.lot || "", false);
  const expiry = input("date", observations.expiry_date || saved.expires_on || "", false);
  const temperature = input("number", observations.manual_temp_c ?? saved.temperature_c ?? "", false);
  const indicator = element("select");
  indicator.required = !linked;
  indicator.add(new Option("Select indicator result", ""));
  if (linked) {
    for (const value of ["WHITE", "GREEN", "INTACT"]) indicator.add(new Option(value, value));
  } else {
    indicator.add(new Option("Clear", "clear"));
  }
  indicator.add(new Option("Excursion shown", linked ? "RED_BREACHED" : "tripped"));
  indicator.add(new Option("Missing or unreadable", linked ? "UNREADABLE" : "unreadable"));
  indicator.value = observations.temp_strip_state || saved.indicator || "";
  const note = element("textarea");
  note.value = saved.note || "";
  note.maxLength = 500;
  let capture = saved.jpeg ? { jpeg: saved.jpeg, id: saved.frame_id || crypto.randomUUID(), result: saved.frame_result } : null;
  const scanStatus = element("p", undefined, "wrap");
  scanStatus.setAttribute("role", "status");
  let confirmedVoice = saved.confirmed_voice;
  let loggerDraft;
  const labelControls = { sku, lot_number: lot, expiry_date: expiry, temp_strip_state: indicator };
  const applySuggestions = button("Apply vision suggestions", () => {
    const result = capture?.result;
    if (!result?.observations) throw new Error("Run label analysis before applying suggestions.");
    const applied = [];
    for (const [name, control] of Object.entries(labelControls)) {
      const value = result.observations[name];
      const confidence = result.field_confidence?.[name];
      if (value && confidence != null && confidence < 1) {
        control.value = value;
        control.dispatchEvent(new Event("input", { bubbles: true }));
        applied.push(name.replaceAll("_", " "));
      }
    }
    if (!applied.length) throw new Error("There are no vision suggestions to apply.");
    confirmedVoice = undefined;
    scanStatus.textContent = "Suggestions copied for " + applied.join(", ")
      + ". Verify each against the pallet label and strip before saving.";
  });
  applySuggestions.hidden = true;
  const barcodeFields = new Map();
  for (const [name, control] of Object.entries(labelControls)) {
    if (saved.frame_result?.field_confidence?.[name] === 1 && saved.frame_result.observations[name] === control.value) {
      barcodeFields.set(control, control.value);
    }
    control.addEventListener("input", () => barcodeFields.delete(control));
  }

  async function analyze() {
    const frame = capture;
    if (!frame) throw new Error("Take a photo before analyzing the label.");
    if (frame.result) return;
    if (localOnly()) {
      scanStatus.textContent = "Offline capture saved with the inspection. Enter verified label fields.";
      return;
    }
    scanStatus.textContent = "Checking frame and reading label…";
    try {
      const result = await json(palletPath(order, pallet) + "/extract", "POST", { id: frame.id, jpeg: frame.jpeg });
      if (capture !== frame) return;
      frame.result = result;
      const hasVisionSuggestion = Object.entries(result.observations || {}).some(([name, value]) =>
        value && result.field_confidence?.[name] != null && result.field_confidence[name] < 1);
      applySuggestions.hidden = !hasVisionSuggestion;
      if (!result.quality.accepted) {
        scanStatus.textContent = ({
          low_light: "Frame too dark. Open the camera and use the torch or improve lighting.",
          glare: "Glare covers the label. Tilt the camera and take another photo.",
          blur: "Frame blurry. Hold still, clear the lens if needed, and retake.",
          duplicate: "Frame repeats the previous capture. Change the angle and retake.",
          too_small: "Frame resolution is too low. Retake with a higher-resolution camera.",
        })[result.quality.reason] || "Retake the label photo.";
        return;
      }
      const fields = [["sku", sku, "SKU"], ["lot_number", lot, "lot"], ["expiry_date", expiry, "expiry"],
        ["temp_strip_state", indicator, "strip"]];
      const suggestions = [];
      for (const [key, control, label] of fields) {
        const value = result.observations[key];
        const confidence = result.field_confidence[key];
        if (!value) continue;
        if (confidence === 1 && !control.value) {
          control.value = value;
          barcodeFields.set(control, value);
        }
        if (confidence < 1) suggestions.push(label + " " + value + " (" + Math.round(confidence * 100) + "%)");
      }
      scanStatus.textContent = [
        result.barcode_gtin ? "Decoded GTIN " + result.barcode_gtin + "." : "No GS1 barcode read.",
        suggestions.length ? "OCR suggestions to verify and enter manually: " + suggestions.join(", ") + "."
          : (["unavailable", "vision_scope_required"].includes(result.ocr_status) ? "OCR unavailable. Enter verified fields from the label."
            : "Enter missing fields from the label."),
        result.verification.reasons.join(" "),
      ].filter(Boolean).join(" ");
    } catch (error) {
      if (error.network && offlineReady) {
        scanStatus.textContent = "Offline capture. Enter verified label fields from the pallet.";
        queueStatus();
        return;
      }
      if (capture === frame) scanStatus.textContent = "Analysis could not finish. Retry analysis or retake the photo.";
      throw error;
    }
  }

  async function saveInspection(retryOnly = false) {
    const { jpeg, source } = getPhoto();
    if (!jpeg) throw new Error("Take a photo before saving.");
    const voiceVerified = confirmedVoice && Object.entries(confirmedVoice).every(([key, value]) => labelControls[key].value.trim() === value);
    if (retryOnly && (capture?.jpeg !== jpeg || capture.result?.quality.accepted !== false)) {
      throw new Error("Use this action after a photo fails frame checks.");
    }
    if (linked && !localOnly() && !retryOnly && !voiceVerified && (capture?.jpeg !== jpeg || !capture.result?.quality.accepted)) {
      throw new Error("Use a photo that passed frame checks or confirm the fields read by voice.");
    }
    const reading = temperature.value ? temperature.valueAsNumber : null;
    if (reading != null && (!Number.isFinite(reading) || reading < -100 || reading > 80)) {
      throw new Error("Enter a temperature between −100 and 80 °C.");
    }
    if ([sku.value.trim(), lot.value.trim()].some((value) => value && !/^[a-z0-9][a-z0-9_./: -]{0,79}$/i.test(value))) {
      throw new Error("Enter the observed SKU and lot using letters, numbers, spaces or label separators.");
    }
    const decoded = capture?.result?.observations;
    const barcodeVerified = decoded?.source === "CAMERA_BARCODE" && decoded.ocr_confidence === 1
      && decoded.sku === sku.value.trim() && decoded.lot_number === lot.value.trim() && decoded.expiry_date === expiry.value;
    const fields = linked ? { observations: {
      sku: sku.value.trim() || null, lot_number: lot.value.trim() || null, expiry_date: expiry.value || null,
      manual_temp_c: reading, temp_strip_state: indicator.value || null,
      source: voiceVerified ? "VOICE_FALLBACK" : barcodeVerified ? "CAMERA_BARCODE" : "MANUAL_ENTRY",
      ocr_confidence: voiceVerified || barcodeVerified ? 1 : null,
    } } : { lot: lot.value.trim() || null, expires_on: expiry.value || null, temperature_c: reading, indicator: indicator.value };
    if (retryOnly) fields.observations = { source: "CAMERA_OCR", ocr_confidence: 0 };
    const body = { ...fields, note: note.value.trim(), jpeg, evidence_source: source || null,
      revision: order.revision, session_id: sessionId || null };
    if (offlineReady && loggerDraft) body.logger = loggerDraft;
    const prior = unsaved?.path === path ? unsaved.body : null;
    body.id = prior && Object.keys(body).every((key) => key === "revision"
      || JSON.stringify(body[key]) === JSON.stringify(prior[key])) ? prior.id : crypto.randomUUID();
    unsaved = { path, body: { ...body, frame_id: capture?.id, frame_result: capture?.result, confirmed_voice: confirmedVoice } };
    const result = offlineReady ? await queueInspection(order, pallet, body) : null;
    const updated = result?.order || await json(path, "PUT", body);
    if (result) {
      order = updated;
      unsaved = undefined;
      feedback(result.verification);
      if (result.verification.verdict === "RETRY_WIPE_OR_VOICE") {
        say(result.verification.reasons.join(" "), true);
        return;
      }
    }
    if (updated.verification?.verdict === "RETRY_WIPE_OR_VOICE") {
      order = updated.order;
      feedback(updated.verification);
      say(updated.verification.reasons.join(" "), true);
      return;
    }
    unsaved = undefined;
    showOrder(updated);
    const record = updated.pallets[pallet.id];
    const verification = result?.verification || record.inspection?.verification;
    if (!result) feedback(verification);
    const message = record.status === "hold" ? "Pallet placed on quarantine hold for QA." : "Pallet accepted.";
    say(message + (verification?.destination ? " Destination: " + verification.destination + "." : "")
      + (result?.queued ? " Saved on this device." : ""));
  }
  const { form, save } = attachForm(section, "Save inspection", () => saveInspection());
  const inputs = element("div", undefined, "grid");
  if (linked) inputs.append(field("Observed SKU", sku));
  inputs.append(field("Observed lot", lot), field("Expiry date", expiry), field("Observed temperature (°C)", temperature), field("Temperature indicator", indicator));
  const getPhoto = attachCapture(form, {jpeg: saved.jpeg, source: saved.evidence_source}, linked ? async (jpeg) => {
    for (const [control, previous] of barcodeFields) {
      if (control.value === previous) control.value = "";
    }
    barcodeFields.clear();
    capture = { jpeg, id: crypto.randomUUID() };
    applySuggestions.hidden = true;
    await analyze();
  } : null);
  if (linked) form.append(scanStatus, applySuggestions, button("Retry label analysis", analyze));
  form.append(inputs, field("Notes (optional)", note));
  if (linked && sessionId) form.append(button("Record failed frame as retry", () => saveInspection(true)));
  if (linked && sessionId && voiceFallback && !localOnly()) {
    const voicePath = palletPath(order, pallet) + "/voice?session_id=" + encodeURIComponent(sessionId);
    const proposal = element("div", undefined, "stack");
    form.append(element("h3", "Read label by voice"), element("p",
      "Say each label field and its observed value. Include the day, month and year for expiry."));
    form.append(...pushToTalk(voicePath, (result) => {
      proposal.replaceChildren();
      if (!result) return;
      const values = Object.fromEntries(Object.keys(labelControls).filter((key) => result[key]).map((key) => [key, result[key]]));
      if (!result.expiry_date) proposal.append(element("p", "No exact expiry date was recognized. Check the label for the day."));
      if (Object.keys(values).length) proposal.append(element("p", Object.entries(values).map(([key, value]) => {
        const labels = { sku: "SKU", lot_number: "Lot", expiry_date: "Expiry", temp_strip_state: "Strip" };
        return labels[key] + " " + value;
      }).join(" · "), "wrap"), button("Confirm voice fields", () => {
        for (const [key, value] of Object.entries(values)) {
          const control = labelControls[key];
          control.value = value;
          barcodeFields.delete(control);
        }
        confirmedVoice = values;
        proposal.replaceChildren(element("p", "Voice fields confirmed. Verify any remaining fields before saving."));
      }));
    }), proposal);
  } else if (linked && sessionId) {
    form.append(element("p", localOnly() ? "Voice transcription requires a connection. Enter verified fields."
      : "Voice fallback requires a receiver key with speech access.", "muted"));
  }
  if (linked && sessionId) {
    const logger = element("section", undefined, "stack");
    function showLogger(current) {
      logger.replaceChildren(element("h3", "BLE logger reading"));
      if (current) {
        logger.append(element("p", current.logger_id + " · max " + current.max_recorded_c + " °C · "
          + (current.excursion ? "excursion recorded" : "no excursion reported")));
        return;
      }
      const payload = element("textarea");
      payload.maxLength = 1000;
      logger.append(field("Paste decoded JSON from the companion phone", payload), button("Attach logger reading", async () => {
        let reading;
        try { reading = JSON.parse(payload.value); }
        catch { throw new Error("Paste the companion’s JSON with logger_id, max_recorded_c and excursion."); }
        if (typeof reading?.logger_id !== "string" || !/^[a-z0-9][a-z0-9_./: -]{0,79}$/i.test(reading.logger_id.trim())
            || !Number.isFinite(reading.max_recorded_c) || reading.max_recorded_c < -100 || reading.max_recorded_c > 80
            || typeof reading.excursion !== "boolean" || Object.keys(reading).length !== 3) {
          throw new Error("Enter a logger ID, a numeric maximum temperature and a true or false excursion flag.");
        }
        reading.logger_id = reading.logger_id.trim();
        if (!localOnly()) {
          try {
            order = await rememberOrder(await json(palletPath(order, pallet) + "/logger", "PUT",
              { ...reading, session_id: sessionId, revision: order.revision }));
            showLogger(order.pallets[pallet.id].logger_reading);
            return;
          } catch (error) {
            if (!error.network || !offlineReady) throw error;
          }
        }
        loggerDraft = reading;
        showLogger(loggerDraft);
        logger.append(element("p", "This reading will be queued when you save the inspection.", "muted"));
      }));
    }
    showLogger(pallet.logger_reading);
    form.append(logger);
  }
  form.append(save);
  section.append(button("Back to order", () => showOrder(order)));
}

function review(order, pallet) {
  clear();
  work.classList.add("qa-review");
  const queue = element("section", undefined, "qa-queue");
  queue.append(element("h2", "Held pallets"), element("p", order.number + " · " + order.site, "muted"));
  const detail = element("div", undefined, "qa-detail");
  for (const held of Object.values(order.pallets).filter(item => item.status === "hold")) {
    const item = button(held.id + " · " + held.sku, () => review(order, held));
    if (held.id === pallet.id) {
      item.setAttribute("aria-current", "true");
      item.disabled = true;
    }
    queue.append(item);
  }
  work.append(queue, detail);
  const card = palletCard(order, pallet, false, true);
  const inspection = pallet.inspection;
  if (inspection) {
    const rule = order.rules[pallet.sku];
    const comparison = element("div", undefined, "qa-comparison");
    function values(title, entries) {
      const section = element("section");
      const list = element("dl");
      for (const [key, value] of entries) {
        list.append(element("dt", key), element("dd", value ?? "Unverified"));
      }
      section.append(element("h4", title), list);
      return section;
    }
    comparison.append(
      values("Expected from order", [["SKU", pallet.sku], ["Lot", pallet.expected_lot],
        ["Temperature", rule.min_c + " to " + rule.max_c + " °C"]]),
      values("Observed during inspection", [["Lot", inspection.lot], ["Expiry", inspection.expires_on],
        ["Temperature", inspection.temperature_c == null ? null : inspection.temperature_c + " °C"],
        ["Indicator", inspection.indicator]]),
    );
    const evidence = element("section", undefined, "qa-evidence");
    evidence.append(element("h4", "Inspection evidence"));
    if (inspection.evidence) {
      evidencePreview(order, inspection.evidence, evidence, "Photo evidence for " + pallet.id, "View inspection photo");
    } else {
      evidence.append(element("p", "No inspection photo was recorded.", "muted"));
    }
    const details = element("div", undefined, "qa-evidence-grid");
    details.append(evidence, comparison);
    card.insertBefore(details, card.children[1]);
  }
  detail.append(card);
  const path = palletPath(order, pallet) + "/review";
  const previous = pendingReview?.path === path ? pendingReview.body : {};
  const section = panel("QA disposition for " + pallet.id, "Use the approved SOP to decide whether the held pallet can be released.");
  detail.append(section);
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
    let session;
    try {
      workspaceKey = await ColdOffline.keyFor(key);
      workspace = await ColdOffline.workspace(workspaceKey);
    } catch {
      workspaceKey = undefined;
    }
    try {
      session = await json("/session");
      if (workspaceKey && session.scopes.includes("cold_chain:receive")) {
        try {
          workspace = await ColdOffline.workspace(workspaceKey, (current) =>
            ({ order: null, queue: [], ...current, session }));
        } catch {
          workspaceKey = undefined;
        }
      }
    } catch (error) {
      if (!error.network || !workspace?.order || !workspace.session?.scopes.includes("cold_chain:receive")) throw error;
      session = { ...workspace.session, scopes: ["cold_chain:receive"] };
    }
    const views = [["receive", "Receiving"], ["review", "QA quarantine"], ["publish", "SKU rules"]];
    if (workspacePage === "admin") views.push(views.shift());
    const choices = views.filter(([scope]) => session.scopes.includes("cold_chain:" + scope));
    if (!choices.length) throw new Error("This key has no receiving, QA review, or SKU rule access.");

    sopAuthoring = session.sop_authoring;
    voiceFallback = session.voice_fallback;
    $("identity").textContent = session.actor.name;
    $("key").value = "";
    $("sign-in").hidden = true;
    $("sign-out").hidden = false;
    $("views").replaceChildren(...choices.map(([scope, label]) => button(label, () => open(scope))));
    $("views").hidden = false;
    say("");
    await open(choices[0][0]);
    queueStatus();
    syncQueue();
  } catch (error) { say(error.message, true); }
  finally { submit.disabled = false; }
});
$("sync-now").addEventListener("click", () => syncQueue(true));
$("audio-toggle").addEventListener("click", () => {
  audioEnabled = !audioEnabled;
  $("audio-toggle").setAttribute("aria-pressed", String(audioEnabled));
  if (audioEnabled) window.speechSynthesis?.getVoices();
});
window.addEventListener("online", () => syncQueue(true));
window.addEventListener("offline", queueStatus);
setInterval(() => {
  if (workspace?.queue.length && !syncBlocked) syncQueue(true);
}, 10000);
if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("/cold-chain/sw.js", { scope: "/cold-chain" })
    .then(() => navigator.serviceWorker.ready).then(() => {
      shellReady = true;
      queueStatus();
    }).catch(() => {});
}
$("sign-out").addEventListener("click", () => location.reload());
window.addEventListener("pagehide", () => {
  stopCamera();
  cancelVoice?.();
  ColdCompanion.cancel();
});
