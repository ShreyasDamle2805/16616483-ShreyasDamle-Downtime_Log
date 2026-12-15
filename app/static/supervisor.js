/* Supervisor workbench: review claims, direct-tag, split/merge, sign off, amendments and audit. */
(function () {
  "use strict";
  const {
    el, clear, fillSelect, api, toast, fmtDuration, fmtPct, fmtIST, fmtDate, toIstInput, stateBadge,
    renderSummary, renderDrivers, renderWarnings, claimDescription,
  } = window.DT;

  const $ = (id) => document.getElementById(id);
  const dateSelect = $("wb-date");
  const shiftSelect = $("wb-shift");
  let meta = null;
  let wb = null;
  let session = null;
  let loading = false;

  const STATE_PRIORITY = { disputed: 0, provisional: 1, untagged: 2, tagged: 3 };
  const KIND_LABELS = {
    claim_resolution: "Claim decision",
    structural_split: "Split",
    structural_merge: "Merge",
    feed_closure: "Feed closure",
    late_feed_stop: "Late feed stop",
  };

  async function fetchMe() {
    try {
      const me = await api("/api/auth/me");
      if (!me.authenticated) {
        window.location.replace("/login");
        return null;
      }
      if (me.user.role === "operator") {
        window.location.replace(me.redirect || "/tablet");
        return null;
      }
      $("wb-user").textContent = `${me.user.name} · ${me.user.role}`;
      return me;
    } catch (err) {
      if (err.code === "network") {
        toast("Cannot reach the server. Check that it is running.", "error", 6000);
      } else {
        window.location.replace("/login");
      }
      return null;
    }
  }

  function currentSelection() {
    return { date: dateSelect.value, shift: shiftSelect.value };
  }

  async function init() {
    session = await fetchMe();
    if (!session) return;
    try {
      meta = await window.DT.loadMeta();
    } catch (err) {
      toast(err.message || "Could not load shift metadata.", "error", 6000);
      return;
    }
    const qDate = window.DT.qs("date");
    const qShift = window.DT.qs("shift");
    const date = qDate || meta.default_date;
    const shift = qShift || meta.default_shift;
    window.DT.populateShiftPickers(meta, dateSelect, shiftSelect, date, shift);
    dateSelect.addEventListener("change", () => { window.DT.setQuery(dateSelect.value, shiftSelect.value); loadWorkbench(); });
    shiftSelect.addEventListener("change", () => { window.DT.setQuery(dateSelect.value, shiftSelect.value); loadWorkbench(); });
    $("wb-refresh").addEventListener("click", () => loadWorkbench());
    $("audit-details").addEventListener("toggle", () => { if ($("audit-details").open) loadAudit(); });
    window.DT.wireLogout("logout-btn");
    await loadWorkbench();
  }

  async function loadWorkbench() {
    if (loading) return;
    loading = true;
    const { date, shift } = currentSelection();
    try {
      wb = await api(`/api/workbench?date=${encodeURIComponent(date)}&shift=${encodeURIComponent(shift)}`);
      renderWorkbench();
      await loadAudit();
    } catch (err) {
      if (err.status === 401) {
        window.location.replace("/login");
      } else {
        toast(err.message || "Could not load the workbench.", "error", 6000);
      }
    } finally {
      loading = false;
    }
  }

  async function act(url, payload) {
    if (wb && wb.signed && payload.reason === undefined) {
      const reason = window.prompt("Reason for this correction (required because this shift is signed off):");
      if (reason === null || !reason.trim()) {
        const cancelled = new Error("Cancelled");
        cancelled.cancelled = true;
        throw cancelled;
      }
      payload = { ...payload, reason: reason.trim() };
    }
    try {
      return await api(url, { method: "POST", body: payload });
    } catch (err) {
      if (err.code === "reason_required") {
        const reason = window.prompt(err.message || "Reason for this correction (required because this shift is signed off):");
        if (reason === null || !reason.trim()) {
          const cancelled = new Error("Cancelled");
          cancelled.cancelled = true;
          throw cancelled;
        }
        return api(url, { method: "POST", body: { ...payload, reason: reason.trim() } });
      }
      throw err;
    }
  }

  function amendmentMessage(result, base) {
    const amended = result && result.amended_shifts ? result.amended_shifts : [];
    if (amended.length) {
      const shifts = amended.map((a) => `${a.shift} (${fmtDate(a.business_date)})`).join(", ");
      toast(`${base} An amendment was appended for signed shift ${shifts}.`, "success", 6500);
    } else {
      toast(base, "success");
    }
  }

  async function runAction(button, action) {
    if (button) button.disabled = true;
    try {
      await action();
    } catch (err) {
      if (!err.cancelled) toast(err.message || "Action failed.", "error", 6500);
    } finally {
      if (button) button.disabled = false;
    }
  }

  /* ---------- Workbench rendering ---------- */

  function shiftWindowLabel(report) {
    return `${fmtIST(report.shift_start_ts, false)}–${fmtIST(report.shift_end_ts, false)} IST`;
  }

  function renderWorkbench() {
    if (!wb) return;
    $("wb-title").textContent = `Shift ${wb.shift} · ${fmtDate(wb.date)}`;
    $("wb-subtitle").textContent = `${shiftWindowLabel(wb.report)} · generated ${fmtIST(wb.now)} IST`;
    $("wb-readonly").hidden = wb.can_act;

    const banner = $("wb-signed-banner");
    banner.hidden = false;
    banner.className = "banner";
    clear(banner);
    if (wb.signed) {
      const signoff = wb.signoff;
      banner.classList.add(wb.changed_since_signoff ? "banner-warn" : "banner-ok");
      banner.appendChild(el("strong", { text: wb.changed_since_signoff ? "Signed off — changed by amendment." : "Signed off." }));
      banner.appendChild(document.createTextNode(
        ` ${signoff.signed_by_name} signed this baseline at ${fmtIST(signoff.signed_at)} IST. ${wb.amendments.length} amendment${wb.amendments.length === 1 ? "" : "s"} since.`
      ));
    } else {
      banner.classList.add("banner-info");
      banner.appendChild(el("strong", { text: "Not yet signed off." }));
      banner.appendChild(document.createTextNode(" Sign-off records provisional, disputed and untagged time as warnings; it never blocks on them."));
    }

    renderSummary($("wb-summary"), wb.report);
    renderDrivers($("wb-drivers"), wb.report.drivers);
    renderWarnings($("wb-warnings"), wb.report.warnings);

    const items = [...(wb.report.items || [])].sort((a, b) =>
      (STATE_PRIORITY[a.state] - STATE_PRIORITY[b.state]) ||
      String(a.cell_id).localeCompare(String(b.cell_id)) ||
      String(a.machine_id).localeCompare(String(b.machine_id)) ||
      a.start_ts - b.start_ts
    );
    const unresolved = items.filter((i) => i.state !== "tagged").length;
    $("wb-count").textContent = `${unresolved} need attention · ${items.length - unresolved} tagged · ${items.length} segment${items.length === 1 ? "" : "s"}`;
    const segmentsEl = $("wb-segments");
    clear(segmentsEl);
    if (!items.length) {
      segmentsEl.appendChild(el("div", { class: "empty-state", text: "No downtime segments overlap this shift." }));
    } else {
      for (const item of items) segmentsEl.appendChild(segmentCard(item));
    }

    renderMergeCandidates();
    renderSignoff();
  }

  function claimCard(item, claim) {
    const accepted = item.state === "tagged" && claim.id === item.accepted_claim_id;
    const statusText = accepted ? "Accepted" : item.state === "disputed" ? "Competing" : "Pending acceptance";
    const card = el("div", { class: `claim-card ${accepted ? "accepted" : ""}` });
    card.appendChild(el("div", { class: "claim-card-head" },
      el("strong", { text: `${claim.author_name} (${claim.author_role})` }),
      el("div", {},
        accepted ? el("span", { class: "badge badge-tagged", text: "Accepted" }) : el("span", { class: "badge badge-neutral", text: statusText }),
        !claim.complete ? el("span", { class: "badge badge-provisional", text: "Incomplete", style: "margin-left:0.3rem" }) : null
      )
    ));
    card.appendChild(el("div", { class: "claim-card-meta" },
      el("span", { text: claim.capture_mode === "offline" ? "Offline capture" : claim.capture_mode === "supervisor" ? "Supervisor entry" : "Tablet capture" }),
      el("span", { text: `Captured ${fmtIST(claim.captured_at)}` }),
      el("span", { text: `Received ${fmtIST(claim.received_at)}` }),
      claim.tablet_id ? el("span", { text: claim.tablet_id }) : null
    ));
    const details = [claim.part_number ? `Part ${claim.part_number}` : "", claim.comment ? `Comment: ${claim.comment}` : ""].filter(Boolean).join(" · ");
    card.appendChild(el("div", { class: "claim-card-detail" },
      el("strong", { text: claimDescription(claim) }),
      details ? el("div", { class: "muted", text: details }) : null
    ));
    if (claim.issues && claim.issues.length) {
      card.appendChild(el("div", { class: "claim-card-issues", text: `Not acceptable yet: ${claim.issues.join("; ")}` }));
    }
    if (wb.can_act && !accepted) {
      const button = el("button", {
        class: "btn btn-success btn-small", type: "button",
        disabled: !claim.complete,
        title: claim.complete ? "Accept this claim and dismiss competing answers for this segment" : "Complete the required details first or tag directly as supervisor",
        text: claim.complete ? "Accept this claim" : "Needs details before acceptance",
        onClick: () => runAction(button, async () => {
          const result = await act(`/api/segments/${item.segment_id}/resolve`, { claim_id: claim.id });
          amendmentMessage(result, "Claim accepted.");
          await loadWorkbench();
        }),
      });
      card.appendChild(el("div", { class: "claim-card-actions" }, button));
    }
    return card;
  }

  function directTagForm(item) {
    const details = el("details", { class: "action-details" });
    details.appendChild(el("summary", { text: "Tag directly as supervisor" }));
    const form = el("div", { class: "action-form" });
    const reasonSelect = el("select", {});
    const subSelect = el("select", {});
    const extraBox = el("div", { class: "claim-extra" });
    extraBox.hidden = true;
    let commentInput = null;
    let pnInput = null;
    const reasons = wb.taxonomy.reasons || [];

    fillSelect(reasonSelect, [{ value: "", label: "Choose reason…" }].concat(reasons.map((r) => ({
      value: r.code,
      label: `${r.label}${r.supervisor_only ? " (supervisor only)" : ""}`,
    }))), "");

    function chosenReason() { return reasons.find((r) => r.code === reasonSelect.value) || null; }
    function chosenSub() {
      const reason = chosenReason();
      return reason ? (reason.subreasons || []).find((s) => s.code === subSelect.value) || null : null;
    }

    function refreshExtra() {
      clear(extraBox);
      commentInput = null;
      pnInput = null;
      const sub = chosenSub();
      if (!sub || (!sub.comment_required && !sub.part_number_required)) {
        extraBox.hidden = true;
        return;
      }
      extraBox.hidden = false;
      if (sub.comment_required) {
        commentInput = el("textarea", { placeholder: "At least 10 characters", maxlength: 1000 });
        extraBox.appendChild(el("label", {}, "Comment (required, at least 10 characters)", commentInput));
      }
      if (sub.part_number_required) {
        pnInput = el("input", { type: "text", placeholder: "PN-12345", maxlength: 12, autocomplete: "off" });
        extraBox.appendChild(el("label", {}, "Part number (required, PN- + 5 digits)", pnInput));
      }
    }

    function refreshSubs() {
      const reason = chosenReason();
      const opts = [{ value: "", label: reason && (reason.subreasons || []).length ? "Choose sub-reason…" : "No sub-reason" }];
      for (const sub of (reason ? reason.subreasons || [] : [])) opts.push({ value: sub.code, label: sub.label });
      fillSelect(subSelect, opts, "");
      refreshExtra();
    }

    reasonSelect.addEventListener("change", refreshSubs);
    subSelect.addEventListener("change", refreshExtra);
    refreshSubs();

    const row = el("div", { class: "action-form-row" },
      el("label", { class: "field" }, el("span", { text: "Reason" }), reasonSelect),
      el("label", { class: "field" }, el("span", { text: "Sub-reason" }), subSelect)
    );
    form.appendChild(row);
    form.appendChild(extraBox);
    const save = el("button", {
      class: "btn btn-primary", type: "button", text: "Save supervisor tag",
      onClick: () => runAction(save, async () => {
        const reason = chosenReason();
        if (!reason) { toast("Choose a reason.", "error"); return; }
        const sub = chosenSub();
        if ((reason.subreasons || []).length && !sub) { toast("Choose a sub-reason.", "error"); return; }
        const payload = {
          reason_version: wb.taxonomy.version,
          reason_code: reason.code,
          subreason_code: sub ? sub.code : null,
          comment: commentInput ? commentInput.value.trim() || null : null,
          part_number: pnInput ? pnInput.value.trim().toUpperCase() || null : null,
        };
        const result = await act(`/api/segments/${item.segment_id}/resolve`, payload);
        amendmentMessage(result, "Supervisor tag saved.");
        await loadWorkbench();
      }),
    });
    form.appendChild(el("div", {}, save));
    details.appendChild(form);
    return details;
  }

  function splitForm(item) {
    const details = el("details", { class: "action-details" });
    details.appendChild(el("summary", { text: "Split this stop" }));
    const form = el("div", { class: "action-form" });
    const upper = item.end_ts === null || item.end_ts === undefined ? wb.now : item.end_ts;
    const mid = item.start_ts + Math.max(60, Math.floor((upper - item.start_ts) / 120) * 60);
    const input = el("input", {
      type: "datetime-local",
      value: toIstInput(Math.min(mid, upper - 60)),
      step: 60,
    });
    const button = el("button", {
      class: "btn btn-secondary", type: "button", text: "Split at this IST time",
      onClick: () => runAction(button, async () => {
        if (!input.value) { toast("Choose the split time.", "error"); return; }
        const atIst = input.value.replace("T", " ");
        const result = await act(`/api/segments/${item.segment_id}/split`, { at_ist: atIst });
        amendmentMessage(result, `Stop split into ${result.segment_ids.length} segments.`);
        await loadWorkbench();
      }),
    });
    form.appendChild(el("div", { class: "action-form-row" },
      el("label", { class: "field" }, el("span", { text: "Split time (IST, YYYY-MM-DD HH:MM)" }), input),
      el("div", {}, button)
    ));
    form.appendChild(el("p", { class: "muted small", text: "Both children keep every active claim and need supervisor acceptance again. Minimum segment length is one second." }));
    details.appendChild(form);
    return details;
  }

  function segmentCard(item) {
    const card = el("article", { class: `segment-card state-${item.state}` });
    const fullRange = `${fmtIST(item.start_ts)}–${item.end_ts === null || item.end_ts === undefined ? "open" : fmtIST(item.end_ts, false)}`;
    const acceptedMeta = item.state === "tagged"
      ? `Accepted by ${item.accepted_by_name || "supervisor"} at ${fmtIST(item.accepted_at)}`
      : "";
    card.appendChild(el("div", { class: "segment-head" },
      el("div", {},
        el("div", { class: "segment-title" },
          el("span", { class: "machine-pill", text: item.machine_id }),
          el("h3", { text: `${item.cell_name} · ${fmtDuration(item.seconds)} in this shift` }),
          stateBadge(item.state)
        ),
        el("div", { class: "segment-facts" },
          el("span", { text: `Full stop ${fullRange}` }),
          el("span", { text: `In shift ${fmtIST(item.clip_start_ts, false)}–${fmtIST(item.clip_end_ts, false)}` }),
          el("span", { text: `Sources: ${(item.source_stop_ids || []).join(", ") || "—"}` }),
          item.ongoing ? el("span", { text: "Ongoing at cutoff" }) : null,
          acceptedMeta ? el("span", { text: acceptedMeta }) : null
        )
      )
    ));

    const body = el("div", { class: "segment-body" });
    const claims = item.claims || [];
    if (!claims.length) {
      body.appendChild(el("div", { class: "empty-state", text: "No claims on this segment yet." }));
    } else {
      const list = el("div", { class: "claim-list" });
      for (const claim of claims) list.appendChild(claimCard(item, claim));
      body.appendChild(list);
    }
    if (wb.can_act) {
      body.appendChild(directTagForm(item));
      body.appendChild(splitForm(item));
    } else {
      body.appendChild(el("p", { class: "muted small", text: "Manager view is read-only. Ask a supervisor to accept, split, merge or sign off." }));
    }
    card.appendChild(body);
    return card;
  }

  function renderMergeCandidates() {
    const list = $("wb-merge-list");
    clear(list);
    const candidates = wb.merge_candidates || [];
    if (!candidates.length) {
      list.appendChild(el("div", { class: "empty-state", text: "No two touching segments on the same machine are candidates in this shift." }));
      return;
    }
    for (const c of candidates) {
      const end = c.end_ts === null || c.end_ts === undefined ? "open" : fmtIST(c.end_ts, false);
      const btn = wb.can_act ? el("button", {
        class: "btn btn-secondary", type: "button", text: "Merge these stops",
        onClick: () => runAction(btn, async () => {
          const result = await act("/api/segments/merge", { segment_ids: c.segment_ids });
          amendmentMessage(result, `Merged ${c.source_stop_ids.join(" + ")}.`);
          await loadWorkbench();
        }),
      }) : null;
      list.appendChild(el("div", { class: "merge-card" },
        el("div", {},
          el("strong", { text: `${c.machine_id} · ${c.source_stop_ids.join(" + ")}` }),
          el("div", { class: "muted", text: `${fmtIST(c.start_ts)}–${end} · touching at ${fmtIST(c.boundary_ts, false)} · same machine, no gap` })
        ),
        btn
      ));
    }
  }

  function deltaCell(value, formatter) {
    if (value === null || value === undefined || value === 0) return el("td", { text: "—" });
    const cls = value > 0 ? "pos" : "neg";
    const text = `${value > 0 ? "+" : "−"}${formatter(Math.abs(value))}`;
    return el("td", { class: cls, text });
  }

  function comparisonTable(baseline, current, delta) {
    const table = el("table", { class: "compare-table" });
    table.appendChild(el("thead", {}, el("tr", {},
      el("th", { text: "Metric" }), el("th", { text: "Signed baseline" }), el("th", { text: "Current" }), el("th", { text: "Change" })
    )));
    const rows = [
      { label: "Total downtime", key: "total_seconds", fmt: fmtDuration, field: "total_seconds", get: (r) => r.total_seconds },
      { label: "% tagged", key: "tagged_pct", fmt: fmtPct, field: "tagged_pct", get: (r) => r.tagged_pct },
      { label: "Tagged", key: "tagged_seconds", fmt: fmtDuration, field: "tagged_seconds", get: (r) => r.tagged_seconds },
      { label: "Provisional", key: "provisional_seconds", fmt: fmtDuration, field: "provisional_seconds", get: (r) => r.provisional_seconds },
      { label: "Disputed", key: "disputed_seconds", fmt: fmtDuration, field: "disputed_seconds", get: (r) => r.disputed_seconds },
      { label: "Untagged", key: "untagged_seconds", fmt: fmtDuration, field: "untagged_seconds", get: (r) => r.untagged_seconds },
    ];
    const tbody = el("tbody");
    for (const row of rows) {
      const d = delta ? delta[row.field] : null;
      tbody.appendChild(el("tr", { class: d ? "diff" : "" },
        el("td", { text: row.label }),
        el("td", { text: row.fmt(row.get(baseline)) }),
        el("td", { text: row.fmt(row.get(current)) }),
        deltaCell(d, row.fmt)
      ));
    }
    table.appendChild(tbody);
    return table;
  }

  function fmtDeltaValue(value, formatter) {
    if (!value) return "no change";
    return `${value > 0 ? "+" : "−"}${formatter(Math.abs(value))}`;
  }

  function amendmentItem(a) {
    const b = a.before || {};
    const c = a.after || {};
    const changes = [
      ["total", fmtDeltaValue((c.total_seconds || 0) - (b.total_seconds || 0), fmtDuration)],
      ["tagged", fmtDeltaValue((c.tagged_seconds || 0) - (b.tagged_seconds || 0), fmtDuration)],
      ["provisional", fmtDeltaValue((c.provisional_seconds || 0) - (b.provisional_seconds || 0), fmtDuration)],
      ["disputed", fmtDeltaValue((c.disputed_seconds || 0) - (b.disputed_seconds || 0), fmtDuration)],
      ["untagged", fmtDeltaValue((c.untagged_seconds || 0) - (b.untagged_seconds || 0), fmtDuration)],
      ["% tagged", fmtDeltaValue((c.tagged_pct || 0) - (b.tagged_pct || 0), fmtPct)],
    ];
    const detailBits = [];
    if (a.detail && a.detail.machine_id) detailBits.push(a.detail.machine_id);
    if (a.detail && a.detail.segment_id) detailBits.push(`segment ${a.detail.segment_id.slice(0, 8)}…`);
    if (a.detail && a.detail.action) detailBits.push(a.detail.action.replace(/_/g, " "));
    const item = el("div", { class: "amendment-item" },
      el("h3", { text: `Amendment #${a.seq} · ${KIND_LABELS[a.kind] || a.kind}` }),
      el("div", { class: "amendment-meta" },
        el("span", { text: `${a.actor_name || "Machine feed"}` }),
        el("span", { text: fmtIST(a.created_at) }),
        detailBits.length ? el("span", { text: detailBits.join(" · ") }) : null
      ),
      el("p", { class: "amendment-reason", text: `Reason: ${a.reason}` }),
      el("div", { class: "amendment-diff" }, changes.map(([label, value]) => el("span", {}, `${label}: `, el("b", { text: value }))))
    );
    return item;
  }

  function renderSignoff() {
    const section = $("wb-signoff-section");
    clear(section);
    if (!wb.signed) {
      section.appendChild(el("h2", { text: "Sign off this shift" }));
      section.appendChild(el("p", { class: "muted", text: "Sign-off freezes the cutoff, segments, totals in all four states, tagged drivers and warnings. Provisional, disputed and untagged time does not block sign-off; it is recorded as a warning for later amendment. An open stop is frozen as at the shift end." }));
      const endsInFuture = wb.now < wb.shift_end_ts;
      const unresolved = (wb.report.items || []).filter((i) => i.state !== "tagged").length;
      const button = el("button", {
        class: "btn btn-primary btn-large", type: "button",
        disabled: !wb.can_act || endsInFuture,
        text: endsInFuture ? "Shift has not ended yet" : "Sign off shift",
        onClick: () => runAction(button, async () => {
          const ok = window.confirm(`Sign off shift ${wb.shift} for ${fmtDate(wb.date)}?\n\n${unresolved} segment${unresolved === 1 ? "" : "s"} still need attention; they will be recorded as warnings. Later changes will be amendments.`);
          if (!ok) return;
          const result = await api("/api/shifts/signoff", { method: "POST", body: { business_date: wb.date, shift: wb.shift } });
          toast(`Shift signed off. Baseline hash ${result.baseline_hash.slice(0, 12)}…`, "success", 5500);
          await loadWorkbench();
        }),
      });
      const info = endsInFuture
        ? `This shift ends at ${fmtIST(wb.shift_end_ts)} IST; sign-off unlocks after that.`
        : !wb.can_act
          ? "Only a supervisor can sign off this shift."
          : `${unresolved} segment${unresolved === 1 ? "" : "s"} will be recorded with warnings.`;
      section.appendChild(el("div", { class: "signoff-actions" }, button, el("span", { class: "muted small", text: info })));
      return;
    }

    const s = wb.signoff;
    const baseline = s.baseline || {};
    section.appendChild(el("div", { class: "section-head" },
      el("div", {},
        el("p", { class: "eyebrow", text: "Immutable signed baseline" }),
        el("h2", { text: `Signed off by ${s.signed_by_name}` }),
        el("p", { class: "muted small", text: `${fmtIST(s.signed_at)} IST · cutoff ${fmtIST(s.cutoff_ts)} IST · baseline ${s.baseline_hash.slice(0, 16)}…` })
      )
    ));
    if (wb.changed_since_signoff) {
      section.appendChild(el("div", { class: "banner banner-warn", text: "Current figures differ from the signed baseline. The baseline is unchanged; see the amendments below for who changed what and why." }));
    } else {
      section.appendChild(el("div", { class: "banner banner-ok", text: "No amendments since sign-off. Current figures equal the signed baseline." }));
    }
    section.appendChild(comparisonTable(baseline, wb.report, wb.delta));

    section.appendChild(el("h3", { text: "Amendments", style: "margin-top:1rem" }));
    if (!wb.amendments.length) {
      section.appendChild(el("div", { class: "empty-state", text: "No amendments since sign-off." }));
    } else {
      const list = el("div", { class: "amendment-list" });
      for (const a of wb.amendments) list.appendChild(amendmentItem(a));
      section.appendChild(list);
    }
    const integrity = wb.integrity || {};
    const line = el("div", { class: "integrity-line" },
      el("span", { class: `badge ${integrity.valid ? "badge-tagged" : "badge-disputed"}`, text: integrity.valid ? "Audit chain valid" : "Integrity check failed" }),
      el("span", { class: "muted small", text: integrity.valid
        ? `${integrity.audit_entries} chained audit entries verified`
        : (integrity.problems || []).join("; ") })
    );
    section.appendChild(line);
  }

  /* ---------- Audit log ---------- */

  async function loadAudit() {
    try {
      const audit = await api("/api/audit");
      const summary = $("audit-summary");
      summary.textContent = `${audit.entries.length} entries · ${audit.integrity.valid ? "chain valid" : "INTEGRITY FAILURE"}`;
      const list = $("audit-list");
      clear(list);
      if (!audit.integrity.valid) {
        list.appendChild(el("div", { class: "banner banner-danger", text: (audit.integrity.problems || []).join("; ") }));
      }
      const entries = [...audit.entries].reverse().slice(0, 250);
      for (const entry of entries) {
        const details = el("details", { class: "audit-entry" });
        details.appendChild(el("summary", {},
          el("span", { class: "audit-seq", text: `#${entry.seq}` }),
          el("span", { class: "audit-type", text: entry.event_type.replace(/_/g, " ") }),
          el("span", { class: "audit-meta", text: `${entry.actor_id || "system"} · ${fmtIST(entry.created_at)}` })
        ));
        let payload = "";
        try { payload = JSON.stringify(entry.payload, null, 2); } catch (_) { payload = String(entry.payload); }
        details.appendChild(el("pre", { text: payload }));
        list.appendChild(details);
      }
      if (!entries.length) list.appendChild(el("div", { class: "empty-state", text: "No audit entries yet." }));
    } catch (err) {
      if (err.status !== 401) toast(err.message || "Could not load the audit log.", "error");
    }
  }

  init();
})();
