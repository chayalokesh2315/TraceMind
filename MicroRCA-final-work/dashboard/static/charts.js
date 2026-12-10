/* Charts as plain SVG: signal sparklines with the normal band, the dependency map, and the failure path. */
(function () {
  const h = RCA.h;

  RCA.sparkline = function sparkline(ch) {
    const W = 240, H = 64, v = ch.values, n = v.length;
    const [mean, sd] = ch.baseline, lo0 = mean - 2 * sd, hi0 = mean + 2 * sd;
    let lo = Math.min(...v, lo0), hi = Math.max(...v, hi0);
    if (hi - lo < 1e-9) { hi += 1; lo -= 1; }
    const pad = (hi - lo) * 0.08; lo -= pad; hi += pad;
    const x = (i) => (n <= 1 ? 0 : (i / (n - 1)) * W), y = (val) => H - ((val - lo) / (hi - lo)) * H;
    const pts = v.map((val, i) => x(i).toFixed(1) + "," + y(val).toFixed(1)).join(" ");
    const before = v.slice(0, ch.t0), after = v.slice(ch.t0);
    const avg = (a) => (a.length ? a.reduce((p, c) => p + c, 0) / a.length : 0);
    const label = ch.channel + ": " + avg(before).toFixed(1) + " before, " + avg(after).toFixed(1) + " after";
    return h("svg", { viewBox: "0 0 " + W + " " + H, preserveAspectRatio: "none", role: "img", "aria-label": label },
      h("title", null, label),
      h("rect", { class: "band", x: 0, width: W, y: y(hi0), height: Math.max(1, y(lo0) - y(hi0)) }),
      h("rect", { class: "fault", x: x(ch.t0), width: Math.max(0, W - x(ch.t0)), y: 0, height: H, opacity: 0.55 }),
      h("polyline", { class: "line", points: pts }));
  };

  // layers by longest path from the entry points; nodes ordered inside a layer to reduce crossing lines
  function layout(d) {
    const n = d.names.length, layer = Array(n).fill(0);
    for (let k = 0; k < n; k++) d.edges.forEach(([a, b]) => { layer[b] = Math.max(layer[b], layer[a] + 1); });
    const depth = Math.max(...layer) + 1, W = 680, by = Array.from({ length: depth }, () => []);
    layer.forEach((l, i) => by[l].push(i));
    const idx = Array(n).fill(0);
    const place = () => by.forEach((ids) => ids.forEach((i, k) => { idx[i] = (k + 1) / (ids.length + 1); }));
    place();
    const sweep = (down) => {
      const order = down ? [...by.keys()].slice(1) : [...by.keys()].slice(0, -1).reverse();
      order.forEach((l) => {
        const bary = (i) => {
          const nb = d.edges.filter(([a, b]) => (down ? b === i : a === i)).map(([a, b]) => idx[down ? a : b]);
          return nb.length ? nb.reduce((p, c) => p + c, 0) / nb.length : idx[i];
        };
        by[l].sort((a, b) => bary(a) - bary(b));
        place();
      });
    };
    for (let k = 0; k < 4; k++) { sweep(true); sweep(false); }
    const pos = [];
    by.forEach((ids, l) => ids.forEach((i, k) => { pos[i] = [(W * (k + 1)) / (ids.length + 1), 34 + l * 78]; }));
    return { pos, H: 34 + (depth - 1) * 78 + 46, W };
  }

  RCA.serviceMap = function serviceMap(d, selected, onSelect) {
    const { pos, H, W } = layout(d);
    const edges = d.edges.map(([a, b]) => h("line", { class: "edge", x1: pos[a][0], y1: pos[a][1], x2: pos[b][0], y2: pos[b][1] }));
    const nodes = d.names.map((name, i) => {
      const role = d.roles[i], pick = () => onSelect(name);
      const text = name + ": " + ({ root: "where it started", affected: "affected", anomalous: "unusual but unrelated", healthy: "normal" }[role]);
      return h("g", { class: "node " + role + (name === selected ? " selected" : ""), tabindex: 0, role: "button", "aria-label": text, onclick: pick,
        onkeydown: (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); pick(); } } },
        h("title", null, text), h("circle", { cx: pos[i][0], cy: pos[i][1], r: 17 }), h("text", { x: pos[i][0], y: pos[i][1] + 34, "text-anchor": "middle" }, name));
    });
    return h("svg", { viewBox: "0 0 " + W + " " + H, role: "group", "aria-label": "Service dependency map" }, edges, nodes);
  };

  RCA.legend = () => h("div", { class: "legend" },
    h("span", null, h("span", { class: "chip origin" }, "Started here"), " where the failure began"),
    h("span", null, h("span", { class: "chip affected" }, "Affected"), " callers that felt it"),
    h("span", null, h("span", { class: "chip" }, "Normal"), " no unusual change"));

  // the order in which services started to misbehave: the signature view of an incident
  RCA.failurePath = function failurePath(d, selected, onSelect) {
    const items = d.timeline.length ? d.timeline : d.names.map((n, i) => ({ service: n, role: d.roles[i], steps: 0, seconds: 0 })).filter((e) => e.role === "root");
    const first = items.length ? items[0].steps : 0;
    const parts = [];
    items.forEach((e, i) => {
      if (i) parts.push(h("span", { class: "path-link", "aria-hidden": "true" }));
      const gap = e.seconds != null ? e.seconds - (items[0].seconds || 0) : e.steps - first;
      const off = e.seconds != null ? gap.toFixed(1) + " s" : gap + " steps";
      const same = e.seconds != null ? gap < 0.5 : gap < 1;
      const role = e.role === "root" ? "Started here" : e.role === "affected" ? "Affected" : "Unusual";
      parts.push(h("button", { class: "path-node " + e.role, "aria-pressed": String(e.service === selected), onclick: () => onSelect(e.service) },
        h("b", null, e.service), h("span", null, role), h("span", null, i === 0 ? "first sign" : same ? "same moment" : "+" + off + " later")));
    });
    return h("div", { class: "path", role: "group", "aria-label": "Services in the order their problems began" }, parts);
  };
})();
