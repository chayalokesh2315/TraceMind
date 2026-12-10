/* Helpers: DOM builder (text nodes only, never raw HTML strings), API client with plain-language errors, toasts, confirm dialog, theme. */
(function () {
  const RCA = (window.RCA = {});
  const SVG = new Set(["svg", "g", "line", "circle", "rect", "path", "polyline", "text", "title"]);

  RCA.h = function h(tag, props, ...kids) {
    const el = SVG.has(tag) ? document.createElementNS("http://www.w3.org/2000/svg", tag) : document.createElement(tag);
    for (const [k, v] of Object.entries(props || {})) {
      if (v == null || v === false) continue;
      if (k.startsWith("on") && typeof v === "function") el.addEventListener(k.slice(2).toLowerCase(), v);
      else if (v === true) el.setAttribute(k, "");
      else el.setAttribute(k, String(v));
    }
    for (const kid of kids.flat(Infinity)) {
      if (kid == null || kid === false) continue;
      el.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
    }
    return el;
  };

  class ApiError extends Error {
    constructor(status, message) { super(message); this.status = status; }
  }
  RCA.ApiError = ApiError;

  RCA.api = async function api(path, body) {
    let res;
    try {
      res = await fetch(path, body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    } catch (e) {
      throw new ApiError(0, "Can't reach the dashboard server. Check that it is still running, then try again.");
    }
    if (res.status === 401 && path !== "/api/login") {
      location.href = "/login?expired=1";
      throw new ApiError(401, "Your session has ended. Sign in again.");
    }
    const json = (res.headers.get("content-type") || "").includes("json");
    const data = json ? await res.json().catch(() => null) : await res.text();
    if (!res.ok) throw new ApiError(res.status, (data && data.error) || "The server answered with an error (" + res.status + ").");
    return data;
  };

  // text with `code` spans -> nodes (still text only)
  RCA.rich = function rich(text) {
    return String(text || "").split("`").map((part, i) => (i % 2 ? RCA.h("code", null, part) : part));
  };

  RCA.ago = function ago(epoch, now) {
    if (!epoch) return "time not recorded";
    const s = Math.max(0, Math.round(((now || Date.now() / 1000) - epoch)));
    if (s < 10) return "just now";
    if (s < 90) return s + " s ago";
    if (s < 5400) return Math.round(s / 60) + " min ago";
    if (s < 129600) return Math.round(s / 3600) + " h ago";
    return new Date(epoch * 1000).toLocaleDateString();
  };
  RCA.clock = (epoch) => (epoch ? new Date(epoch * 1000).toLocaleTimeString() : "");
  RCA.plural = (n, one, many) => n + " " + (n === 1 ? one : many || one + "s");
  RCA.FAULT = { cpu: "CPU overload", network: "Network delay", error: "Failing requests", memory: "Memory pressure", unknown: "Unclear type" };
  RCA.faultName = (f) => String(f || "unknown").split("+").map((x) => RCA.FAULT[x] || x).join(" and ");

  RCA.toast = function toast(message, kind, link) {
    const box = document.getElementById("toasts");
    if (!box) return;
    const t = RCA.h("div", { class: "toast " + (kind || "") }, message, link ? [" ", RCA.h("a", { href: link.href }, link.text)] : null);
    box.append(t);
    setTimeout(() => t.remove(), kind === "error" ? 9000 : 5000);
  };

  RCA.confirm = function confirm(title, body, okLabel) {
    return new Promise((resolve) => {
      const prev = document.activeElement;
      const done = (v) => { scrim.remove(); document.removeEventListener("keydown", onKey); if (prev && prev.focus) prev.focus(); resolve(v); };
      const onKey = (e) => { if (e.key === "Escape") done(false); };
      const ok = RCA.h("button", { onclick: () => done(true) }, okLabel || "Continue");
      const scrim = RCA.h("div", { class: "scrim", onclick: (e) => { if (e.target === scrim) done(false); } },
        RCA.h("div", { class: "modal", role: "dialog", "aria-modal": "true", "aria-label": title },
          RCA.h("h2", null, title), RCA.h("p", null, body),
          RCA.h("div", { class: "row" }, ok, RCA.h("button", { class: "quiet", onclick: () => done(false) }, "Cancel"))));
      document.body.append(scrim);
      document.addEventListener("keydown", onKey);
      ok.focus();
    });
  };

  RCA.theme = {
    init() {
      let t = null;
      try { t = localStorage.getItem("theme"); } catch (e) { /* storage blocked: follow the system */ }
      if (t) document.documentElement.dataset.theme = t;
    },
    toggle() {
      const dark = document.documentElement.dataset.theme
        ? document.documentElement.dataset.theme === "dark"
        : window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches;
      const next = dark ? "light" : "dark";
      document.documentElement.dataset.theme = next;
      try { localStorage.setItem("theme", next); } catch (e) { /* ignore */ }
    },
  };

  RCA.errorBox = function errorBox(err, retry) {
    return RCA.h("div", { class: "notice error", role: "alert" },
      RCA.h("strong", null, err.status === 0 ? "No connection" : "Something went wrong"), err.message,
      retry ? RCA.h("div", { class: "row" }, RCA.h("button", { class: "quiet", onclick: retry }, "Try again")) : null);
  };
  RCA.skeleton = () => RCA.h("div", { "aria-busy": "true" }, RCA.h("div", { class: "skeleton big" }), RCA.h("div", { class: "skeleton" }), RCA.h("div", { class: "skeleton" }));
})();
