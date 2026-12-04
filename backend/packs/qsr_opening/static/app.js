// QSR Opening Standards - one page for the store manager's phone and for HQ.
//   Store manager: Today -> start (location) -> station by station: answer + live photo -> pass / fix cue -> send to HQ.
//                  Photos taken offline wait on the phone (IndexedDB) and are sent when the network is back.
//   HQ operations: the 9:00 board (one ticket per store) -> scorecard with photos and flags -> follow-up -> exports.
//   HQ standards:  stations and checks, the campaign switch, stores and their managers, the brand manual.
// Every text is set with textContent. The key stays in memory, or on this phone only if the manager asks for it.
"use strict";

const $ = (id) => document.getElementById(id);
const work = $("work");
const API = "/api/v1/packs/qsr_opening";
const KEY_STORE = "qsr-opening-key";
let key = "", session = null, viewRevision = 0, cleanup = [];

// ------------------------------------------------------------------ helpers
function h(tag, className, ...children) {
  const el = document.createElement(tag);
  if (className) el.className = className;
  for (const c of children.flat()) if (c !== null && c !== undefined && c !== false)
    el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  return el;
}
const t = (tag, text, className) => h(tag, className, text);
const fill = (el, ...kids) => el.replaceChildren(...kids.flat().filter((k) => k !== null && k !== undefined && k !== false));

function say(text, error = false) { $("message").textContent = text; $("message").dataset.error = String(error); }

function uuid() {
  if (crypto.randomUUID) return crypto.randomUUID();
  const b = crypto.getRandomValues(new Uint8Array(16)); b[6] = (b[6] & 15) | 64; b[8] = (b[8] & 63) | 128;
  const x = [...b].map((v) => v.toString(16).padStart(2, "0")).join("");
  return `${x.slice(0, 8)}-${x.slice(8, 12)}-${x.slice(12, 16)}-${x.slice(16, 20)}-${x.slice(20)}`;
}

class ApiError extends Error { constructor(message, status, data) { super(message); this.status = status; this.data = data; } }

async function raw(path, method = "GET", body, isForm = false) {
  let r;
  try {
    r = await fetch(API + path, { method, cache: "no-store",
      headers: { Authorization: "Bearer " + key, ...(body && !isForm ? { "Content-Type": "application/json" } : {}) },
      body: body === undefined ? undefined : (isForm ? body : JSON.stringify(body)) });
  } catch { throw new ApiError("No connection.", 0); }
  if (!r.ok) {
    const data = await r.json().catch(() => ({}));
    const detail = typeof data.detail === "string" ? data.detail : data.detail?.[0]?.msg;
    throw new ApiError(data.error && data.error !== "not found" ? data.error : detail || data.error || "Request failed (" + r.status + ")", r.status, data);
  }
  return r;
}
const api = async (...a) => (await raw(...a)).json();

function button(label, run, kind = "") {
  const b = t("button", label, kind);
  b.type = "button";
  b.addEventListener("click", async () => {
    say(""); b.disabled = true;
    try { await run(); } catch (e) { say(e.message, true); } finally { if (b.isConnected) b.disabled = false; }
  });
  return b;
}

function field(label, input, help) {
  const l = t("label", label);
  l.append(input);
  if (help) l.append(t("span", help, "muted small"));
  return l;
}

function input(value = "", attrs = {}) {
  const i = document.createElement(attrs.tag || "input");
  delete attrs.tag;
  Object.assign(i, attrs);
  if (value !== null && value !== undefined) i.value = value;
  return i;
}

function select(options, value) {
  const s = document.createElement("select");
  options.forEach(([v, label]) => s.add(new Option(label, v)));
  if (value !== undefined) s.value = value;
  return s;
}

function panel(title, description, parent = work) {
  const p = h("section", "panel");
  if (title || description) p.append(h("header", "", title ? t("h2", title) : null, description ? t("p", description, "muted") : null));
  parent.append(p);
  return p;
}

const empty = (title, text) => h("div", "empty", t("b", title), t("p", text));

function table(headers, rows) {
  const tb = h("table", "", h("tr", "", headers.map((x) => t("th", x))));
  rows.forEach((cells) => tb.append(h("tr", "", cells.map((c, i) => {
    const td = h("td", "", c instanceof Node ? c : t("span", c));
    if (headers[i]) td.dataset.label = headers[i];
    return td;
  }))));
  return h("div", "table", tb);
}

const clock = (iso) => iso ? new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : "-";
const dayName = (d) => new Date(d + "T12:00:00").toLocaleDateString([], { weekday: "long", day: "numeric", month: "long" });
const status = (colour, text) => t("span", text, "st " + colour);
const has = (scope) => session.scopes.includes("qsr_opening:" + scope);

function clear() {
  cleanup.forEach((fn) => { try { fn(); } catch { /* already gone */ } });
  cleanup = [];
  work.replaceChildren();
  return ++viewRevision;
}

async function photoURL(openingId, digest) {          // photos need the key: fetch them, show a local copy
  const blob = await (await raw(`/openings/${encodeURIComponent(openingId)}/evidence/${digest}`)).blob();
  const url = URL.createObjectURL(blob);
  cleanup.push(() => URL.revokeObjectURL(url));
  return url;
}

function zoomable(img) {
  img.addEventListener("click", () => { $("zoom").querySelector("img").src = img.src; $("zoom").showModal(); });
  return img;
}
$("zoom").addEventListener("click", () => $("zoom").close());

async function download(path, filename) {
  const url = URL.createObjectURL(await (await raw(path)).blob());
  const a = h("a"); a.href = url; a.download = filename; a.click();
  setTimeout(() => URL.revokeObjectURL(url), 30000);
}

// ------------------------------------------------------------------ navigation
function tabs(active) {
  const items = [
    ...(has("operate") ? [["today", "Today", openToday], ["history", "My store's openings", openHistory]] : []),
    ...(has("review") || has("publish") ? [["board", "Board", () => openBoard()]] : []),
    ...(has("publish") ? [["standards", "Standards", openStandards], ["stores", "Stores", openStores], ["manual", "Brand manual", openManual]] : []),
  ];
  const nav = $("tabs");
  nav.replaceChildren(...items.map(([id, label, run]) => {
    const b = button(label, run);
    if (id === active) b.setAttribute("aria-current", "page");
    return b;
  }));
  nav.hidden = items.length < 2;
}

// ------------------------------------------------------------------ HQ: the board
let boardTimer = null;
async function openBoard(date = "") {
  const view = clear();
  tabs("board");
  const data = await api("/board" + (date ? "?date=" + date : ""));
  if (view !== viewRevision) return;
  if (!data.published) {
    panel("No standards yet", "").append(empty("Publish the opening standards first",
      has("publish") ? "Open Standards, check the stations and press Publish." : "Ask HQ standards to publish them."));
    return;
  }
  const due = new Date(data.deadline), now = new Date(data.now);
  const minutes = Math.round((due - now) / 60000);
  const today = data.date === data.now.slice(0, 10);
  const deadline = clock(data.deadline);
  const left = minutes >= 60 ? `${Math.floor(minutes / 60)} h ${minutes % 60} min` : `${minutes} min`;
  const big = today ? (minutes > 0 ? `${left} to ${deadline}` : `${deadline} has passed`) : dayName(data.date);
  const head = h("div", "clock",
    h("div", "", t("p", today ? dayName(data.date) : "Board for", "muted"), t("p", big, "wide big")),
    h("div", "legend", [["red", "Red"], ["amber", "Amber"], ["green", "Green"], ["waiting", "Not started"]]
      .map(([k, label]) => status(k, `${data.totals[k]} ${label.toLowerCase()}`))),
    h("div", "row", button("Previous day", () => openBoard(shift(data.date, -1))),
      today ? null : button("Today", () => openBoard()),
      today ? null : button("Next day", () => openBoard(shift(data.date, 1))),
      button("Export CSV", () => download("/board.csv?date=" + data.date, `opening-board-${data.date}.csv`))));
  work.append(head);
  if (!data.stores.length) {
    work.append(h("div", "panel", empty("No stores yet", has("publish") ? "Add your stores under Stores." : "Ask HQ standards to add the stores.")));
    return;
  }
  const rail = h("div", "rail", h("div", "tickets", data.stores.map((r) => {
    const o = r.opening, s = o?.summary;
    return h("article", "ticket " + r.rag,
      t("p", r.store.name, "wide name"), r.store.city ? t("p", r.store.city, "muted small") : null,
      status(r.rag, { red: "Red", amber: "Amber", green: "Green", waiting: "Not started" }[r.rag]),
      t("p", r.reason),
      o ? t("p", o.status === "submitted" ? `Sent ${clock(o.submitted_at)} by ${o.started_by}` : `Started ${clock(o.started_at)} by ${o.started_by}`, "muted small") : null,
      s ? h("div", "counts", h("span", "", t("b", s.passed), " passed"), h("span", "", t("b", s.failed), " failed"),
        s.fixed ? h("span", "", t("b", s.fixed), " fixed") : null, s.flags ? h("span", "", t("b", s.flags), s.flags === 1 ? " flag" : " flags") : null) : null,
      h("div", "grow"), o ? button("Open scorecard", () => openScorecard(o.id)) : null);
  })));
  work.append(rail);
  if (today) {                                         // a live board: refresh every minute
    boardTimer = setInterval(() => { if (view === viewRevision) openBoard(); }, 60000);
    cleanup.push(() => clearInterval(boardTimer));
  }
}

function shift(day, n) {
  const d = new Date(day + "T12:00:00Z"); d.setUTCDate(d.getUTCDate() + n);
  return d.toISOString().slice(0, 10);
}

// ------------------------------------------------------------------ scorecard (HQ and managers)
async function openScorecard(id, back) {
  const view = clear();
  tabs(has("review") || has("publish") ? "board" : "history");
  const item = await api("/openings/" + encodeURIComponent(id));
  if (view !== viewRevision) return;
  const s = item.summary;
  const colour = item.status !== "submitted" ? "amber" : s.open.length ? "red" : (s.failed || s.fixed || s.flags || item.late) ? "amber" : "green";
  const head = panel("", "");
  head.append(h("div", "row", t("p", item.store.name, "wide store-title"), status(colour, item.status === "submitted" ? "Sent to HQ" : "In progress")),
    t("p", `${dayName(item.date)}. Started ${clock(item.started_at)} by ${item.started_by.name}` +
      (item.submitted_at ? `, sent ${clock(item.submitted_at)}${item.late ? " (after the deadline)" : ""}` : "") + ".", "muted"),
    h("div", "row", t("span", `${s.passed} passed`), t("span", `${s.failed} failed`), t("span", `${s.fixed} fixed on the spot`),
      t("span", `${s.flags} flags`)),
    ...item.flags.map((f) => t("span", f.text, "flag")),
    h("div", "row", button(back ? "Back" : (has("review") ? "Back to the board" : "Back"), back || (has("review") || has("publish") ? () => openBoard(item.date) : openHistory)),
      has("review") && item.status === "submitted" ? button("Export ZIP (scorecard and photos)", () => download(`/openings/${encodeURIComponent(item.id)}/export`, `opening-${item.id}.zip`)) : null));
  const list = h("div", "stations");
  panel("Stations", "Latest photo first. Earlier attempts show what was fixed on the spot.").append(list);
  for (const station of item.standards.stations) {
    const attempts = item.observations[station.id] || [];
    const last = attempts[attempts.length - 1];
    const reviews = item.reviews[station.id] || [];
    const review = reviews[reviews.length - 1];
    const c = !last ? "waiting" : last.result === "failed" ? (review?.status === "resolved" ? "amber" : "red") : (attempts.length > 1 || last.flags.length ? "amber" : "green");
    const thumbs = h("div", "thumbs");
    const row = h("article", "srow " + c, thumbs, h("div", "stack",
      h("div", "row", t("h3", station.name), status(c, !last ? "Not checked" : last.result === "passed" ? (attempts.length > 1 ? "Fixed on the spot" : "Passed")
        : (review?.status === "resolved" ? "Failed, resolved by HQ" : review ? "Failed, follow-up" : "Failed"))),
      t("p", "Standard: " + item.expected[station.id], "muted small"),
      last ? t("p", "Seen: " + seen(station, last.observation) + (attempts.length > 1 ? `. Before: ${attempts.slice(0, -1).map((a) => seen(station, a.observation)).join(", ")}` : ""), "small") : null,
      last?.note ? t("p", "Note: " + last.note, "small") : null,
      ...(last ? last.flags.map((f) => t("span", f.text, "flag")) : []),
      ...reviews.map((r) => t("p", `${r.status === "resolved" ? "Resolved" : "Follow-up"} by ${r.by.name}, ${clock(r.at)}: ${r.note}`, "small")),
      reviewForm(item, station, last)));
    list.append(row);
    [...attempts].reverse().forEach((a, i) => photoURL(item.id, a.evidence).then((url) => {
      const img = zoomable(h("img", i ? "small" : "")); img.src = url; img.alt = `${station.name} photo ${clock(a.captured_at)}`;
      thumbs.append(img);
    }).catch(() => thumbs.append(t("span", "Photo unavailable", "muted small"))));
  }
}

function seen(station, value) {
  const kind = station.check.kind;
  if (kind === "temperature") return `${value} °C`;
  if (kind === "day_dot") return `${value} day dots`;
  return value ? "yes" : "no";
}

function reviewForm(item, station, last) {
  if (!has("review") || item.status !== "submitted" || !last || (last.result !== "failed" && !last.flags.length)) return null;
  const choice = select([["resolved", "Resolved"], ["follow_up", "Needs follow-up"]]);
  const note = input("", { tag: "textarea", maxLength: 500, required: true, placeholder: "What was done, or what the store must do" });
  return h("div", "stack", h("div", "grid2", field("Your decision", choice), field("Note", note)),
    button("Save review", async () => {
      if (!note.value.trim()) throw new Error("Write a short note first.");
      const latest = await api("/openings/" + encodeURIComponent(item.id));
      await api(`/openings/${encodeURIComponent(item.id)}/reviews/${station.id}`, "PUT", { revision: latest.revision, status: choice.value, note: note.value.trim() });
      await openScorecard(item.id);
      say(`Review saved for ${station.name}.`);
    }, "primary"));
}

// ------------------------------------------------------------------ HQ standards
async function openStandards() {
  const view = clear();
  tabs("standards");
  const data = await api("/standards");
  if (view !== viewRevision) return;
  const std = data.standards;
  const state = JSON.parse(JSON.stringify(std));

  // campaign: switch in two minutes, without touching the stations
  const camp = panel("Active campaign", "Stores check the promo stand against this. Switching it publishes a new version at once.");
  if (!data.published) camp.append(t("p", "Publish the standards below first.", "muted"));
  else {
    const name = input(std.campaign?.name || "", { maxLength: 80, placeholder: "Winter Mocha" });
    const details = input(std.campaign?.details || "", { maxLength: 300, placeholder: "Poster at the counter, menu insert on every table" });
    const ends = input(std.campaign?.ends_on || "", { type: "date" });
    camp.append(t("p", std.campaign ? `Now running: ${std.campaign.name}${std.campaign.ends_on ? ", until " + std.campaign.ends_on : ""}.` : "No campaign is running.", "small"),
      h("div", "grid2", field("Campaign name", name), field("What must be on display", details), field("Ends on (optional)", ends)),
      h("div", "row", button("Switch campaign", async () => {
        if (!name.value.trim()) throw new Error("Give the campaign a name.");
        await api("/standards/campaign", "PUT", { expected_version: std.version,
          campaign: { name: name.value.trim(), details: details.value.trim(), ends_on: ends.value || null } });
        await openStandards(); say(`Campaign "${name.value.trim()}" is live for every store.`);
      }, "primary"), std.campaign ? button("End campaign", async () => {
        await api("/standards/campaign", "PUT", { expected_version: std.version, campaign: null });
        await openStandards(); say("Campaign ended. Stores now check that no old promo material is on display.");
      }, "danger") : null));
  }

  const general = panel("Opening rules", data.published
    ? `Version published ${new Date(std.published_at).toLocaleString()} by ${std.published_by.name}.`
    : "Not published yet: this is a starter template for a café or QSR. Change it, then publish.");
  const tz = input(state.timezone, { maxLength: 60 });
  const deadline = input(state.deadline, { type: "time" });
  general.append(h("div", "grid2", field("Store time zone", tz, "For example Asia/Kolkata, Asia/Dubai, Europe/London"),
    field("Opening audits due by", deadline, "Each store's own local time")));

  const stationsPanel = panel("Stations, in walking order", "One check per station keeps the walkthrough under 5 minutes. 2 to 8 stations.");
  const list = h("div", "stack");
  stationsPanel.append(list);

  function drawStations() {
    fill(list, state.stations.map((s, i) => stationEditor(s, i)),
      state.stations.length < 8 ? button("Add a station", () => {
        state.stations.push({ id: "station-" + (state.stations.length + 1), name: "New station", prompt: "Photograph the station.",
          check: { kind: "confirm", requirement: "", min_c: null, max_c: null, read_display: true, dots: { ...std.stations.find((x) => x.check.dots)?.check.dots } },
          on_fail: "", manual_query: "" });
        drawStations();
      }) : null);
  }

  function stationEditor(s, i) {
    const name = input(s.name, { maxLength: 60 });
    name.addEventListener("input", () => { s.name = name.value; });
    const bind = (el, prop, target = s, cast = (v) => v) => { el.addEventListener("input", () => { target[prop] = cast(el.value); }); return el; };
    const kind = select([["confirm", "Yes / no against a written standard"], ["temperature", "Temperature from a display"],
      ["day_dot", "Day-dot colour on labels (FIFO)"], ["campaign", "Active campaign on display"]], s.check.kind);
    const details = h("div", "stack");
    function drawCheck() {
      const c = s.check;
      details.replaceChildren();
      if (c.kind === "confirm") details.append(field("What 'yes' means", bind(input(c.requirement, { maxLength: 240 }), "requirement", c)));
      if (c.kind === "temperature") {
        const read = input(null, { type: "checkbox", checked: c.read_display !== false });
        read.addEventListener("change", () => { c.read_display = read.checked; });
        details.append(h("div", "grid2", field("Lowest °C", bind(input(c.min_c ?? "", { type: "number", step: "0.5" }), "min_c", c, Number)),
          field("Highest °C", bind(input(c.max_c ?? "", { type: "number", step: "0.5" }), "max_c", c, Number))),
        h("label", "check", read, "Let the AI read the display and flag a mismatch for HQ"));
      }
      if (c.kind === "day_dot") {
        c.dots = c.dots && Object.keys(c.dots).length === 7 ? c.dots : { mon: "blue", tue: "yellow", wed: "red", thu: "brown", fri: "green", sat: "orange", sun: "black" };
        details.append(t("p", "Colour of the day dot for each weekday:", "small"), h("div", "weekdays", data.days.map((d) => {
          const sel = select(data.colours.map((x) => [x, x]), c.dots[d]);
          sel.addEventListener("change", () => { c.dots[d] = sel.value; });
          return field(d[0].toUpperCase() + d.slice(1), sel);
        })));
      }
      if (c.kind === "campaign") details.append(t("p", "Uses the active campaign above. With no campaign, the store confirms no expired promo material is on display.", "muted small"));
    }
    kind.addEventListener("change", () => {
      s.check.kind = kind.value;
      if (kind.value === "temperature" && s.check.min_c === null) { s.check.min_c = 1; s.check.max_c = 4; }
      drawCheck();
    });
    drawCheck();
    const move = (d) => () => { const j = i + d; [state.stations[i], state.stations[j]] = [state.stations[j], state.stations[i]]; drawStations(); };
    return h("article", "station-edit",
      h("header", "", t("span", `${i + 1}`, "wide num"), t("span", s.name || "Station", "wide title"),
        i > 0 ? button("Move up", move(-1), "quiet") : null, i < state.stations.length - 1 ? button("Move down", move(1), "quiet") : null,
        state.stations.length > 2 ? button("Remove", () => { state.stations.splice(i, 1); drawStations(); }, "quiet") : null),
      h("div", "grid2", field("Station name", name), field("What to photograph", bind(input(s.prompt, { maxLength: 200 }), "prompt"))),
      field("Check", kind), details,
      h("div", "grid2", field("Fix cue when it fails", bind(input(s.on_fail, { maxLength: 240, placeholder: "Move dairy to the backup chiller and log maintenance" }), "on_fail")),
        field("Look up in the brand manual (optional)", bind(input(s.manual_query, { maxLength: 160 }), "manual_query"))));
  }
  drawStations();

  const publish = panel("", "");
  publish.append(h("div", "row", button(data.published ? "Publish new version" : "Publish standards", async () => {
    const stations = state.stations.map((s) => ({ ...s, id: slug(s.id === "" || s.id.startsWith("station-") ? s.name : s.id),
      check: clean(s.check) }));
    const body = { timezone: tz.value.trim(), deadline: deadline.value, stations, campaign: std.campaign || null, expected_version: std.version };
    await api("/standards", "PUT", body);
    await openStandards();
    say("Published. Openings that start from now use this version; today's started audits keep theirs.");
  }, "primary"), t("span", "Audits already started today keep the version they started with.", "muted small")));
}

function clean(c) {
  const out = { kind: c.kind, read_display: c.read_display !== false };
  if (c.kind === "confirm") out.requirement = c.requirement || "";
  if (c.kind === "temperature") { out.min_c = Number(c.min_c); out.max_c = Number(c.max_c); }
  if (c.kind === "day_dot") out.dots = c.dots;
  return out;
}

const slug = (text) => String(text).toLowerCase().normalize("NFKD").replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 40) || "station";

// ------------------------------------------------------------------ HQ stores
async function openStores(editing) {
  const view = clear();
  tabs("stores");
  const [{ stores }, { managers }] = await Promise.all([api("/stores"), api("/managers")]);
  if (view !== viewRevision) return;
  const list = panel("Stores", "Each store has one or more manager keys. Only they can run its opening audit.");
  if (!stores.length) list.append(empty("No stores yet", "Add your first store below."));
  else list.append(table(["Store", "City", "Managers", "Location", ""], stores.map((s) => [
    h("span", "", t("b", s.name), s.active ? null : t("span", " (closed)", "muted")), s.city || "-",
    s.managers.map((id) => managers.find((m) => m.id === id)?.name || "revoked key").join(", ") || "None yet",
    s.lat !== null && s.lat !== undefined ? `Within ${s.radius_m} m` : "Not set",
    button("Edit", () => openStores(s.id)),
  ])));
  const s = stores.find((x) => x.id === editing);
  const form = panel(s ? "Edit " + s.name : "Add a store", s ? "" : "Managers appear here once the administrator has created their store-manager key.");
  const name = input(s?.name || "", { maxLength: 80, placeholder: "Indiranagar" });
  const id = input(s?.id || "", { maxLength: 40, placeholder: "indiranagar", disabled: !!s });
  name.addEventListener("input", () => { if (!s) id.value = slug(name.value); });
  const city = input(s?.city || "", { maxLength: 60 });
  const lat = input(s?.lat ?? "", { type: "number", step: "0.000001", placeholder: "12.978400" });
  const lon = input(s?.lon ?? "", { type: "number", step: "0.000001", placeholder: "77.640800" });
  const radius = input(s?.radius_m ?? 300, { type: "number", min: 50, max: 5000 });
  const active = input(null, { type: "checkbox", checked: s ? s.active : true });
  const picks = managers.map((m) => {
    const box = input(null, { type: "checkbox", value: m.id, checked: !!s?.managers.includes(m.id) });
    const elsewhere = m.store && m.store !== s?.name;
    box.disabled = elsewhere;
    return h("label", "check", box, m.name, elsewhere ? t("span", ` (runs ${m.store})`, "muted small") : null);
  });
  form.append(h("div", "grid2", field("Store name", name), field("Store id", id, "Used in links and exports. Cannot change later."), field("City", city)),
    h("div", "grid2", field("Latitude", lat), field("Longitude", lon), field("Allowed distance (m)", radius, "Openings started further away are flagged")),
    button("Use this device's location", () => new Promise((ok, fail) => navigator.geolocation
      ? navigator.geolocation.getCurrentPosition((p) => { lat.value = p.coords.latitude.toFixed(6); lon.value = p.coords.longitude.toFixed(6); ok(); },
        () => fail(new Error("Location is off on this device.")), { enableHighAccuracy: true, timeout: 10000 })
      : fail(new Error("This browser has no location.")))),
    h("fieldset", "stack", t("legend", "Managers"), picks.length ? picks : t("p", "No store-manager keys yet. Create them in Admin Centre.", "muted")),
    h("label", "check", active, "Store is open (on the board)"),
    h("div", "row", button(s ? "Save store" : "Add store", async () => {
      if (!name.value.trim() || !id.value.trim()) throw new Error("Give the store a name.");
      await api("/stores/" + encodeURIComponent(id.value.trim()), "PUT", {
        name: name.value.trim(), city: city.value.trim(), radius_m: Number(radius.value) || 300, active: active.checked,
        lat: lat.value === "" ? null : Number(lat.value), lon: lon.value === "" ? null : Number(lon.value),
        managers: picks.map((p) => p.querySelector("input")).filter((b) => b.checked).map((b) => b.value),
        ...(s ? { expected_revision: s.revision } : {}) });
      await openStores(); say(`Saved ${name.value.trim()}.`);
    }, "primary"), s ? button("Cancel", () => openStores()) : null));
}

// ------------------------------------------------------------------ HQ brand manual
async function openManual() {
  const view = clear();
  tabs("manual");
  const section = panel("Brand manual", "Upload the brand manual, seasonal promo rules and the hygiene checklist. Managers can look up what it says at each station.");
  if (!session.can.upload_manual) { section.append(empty("This key cannot upload documents", "Ask the administrator to recreate the HQ standards key.")); return; }
  const { documents } = await api("/manual/documents");
  if (view !== viewRevision) return;
  const file = input(null, { type: "file", accept: ".pdf,.docx,.txt" });
  section.append(h("div", "row", field("Add a document (PDF, Word or text, up to 25 MB)", file), button("Upload", async () => {
    if (!file.files[0]) throw new Error("Choose a file first.");
    const form = new FormData(); form.append("file", file.files[0]);
    await api("/manual/documents", "POST", form, true);
    await openManual(); say(`Uploaded ${file.files[0].name}. It can take a minute before it can be searched.`);
  }, "primary")));
  section.append(documents.length ? table(["Document", "Pages", "Type"], documents.map((d) => [d.title || d.id, String(d.pages ?? "-"), d.type || "-"]))
    : empty("No documents yet", "Upload the brand manual above."));
}

// ------------------------------------------------------------------ store manager: today
async function openToday() {
  const view = clear();
  tabs("today");
  if (!session.store) {
    panel("", "").append(empty("Your key is not linked to a store yet", "Ask HQ to add you as the manager of your store, then sign in again."));
    return;
  }
  const { openings } = await api("/openings?days=1");
  if (view !== viewRevision) return;
  const today = openings.find((o) => o.store.id === session.store.id);
  if (today?.status === "submitted") return doneScreen(today.id);
  if (today) return walk(await api("/openings/" + encodeURIComponent(today.id)));
  const { standards, published } = await api("/standards");
  if (view !== viewRevision) return;
  const p = panel("", "");
  p.classList.add("walk");
  if (!published) { p.append(empty("No opening standards yet", "HQ has not published them. Check again later.")); return; }
  p.append(t("p", session.store.name, "wide"), t("p", `Opening walkthrough. Due by ${standards.deadline}.`, "muted"),
    h("ol", "", standards.stations.map((s) => t("li", s.name))),
    t("p", "Each station: answer one question, then take a live photo. It takes about 4 minutes.", "small"),
    button("Start the walkthrough", async () => {
      const where = await locate();
      const item = await api("/openings", "POST", where);
      walk(item);
    }, "primary shoot"));
}

function locate() {
  return new Promise((resolve) => {
    if (!navigator.geolocation) return resolve({ location_error: "not available" });
    navigator.geolocation.getCurrentPosition(
      (p) => resolve({ location: { lat: p.coords.latitude, lon: p.coords.longitude, accuracy_m: Math.min(p.coords.accuracy, 100000) } }),
      (e) => resolve({ location_error: e.code === 1 ? "permission denied" : "not available" }),
      { enableHighAccuracy: true, timeout: 8000, maximumAge: 60000 });
  });
}

async function walk(item) {
  const view = clear();
  tabs("today");
  const stations = item.standards.stations;
  let here = stations.findIndex((s) => !item.observations[s.id]?.length);
  if (here === -1) here = stations.length;
  let answer = null, stream = null, torch = false;
  const pending = new Set((await outbox.all()).filter((e) => e.opening === item.id && e.kind === "photo").map((e) => e.station));
  if (view !== viewRevision) return;

  const box = h("div", "walk");
  work.append(box);
  const steps = h("div", "steps");
  const finder = h("div", "viewfinder");
  const video = h("video"); video.playsInline = true; video.muted = true; video.autoplay = true;
  const word = h("span", "word");
  const tools = h("div", "tools");
  finder.append(video, word, tools);
  const sheet = h("div", "ticketsheet");
  const checklist = h("section", "opening-checklist", t("h2", "Opening checklist"));
  const count = t("p", "", "muted");
  checklist.append(count, steps);
  box.append(checklist, finder, sheet);

  async function camera() {
    if (!navigator.mediaDevices?.getUserMedia) throw new Error("This browser cannot use the camera. Open the page in Chrome or Safari over https.");
    stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: { ideal: "environment" }, width: { ideal: 1280 } }, audio: false });
    cleanup.push(() => stream.getTracks().forEach((tr) => tr.stop()));
    video.srcObject = stream;
    const track = stream.getVideoTracks()[0];
    if (track.getCapabilities?.().torch) tools.append(button("Flashlight", async () => {
      torch = !torch; await track.applyConstraints({ advanced: [{ torch }] });
    }));
  }

  function drawSteps() {
    const checked = stations.filter(s => item.observations[s.id]?.length).length;
    count.textContent = `${checked} / ${stations.length} checked`;
    steps.replaceChildren(...stations.map((s, i) => {
      const atts = item.observations[s.id] || [];
      const last = atts[atts.length - 1];
      const b = t("button", String(i + 1), pending.has(s.id) ? "queued" : !last ? "" : last.result === "passed" ? "done" : "fail");
      const status = pending.has(s.id) ? "Photo queued" : !last ? "Needs a photo" : last.result === "passed" ? "Passed" : "Needs correction";
      b.replaceChildren(t("span", s.name), t("span", status, "station-state"));
      b.title = s.name + " · " + status;
      b.setAttribute("aria-label", b.title);
      b.type = "button";
      if (i === here) {
        b.classList.add("here");
        b.setAttribute("aria-current", "step");
      }
      b.addEventListener("click", () => { here = i; answer = null; draw(); });
      return b;
    }));
  }

  function draw(result) {
    drawSteps();
    if (here >= stations.length) return review();
    const s = stations[here];
    word.textContent = "Stamp word: " + item.challenge[s.id];
    finder.hidden = false;
    const shoot = t("button", "Take photo", "primary shoot");
    shoot.type = "button";
    shoot.disabled = answer === null;
    const answerBox = answerControl(s, (v) => { answer = v; shoot.disabled = v === null || v === ""; });
    shoot.addEventListener("click", () => capture(s, shoot));
    // the result of the last photo comes first: on a phone it must be visible without scrolling
    fill(sheet, result || null, t("p", `${item.store?.name || session.store.name} · Station ${here + 1} of ${stations.length}`, "n"), t("h2", s.name), t("p", s.prompt),
      t("p", item.expected[s.id], "small"), answerBox, shoot,
      session.can.manual ? button("What does the manual say?", () => manual(s)) : null);
    if (result) sheet.scrollIntoView({ block: "start", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
  }

  function answerControl(s, set) {
    const kind = s.check.kind;
    if (kind === "temperature") {
      const v = input("", { type: "number", inputMode: "decimal", step: "0.1", placeholder: "°C on the display" });
      v.addEventListener("input", () => set(v.value === "" ? null : Number(v.value)));
      return h("div", "temp", v, t("span", "°C", "wide"));
    }
    if (kind === "day_dot") {
      const colours = { blue: "#2f6fd6", yellow: "#f2cf1d", red: "#d23a2b", brown: "#7a4a2a", green: "#2c9a56", orange: "#ef7f1a",
        black: "#1d1d1d", white: "#ffffff", purple: "#7d3fb5", pink: "#ee7ab0" };
      const wrap = h("div", "dots");
      Object.entries(colours).forEach(([name, hex]) => {
        const b = t("button", name); b.type = "button"; b.style.background = hex; b.title = name; b.setAttribute("aria-label", name);
        b.setAttribute("aria-pressed", "false");
        b.addEventListener("click", () => { wrap.querySelectorAll("button").forEach((x) => x.setAttribute("aria-pressed", "false"));
          b.setAttribute("aria-pressed", "true"); set(name); });
        wrap.append(b);
      });
      return h("div", "", t("p", "Which colour are the day dots on the bins?", "small"), wrap);
    }
    const wrap = h("div", "answer");
    [["Yes, it meets the standard", true], ["No", false]].forEach(([label, v]) => {
      const b = t("button", label); b.type = "button"; b.setAttribute("aria-pressed", "false");
      b.addEventListener("click", () => { wrap.querySelectorAll("button").forEach((x) => x.setAttribute("aria-pressed", "false"));
        b.setAttribute("aria-pressed", "true"); set(v); });
      wrap.append(b);
    });
    return wrap;
  }

  function frame(s) {                                // the live frame, stamped so HQ sees it came from this walkthrough
    const w = video.videoWidth, hgt = video.videoHeight;
    if (!w || !hgt) throw new Error("The camera is still starting. Try again in a second.");
    const scale = Math.min(1, 1280 / Math.max(w, hgt));
    const c = document.createElement("canvas");
    c.width = Math.round(w * scale); c.height = Math.round(hgt * scale);
    const g = c.getContext("2d");
    g.drawImage(video, 0, 0, c.width, c.height);
    const bar = Math.max(28, Math.round(c.height * 0.055));
    g.fillStyle = "rgba(0,0,0,.6)"; g.fillRect(0, c.height - bar, c.width, bar);
    g.fillStyle = "#fff"; g.font = `700 ${Math.round(bar * 0.5)}px Archivo, sans-serif`; g.textBaseline = "middle";
    g.fillText(`${item.store.name}  |  ${s.name}  |  ${item.challenge[s.id].toUpperCase()}  |  ${new Date().toLocaleString()}`, 10, c.height - bar / 2);
    return c.toDataURL("image/jpeg", 0.82).split(",")[1];
  }

  async function capture(s, shoot) {
    shoot.disabled = true;
    say("");
    const body = { id: uuid(), revision: item.revision, jpeg: frame(s), observation: answer, note: "" };
    try {
      const reply = await api(`/openings/${encodeURIComponent(item.id)}/stations/${s.id}`, "PUT", body);
      item = reply;
      const r = reply.result;
      if (r.passed) {
        here = nextOpen(here);
        answer = null;
        draw(h("div", "ok pop", `${s.name}: passed.`, ...r.flags.map((f) => t("p", f.text, "small"))));
      } else {
        speak(r.cue);
        answer = null;
        draw(h("div", "cue pop", t("b", `${s.name}: does not meet the standard`), t("p", r.cue),
          h("div", "row", button("I fixed it, retake", () => { answer = null; draw(); }), button("Keep as failed, next station", () => { here = nextOpen(here); answer = null; draw(); }))));
      }
    } catch (e) {
      if (e.status === 422 && e.data?.quality) {
        draw(h("div", "cue pop", t("b", "Take the photo again"), t("p", e.message),
          e.data.suggest_torch && tools.childElementCount ? t("p", "Tap Flashlight at the top of the camera.") : null));
        shoot.disabled = false;
      } else if (e.status === 0) {                  // no network: keep it on the phone, send it later
        await outbox.add({ id: body.id, kind: "photo", opening: item.id, station: s.id, body, at: Date.now() });
        pending.add(s.id);
        here = nextOpen(here); answer = null;
        draw(h("div", "queued-note pop", t("b", "Saved on this phone"), t("p", "No connection right now. The photo is sent as soon as the phone is back online.")));
        outbox.kick();
      } else if (e.status === 409) {
        item = await api("/openings/" + encodeURIComponent(item.id)); say(e.message, true); draw();
      } else { say(e.message, true); shoot.disabled = false; }
    }
  }

  function nextOpen(from) {
    for (let i = 1; i <= stations.length; i++) {
      const j = (from + i) % stations.length;
      if (!item.observations[stations[j].id] && !pending.has(stations[j].id)) return j;
    }
    return stations.length;
  }

  async function manual(s) {
    const r = await api(`/openings/${encodeURIComponent(item.id)}/stations/${s.id}/manual`);
    const out = h("div", "stack", t("h3", "From the brand manual"));
    out.append(...(r.passages.length ? r.passages.map((p) => h("div", "", t("p", `${p.title}, page ${p.page}`, "muted small"), t("p", p.text)))
      : [t("p", "Nothing found in the uploaded manual for this station.", "muted")]));
    draw(out);
  }

  function review() {
    finder.hidden = true;
    const s = item.summary;
    const waiting = pending.size;
    fill(sheet, t("h2", "All stations checked"),
      t("p", `${s.passed} passed, ${s.failed} failed${s.fixed ? `, ${s.fixed} fixed on the spot` : ""}.`),
      waiting ? t("p", `${waiting} photo(s) still waiting for a connection. Send to HQ once they are uploaded.`, "queued-note") : null,
      button("Send to HQ", async () => {
        if (pending.size) throw new Error("Some photos are still on this phone. Wait for a connection.");
        const latest = await api("/openings/" + encodeURIComponent(item.id));
        const done = await api(`/openings/${encodeURIComponent(item.id)}/submit`, "POST", { revision: latest.revision });
        doneScreen(done.id);
      }, "primary shoot"),
      button("Go back to a station", () => { here = 0; draw(); }, "quiet"));
  }

  const onSynced = async (e) => {
    if (e.detail.opening !== item.id || view !== viewRevision) return;
    pending.delete(e.detail.station);
    item = await api("/openings/" + encodeURIComponent(item.id));
    drawSteps();
    if (here >= stations.length) review();
  };
  window.addEventListener("qsr-synced", onSynced);
  cleanup.push(() => window.removeEventListener("qsr-synced", onSynced));
  draw();
  try { await camera(); } catch (e) { say(e.message.includes("ermission") ? "Allow the camera for this page, then reload it." : e.message, true); }
}

function speak(text) {
  try {
    if (localStorage.getItem("qsr-voice") === "off" || !window.speechSynthesis) return;
    speechSynthesis.cancel(); speechSynthesis.speak(new SpeechSynthesisUtterance(text));
  } catch { /* no speech on this phone */ }
}

async function doneScreen(id) {
  const view = clear();
  tabs("today");
  const item = await api("/openings/" + encodeURIComponent(id));
  if (view !== viewRevision) return;
  const s = item.summary;
  const p = panel("", "");
  p.classList.add("walk");
  p.append(t("p", item.store.name, "wide"), status(s.open.length ? "red" : "green", `Sent to HQ at ${clock(item.submitted_at)}`),
    t("p", `${s.passed} passed, ${s.failed} failed, ${s.fixed} fixed on the spot.` + (item.late ? " Sent after the deadline." : "")),
    s.open.length ? t("p", "HQ will follow up on the failed checks.", "muted") : t("p", "Have a good opening.", "muted"),
    button("See the scorecard", () => openScorecard(item.id, openToday)));
}

async function openHistory() {
  const view = clear();
  tabs("history");
  const { openings } = await api("/openings?days=30");
  if (view !== viewRevision) return;
  const p = panel("Last 30 days", "");
  p.append(openings.length ? table(["Day", "Status", "Passed", "Failed", ""], openings.map((o) => [
    dayName(o.date), o.status === "submitted" ? (o.late ? "Sent late" : "Sent") : "Not sent", String(o.summary.passed), String(o.summary.failed),
    button("Open", () => openScorecard(o.id, openHistory))])) : empty("No openings yet", "Your first walkthrough appears here."));
}

// ------------------------------------------------------------------ offline outbox (IndexedDB)
const outbox = (() => {
  let dbp = null, running = false;
  const db = () => dbp || (dbp = new Promise((ok, fail) => {
    const r = indexedDB.open("qsr-opening", 1);
    r.onupgradeneeded = () => r.result.createObjectStore("outbox", { keyPath: "id" });
    r.onsuccess = () => ok(r.result); r.onerror = () => fail(r.error);
  }));
  const tx = async (mode, fn) => { const d = await db(); return new Promise((ok, fail) => {
    const x = d.transaction("outbox", mode); const s = x.objectStore("outbox"); const out = fn(s);
    x.oncomplete = () => ok(out?.result); x.onerror = () => fail(x.error); }); };
  async function all() { try { return (await tx("readonly", (s) => s.getAll())) || []; } catch { return []; } }
  async function kick() {
    if (running || !key) return;
    running = true;
    try {
      for (const e of (await all()).sort((a, b) => a.at - b.at)) {
        try {
          const latest = await api("/openings/" + encodeURIComponent(e.opening));
          await api(`/openings/${encodeURIComponent(e.opening)}/stations/${e.station}`, "PUT", { ...e.body, revision: latest.revision });
        } catch (err) {
          if (err.status === 0) break;              // still offline: try again later
          if (err.status === 409 && !/already sent/.test(err.message)) continue;    // a race: next round
        }
        await tx("readwrite", (s) => s.delete(e.id));   // sent, or refused for good (shown on the scorecard as missing)
        window.dispatchEvent(new CustomEvent("qsr-synced", { detail: e }));
      }
    } finally { running = false; }
  }
  return { add: (e) => tx("readwrite", (s) => s.put(e)), all, kick };
})();
window.addEventListener("online", () => outbox.kick());
setInterval(() => outbox.kick(), 20000);

// ------------------------------------------------------------------ sign in
async function signIn(value, remember) {
  key = value.trim();
  try {
    session = await api("/session");
  } catch (e) {
    key = "";
    try { localStorage.removeItem(KEY_STORE); } catch { /* */ }
    throw e.status === 401 || e.status === 403 || e.status === 404 ? new Error("This access key is not valid for the opening audits.") : e;
  }
  try { if (remember) localStorage.setItem(KEY_STORE, key); else localStorage.removeItem(KEY_STORE); } catch { /* storage blocked */ }
  $("sign-in").hidden = true;
  $("who").hidden = false;
  $("who-name").textContent = session.actor.name;
  $("identity").textContent = has("operate") && session.store ? session.store.name : (has("publish") ? "HQ standards" : "HQ operations");
  outbox.kick();
  await (has("operate") ? openToday() : openBoard());
}

$("sign-in").addEventListener("submit", async (event) => {
  event.preventDefault();
  const b = event.currentTarget.querySelector("button");
  b.disabled = true;
  try { await signIn($("key").value, $("remember").checked); $("key").value = ""; } catch (e) { say(e.message, true); }
  finally { b.disabled = false; }
});
$("sign-out").addEventListener("click", () => { try { localStorage.removeItem(KEY_STORE); } catch { /* */ } location.replace(location.pathname); });

(async () => {                                          // a sign-in link (#key=...) or a remembered key
  let stored = "";
  const fromLink = new URLSearchParams(location.hash.slice(1)).get("key");
  if (fromLink) history.replaceState(null, "", location.pathname);
  try { stored = localStorage.getItem(KEY_STORE) || ""; } catch { /* */ }
  const value = fromLink || stored;
  if (!value) return;
  try { await signIn(value, true); } catch (e) { say(e.message, true); }
})();
