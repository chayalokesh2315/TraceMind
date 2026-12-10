// Runs the real pages in jsdom against a real dashboard server. Usage: node smoke.js <open-server-url> <auth-server-url>
const { JSDOM, CookieJar } = require("jsdom");
const [OPEN, AUTH] = process.argv.slice(2);
let failures = 0;
const ok = (cond, name, extra) => { console.log((cond ? "PASS " : "FAIL ") + name + (!cond && extra ? "  -> " + extra : "")); if (!cond) failures++; };
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function until(fn, what, ms = 8000) { const t = Date.now(); while (Date.now() - t < ms) { try { const v = fn(); if (v) return v; } catch (e) { /* retry */ } await sleep(40); } return null; }

async function open(base, path, hooks = {}) {
  const jar = new CookieJar();
  const statuses = [];
  let down = false;
  const dom = await JSDOM.fromURL(base + path, {
    runScripts: "dangerously", resources: "usable", pretendToBeVisual: true, cookieJar: jar,
    beforeParse(w) {
      w.scrollTo = () => {};
      w.fetch = async (u, o = {}) => {
        if (down) throw new TypeError("network down");
        const url = new URL(u, base).href;
        const headers = { ...(o.headers || {}), Cookie: jar.getCookieStringSync(url) };
        const r = await fetch(url, { ...o, headers, redirect: "manual" });
        for (const c of r.headers.getSetCookie ? r.headers.getSetCookie() : []) jar.setCookieSync(c, url);
        statuses.push([o.method || "GET", new URL(url).pathname, r.status]);
        return r;
      };
      hooks.before && hooks.before(w);
    },
  });
  dom.statuses = statuses; dom.setDown = (v) => { down = v; };
  return dom;
}
const text = (d, sel) => [...d.window.document.querySelectorAll(sel)].map((e) => e.textContent).join(" | ");

(async () => {
  // ---------- signed-in app, no password (open server)
  let dom = await open(OPEN, "/");
  const d = dom.window.document, w = dom.window;
  ok(await until(() => d.querySelector("main h1")), "home renders a verdict heading");
  ok(/Not watching anything yet/.test(text(dom, "main h1")), "home says it is not watching when no source is connected", text(dom, "main h1"));
  ok(/Needs attention/.test(text(dom, "main h2")) && /Nothing needs attention|Settings/.test(d.querySelector("main").textContent), "home shows a Needs attention section");
  ok(d.querySelectorAll(".nav a").length === 4 && d.querySelector(".nav a[aria-current=page]").textContent === "Home", "nav has 4 links and marks Home current");
  ok(!!d.querySelector("a.skip"), "skip link present");

  w.location.hash = "#/incidents?tab=recorded";
  const rows = await until(() => d.querySelectorAll("tbody tr").length > 5 && d.querySelectorAll("tbody tr"), "recorded rows");
  ok(rows && rows.length >= 20, "recorded examples listed", rows && String(rows.length));
  const search = d.querySelector("input[type=text]");
  search.value = "live-00"; search.dispatchEvent(new w.Event("input"));
  ok(d.querySelectorAll("tbody tr").length > 0 && d.querySelectorAll("tbody tr").length < rows.length, "filter narrows the list");

  w.location.hash = "#/incidents/live-000";
  ok(await until(() => d.querySelector("h1.headline") && d.querySelector("h1.headline").textContent.length > 20), "incident headline is a sentence");
  ok(d.querySelectorAll(".path-node").length >= 1 && d.querySelector(".path-node.root"), "failure path shows the root cause node");
  const h2s = text(dom, "main h2");
  for (const t of ["How it spread", "What to check first", "Errors the callers received", "What changed on", "Evidence for", "Service map", "Signals used", "Code to check", "Was this diagnosis right?"])
    ok(h2s.includes(t), "section: " + t);
  ok(await until(() => d.querySelectorAll(".spark svg polyline").length >= 1), "signal charts are drawn");
  ok(d.querySelectorAll("ol.steps li").length >= 2, "suggested first checks are listed");
  ok(d.querySelectorAll(".map .node").length >= 9, "service map has a node per service");
  ok(/No error responses|not available/.test(d.querySelector("main").textContent), "errors section explains when no error bodies exist");
  ok(d.querySelectorAll("tbody tr").length >= 1, "symptoms listed with before/after numbers");

  const fb = [...d.querySelectorAll("button")].find((b) => b.textContent === "Partly right");
  fb.click();
  ok(await until(() => /You rated this diagnosis: partly right/.test(d.querySelector("main").textContent)), "feedback saves and is shown back");
  const sel = d.querySelector("select[aria-label='Incident status']"); sel.value = "acknowledged"; sel.dispatchEvent(new w.Event("change"));
  ok(await until(() => dom.statuses.some((s) => s[1] === "/api/incident/status" && s[2] === 200)), "status change is sent and accepted");

  const logsBox = [...d.querySelectorAll("input[type=checkbox]")].find((c) => c.parentElement.textContent.startsWith("Logs"));
  logsBox.checked = false; logsBox.dispatchEvent(new w.Event("change"));
  ok(await until(() => { const b = [...d.querySelectorAll("input[type=checkbox]")].find((c) => c.parentElement.textContent.startsWith("Logs")); return b && !b.checked; }), "turning a signal off reloads with it off");
  ok(await until(() => dom.statuses.some((s) => s[1] === "/api/diagnose" && s[2] === 200)), "diagnosis re-requested");

  w.location.hash = "#/incidents/does-not-exist";
  ok(await until(() => /does not exist/.test(d.querySelector("main").textContent)), "unknown incident shows a plain error with a retry button");
  ok(!!d.querySelector("main .notice.error button"), "error box offers Try again");

  w.location.hash = "#/repo";
  ok(await until(() => d.querySelector("main input[type=text]")), "code page renders");
  d.querySelector("main input[type=text]").value = "not-a-url";
  [...d.querySelectorAll("button")].find((b) => b.textContent === "Scan repository").click();
  ok(await until(() => /The scan did not run/.test(d.querySelector("main").textContent)), "bad repository URL shows what to do");

  w.location.hash = "#/settings";
  ok(await until(() => d.querySelectorAll(".check-row").length === 9), "settings lists every integration with its state");
  ok(/Not set up/.test(d.querySelector("main").textContent) && /Set WEBHOOK_TOKEN/.test(d.querySelector("main").textContent), "settings explain how to fix what is off");
  ok(/curl -X POST/.test(d.querySelector("pre.code").textContent), "webhook example is shown");

  dom.setDown(true);
  d.dispatchEvent(new w.Event("visibilitychange"));
  ok(await until(() => d.getElementById("offline").hidden === false), "offline banner appears when the server is unreachable");
  dom.setDown(false);
  d.dispatchEvent(new w.Event("visibilitychange"));
  ok(await until(() => d.getElementById("offline").hidden === true), "banner clears when the server is back");
  w.close();

  // ---------- password-protected server
  let login = await open(AUTH, "/");
  const ld = login.window.document;
  ok(await until(() => ld.body.dataset.ready === "1"), "unauthenticated visit lands on the login page with its script running", ld.title);
  ld.getElementById("form").dispatchEvent(new login.window.Event("submit", { cancelable: true }));
  ok(await until(() => /Enter the password/.test(ld.getElementById("err").textContent)), "empty password is caught before sending");
  ld.getElementById("pw").value = "wrong";
  ld.getElementById("form").dispatchEvent(new login.window.Event("submit", { cancelable: true }));
  ok(await until(() => /does not match/.test(ld.getElementById("err").textContent)), "wrong password gives a clear message");
  ld.getElementById("toggle").click();
  ok(ld.getElementById("pw").type === "text" && ld.getElementById("toggle").getAttribute("aria-pressed") === "true", "show/hide password works");
  for (let i = 0; i < 5; i++) { ld.getElementById("pw").value = "wrong" + i; ld.getElementById("form").dispatchEvent(new login.window.Event("submit", { cancelable: true })); await sleep(60); }
  ok(await until(() => /Too many wrong passwords/.test(ld.getElementById("err").textContent)), "repeated wrong passwords show the lock-out message");
  login.window.close();

  const exp = await open(AUTH, "/login?expired=1");
  await until(() => exp.window.document.body.dataset.ready === "1");
  ok(await until(() => /session ended/.test(exp.window.document.getElementById("notice").textContent)), "expired session shows why you were sent here");
  exp.window.close();

  console.log(failures ? "\nUI FAILED (" + failures + ")" : "\nUI OK");
  process.exit(failures ? 1 : 0);
})().catch((e) => { console.error("UI test crashed:", e); process.exit(2); });
