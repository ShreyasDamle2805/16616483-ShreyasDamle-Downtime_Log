(function () {
  "use strict";
  const { el, fillSelect, api, toast } = window.DT;

  const form = document.getElementById("login-form");
  const userSelect = document.getElementById("login-user");
  const pinInput = document.getElementById("login-pin");
  const tabletWrap = document.getElementById("login-tablet-wrap");
  const tabletSelect = document.getElementById("login-tablet");
  const errorBox = document.getElementById("login-error");
  const submitBtn = document.getElementById("login-submit");
  let users = [];

  function selectedUser() {
    return users.find((u) => u.id === userSelect.value);
  }

  function syncTabletField() {
    const user = selectedUser();
    const needsTablet = !!user && user.role === "operator";
    tabletWrap.hidden = !needsTablet;
    tabletSelect.required = needsTablet;
    if (!needsTablet) tabletSelect.value = "";
  }

  function showError(message) {
    errorBox.textContent = message;
    errorBox.hidden = !message;
  }

  async function init() {
    try {
      const session = await api("/api/auth/me");
      if (session.authenticated) {
        window.location.replace(session.redirect || "/");
        return;
      }
    } catch (_) { /* still show the form */ }

    try {
      const options = await api("/api/auth/options");
      users = options.users || [];
      fillSelect(userSelect, users.map((u) => ({
        value: u.id,
        label: `${u.name} — ${u.role}`,
      })), "ravi");
      fillSelect(tabletSelect, (options.tablets || []).map((t) => ({
        value: t.id,
        label: `${t.id} · ${t.label.replace(/^Shared tablet\s*/i, "")}`,
      })), "TAB-C1");
      syncTabletField();
    } catch (err) {
      showError(err.message || "Could not load sign-in options.");
    }
  }

  userSelect.addEventListener("change", syncTabletField);
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    showError("");
    const user = selectedUser();
    if (!user) return showError("Choose a user.");
    if (!pinInput.value.trim()) return showError("Enter your PIN.");
    if (user.role === "operator" && !tabletSelect.value) return showError("Choose the shared tablet you are using.");

    submitBtn.disabled = true;
    submitBtn.textContent = "Signing in…";
    try {
      const body = { user_id: user.id, pin: pinInput.value.trim() };
      if (user.role === "operator") body.tablet_id = tabletSelect.value;
      const result = await api("/api/auth/login", { method: "POST", body });
      window.location.replace(result.redirect || "/");
    } catch (err) {
      showError(err.message || "Sign-in failed.");
      pinInput.value = "";
      pinInput.focus();
      if (err.code === "rate_limited") toast(err.message, "error", 6000);
    } finally {
      submitBtn.disabled = false;
      submitBtn.textContent = "Sign in";
    }
  });

  init();
})();
