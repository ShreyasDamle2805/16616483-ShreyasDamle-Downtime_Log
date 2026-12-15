/* Manager live screen: SSE refresh, coverage, tagged drivers and signed-vs-current. */
(function () {
  "use strict";
  const {
    el, clear, api, toast, fmtDuration, fmtPct, fmtIST, fmtDate, renderSummary, renderDrivers, renderWarnings,
  } = window.DT;

  const $ = (id) => document.getElementById(id);
  const dateSelect = $("live-date");
  const shiftSelect = $("live-shift");
  const sseBadge = $("sse-status");
  let meta = null;
  let session = null;
  let data = null;
  let refreshTimer = null;
  let refreshSeq = 0;
  let eventSource = null;
  const STATE_ORDER = ["tagged", "provisional", "disputed", "untagged"];
  const STATE_LABELS = { tagged: "Tagged", provisional: "Provisional", disputed: "Disputed", untagged: "Untagged" };
  const KIND_LABELS = {
    claim_resolution: "Claim decision",
    structural_split: "Split",
    structural_merge: "Merge",
    feed_closure: "Feed closure",
    late_feed_stop: "Late feed stop",
  };

  function tickClock() {
    const now = Math.floor(Date.now() / 1000);
    $("live-clock").textContent = `${fmtIST(now, false)} IST`;
  }

  function setSse(online, text) {
    sseBadge.textContent = text;
    sseBadge.className = `conn-badge ${online ? "online" : "offline"}`;
  }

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
      $("live-user").textContent = `${me.user.name} · ${me.user.role}`;
      return me;
    } catch (err) {
      if (err.code === "network") {
        setSse(false, "Server unreachable");
        toast("Cannot reach the server. Check that it is running.", "error", 6000);
      } else {
        window.location.replace("/login");
      }
      return null;
    }
  }

  function scheduleRefresh() {
    if (refreshTimer) window.clearTimeout(refreshTimer);
    refreshTimer = window.setTimeout(() => { refreshTimer = null; refreshData(); }, 220);
  }

  async function refreshData() {
    const date = dateSelect.value;
    const shift = shiftSelect.value;
    if (!date || !shift) return;
    const seq = ++refreshSeq;
    try {
      const next = await api(`/api/reports/shift?date=${encodeURIComponent(date)}&shift=${encodeURIComponent(shift)}`);
      if (seq !== refreshSeq) return; // a newer request won
      data = next;
      renderLive();
    } catch (err) {
      if (err.status === 401) {
        window.location.replace("/login");
      } else if (err.code !== "network") {
        toast(err.message || "Could not refresh the report.", "error", 5000);
      }
    }
  }

  function connectSSE() {
    if (!("EventSource" in window)) {
      setSse(false, "Polling");
      return;
    }
    if (eventSource) eventSource.close();
    eventSource = new EventSource("/api/events");
    eventSource.onopen = () => setSse(true, "Live updates");
    eventSource.addEventListener("refresh", () => scheduleRefresh());
    eventSource.onerror = () => {
      setSse(false, navigator.onLine ? "Reconnecting…" : "Offline");
    };
  }

  function deltaClass(value) {
    if (!value) return "";
    return value > 0 ? "pos" : "neg";
  }

  function deltaText(value, formatter) {
    if (value === null || value === undefined || value === 0) return "—";
    return `${value > 0 ? "+" : "−"}${formatter(Math.abs(value))}`;
  }

  function comparisonTable(baseline, current, delta) {
    const table = el("table", { class: "compare-table" });
    table.appendChild(el("thead", {}, el("tr", {},
      el("th", { text: "Metric" }), el("th", { text: "Signed" }), el("th", { text: "Current" }), el("th", { text: "Change" })
    )));
    const rows = [
      { label: "Total downtime", field: "total_seconds", render: fmtDuration },
      { label: "% tagged", field: "tagged_pct", render: fmtPct },
      { label: "Tagged", field: "tagged_seconds", render: fmtDuration },
      { label: "Provisional", field: "provisional_seconds", render: fmtDuration },
      { label: "Disputed", field: "disputed_seconds", render: fmtDuration },
      { label: "Untagged", field: "untagged_seconds", render: fmtDuration },
    ];
    const tbody = el("tbody");
    for (const row of rows) {
      const d = delta ? delta[row.field] : null;
      tbody.appendChild(el("tr", { class: d ? "diff" : "" },
        el("td", { text: row.label }),
        el("td", { text: row.render(baseline[row.field]) }),
        el("td", { text: row.render(current[row.field]) }),
        el("td", { class: deltaClass(d), text: deltaText(d, row.render) })
      ));
    }
    table.appendChild(tbody);
    return table;
  }

  function renderSigned() {
    const container = $("live-signed-card");
    container.hidden = false;
    const content = $("live-signed-content");
    clear(content);
    if (!data.signed) {
      content.appendChild(el("div", { class: "empty-state", text: "This shift is not signed off yet. After sign-off, the frozen baseline appears here with every later change shown as an amendment." }));
      return;
    }
    const s = data.signoff;
    const baseline = s.baseline || {};
    const changed = data.changed_since_signoff;
    content.appendChild(el("div", {
      class: `signed-delta-banner ${changed ? "" : "ok"}`,
      text: changed
        ? `Current figures differ from the signed baseline. ${data.amendments.length} amendment${data.amendments.length === 1 ? "" : "s"} appended; the original is unchanged.`
        : "Current figures equal the signed baseline. No amendments have been appended.",
    }));
    content.appendChild(el("div", { class: "signed-meta" },
      `Signed by ${s.signed_by_name} at ${fmtIST(s.signed_at)} IST · cutoff ${fmtIST(s.cutoff_ts, false)} IST · ${s.baseline_hash.slice(0, 16)}…`
    ));
    content.appendChild(comparisonTable(baseline, data.report, data.delta));

    if (data.amendments.length) {
      const list = el("div", { class: "amendment-list" });
      for (const a of data.amendments) {
        const b = a.before || {};
        const c = a.after || {};
        const diff = [
          `tagged ${deltaText((c.tagged_seconds || 0) - (b.tagged_seconds || 0), fmtDuration)}`,
          `provisional ${deltaText((c.provisional_seconds || 0) - (b.provisional_seconds || 0), fmtDuration)}`,
          `disputed ${deltaText((c.disputed_seconds || 0) - (b.disputed_seconds || 0), fmtDuration)}`,
          `untagged ${deltaText((c.untagged_seconds || 0) - (b.untagged_seconds || 0), fmtDuration)}`,
        ].join(" · ");
        list.appendChild(el("div", { class: "amendment-item" },
          el("h3", { text: `Amendment #${a.seq} · ${KIND_LABELS[a.kind] || a.kind}` }),
          el("div", { class: "amendment-meta" },
            el("span", { text: `${a.actor_name || "Machine feed"}` }),
            el("span", { text: fmtIST(a.created_at) })
          ),
          el("p", { class: "amendment-reason", text: `Reason: ${a.reason}` }),
          el("div", { class: "amendment-diff", text: diff })
        ));
      }
      content.appendChild(list);
    }
    const integrity = data.integrity || {};
    content.appendChild(el("div", { class: "integrity-line" },
      el("span", { class: `badge ${integrity.valid ? "badge-tagged" : "badge-disputed"}`, text: integrity.valid ? "Audit chain valid" : "Integrity check failed" }),
      !integrity.valid ? el("span", { class: "small", text: (integrity.problems || []).join("; ") }) : null
    ));
  }

  function renderLive() {
    if (!data) return;
    const report = data.report;
    $("live-title").textContent = `Shift ${data.shift} · ${fmtDate(data.date)}`;
    $("live-subtitle").textContent = `${fmtIST(report.shift_start_ts, false)}–${fmtIST(report.shift_end_ts, false)} IST · refreshed ${fmtIST(report.generated_at)} IST`;

    const banner = $("live-signed-banner");
    banner.hidden = false;
    banner.className = "banner";
    clear(banner);
    if (data.signed) {
      banner.classList.add(data.changed_since_signoff ? "banner-warn" : "banner-ok");
      banner.appendChild(el("strong", { text: data.changed_since_signoff ? "Signed off — amended since." : "Signed off." }));
      banner.appendChild(document.createTextNode(
        ` ${data.signoff.signed_by_name} signed at ${fmtIST(data.signoff.signed_at)} IST. The baseline is frozen; changes are visible as amendments below.`
      ));
    } else {
      banner.classList.add("banner-warn");
      banner.appendChild(el("strong", { text: "Live, not signed off." }));
      banner.appendChild(document.createTextNode(" Figures can still change as tablets sync and the supervisor reviews claims."));
    }

    renderSummary($("live-summary"), report);
    $("live-coverage-number").textContent = fmtPct(report.tagged_pct);
    $("live-coverage-bar").style.width = `${report.tagged_pct === null ? 0 : Math.max(0, Math.min(100, report.tagged_pct))}%`;

    const stateBar = $("live-state-bar");
    const legend = $("live-state-legend");
    clear(stateBar);
    clear(legend);
    for (const key of STATE_ORDER) {
      const seconds = report.state_totals[key] || 0;
      const pct = report.total_seconds > 0 ? (seconds / report.total_seconds) * 100 : 0;
      if (pct > 0) {
        stateBar.appendChild(el("div", { class: `state-seg ${key}`, style: `width:${pct}%`, title: `${STATE_LABELS[key]} ${fmtDuration(seconds)}` }));
      }
      legend.appendChild(el("span", {},
        el("span", { class: `legend-dot ${key}` }),
        `${STATE_LABELS[key]}: ${fmtDuration(seconds)} (${pct.toFixed(1)}%)`
      ));
    }
    if (report.total_seconds === 0) {
      stateBar.appendChild(el("div", { class: "state-seg untagged", style: "width:100%" }));
    }

    const shares = (report.drivers || []).map((d) => report.tagged_seconds > 0 ? (d.seconds / report.tagged_seconds) * 100 : 0);
    renderDrivers($("live-drivers"), report.drivers, { fillClass: "tagged", showShare: shares, empty: "No tagged downtime drivers yet. Accept claims in the workbench to make them count." });
    renderSigned();

    $("live-warning-count").textContent = `${(report.warnings || []).length} warning${(report.warnings || []).length === 1 ? "" : "s"}`;
    renderWarnings($("live-warnings"), report.warnings, "No unresolved warnings for this shift.");
  }

  async function init() {
    tickClock();
    window.setInterval(tickClock, 1000);
    session = await fetchMe();
    if (!session) return;
    try {
      meta = await window.DT.loadMeta();
    } catch (err) {
      setSse(false, "Metadata error");
      toast(err.message || "Could not load shift metadata.", "error", 6000);
      return;
    }
    const qDate = window.DT.qs("date");
    const qShift = window.DT.qs("shift");
    const date = qDate || meta.default_date;
    const shift = qShift || meta.default_shift;
    window.DT.populateShiftPickers(meta, dateSelect, shiftSelect, date, shift);
    dateSelect.addEventListener("change", () => { window.DT.setQuery(dateSelect.value, shiftSelect.value); refreshData(); });
    shiftSelect.addEventListener("change", () => { window.DT.setQuery(dateSelect.value, shiftSelect.value); refreshData(); });
    window.DT.wireLogout("logout-btn");
    await refreshData();
    connectSSE();
    window.setInterval(() => {
      if (!eventSource || eventSource.readyState !== 1) refreshData();
    }, 15000);
    document.addEventListener("visibilitychange", () => {
      if (!document.hidden) refreshData();
    });
    window.addEventListener("online", () => { scheduleRefresh(); connectSSE(); });
  }

  init();
})();
