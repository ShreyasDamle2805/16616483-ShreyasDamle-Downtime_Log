/* Tablet capture PWA: fast tagging, IndexedDB snapshot/outbox and idempotent sync. */
(function () {
  "use strict";
  const {
    el, clear, fillSelect, api, toast, modal, fmtDuration, fmtPct, fmtIST, fmtDate,
    stateBadge, renderSummary, claimDescription,
  } = window.DT;

  const DB_NAME = "downtime-log";
  const DB_VERSION = 1;
  let dbPromise = null;
  let snapshot = null;
  let outbox = [];
  let session = null;
  let serverReachable = navigator.onLine;
  let selection = null;
  let flushing = false;
  let installPrompt = null;
  let currentModal = null;
  let cachedUser = null;
  let cachedOperator = null;

  const $ = (id) => document.getElementById(id);
  const netBadge = $("net-badge");
  const userChip = $("tablet-user");
  const offlineBanner = $("offline-banner");
  const dateSelect = $("date-select");
  const shiftSelect = $("shift-select");
  const operatorSelect = $("operator-select");
  const syncBtn = $("sync-btn");
  const pendingBadge = $("pending-badge");
  const outboxSection = $("outbox-section");
  const outboxList = $("outbox-list");
  const summaryEl = $("summary");
  const stopList = $("stop-list");
  const signedBanner = $("signed-banner");
  const installBtn = $("install-btn");

  /* ---------- IndexedDB ---------- */

  function openDB() {
    if (dbPromise) return dbPromise;
    dbPromise = new Promise((resolve, reject) => {
      if (!("indexedDB" in window)) {
        reject(new Error("This browser does not provide IndexedDB."));
        return;
      }
      const request = indexedDB.open(DB_NAME, DB_VERSION);
      request.onupgradeneeded = () => {
        const db = request.result;
        if (!db.objectStoreNames.contains("snapshots")) db.createObjectStore("snapshots", { keyPath: "key" });
        if (!db.objectStoreNames.contains("outbox")) db.createObjectStore("outbox", { keyPath: "id" });
        if (!db.objectStoreNames.contains("kv")) db.createObjectStore("kv", { keyPath: "key" });
      };
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error || new Error("Could not open local storage."));
    });
    return dbPromise;
  }

  async function idbGet(store, key) {
    const db = await openDB();
    return new Promise((resolve, reject) => {
      const req = db.transaction(store, "readonly").objectStore(store).get(key);
      req.onsuccess = () => resolve(req.result || null);
      req.onerror = () => reject(req.error);
    });
  }

  async function idbAll(store) {
    const db = await openDB();
    return new Promise((resolve, reject) => {
      const req = db.transaction(store, "readonly").objectStore(store).getAll();
      req.onsuccess = () => resolve(req.result || []);
      req.onerror = () => reject(req.error);
    });
  }

  async function idbPut(store, value) {
    const db = await openDB();
    return new Promise((resolve, reject) => {
      const tx = db.transaction(store, "readwrite");
      tx.objectStore(store).put(value);
      tx.oncomplete = () => resolve(value);
      tx.onerror = () => reject(tx.error);
      tx.onabort = () => reject(tx.error || new Error("Local storage write was aborted."));
    });
  }

  async function idbDelete(store, key) {
    const db = await openDB();
    return new Promise((resolve, reject) => {
      const tx = db.transaction(store, "readwrite");
      tx.objectStore(store).delete(key);
      tx.oncomplete = () => resolve();
      tx.onerror = () => reject(tx.error);
    });
  }

  async function clearLocalData() {
    // Clear cached operational data and the remembered user, tablet and operator.
    for (const store of ["snapshots", "outbox", "kv"]) {
      try {
        const db = await openDB();
        await new Promise((resolve, reject) => {
          const tx = db.transaction(store, "readwrite");
          tx.objectStore(store).clear();
          tx.oncomplete = resolve;
          tx.onerror = () => reject(tx.error);
        });
      } catch (_) { /* best effort on sign-out */ }
    }
  }

  /* ---------- Helpers ---------- */

  const IST = 19800;
  function fmtTime(ts) {
    if (ts === null || ts === undefined) return "open";
    const d = new Date((Number(ts) + IST) * 1000);
    return `${String(d.getUTCHours()).padStart(2, "0")}:${String(d.getUTCMinutes()).padStart(2, "0")}`;
  }

  function newId() {
    if (window.crypto && typeof window.crypto.randomUUID === "function") return window.crypto.randomUUID();
    const bytes = new Uint8Array(16);
    window.crypto.getRandomValues(bytes);
    return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
  }

  function isOffline() {
    return !navigator.onLine || !serverReachable;
  }

  function updateNetUI() {
    const offline = isOffline();
    netBadge.textContent = offline ? "Offline" : "Online";
    netBadge.className = `conn-badge ${offline ? "offline" : "online"}`;
    offlineBanner.hidden = !offline;
    const pending = outbox.filter((x) => x.status === "pending").length;
    const failed = outbox.filter((x) => x.status === "error").length;
    pendingBadge.hidden = outbox.length === 0;
    pendingBadge.textContent = failed
      ? `${pending} queued · ${failed} failed`
      : `${pending} queued`;
  }

  function taxonomyLabels(version, reasonCode, subreasonCode) {
    const taxonomy = snapshot && snapshot.taxonomy;
    if (!taxonomy || version !== taxonomy.version) {
      return { reason: `${reasonCode} [unknown ${version} code]`, sub: subreasonCode || null };
    }
    const reason = (taxonomy.reasons || []).find((r) => r.code === reasonCode);
    if (!reason) return { reason: `${reasonCode} [unknown ${version} code]`, sub: subreasonCode || null };
    const sub = subreasonCode ? (reason.subreasons || []).find((s) => s.code === subreasonCode) : null;
    return {
      reason: reason.label,
      sub: subreasonCode ? (sub ? sub.label : `${subreasonCode} [unknown sub-reason]`) : null,
    };
  }

  function claimOverlapsItem(payload, item) {
    if (payload.machine_id !== item.machine_id) return false;
    const sources = payload.source_stop_ids || [];
    if (sources.some((sid) => (item.source_stop_ids || []).includes(sid))) return true;
    const aEnd = payload.end_ts === null || payload.end_ts === undefined ? Infinity : payload.end_ts;
    const bEnd = item.end_ts === null || item.end_ts === undefined ? Infinity : item.end_ts;
    return payload.start_ts < bEnd && item.start_ts < aEnd;
  }

  function operatorName(id) {
    if (session && session.user && session.user.id === id) return session.user.name;
    const found = (snapshot && snapshot.operators || []).find((o) => o.id === id);
    return found ? found.name : id;
  }

  function selectedOperatorId() {
    return operatorSelect.value || (snapshot && snapshot.operators && snapshot.operators[0] && snapshot.operators[0].id) || "";
  }

  /* ---------- Auth and state ---------- */

  async function getSessionOrCached() {
    try {
      const me = await api("/api/auth/me");
      serverReachable = true;
      if (!me.authenticated) {
        window.location.replace("/login");
        return false;
      }
      if (!me.tablet) {
        window.location.replace(me.redirect || "/login");
        return false;
      }
      session = me;
      cachedUser = { user: me.user, tablet: me.tablet };
      await idbPut("kv", { key: "last_user", value: cachedUser }).catch(() => {});
    } catch (err) {
      if (err.code === "network") {
        serverReachable = false;
        const stored = await idbGet("kv", "last_user").catch(() => null);
        cachedUser = stored ? stored.value : null;
        session = cachedUser;
      } else {
        window.location.replace("/login");
        return false;
      }
    }
    if (session) {
      userChip.textContent = `${session.user.name}${session.tablet ? ` · ${session.tablet.id}` : ""}`;
    } else {
      userChip.textContent = "Offline tablet";
    }
    return true;
  }

  function populateControls() {
    if (!snapshot) return;
    const dates = [...(snapshot.dates || [])];
    if (!dates.includes(snapshot.date)) dates.unshift(snapshot.date);
    fillSelect(dateSelect, dates.map((d) => ({ value: d, label: fmtDate(d) })), snapshot.date);
    fillSelect(shiftSelect, (snapshot.shifts || ["A", "B", "C"].map((code) => ({
      value: code, label: `Shift ${code}`,
    }))).map((s) => ({ value: s.code || s.value, label: s.label || `Shift ${s}` })), snapshot.shift);

    const operators = snapshot.operators || [];
    const preferred = cachedOperator
      || (session && session.user && session.user.role === "operator" ? session.user.id : "")
      || (operators[0] && operators[0].id) || "";
    fillSelect(operatorSelect, operators.map((o) => ({ value: o.id, label: `${o.name}` })), preferred);
    if (!operatorSelect.value && operators.length) operatorSelect.value = operators[0].id;
  }

  async function loadState(opts = {}) {
    const wantDate = opts.date || selection && selection.date || dateSelect.value || null;
    const wantShift = opts.shift || selection && selection.shift || shiftSelect.value || null;
    const previous = snapshot;
    let next = null;

    if (navigator.onLine) {
      try {
        const q = wantDate && wantShift
          ? `?date=${encodeURIComponent(wantDate)}&shift=${encodeURIComponent(wantShift)}`
          : "";
        next = await api(`/api/tablet/state${q}`);
        serverReachable = true;
      } catch (err) {
        if (err.status === 401 || err.status === 403) {
          window.location.replace("/login");
          return;
        }
        if (err.code === "network") {
          serverReachable = false;
        } else {
          toast(err.message || "Could not load the tablet state.", "error");
          return;
        }
      }
    } else {
      serverReachable = false;
    }

    if (next) {
      snapshot = next;
      selection = { date: next.date, shift: next.shift };
      await idbPut("snapshots", { key: `${next.date}|${next.shift}`, saved_at: Date.now(), state: next }).catch(() => {});
      await idbPut("kv", { key: "last_selection", value: selection }).catch(() => {});
    } else {
      // Offline: use the requested snapshot, or fall back to the most recent cached one.
      if (wantDate && wantShift) {
        const entry = await idbGet("snapshots", `${wantDate}|${wantShift}`).catch(() => null);
        if (entry) next = entry.state;
      }
      if (!next && !wantDate) {
        const all = (await idbAll("snapshots").catch(() => [])).sort((a, b) => b.saved_at - a.saved_at);
        if (all.length) next = all[0].state;
      }
      if (!next) {
        if (previous) {
          snapshot = previous;
          applySnapshot();
          toast("No offline copy of that shift is saved on this tablet. Choose a cached shift or reconnect.", "", 5500);
        } else {
          renderEmpty("No offline copy is available on this tablet yet. Connect to the server once, then try again.");
        }
        updateNetUI();
        return;
      }
      snapshot = next;
      selection = { date: next.date, shift: next.shift };
    }

    applySnapshot();
    updateNetUI();
    if (!opts.skipFlush && navigator.onLine) {
      await flushOutbox();
    }
  }

  function applySnapshot() {
    if (!snapshot) return;
    clear(dateSelect);
    clear(shiftSelect);
    populateControls();
    $("tablet-eyebrow").textContent = `${snapshot.tablet.label} · ${snapshot.tablet.id}`;
    $("tablet-title").textContent = `${snapshot.cell.name} downtime`;
    $("tablet-subtitle").textContent = `${fmtDate(snapshot.date)} · Shift ${snapshot.shift} · ${snapshot.shift_window_label || (snapshot.shifts.find((s) => s.code === snapshot.shift) || {}).window || ""} IST`;
    renderSummary(summaryEl, snapshot.report);
    signedBanner.hidden = !snapshot.signed;
    if (snapshot.signed) {
      signedBanner.textContent = "This shift is signed off. Operators cannot add claims; a supervisor records corrections as reasoned amendments.";
    }
    renderStops();
    renderOutbox();
    updateNetUI();
  }

  function renderEmpty(message) {
    $("tablet-title").textContent = "Tablet offline";
    $("tablet-subtitle").textContent = "No cached shift is available yet.";
    clear(stopList);
    stopList.appendChild(el("div", { class: "empty-state", text: message }));
    clear(outboxList);
    clear(summaryEl);
    signedBanner.hidden = true;
  }

  /* ---------- Outbox and sync ---------- */

  function outboxSorted() {
    return [...outbox].sort((a, b) => (a.queued_at || 0) - (b.queued_at || 0));
  }

  async function reloadOutbox() {
    outbox = await idbAll("outbox").catch(() => outbox);
    updateNetUI();
  }

  async function queueClaim(payload, status = "pending", error = null) {
    const queued = {
      id: payload.id,
      payload: { ...payload, capture_mode: "offline" },
      status,
      error,
      queued_at: Date.now(),
    };
    await idbPut("outbox", queued);
    await reloadOutbox();
    renderStops();
    renderOutbox();
  }

  async function removeOutboxItem(id) {
    await idbDelete("outbox", id);
    await reloadOutbox();
    renderStops();
    renderOutbox();
  }

  async function flushOutbox() {
    if (flushing) return;
    await reloadOutbox();
    const pending = outboxSorted().filter((x) => x.status === "pending");
    if (!pending.length) return;
    if (!navigator.onLine) {
      toast("Still offline — queued claims are safe on this tablet.", "", 3500);
      return;
    }
    flushing = true;
    syncBtn.disabled = true;
    syncBtn.textContent = "Syncing…";
    let synced = 0;
    let rejected = 0;
    try {
      const result = await api("/api/sync", { method: "POST", body: { events: pending.map((x) => x.payload) } });
      serverReachable = true;
      for (const res of result.results || []) {
        const item = pending.find((x) => x.id === res.id);
        if (!item) continue;
        if (res.ok) {
          await idbDelete("outbox", res.id);
          synced += 1;
        } else {
          rejected += 1;
          const current = await idbGet("outbox", res.id);
          if (current) {
            current.status = "error";
            current.error = `${res.error || "Rejected by server"}${res.code ? ` (${res.code})` : ""}`;
            await idbPut("outbox", current);
          }
        }
      }
      await reloadOutbox();
      if (synced) {
        toast(`${synced} queued claim${synced === 1 ? "" : "s"} synced.`, "success");
        await loadState({ skipFlush: true });
      }
      if (rejected) {
        toast(`${rejected} queued claim${rejected === 1 ? "" : "s"} could not be synced. See “Queued on this tablet”.`, "error", 6500);
      }
    } catch (err) {
      if (err.status === 401) {
        serverReachable = false;
        toast("Your session has expired. Sign in again to sync the queued claims.", "error", 6500);
      } else if (err.code === "network") {
        serverReachable = false;
        toast("Still offline — queued claims remain on this tablet.", "", 4000);
      } else {
        toast(err.message || "Sync failed.", "error", 5500);
      }
    } finally {
      flushing = false;
      syncBtn.disabled = false;
      syncBtn.textContent = "Sync now";
      await reloadOutbox().catch(() => {});
      renderOutbox();
      renderStops();
      updateNetUI();
    }
  }

  function renderOutbox() {
    if (!outbox.length) {
      outboxSection.hidden = true;
      clear(outboxList);
      return;
    }
    outboxSection.hidden = false;
    clear(outboxList);
    for (const item of outboxSorted()) {
      const p = item.payload;
      const labels = taxonomyLabels(p.reason_version, p.reason_code, p.subreason_code);
      const isError = item.status === "error";
      const metaBits = [
        p.machine_id,
        operatorName(p.operator_id),
        fmtIST(p.captured_at),
        p.part_number ? `PN ${p.part_number}` : "",
      ].filter(Boolean).join(" · ");
      const action = el("button", {
        class: `btn btn-small ${isError ? "btn-danger" : "btn-secondary"}`,
        type: "button",
        text: isError ? "Discard" : "Cancel",
        onClick: async () => {
          if (!window.confirm(isError ? "Discard this rejected claim from the tablet?" : "Cancel and remove this queued claim?")) return;
          await removeOutboxItem(item.id);
          toast("Removed from this tablet.", "");
        },
      });
      outboxList.appendChild(el("div", { class: `outbox-item ${isError ? "error" : ""}` },
        el("div", {},
          el("strong", { text: `${labels.reason}${labels.sub ? ` · ${labels.sub}` : ""}` }),
          el("div", { class: "outbox-meta", text: metaBits }),
          el("div", { class: "outbox-meta", text: isError ? "Rejected — not synced" : "Waiting to sync" }),
          isError ? el("div", { class: "outbox-error", text: item.error || "Server rejected this claim." }) : null
        ),
        action
      ));
    }
  }

  /* ---------- Stop cards ---------- */

  function stopRange(item) {
    const start = fmtIST(item.start_ts);
    const end = item.end_ts === null || item.end_ts === undefined ? "open" : fmtIST(item.end_ts, false);
    return `${start}–${end}`;
  }

  function stopCard(item) {
    const report = snapshot.report;
    const card = el("article", { class: `stop-card state-${item.state}` });
    const top = el("div", { class: "stop-top" },
      el("div", {},
        el("div", { class: "stop-machine" },
          el("span", { class: "machine-pill", text: item.machine_id }),
          el("span", { class: "stop-time", text: stopRange(item) }),
          item.ongoing ? stateBadge("ongoing") : null
        ),
        el("div", { class: "stop-meta" },
          el("span", { text: `${item.seconds === 0 ? "" : ""}${fmtDuration(item.seconds)} in this shift` }),
          el("span", { text: `Clip ${fmtTime(item.clip_start_ts)}–${fmtTime(item.clip_end_ts)}` }),
          el("span", { text: `Rev ${item.revision}` })
        )
      ),
      el("div", { class: "stop-top-right" }, stateBadge(item.state))
    );
    card.appendChild(top);

    const reasonBox = el("div", { class: "stop-reason" });
    if (item.state === "tagged") {
      reasonBox.appendChild(el("strong", { text: claimDescription({
        reason_label: item.reason_label, reason_code: item.reason_code,
        subreason_label: item.subreason_label,
      }) }));
      const detail = [item.comment ? `Comment: ${item.comment}` : "", item.part_number ? `Part: ${item.part_number}` : ""].filter(Boolean).join(" · ");
      reasonBox.appendChild(el("span", {
        text: `${detail ? `${detail} · ` : ""}Accepted by ${item.accepted_by_name || "supervisor"}`,
      }));
    } else if (item.state === "disputed") {
      reasonBox.appendChild(el("strong", { text: "Supervisor decision needed" }));
      reasonBox.appendChild(el("span", { text: "Operators disagree. Both claims are kept and neither counts as tagged." }));
    } else if (item.state === "provisional") {
      reasonBox.appendChild(el("strong", { text: item.reason_label ? claimDescription({
        reason_label: item.reason_label, subreason_label: item.subreason_label,
      }) : "Claim waiting for a supervisor" }));
      reasonBox.appendChild(el("span", {
        text: item.issues && item.issues.length ? item.issues.join("; ") : "Not yet accepted, so this time is not counted as tagged.",
      }));
    } else {
      reasonBox.appendChild(el("strong", { text: "No reason recorded yet" }));
      reasonBox.appendChild(el("span", { text: "Tag this stop before the supervisor signs off." }));
    }
    card.appendChild(reasonBox);

    if (item.claims && item.claims.length) {
      const chips = el("div", { class: "claim-chips" });
      item.claims.forEach((claim) => {
        const accepted = item.state === "tagged" && claim.id === item.accepted_claim_id;
        const status = accepted ? "Accepted" : item.state === "disputed" ? "Competing" : "Awaiting supervisor";
        const extra = [];
        if (claim.part_number) extra.push(`Part ${claim.part_number}`);
        if (claim.comment) extra.push(`“${claim.comment}”`);
        if (!claim.complete && claim.issues && claim.issues.length) extra.push(claim.issues.join("; "));
        chips.appendChild(el("div", { class: `claim-chip ${accepted ? "accepted" : ""}` },
          el("b", { text: claim.author_name }),
          el("span", { text: `${claimDescription(claim)} · ${status}` }),
          el("span", { class: "claim-note", text: `${claim.capture_mode === "offline" ? "Offline" : claim.capture_mode === "supervisor" ? "Supervisor" : "Tablet"} · ${fmtIST(claim.captured_at)}` }),
          extra.length ? el("span", { class: "claim-note", text: extra.join(" · ") }) : null
        ));
      });
      card.appendChild(chips);
    }

    const pendingForStop = outboxSorted().filter((x) => claimOverlapsItem(x.payload, item));
    if (pendingForStop.length) {
      const overlay = el("div", { class: "pending-overlay" });
      for (const queued of pendingForStop) {
        const p = queued.payload;
        const labels = taxonomyLabels(p.reason_version, p.reason_code, p.subreason_code);
        overlay.appendChild(el("div", { class: `claim-chip ${queued.status === "error" ? "" : "pending-chip"}` },
          el("b", { text: queued.status === "error" ? "Not synced" : "Queued on tablet" }),
          el("span", { text: `${operatorName(p.operator_id)} · ${labels.reason}${labels.sub ? ` · ${labels.sub}` : ""}` }),
          queued.status === "error" ? el("span", { class: "claim-issue", text: queued.error || "Rejected" }) : null
        ));
      }
      card.appendChild(overlay);
    }

    const canTag = !snapshot.signed && !!selectedOperatorId();
    const button = el("button", {
      class: "btn btn-primary btn-large",
      type: "button",
      disabled: !canTag,
      text: snapshot.signed ? "Shift signed off" : (item.state === "tagged" ? "Add claim" : "Tag this stop"),
      onClick: () => openTagModal(item),
    });
    card.appendChild(el("div", { class: "stop-actions" },
      el("span", { class: "muted small", text: snapshot.signed ? "Corrections need a supervisor amendment." : `Tagging as ${operatorName(selectedOperatorId())}` }),
      button
    ));
    return card;
  }

  function renderStops() {
    if (!snapshot) return;
    clear(stopList);
    const items = snapshot.report.items || [];
    $("stop-count").textContent = `${items.length} stop${items.length === 1 ? "" : "s"}`;
    if (!items.length) {
      stopList.appendChild(el("div", { class: "empty-state", text: "No downtime stops for this cell in this shift." }));
      return;
    }
    for (const item of items) stopList.appendChild(stopCard(item));
  }

  /* ---------- Tagging modal: stop -> reason -> sub-reason -> (extra input) ---------- */

  function closeTagModal() {
    if (currentModal && currentModal.parentNode) currentModal.parentNode.removeChild(currentModal);
    currentModal = null;
    document.removeEventListener("keydown", modalKeydown);
  }

  function modalKeydown(event) {
    if (event.key === "Escape") closeTagModal();
  }

  function openTagModal(item) {
    if (!snapshot || snapshot.signed) return;
    const taxonomy = snapshot.taxonomy;
    const reasons = (taxonomy.reasons || []).filter((r) => !r.supervisor_only);
    const operatorId = selectedOperatorId();
    if (!operatorId) {
      toast("Choose the operator who is tagging.", "error");
      return;
    }
    let step = "reason";
    let chosenReason = null;
    let chosenSub = null;
    let saving = false;
    let errorMessage = "";
    let commentValue = "";
    let pnValue = "";

    const backdrop = el("div", { class: "modal-backdrop", role: "dialog", "aria-modal": "true", "aria-label": "Tag downtime stop" });
    const panel = el("div", { class: "modal" });
    backdrop.appendChild(panel);
    currentModal = backdrop;
    document.addEventListener("keydown", modalKeydown);

    function close() {
      if (saving) return;
      closeTagModal();
    }

    function payloadFor(reason, sub) {
      return {
        id: newId(),
        operator_id: operatorId,
        machine_id: item.machine_id,
        start_ts: item.start_ts,
        end_ts: item.end_ts,
        source_stop_ids: item.source_stop_ids || [],
        reason_version: taxonomy.version,
        reason_code: reason.code,
        subreason_code: sub ? sub.code : null,
        comment: commentValue.trim() || null,
        part_number: pnValue.trim() ? pnValue.trim().toUpperCase() : null,
        captured_at: Math.floor(Date.now() / 1000),
        capture_mode: navigator.onLine ? "online" : "offline",
      };
    }

    async function save(reason, sub) {
      if (saving) return;
      saving = true;
      errorMessage = "";
      render();
      const payload = payloadFor(reason, sub);
      try {
        if (!navigator.onLine) {
          await queueClaim(payload);
          toast("Offline — claim queued on this tablet.", "success");
          saving = false;
          closeTagModal();
          return;
        }
        try {
          await api("/api/claims", { method: "POST", body: payload });
          serverReachable = true;
          toast("Claim saved as provisional. A supervisor can accept it.", "success");
          saving = false;
          closeTagModal();
          await loadState({ skipFlush: true });
          await flushOutbox();
        } catch (err) {
          if (err.code === "network" || err.status === 0 || err.status === 401 || err.status >= 500) {
            await queueClaim({ ...payload, capture_mode: "offline" });
            if (err.status === 401) serverReachable = false;
            toast(err.status === 401
              ? "Session expired — claim queued. Sign in again to sync."
              : "Server unreachable — claim queued on this tablet.", "success", 5500);
            saving = false;
            closeTagModal();
            updateNetUI();
            return;
          }
          throw err;
        }
      } catch (err) {
        saving = false;
        errorMessage = err.message || "Could not save the claim.";
        render();
      }
    }

    function reasonStep() {
      panel.appendChild(el("div", { class: "modal-head" },
        el("div", {},
          el("p", { class: "eyebrow", text: `${item.machine_id} · ${stopRange(item)}` }),
          el("h2", { text: "What caused this stop?" }),
          el("p", { class: "muted small", text: `Tap a reason. Tagging as ${operatorName(operatorId)}.` })
        ),
        el("button", { class: "modal-close", type: "button", "aria-label": "Close", text: "×", onClick: close })
      ));
      panel.appendChild(el("div", { class: "modal-step-label", text: "Step 1 of 3 · Reason" }));
      const grid = el("div", { class: "reason-grid" });
      for (const reason of reasons) {
        const needsExtra = (reason.subreasons || []).some((s) => s.comment_required || s.part_number_required);
        grid.appendChild(el("button", {
          class: "reason-tile", type: "button",
          onClick: () => {
            chosenReason = reason;
            chosenSub = null;
            step = (reason.subreasons || []).length ? "sub" : "extra";
            render();
          },
        },
          el("span", { text: reason.label }),
          el("small", { text: needsExtra ? "Some choices need a comment or part number" : "Choose a sub-reason next" })
        ));
      }
      panel.appendChild(grid);
      panel.appendChild(el("p", { class: "modal-note", text: "No sub-reason or comment? Save and the claim stays provisional until a supervisor completes or accepts it." }));
      const cancel = el("button", { class: "btn btn-secondary", type: "button", text: "Cancel", onClick: close });
      panel.appendChild(el("div", { class: "modal-actions" }, el("span"), cancel));
    }

    function subStep() {
      panel.appendChild(el("div", { class: "modal-head" },
        el("div", {},
          el("p", { class: "eyebrow", text: `${item.machine_id} · ${stopRange(item)}` }),
          el("h2", { text: chosenReason.label }),
          el("p", { class: "muted small", text: "Tap a sub-reason. If it needs no extra detail, the claim saves immediately." })
        ),
        el("button", { class: "modal-close", type: "button", "aria-label": "Close", text: "×", onClick: close })
      ));
      panel.appendChild(el("div", { class: "modal-step-label", text: "Step 2 of 3 · Sub-reason" }));
      const grid = el("div", { class: "sub-grid" });
      for (const sub of chosenReason.subreasons || []) {
        const needsExtra = sub.comment_required || sub.part_number_required;
        const requirement = [sub.comment_required ? "comment needed" : "", sub.part_number_required ? "part number needed" : ""].filter(Boolean).join(" + ");
        grid.appendChild(el("button", {
          class: "sub-tile", type: "button",
          onClick: () => {
            chosenSub = sub;
            if (needsExtra) {
              step = "extra";
              render();
            } else {
              save(chosenReason, sub);
            }
          },
        },
          el("span", { text: sub.label }),
          requirement ? el("span", { class: "req", text: requirement }) : null
        ));
      }
      panel.appendChild(grid);
      panel.appendChild(el("div", { class: "modal-actions" },
        el("button", { class: "btn btn-secondary", type: "button", text: "Back to reasons", disabled: saving, onClick: () => { step = "reason"; render(); } }),
        el("button", { class: "btn btn-secondary", type: "button", text: "Cancel", disabled: saving, onClick: close })
      ));
      if (saving) panel.appendChild(el("p", { class: "modal-note", text: "Saving claim…" }));
    }

    function extraStep() {
      panel.appendChild(el("div", { class: "modal-head" },
        el("div", {},
          el("p", { class: "eyebrow", text: `${item.machine_id} · ${stopRange(item)}` }),
          el("h2", { text: chosenReason.label }),
          el("p", { class: "muted small", text: chosenSub.label })
        ),
        el("button", { class: "modal-close", type: "button", "aria-label": "Close", text: "×", onClick: close })
      ));
      panel.appendChild(el("div", { class: "modal-step-label", text: "Step 3 of 3 · Extra detail" }));
      panel.appendChild(el("div", { class: "reason-confirm" },
        el("strong", { text: `${chosenReason.label} · ${chosenSub.label}` }),
        el("div", { class: "muted small", text: `Tagging as ${operatorName(operatorId)}` })
      ));
      const extra = el("div", { class: "claim-extra" });
      if (chosenSub.comment_required) {
        extra.appendChild(el("label", {},
          "Comment (at least 10 characters for acceptance)",
          el("textarea", {
            id: "tag-comment", placeholder: "What happened? e.g. Controller lost its program position",
            maxlength: 1000, value: commentValue,
            onInput: (event) => { commentValue = event.target.value; },
          })
        ));
      }
      if (chosenSub.part_number_required) {
        extra.appendChild(el("label", {},
          "Part number (PN- + 5 digits, e.g. PN-12345)",
          el("input", {
            id: "tag-pn", type: "text", placeholder: "PN-12345", maxlength: 12, value: pnValue,
            autocapitalize: "characters", autocomplete: "off",
            onInput: (event) => { pnValue = event.target.value; },
          })
        ));
      }
      panel.appendChild(extra);
      if (errorMessage) panel.appendChild(el("p", { class: "form-error", role: "alert", text: errorMessage }));
      panel.appendChild(el("p", { class: "modal-note", text: "You can save without this detail; the claim stays provisional until it is completed and accepted by a supervisor." }));
      panel.appendChild(el("div", { class: "modal-actions" },
        el("button", { class: "btn btn-secondary", type: "button", text: "Change sub-reason", disabled: saving, onClick: () => { step = "sub"; render(); } }),
        el("button", { class: "btn btn-primary btn-large", type: "button", text: saving ? "Saving…" : "Save claim", disabled: saving, onClick: () => save(chosenReason, chosenSub) })
      ));
    }

    function render() {
      clear(panel);
      if (step === "reason") reasonStep();
      else if (step === "sub") subStep();
      else extraStep();
      if (errorMessage && step !== "extra") panel.insertBefore(el("p", { class: "form-error", role: "alert", text: errorMessage }), panel.firstChild.nextSibling);
    }

    backdrop.addEventListener("click", (event) => { if (event.target === backdrop) close(); });
    modal(backdrop);
    render();
  }

  /* ---------- Events and startup ---------- */

  dateSelect.addEventListener("change", () => {
    selection = { date: dateSelect.value, shift: shiftSelect.value };
    window.DT.setQuery(dateSelect.value, shiftSelect.value);
    loadState();
  });
  shiftSelect.addEventListener("change", () => {
    selection = { date: dateSelect.value, shift: shiftSelect.value };
    window.DT.setQuery(dateSelect.value, shiftSelect.value);
    loadState();
  });
  operatorSelect.addEventListener("change", async () => {
    cachedOperator = operatorSelect.value;
    await idbPut("kv", { key: "last_operator", value: cachedOperator }).catch(() => {});
    renderStops();
  });
  $("refresh-btn").addEventListener("click", async () => {
    if (navigator.onLine) {
      try { const me = await api("/api/auth/me"); if (me.authenticated) { serverReachable = true; } } catch (_) { if (_.code === "network") serverReachable = false; }
    }
    await loadState();
  });
  syncBtn.addEventListener("click", async () => {
    if (navigator.onLine) serverReachable = true;
    await flushOutbox();
  });
  $("logout-btn").addEventListener("click", async () => {
    if (!navigator.onLine) {
      toast("Connect to the server before signing out. Queued claims stay on this tablet.", "error", 5000);
      return;
    }
    await reloadOutbox();
    if (outbox.length) {
      const ok = window.confirm(`${outbox.length} queued claim${outbox.length === 1 ? "" : "s"} have not been synced. Signing out will discard them from this tablet. Continue?`);
      if (!ok) return;
    }
    try {
      await api("/api/auth/logout", { method: "POST" });
      await clearLocalData();
      window.location.replace("/login");
    } catch (err) {
      toast(err.message || "Could not sign out.", "error");
    }
  });

  window.addEventListener("online", async () => {
    serverReachable = true;
    updateNetUI();
    toast("Back online — checking queued claims.", "success", 3000);
    await loadState({ skipFlush: true });
    await flushOutbox();
  });
  window.addEventListener("offline", () => {
    serverReachable = false;
    updateNetUI();
    toast("Offline — new claims will be queued on this tablet.", "", 4000);
  });

  window.addEventListener("beforeinstallprompt", (event) => {
    event.preventDefault();
    installPrompt = event;
    installBtn.hidden = false;
  });
  installBtn.addEventListener("click", async () => {
    if (!installPrompt) {
      toast("Use the browser menu → Add to Home screen / Install app.");
      return;
    }
    installPrompt.prompt();
    await installPrompt.userChoice.catch(() => {});
    installPrompt = null;
    installBtn.hidden = true;
  });

  function registerServiceWorker() {
    if ("serviceWorker" in navigator) {
      navigator.serviceWorker.register("/sw.js").catch((err) => {
        console.warn("Service worker registration failed:", err);
      });
    }
  }

  async function init() {
    registerServiceWorker();
    try {
      if (!(await getSessionOrCached())) return;
      const fromUrl = { date: window.DT.qs("date"), shift: window.DT.qs("shift") };
      if (fromUrl.date && fromUrl.shift) {
        selection = fromUrl;
      } else {
        const saved = await idbGet("kv", "last_selection").catch(() => null);
        if (saved && saved.value) selection = saved.value;
        if (!selection && window.DT.qs("date") && window.DT.qs("shift")) {
          selection = { date: window.DT.qs("date"), shift: window.DT.qs("shift") };
        }
      }
      const savedOperator = await idbGet("kv", "last_operator").catch(() => null);
      if (savedOperator && savedOperator.value) cachedOperator = savedOperator.value;
      outbox = await idbAll("outbox").catch(() => []);
      renderOutbox();
      await loadState({ skipFlush: true });
      updateNetUI();
      if (navigator.onLine && outbox.some((x) => x.status === "pending")) {
        await flushOutbox();
      }
    } catch (err) {
      console.error(err);
      renderEmpty(err.message || "Could not initialise the tablet.");
      toast(err.message || "Could not initialise the tablet.", "error", 6000);
    }
  }

  init();
})();
