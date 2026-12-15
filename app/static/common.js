/* Shared helpers for the Downtime Log pages. No third-party libraries. */
(function (global) {
  "use strict";

  const IST_OFFSET = 19800; // +05:30 in seconds
  const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

  function el(tag, attrs, ...children) {
    const node = document.createElement(tag);
    if (attrs) {
      for (const [key, value] of Object.entries(attrs)) {
        if (value === null || value === undefined || value === false) continue;
        if (key === "class") node.className = value;
        else if (key === "text") node.textContent = value;
        else if (key === "style") node.setAttribute("style", value);
        else if (key === "dataset") Object.assign(node.dataset, value);
        else if (key === "htmlFor") node.htmlFor = value;
        else if (key.startsWith("on") && typeof value === "function") {
          node.addEventListener(key.slice(2).toLowerCase(), value);
        } else if (key in node && key !== "list" && key !== "form") {
          try { node[key] = value; } catch (_) { node.setAttribute(key, value); }
        } else {
          node.setAttribute(key, value === true ? "" : String(value));
        }
      }
    }
    appendChildren(node, children);
    return node;
  }

  function appendChildren(node, children) {
    for (const child of children) {
      if (child === null || child === undefined || child === false) continue;
      if (Array.isArray(child)) appendChildren(node, child);
      else if (child instanceof Node) node.appendChild(child);
      else node.appendChild(document.createTextNode(String(child)));
    }
  }

  function clear(node) {
    while (node && node.firstChild) node.removeChild(node.firstChild);
    return node;
  }

  function fillSelect(select, options, selected) {
    clear(select);
    for (const opt of options) {
      const value = typeof opt === "string" ? opt : String(opt.value);
      const label = typeof opt === "string" ? opt : opt.label;
      const option = document.createElement("option");
      option.value = value;
      option.textContent = label;
      if (value === String(selected)) option.selected = true;
      select.appendChild(option);
    }
  }

  async function api(path, options = {}) {
    const opts = {
      method: options.method || "GET",
      credentials: "same-origin",
      headers: { "X-Requested-With": "downtime-log", ...(options.headers || {}) },
    };
    if (options.body !== undefined) {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(options.body);
    }
    let response;
    try {
      response = await fetch(path, opts);
    } catch (cause) {
      const err = new Error("Cannot reach the server. Check the connection and try again.");
      err.code = "network";
      err.status = 0;
      throw err;
    }
    const type = response.headers.get("content-type") || "";
    let data = null;
    if (type.includes("application/json")) {
      data = await response.json();
    } else {
      data = await response.text();
    }
    if (!response.ok) {
      const detail = data && data.detail;
      const message = typeof detail === "string"
        ? detail
        : (Array.isArray(detail) && detail[0] && detail[0].msg) || `Request failed (${response.status})`;
      const err = new Error(message);
      err.status = response.status;
      err.code = (data && data.code) || "http_error";
      err.details = data && data.details;
      throw err;
    }
    return data;
  }

  function toast(message, kind = "", ms = 4500) {
    let root = document.getElementById("toast-root");
    if (!root) {
      root = el("div", { id: "toast-root", class: "toast-root", "aria-live": "polite" });
      document.body.appendChild(root);
    }
    const node = el("div", { class: `toast ${kind}`, role: "status", text: message });
    root.appendChild(node);
    window.setTimeout(() => node.remove(), ms);
  }

  function modal(node) {
    let root = document.getElementById("modal-root");
    if (!root) {
      root = el("div", { id: "modal-root" });
      document.body.appendChild(root);
    }
    root.appendChild(node);
  }

  function fmtDuration(seconds) {
    if (seconds === null || seconds === undefined) return "—";
    const s = Math.max(0, Math.round(Number(seconds)));
    if (s === 0) return "0m";
    if (s < 60) return "<1m";
    const hours = Math.floor(s / 3600);
    const minutes = Math.round((s % 3600) / 60);
    if (hours && minutes) return `${hours}h ${minutes}m`;
    if (hours) return `${hours}h`;
    return `${minutes}m`;
  }

  function fmtPct(value) {
    return value === null || value === undefined ? "N/A" : `${Number(value).toFixed(1)}%`;
  }

  function istDate(ts) {
    return new Date((Number(ts) + IST_OFFSET) * 1000);
  }

  function pad2(n) { return String(n).padStart(2, "0"); }

  function fmtIST(ts, withDate = true) {
    if (ts === null || ts === undefined) return "—";
    const d = istDate(ts);
    const time = `${pad2(d.getUTCHours())}:${pad2(d.getUTCMinutes())}`;
    if (!withDate) return time;
    return `${pad2(d.getUTCDate())} ${MONTHS[d.getUTCMonth()]} ${d.getUTCFullYear()}, ${time}`;
  }

  function fmtDate(dateString) {
    if (!dateString) return "—";
    const [y, m, d] = dateString.split("-").map(Number);
    return `${pad2(d)} ${MONTHS[m - 1]} ${y}`;
  }

  function toIstInput(ts) {
    const d = istDate(ts);
    return `${d.getUTCFullYear()}-${pad2(d.getUTCMonth() + 1)}-${pad2(d.getUTCDate())}T${pad2(d.getUTCHours())}:${pad2(d.getUTCMinutes())}`;
  }

  function fromIstInput(value) {
    const parsed = new Date(`${value}:00+05:30`);
    return Math.floor(parsed.getTime() / 1000);
  }

  function stateBadge(state, extra = "") {
    const label = state === "tagged" ? "Tagged"
      : state === "provisional" ? "Provisional"
      : state === "disputed" ? "Disputed"
      : state === "untagged" ? "Untagged"
      : state === "ongoing" ? "Ongoing"
      : state;
    return el("span", { class: `badge badge-${state || "neutral"} ${extra}`, text: label });
  }

  function renderSummary(container, report) {
    if (!container) return;
    clear(container);
    const items = [
      { label: "Total downtime", value: fmtDuration(report.total_seconds), sub: "clipped to shift", cls: "accent" },
      { label: "% tagged", value: fmtPct(report.tagged_pct), sub: "tagged ÷ total", cls: "tagged" },
      { label: "Tagged", value: fmtDuration(report.tagged_seconds), sub: "counts in drivers", cls: "tagged" },
      { label: "Provisional", value: fmtDuration(report.provisional_seconds), sub: "not yet accepted", cls: "provisional" },
      { label: "Disputed", value: fmtDuration(report.disputed_seconds), sub: "competing claims", cls: "disputed" },
      { label: "Untagged", value: fmtDuration(report.untagged_seconds), sub: "no claim", cls: "untagged" },
    ];
    for (const item of items) {
      container.appendChild(el("div", { class: `stat ${item.cls}` },
        el("span", { class: "stat-label", text: item.label }),
        el("span", { class: "stat-value", text: item.value }),
        el("span", { class: "stat-sub", text: item.sub })
      ));
    }
  }

  function driverLabel(driver) {
    return driver.subreason_label ? `${driver.reason_label} · ${driver.subreason_label}` : driver.reason_label;
  }

  function renderDrivers(container, drivers, opts = {}) {
    if (!container) return;
    clear(container);
    if (!drivers || !drivers.length) {
      container.appendChild(el("div", { class: "empty-state", text: opts.empty || "No tagged drivers yet. Only supervisor-accepted claims appear here." }));
      return;
    }
    const max = Math.max(1, ...drivers.map((d) => d.seconds));
    const list = el("div", { class: "driver-list" });
    drivers.forEach((driver, index) => {
      const width = Math.max(2, Math.round((driver.seconds / max) * 100));
      list.appendChild(el("div", { class: "driver-row" },
        el("div", { class: "driver-top" },
          el("strong", { text: `${index + 1}. ${driverLabel(driver)}` }),
          el("span", { text: `${fmtDuration(driver.seconds)}${opts.showShare ? ` · ${Number(opts.showShare[index] || 0).toFixed(1)}% of tagged` : ""}` })
        ),
        el("div", { class: "driver-bar" }, el("div", { class: `driver-fill ${opts.fillClass || ""}`, style: `width:${width}%` }))
      ));
    });
    container.appendChild(list);
  }

  function renderWarnings(container, warnings, emptyText = "No warnings for this shift.") {
    if (!container) return;
    clear(container);
    if (!warnings || !warnings.length) {
      container.appendChild(el("div", { class: "empty-state", text: emptyText }));
      return;
    }
    const list = el("div", { class: "warning-list" });
    for (const warning of warnings) {
      list.appendChild(el("div", { class: `warning-item ${warning.type === "ongoing" ? "ongoing" : ""}` },
        stateBadge(warning.type),
        el("div", {},
          el("strong", { text: warning.machine_name || warning.machine_id || "" }),
          el("div", { text: warning.message || "" })
        )
      ));
    }
    container.appendChild(list);
  }

  function claimDescription(claim) {
    const reason = claim.reason_label || claim.reason_code || "Unknown reason";
    const sub = claim.subreason_label ? ` · ${claim.subreason_label}` : "";
    return `${reason}${sub}`;
  }

  async function refreshUserChip(id) {
    const chip = document.getElementById(id);
    try {
      const session = await api("/api/auth/me");
      if (!session.authenticated) {
        window.location.replace("/login");
        return null;
      }
      if (chip) {
        chip.textContent = `${session.user.name} · ${session.user.role}${session.tablet ? ` · ${session.tablet.id}` : ""}`;
      }
      return session;
    } catch (err) {
      if (err.code === "network") {
        if (chip) chip.textContent = "Offline";
        return null;
      }
      window.location.replace("/login");
      return null;
    }
  }

  function wireLogout(buttonId, beforeLogout) {
    const button = document.getElementById(buttonId);
    if (!button) return;
    button.addEventListener("click", async () => {
      if (beforeLogout) {
        const proceed = await beforeLogout();
        if (!proceed) return;
      }
      try {
        await api("/api/auth/logout", { method: "POST" });
        window.location.replace("/login");
      } catch (err) {
        toast(err.message || "Could not sign out.", "error");
      }
    });
  }

  function qs(name) {
    return new URLSearchParams(window.location.search).get(name);
  }

  function setQuery(date, shift) {
    const url = new URL(window.location.href);
    if (date) url.searchParams.set("date", date); else url.searchParams.delete("date");
    if (shift) url.searchParams.set("shift", shift); else url.searchParams.delete("shift");
    window.history.replaceState({}, "", url);
  }

  async function loadMeta() {
    return api("/api/meta");
  }

  function populateShiftPickers(meta, dateSelect, shiftSelect, date, shift) {
    const dates = [...(meta.dates || [])];
    if (date && !dates.includes(date)) dates.unshift(date);
    if (!dates.length) dates.push(meta.current_date || meta.default_date);
    fillSelect(dateSelect, dates.map((d) => ({ value: d, label: fmtDate(d) })), date || meta.default_date);
    fillSelect(shiftSelect, (meta.shifts || []).map((s) => ({ value: s.code, label: s.label })), shift || meta.default_shift);
  }

  global.DT = {
    el, clear, fillSelect, api, toast, modal, fmtDuration, fmtPct, fmtIST, fmtDate, toIstInput, fromIstInput,
    stateBadge, renderSummary, renderDrivers, renderWarnings, claimDescription, refreshUserChip, wireLogout,
    qs, setQuery, loadMeta, populateShiftPickers, istDate,
  };
})(window);
