"use strict";

const ColdOffline = (() => {
  let db;
  const open = () => db ??= new Promise((resolve, reject) => {
    const request = indexedDB.open("cold-chain-receiving", 1);
    request.onupgradeneeded = () => request.result.createObjectStore("workspaces");
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });

  async function keyFor(secret) {
    const bytes = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(secret));
    return Array.from(new Uint8Array(bytes), (byte) => byte.toString(16).padStart(2, "0")).join("");
  }

  async function workspace(id, change) {
    const database = await open();
    return new Promise((resolve, reject) => {
      const transaction = database.transaction("workspaces", change ? "readwrite" : "readonly");
      const store = transaction.objectStore("workspaces");
      const request = store.get(id);
      let value, failure;
      request.onsuccess = () => {
        try {
          value = request.result;
          if (change) {
            value = change(value);
            store.put(value, id);
          }
        } catch (error) {
          failure = error;
          transaction.abort();
        }
      };
      transaction.oncomplete = () => resolve(value);
      transaction.onabort = () => reject(failure || transaction.error || new Error("Offline storage failed."));
    });
  }

  function hud(verdict, destination) {
    destination = destination?.trim().replace(/\s+/g, " ") || "";
    const pass = verdict === "PASS";
    if (!pass && verdict !== "QUARANTINE") return {
      tone: "AMBER", headline: "WIPE OR SPEAK LOT",
      speech: "Wipe the label or verify the lot and expiry before continuing.",
    };
    const title = pass ? "PASS" : "STOP";
    const speech = (pass ? "Pallet accepted." : "Stop. Move pallet to quarantine.")
      + (destination ? " Destination " + destination + "." : "");
    return { tone: pass ? "GREEN" : "RED",
      headline: (destination ? title + " — " + destination.toUpperCase() : title).slice(0, 28),
      speech: speech.split(/\s+/).slice(0, 18).join(" ") };
  }

  function preview(body, pallet, rule) {
    const data = body.observations;
    const logger = body.logger || pallet.logger_reading;
    function result(verdict, reason, destination) {
      return { verdict, reasons: reason ? [reason] : [], destination,
        cited_sop_clause: rule.sop_clause_id, hud: hud(verdict, destination) };
    }
    const retry = (reason) => result("RETRY_WIPE_OR_VOICE", reason);
    const hold = (reason) => result("QUARANTINE", reason, rule.quarantine_zone);
    if (!data.lot_number || !data.expiry_date ||
        (!["VOICE_FALLBACK", "MANUAL_ENTRY"].includes(data.source) && !(data.ocr_confidence >= .95))) {
      return retry("Label unclear. Wipe the label or verify its lot and expiry directly.");
    }
    const temperatures = [logger?.max_recorded_c, data.manual_temp_c];
    if (logger?.excursion || data.temp_strip_state === "RED_BREACHED" ||
        temperatures.some((value) => value != null && (value < rule.min_c || value > rule.max_c))) {
      return hold("Temperature excursion detected");
    }
    if ((Date.parse(data.expiry_date) - Date.parse(body.captured_at.slice(0, 10))) / 86400000 < rule.shelf_days) {
      return hold("Remaining shelf life is below the published minimum");
    }
    if (!data.sku) return retry("Verify the product SKU before continuing.");
    if (data.sku.toUpperCase() !== pallet.sku.toUpperCase() || data.sku.toUpperCase() !== rule.sku.toUpperCase()) {
      return hold("SKU differs from the expected purchase-order pallet");
    }
    if (pallet.expected_lot && data.lot_number.toUpperCase() !== pallet.expected_lot.toUpperCase()) {
      return hold("Lot differs from the expected purchase-order pallet");
    }
    if (data.temp_strip_state !== rule.strip_pass_state) return retry("Verify the temperature indicator before continuing.");
    return result("PASS", null, rule.assigned_bay);
  }

  function project(state) {
    if (!state?.order) return null;
    const order = structuredClone(state.order);
    for (const entry of state.queue) {
      const pallet = order.pallets[entry.palletId];
      if (entry.body.logger) pallet.logger_reading = entry.body.logger;
      pallet.queued = true;
      if (entry.verification.verdict === "RETRY_WIPE_OR_VOICE") pallet.retry_count = (pallet.retry_count || 0) + 1;
      else pallet.status = entry.verification.verdict === "PASS" ? "accepted" : "hold";
    }
    if (!order.session_summary || !state.queue.length) return order;
    const ids = order.pallet_sequence || Object.keys(order.pallets).sort();
    const pending = ids.filter((id) => order.pallets[id].status === "pending");
    const passed = ids.filter((id) => order.pallets[id].status === "accepted").length;
    Object.assign(order.session_summary, {
      pending: pending.length, passed, quarantined: ids.length - pending.length - passed,
      retries: ids.reduce((sum, id) => sum + (order.pallets[id].retry_count || 0), 0),
      active_pallet_id: pending[0], pallet_index: pending.length ? ids.indexOf(pending[0]) + 1 : null,
      complete: pending.length === 0,
    });
    return order;
  }

  return { keyFor, workspace, project, preview };
})();
