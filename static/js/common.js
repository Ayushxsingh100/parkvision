/* Shared helpers for every ParkVision page. */
(function () {
  "use strict";

  const PV = (window.PV = {});
  PV.mode = document.body.dataset.mode;
  PV.speedLimit = Number(document.body.dataset.speedLimit || 10);

  /** fetch JSON; throws Error(message) with the server's readable message. */
  PV.api = async function (url, { method = "GET", body, token } = {}) {
    const headers = {};
    if (body !== undefined) headers["Content-Type"] = "application/json";
    if (token) headers.Authorization = "Bearer " + token;
    const res = await fetch(url, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
    let data = null;
    try { data = await res.json(); } catch (_) { /* non-JSON */ }
    if (!res.ok) {
      const err = new Error((data && data.error) || `Request failed (${res.status}).`);
      err.status = res.status;
      throw err;
    }
    return data;
  };

  PV.rupees = (n, digits = 0) =>
    "₹" + Number(n).toLocaleString("en-IN", { minimumFractionDigits: digits, maximumFractionDigits: digits });

  PV.time = (iso) => {
    if (!iso) return "–";
    const d = new Date(iso);
    return d.toLocaleTimeString("en-IN", { hour: "numeric", minute: "2-digit" });
  };
  PV.dateTime = (iso) => {
    if (!iso) return "–";
    const d = new Date(iso);
    return d.toLocaleString("en-IN", { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" });
  };

  PV.esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

  /** PB32AB1234 -> PB 32 AB 1234 */
  PV.spacedPlate = (p) => {
    const m = /^([A-Z]{2})(\d{1,2})([A-Z]{0,3})(\d{4})$/.exec(p || "");
    return m ? m.slice(1).filter(Boolean).join(" ") : p || "";
  };
  PV.plateHTML = (p, cls = "") => {
    if (!p) return '<span class="muted small">No plate read</span>';
    const masked = p.includes("•");
    return `<span class="plate ${cls} ${masked ? "masked" : ""}">${PV.esc(masked ? p : PV.spacedPlate(p))}</span>`;
  };

  /** Plain-language meaning of the fuzzy speed classifier's verdict. */
  PV.speedVerdict = (e) => ({
    "Safe": "Within the limit",
    "Safe / Negligible": "Just over, within measurement tolerance",
    "Advisory Warning": "Over the limit: warning, no fine",
    "Moderate Violation": `Speeding: fined ${PV.rupees(e.fine || 500)}`,
    "Aggravated Violation": `Dangerous speeding: fined ${PV.rupees(e.fine || 1500)}`,
  }[e.severity] || e.severity);

  PV.vehicleLabel = { car: "Car / SUV", bike: "Two-wheeler", truck: "Van / truck" };

  let toastTimer;
  PV.toast = function (msg) {
    let el = document.querySelector(".toast");
    if (!el) {
      el = document.createElement("div");
      el.className = "toast";
      el.setAttribute("role", "status");
      document.body.appendChild(el);
    }
    el.textContent = msg;
    el.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => (el.hidden = true), 3500);
  };

  /* Real-time connection (Socket.IO). Pages subscribe with PV.socket.on(...). */
  PV.socket = typeof io === "function" ? io({ transports: ["websocket", "polling"] }) : null;
  const dot = document.getElementById("conn-dot");
  if (PV.socket) {
    PV.socket.on("connect", () => dot && dot.classList.add("on"));
    PV.socket.on("disconnect", () => dot && dot.classList.remove("on"));
  }

  /**
   * Demo mode: keep a <video> in step with the server's replay clock, so what the
   * camera shows matches the bay states and speed events the server publishes.
   */
  PV.syncVideo = function (video, cam) {
    if (!video || !cam || cam.position == null) return;
    const fetchedAt = performance.now();
    const seek = () => {
      const elapsed = (performance.now() - fetchedAt) / 1000;
      const target = (cam.position + elapsed) % cam.duration;
      if (Math.abs(video.currentTime - target) > 0.4) video.currentTime = target;
    };
    if (video.readyState >= 1) seek(); else video.addEventListener("loadedmetadata", seek, { once: true });
    // Re-sync every time the page becomes visible again (browsers pause hidden videos).
    document.addEventListener("visibilitychange", async () => {
      if (document.visibilityState !== "visible") return;
      try {
        const cams = await PV.api("/api/cameras");
        const fresh = cams.find((c) => c.id === cam.id);
        if (fresh) PV.syncVideo(video, fresh);
      } catch (_) { /* ignore */ }
    }, { once: true });
  };

  /** Render a camera <figure> (demo video or live MJPEG stream). */
  PV.cameraFigure = function (cam) {
    const fig = document.createElement("figure");
    fig.className = "camera";
    const media = cam.mode === "demo"
      ? `<video muted playsinline autoplay loop preload="auto" poster="${cam.poster}" aria-label="${PV.esc(cam.name)} camera, annotated"><source src="${cam.video}" type="video/mp4"></video>`
      : `<img src="${cam.stream}" alt="${PV.esc(cam.name)} camera, live annotated stream">`;
    fig.innerHTML = `${media}<figcaption><strong>${PV.esc(cam.name)}</strong><span class="rec">${cam.mode === "demo" ? "Recorded, replayed" : "Live"}</span></figcaption>`;
    if (cam.mode === "demo") PV.syncVideo(fig.querySelector("video"), cam);
    return fig;
  };

  /** Simple SVG area chart for the 24 h forecast. */
  PV.forecastChart = function (el, points, { height = 180 } = {}) {
    const w = 640, h = height, padL = 34, padB = 22, padT = 10;
    const n = points.length;
    const x = (i) => padL + (i * (w - padL - 8)) / (n - 1);
    const y = (v) => padT + (1 - v / 100) * (h - padT - padB);
    const line = points.map((p, i) => `${i ? "L" : "M"}${x(i).toFixed(1)} ${y(p.occupancy_pct).toFixed(1)}`).join(" ");
    const area = `${line} L${x(n - 1)} ${y(0)} L${x(0)} ${y(0)} Z`;
    const grid = [0, 50, 85, 100].map((v) => `<line class="axis" x1="${padL}" x2="${w - 8}" y1="${y(v)}" y2="${y(v)}" ${v === 85 ? 'stroke-dasharray="4 4"' : ""}/><text x="${padL - 6}" y="${y(v) + 4}" text-anchor="end">${v}%</text>`).join("");
    const labels = points.map((p, i) => (i % 3 === 0 ? `<text x="${x(i)}" y="${h - 4}" text-anchor="middle">${p.hour_label.slice(0, 2)}h</text>` : "")).join("");
    const peak = points.reduce((a, b) => (b.occupancy_pct > a.occupancy_pct ? b : a));
    const pi = points.indexOf(peak);
    el.innerHTML = `<svg viewBox="0 0 ${w} ${h}" role="img" aria-label="Forecast occupancy for the next 24 hours, peaking at ${peak.occupancy_pct}% at ${peak.hour_label}">
      ${grid}
      <path d="${area}" fill="#1F5FBF" fill-opacity="0.12"/>
      <path d="${line}" fill="none" stroke="#1F5FBF" stroke-width="2.5" stroke-linejoin="round"/>
      <circle cx="${x(pi)}" cy="${y(peak.occupancy_pct)}" r="5" fill="#F2C230" stroke="#23272B" stroke-width="2"/>
      <text x="${x(pi)}" y="${y(peak.occupancy_pct) - 10}" text-anchor="middle" style="font-weight:700;fill:#23272B">${Math.round(peak.occupancy_pct)}%</text>
      ${labels}
      <text x="${w - 8}" y="${y(85) - 5}" text-anchor="end">full</text>
    </svg>`;
  };

  /** Tiny line chart (convergence curves). */
  PV.sparkline = function (values, { w = 300, h = 70, invert = false, color = "#1F5FBF" } = {}) {
    const min = Math.min(...values), max = Math.max(...values);
    const span = max - min || 1;
    const pts = values.map((v, i) => {
      const px = (i / Math.max(1, values.length - 1)) * (w - 4) + 2;
      const norm = (v - min) / span;
      const py = 4 + (invert ? norm : 1 - norm) * (h - 8);
      return `${px.toFixed(1)},${py.toFixed(1)}`;
    }).join(" ");
    return `<svg viewBox="0 0 ${w} ${h}" width="100%" height="${h}" preserveAspectRatio="none" aria-hidden="true"><polyline points="${pts}" fill="none" stroke="${color}" stroke-width="2"/></svg>`;
  };
})();
