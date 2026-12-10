(function () {
  const $ = (id) => document.getElementById(id);
  const showError = (id, message) => { $(id).textContent = message; };
  const params = new URLSearchParams(location.search);
  if (params.get("expired")) showError("notice", "Your session ended. Sign in again to continue.");
  const setMode = (register) => {
    $("form").hidden = register;
    $("register-form").hidden = !register;
    $("show-register-line").hidden = register;
    $("show-login-line").hidden = !register;
    $(register ? "display-name" : "email").focus();
  };
  fetch("/api/auth-status").then((r) => r.json()).then((s) => {
    if (s.signed_in) location.replace("/app");
    if (!s.registration_available) $("show-register-line").hidden = true;
  }).catch(() => showError("err", "Can't reach the server. Check that it is running, then reload this page."));
  const bindToggle = (button, field) => $(button).addEventListener("click", () => {
    const input = $(field); const visible = input.type === "password";
    input.type = visible ? "text" : "password"; $(button).textContent = visible ? "Hide" : "Show";
  });
  $("show-register").addEventListener("click", (e) => { e.preventDefault(); setMode(true); });
  $("show-login").addEventListener("click", (e) => { e.preventDefault(); setMode(false); });
  bindToggle("toggle", "pw"); bindToggle("register-toggle", "register-pw");
  $("form").addEventListener("submit", async (e) => {
    e.preventDefault(); showError("err", "");
    const email = $("email").value.trim(), password = $("pw").value;
    if (!email || !password) return showError("err", "Enter your email address and password.");
    $("go").disabled = true;
    try {
      const res = await fetch("/api/login", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ email, password }) });
      if (res.ok) { location.replace("/app"); return; }
      const body = await res.json().catch(() => ({})); showError("err", body.error || "Sign-in failed.");
    } catch (_) { showError("err", "Can't reach the server. Check that it is running, then try again."); }
    finally { $("go").disabled = false; }
  });
  $("register-form").addEventListener("submit", async (e) => {
    e.preventDefault(); showError("register-err", "");
    const display_name = $("display-name").value.trim(), email = $("register-email").value.trim(), password = $("register-pw").value;
    if (!display_name || !email || !password) return showError("register-err", "Complete all fields.");
    if (password.length < 10) return showError("register-err", "Use at least 10 characters for your password.");
    $("register-go").disabled = true;
    try {
      const res = await fetch("/api/register", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ display_name, email, password }) });
      if (res.ok) { location.replace("/app"); return; }
      const body = await res.json().catch(() => ({})); showError("register-err", body.error || "Registration failed.");
    } catch (_) { showError("register-err", "Can't reach the server. Check that it is running, then try again."); }
    finally { $("register-go").disabled = false; }
  });
  document.body.dataset.ready = "1";
})();
