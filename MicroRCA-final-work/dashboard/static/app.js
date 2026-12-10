/* Shell: routing, live status strip, new-incident notices, theme, sign-out. */
(function () {
  const { h, api, plural } = RCA;
  const main = document.getElementById("main");
  RCA.theme.init();

  function parse() {
    const raw = location.hash.replace(/^#\/?/, "");
    const [path, query] = raw.split("?");
    const params = Object.fromEntries(new URLSearchParams(query || ""));
    const parts = path.split("/").filter(Boolean);
    if (!parts.length) return { name: "home", params };
    if (parts[0] === "incidents" && parts[1]) return { name: "incident", params: { ...params, id: decodeURIComponent(parts[1]) } };
    return { name: parts[0], params };
  }

  const TITLES = { home: "Overview", incidents: "Incidents", incident: "Incident", repo: "Repository", "service-map": "Service Map", settings: "Settings" };
  let token = 0;
  async function route() {
    const r = parse();
    const view = RCA.views[r.name] || RCA.views.home;
    const mine = ++token;
    document.title = (TITLES[r.name] || "Home") + " - MicroRCA";
    const navKey = r.name === "incident" ? "incidents" : r.name;
    document.querySelectorAll(".nav a").forEach((a) => { if (a.dataset.route === navKey) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current"); });
    try { await view(main, r.params); }
    catch (e) { if (mine === token) main.replaceChildren(RCA.errorBox(e instanceof RCA.ApiError ? e : { status: 1, message: "The page failed to load: " + e.message }, route)); }
    if (mine === token) { main.focus({ preventScroll: true }); window.scrollTo(0, 0); }
  }

  // live strip: source and monitor state; announces new incidents; shows a banner when the server is unreachable
  let lastIncident = null, first = true;
  async function poll() {
    if (document.hidden) return;
    const banner = document.getElementById("offline"), dot = document.getElementById("live-dot"), text = document.getElementById("live-text");
    try {
      const ov = await api("/api/overview");
      banner.hidden = true;
      const m = ov.monitor;
      dot.className = "dot " + (m && m.error ? "error" : m && m.running ? "ok" : ov.source ? "warn" : "");
      text.textContent = !ov.source ? "Telemetry not connected" : m && m.error ? "Monitor needs attention" : m && m.running ? "Monitoring active" : "Monitoring paused";
      const newest = ov.recent[0];
      if (newest && newest.id !== lastIncident) {
        if (!first && newest.status === "open") RCA.toast("New incident: " + newest.top + " looks like the cause.", "", { href: "#/incidents/" + newest.id, text: "Investigate" });
        lastIncident = newest.id;
      }
      first = false;
    } catch (e) {
      if (e.status === 0) { banner.hidden = false; dot.className = "dot error"; text.textContent = "Disconnected"; }
    }
  }

  document.getElementById("theme").addEventListener("click", RCA.theme.toggle);
  document.getElementById("signout").addEventListener("click", async () => { try { await api("/api/logout", {}); } finally { location.href = "/login"; } });
  api("/api/auth-status").then((s) => { document.getElementById("signout").hidden = !s.auth; }).catch(() => {});
  window.addEventListener("hashchange", route);
  window.addEventListener("unhandledrejection", (e) => { if (!(e.reason instanceof RCA.ApiError)) RCA.toast("Something unexpected went wrong: " + (e.reason && e.reason.message || "unknown error"), "error"); });
  route();
  poll();
  setInterval(poll, 5000);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) poll(); });
})();
