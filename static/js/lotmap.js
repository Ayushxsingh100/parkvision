/* LotMap: Lot A as the overhead camera sees it, with the system's live bay
   states drawn on top. Bay rectangles come from the same calibration the camera
   uses (config/parking_slots.json, 1100 x 720 px), so the overlay lines up with
   the footage exactly.

   Background, in order of preference:
     1. demo mode: the clean drone clip, kept in step with the server's replay
        clock, so the cars you see match the bay states the server publishes;
     2. live mode: the camera's MJPEG stream;
     3. no camera: a plain drawn plan of the lot (with parked cars drawn in).

   Options: selectable (free bays can be chosen, for booking), inspectable (any
   bay can be clicked, onInspect(slot)), footage (default true), label. */
(function () {
  "use strict";
  const NS = "http://www.w3.org/2000/svg";
  const W = 1100, H = 720, BW = 104, BH = 44;
  const PAINT = ["#F4F5F6", "#C7CDD2", "#59636C", "#30363C", "#9B3A33", "#34588A", "#D4CEC2", "#46604F"];
  const AISLES = [333, 686];
  const reduceMotion = () => window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const aisleSide = (x) => {
    const cx = x + BW / 2;
    const a = AISLES.reduce((m, v) => (Math.abs(v - cx) < Math.abs(m - cx) ? v : m));
    return a > cx ? 70 : -70;
  };
  const WORD = { available: "free", occupied: "occupied", reserved: "reserved", maintenance: "closed" };

  function el(name, attrs = {}, parent) {
    const node = document.createElementNS(NS, name);
    for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
    if (parent) parent.appendChild(node);
    return node;
  }

  function defs(svg) {
    const d = el("defs", {}, svg);
    const hatch = el("pattern", { id: "lm-hatch", width: 10, height: 10, patternUnits: "userSpaceOnUse", patternTransform: "rotate(45)" }, d);
    el("rect", { width: 10, height: 10, fill: "#C9D0D6" }, hatch);
    el("rect", { width: 4, height: 10, fill: "#6B7682" }, hatch);
    const glow = el("filter", { id: "lm-glow", x: "-20%", y: "-40%", width: "140%", height: "180%" }, d);
    el("feGaussianBlur", { in: "SourceGraphic", stdDeviation: 3.5, result: "b" }, glow);
    const merge = el("feMerge", {}, glow);
    el("feMergeNode", { in: "b" }, merge);
    el("feMergeNode", { in: "SourceGraphic" }, merge);
  }

  /** A plain daylight plan of the lot, used only when there is no camera picture. */
  function drawPlan(g) {
    el("rect", { x: 0, y: 0, width: W, height: H, fill: "#8C949B" }, g);
    const islands = el("g", { fill: "#D9D2C3", stroke: "#BDB4A2", "stroke-width": 2 }, g);
    el("rect", { x: 48, y: 36, width: 220, height: 50, rx: 25 }, islands);
    el("rect", { x: 400, y: 32, width: 220, height: 54, rx: 27 }, islands);
    el("path", { d: "M778 28 H990 a22 22 0 0 1 22 22 V134 H902 V86 H778 a27 27 0 0 1 0 -58 Z" }, islands);
    el("rect", { x: 55, y: 668, width: 213, height: 60, rx: 28 }, islands);
    el("rect", { x: 402, y: 668, width: 218, height: 60, rx: 28 }, islands);
    el("rect", { x: 755, y: 668, width: 257, height: 60, rx: 28 }, islands);
    el("rect", { x: 402, y: 473, width: 219, height: 45, fill: "#D6B25C", opacity: 0.8 }, g);
    el("path", { d: "M333 60 V250 M333 470 V650 M686 60 V250 M686 470 V650", stroke: "#F1F3F4", "stroke-width": 3, "stroke-dasharray": "18 16", opacity: 0.8 }, g);
  }

  function carShape(g, x, y, idx, cls = "") {
    const paint = PAINT[(idx * 7 + 3) % PAINT.length];
    const body = el("g", { class: `car ${cls}`.trim(), "pointer-events": "none" }, g);
    body.style.setProperty("--dx", `${aisleSide(x)}px`);
    el("rect", { x: x + 9, y: y + 7, width: BW - 18, height: BH - 14, rx: 10, fill: paint, stroke: "rgba(0,0,0,0.3)", "stroke-width": 1.5 }, body);
    el("rect", { x: x + 33, y: y + 11, width: 38, height: BH - 22, rx: 5, fill: "rgba(20,24,28,0.5)" }, body);
    el("rect", { x: x + 40, y: y + 13, width: 24, height: BH - 26, rx: 3, fill: paint, opacity: 0.9 }, body);
    return body;
  }

  class LotMap {
    constructor(container, { selectable = false, onSelect = null, inspectable = false, onInspect = null, footage = true, label = "Lot A map", chips = false } = {}) {
      this.container = container;
      this.selectable = selectable;
      this.onSelect = onSelect;
      this.inspectable = inspectable;
      this.onInspect = onInspect;
      this.bays = new Map();
      this.selected = null;
      this.inspected = null;
      this.highlighted = new Set();
      this.plan = !footage;
      container.classList.add("lot-figure");
      container.innerHTML = "";
      this.svg = el("svg", { viewBox: `0 0 ${W} ${H}`, role: "group", "aria-label": label, preserveAspectRatio: "none" });
      defs(this.svg);
      this.ground = el("g", {}, this.svg);
      this.lines = el("g", {}, this.svg);
      this.bayLayer = el("g", {}, this.svg);
      this.overlay = el("g", {}, this.svg);
      container.appendChild(this.svg);
      if (chips) {
        container.insertAdjacentHTML("beforeend",
          '<div class="lot-chip left"><span class="rec-dot" aria-hidden="true"></span><span class="lm-cam">Lot A overhead camera</span><span class="lm-clock muted"></span></div>' +
          `<div class="lot-chip right">${inspectable ? "Click a bay to trace it into the chip" : selectable ? "Click a green bay to choose it" : "Lot A"}</div>`);
      }
      if (this.plan) drawPlan(this.ground);
      else this.ready = this._attachFootage();
    }

    async _attachFootage() {
      let cam = null;
      try {
        const cams = await PV.api("/api/cameras");
        cam = cams.find((c) => c.type === "lot");
      } catch (_) { /* fall through to the plan */ }
      if (!cam) return this._usePlan();
      this.camera = cam;
      let media;
      if (cam.mode === "demo") {
        media = document.createElement("video");
        Object.assign(media, { muted: true, loop: true, playsInline: true, autoplay: !reduceMotion(), preload: "auto" });
        media.setAttribute("muted", ""); media.setAttribute("playsinline", "");
        media.poster = cam.clean_poster || cam.poster;
        media.src = cam.clean_video || cam.video;
        media.setAttribute("aria-hidden", "true");
        media.addEventListener("error", () => this._usePlan(), { once: true });
        PV.syncVideo(media, cam);
        this.video = media;
        const clock = this.container.querySelector(".lm-clock");
        if (clock) media.addEventListener("timeupdate", () => {
          const t = media.currentTime, m = Math.floor(t / 60), s = t - m * 60;
          clock.textContent = `${m}:${s < 10 ? "0" : ""}${s.toFixed(1)}`;
        });
        if (reduceMotion()) media.addEventListener("loadeddata", () => media.pause(), { once: true });
      } else {
        media = document.createElement("img");
        media.className = "lot-media";
        media.alt = "";
        media.src = cam.stream;
        media.addEventListener("error", () => this._usePlan(), { once: true });
      }
      this.container.insertBefore(media, this.svg);
      this.media = media;
      return cam;
    }

    _usePlan() {
      if (this.plan) return null;
      this.plan = true;
      if (this.media) this.media.remove();
      drawPlan(this.ground);
      for (const b of this.bays.values()) this._paint(b.slot);
      return null;
    }

    render(slots) {
      this.bayLayer.replaceChildren();
      this.lines.replaceChildren();
      this.bays.clear();
      for (const s of slots) {
        const g = el("g", { class: "bay", "data-id": s.id }, this.bayLayer);
        this.bays.set(s.id, { g, slot: s });
        this._paint(s);
        g.addEventListener("click", () => this._choose(s.id));
        g.addEventListener("keydown", (e) => {
          if (e.key === "Enter" || e.key === " ") { e.preventDefault(); this._choose(s.id); }
        });
      }
    }

    update(slots) {
      if (!this.bays.size) return this.render(slots);
      const changed = [];
      for (const s of slots) {
        const b = this.bays.get(s.id);
        if (!b) continue;
        if (b.slot.effective_status !== s.effective_status) {
          const prev = b.slot.effective_status;
          b.slot = s;
          this._paint(s, prev);
          changed.push({ slot: s, prev });
        } else b.slot = s;
      }
      if (this.selected && this.bays.get(this.selected)?.slot.effective_status !== "available") {
        const id = this.selected;
        this.select(null);
        this.onSelect && this.onSelect(null, id);
      }
      return changed;
    }

    _paint(s, prev = null) {
      const { g } = this.bays.get(s.id);
      g.replaceChildren();
      const animate = prev && prev !== s.effective_status && !reduceMotion();
      const { x, y } = s;
      const status = s.effective_status;
      const free = status === "available";
      const sel = this.selected === s.id;
      const insp = this.inspected === s.id;
      const hl = this.highlighted.has(s.id);
      const clickable = (this.selectable && free) || this.inspectable;
      g.classList.toggle("selectable", this.selectable && free);
      g.classList.toggle("inspectable", this.inspectable);
      if (clickable) {
        g.setAttribute("tabindex", "0");
        g.setAttribute("role", "button");
        g.setAttribute("aria-pressed", sel || insp ? "true" : "false");
      } else {
        g.removeAttribute("tabindex");
        g.setAttribute("role", "img");
        g.removeAttribute("aria-pressed");
      }
      g.setAttribute("aria-label", `Bay ${s.bay}, ${WORD[status]}${hl ? ", recommended" : ""}`);

      // hit area, so the whole bay is clickable
      el("rect", { x, y, width: BW, height: BH, fill: "transparent" }, g);

      if (this.plan && status === "occupied") carShape(g, x, y, s.slot_index, animate ? "car-arrive" : "");
      if (this.plan && animate && prev === "occupied") {
        const leaving = carShape(g, x, y, s.slot_index, "car-leave");
        setTimeout(() => leaving.remove(), 1000);
      }
      if (status === "occupied") {
        el("rect", { x: x + 1.5, y: y + 1.5, width: BW - 3, height: BH - 3, rx: 3, fill: "none", stroke: "rgba(255,255,255,0.4)", "stroke-width": 1.2 }, g);
      }
      if (free) {
        el("rect", { class: `bay-fill${animate ? " fill-in" : ""}`, x: x + 3, y: y + 3, width: BW - 6, height: BH - 6, rx: 4,
                     fill: "#2BB673", "fill-opacity": sel ? 0.55 : 0.3, stroke: "#6BE3A8", "stroke-width": 2.5 }, g);
      }
      if (status === "maintenance") {
        el("rect", { x: x + 3, y: y + 3, width: BW - 6, height: BH - 6, rx: 3, fill: "url(#lm-hatch)", opacity: 0.85 }, g);
      }
      if (status === "reserved") {
        el("rect", { x: x + 3, y: y + 3, width: BW - 6, height: BH - 6, rx: 4, fill: "rgba(242,179,61,0.28)", stroke: "#F2B33D", "stroke-width": 3, "stroke-dasharray": "9 5" }, g);
      }
      if (hl && free && !sel) {
        el("rect", { x: x + 1, y: y + 1, width: BW - 2, height: BH - 2, rx: 5, fill: "none", stroke: "#F2B33D", "stroke-width": 4, filter: "url(#lm-glow)" }, g);
      }
      el("rect", { class: "bay-outline", x: x + 1, y: y + 1, width: BW - 2, height: BH - 2, rx: 5, fill: "none",
                   stroke: sel ? "#FFFFFF" : "transparent", "stroke-width": 4 }, g);
      if (insp) {
        const c = 11, o = 5;
        el("path", {
          d: `M${x - o} ${y - o + c} V${y - o} H${x - o + c} M${x + BW + o - c} ${y - o} H${x + BW + o} V${y - o + c} ` +
             `M${x + BW + o} ${y + BH + o - c} V${y + BH + o} H${x + BW + o - c} M${x - o + c} ${y + BH + o} H${x - o} V${y + BH + o - c}`,
          fill: "none", stroke: "#FFFFFF", "stroke-width": 3.5, "stroke-linecap": "round",
        }, g);
      }
      if (animate) {
        const ping = el("rect", { class: "bay-ping", x: x + 1, y: y + 1, width: BW - 2, height: BH - 2, rx: 5, fill: "none",
                                  stroke: free ? "#6BE3A8" : status === "reserved" ? "#F2B33D" : "#FFFFFF", "stroke-width": 3 }, g);
        setTimeout(() => ping.remove(), 1500);
      }
      if (status !== "occupied" || insp) {
        const label = status === "reserved" ? `R ${s.bay}` : String(s.bay);
        const w = 12 + label.length * 9;
        el("rect", { x: x + 6, y: y + 6, width: w, height: 20, rx: 4, fill: insp ? "#FFFFFF" : "rgba(13,22,17,0.72)" }, g);
        const t = el("text", {
          x: x + 6 + w / 2, y: y + 21, "text-anchor": "middle", "font-size": 14, "font-weight": 650,
          fill: insp ? "#16202A" : free ? "#BDF5D8" : status === "reserved" ? "#FBD98E" : "#E3E8ED", "pointer-events": "none",
        }, g);
        t.textContent = label;
      }
    }

    _choose(id) {
      const b = this.bays.get(id);
      if (!b) return;
      if (this.inspectable) {
        this.inspect(id);
        this.onInspect && this.onInspect(b.slot);
        return;
      }
      if (b.slot.effective_status !== "available") return;
      this.select(id);
      this.onSelect && this.onSelect(b.slot);
    }

    select(id) {
      const prev = this.selected;
      this.selected = id;
      if (prev && this.bays.get(prev)) this._paint(this.bays.get(prev).slot);
      if (id && this.bays.get(id)) this._paint(this.bays.get(id).slot);
    }

    inspect(id) {
      const prev = this.inspected;
      this.inspected = id;
      if (prev && this.bays.get(prev)) this._paint(this.bays.get(prev).slot);
      if (id && this.bays.get(id)) this._paint(this.bays.get(id).slot);
    }

    highlight(ids) {
      const old = this.highlighted;
      this.highlighted = new Set(ids);
      for (const id of new Set([...old, ...ids])) {
        const b = this.bays.get(id);
        if (b) this._paint(b.slot);
      }
    }

    /** The chip's end-of-frame sweep: visit the bays in order, one gold flash each. */
    sweep(duration = 1500) {
      if (reduceMotion() || !this.bays.size) return;
      const list = [...this.bays.values()].sort((a, b) => a.slot.slot_index - b.slot.slot_index);
      list.forEach((b, i) => {
        setTimeout(() => {
          const { x, y } = b.slot;
          const r = el("rect", { class: "bay-sweep", x: x + 1, y: y + 1, width: BW - 2, height: BH - 2, rx: 5, fill: "none", stroke: "#F2B33D", "stroke-width": 3, "pointer-events": "none" }, this.overlay);
          setTimeout(() => r.remove(), 950);
        }, (i / list.length) * duration);
      });
    }

    drawRoute(route) {
      [...this.overlay.querySelectorAll(".route")].forEach((n) => n.remove());
      if (!route) return;
      const grp = el("g", { class: "route" }, this.overlay);
      el("path", { d: route.svg_path, fill: "none", stroke: "rgba(22,32,42,0.45)", "stroke-width": 12, "stroke-linecap": "round", "stroke-linejoin": "round" }, grp);
      const path = el("path", {
        d: route.svg_path, fill: "none", stroke: "#F2B33D", "stroke-width": 7,
        "stroke-linecap": "round", "stroke-linejoin": "round", class: "route-line",
      }, grp);
      const len = path.getTotalLength();
      path.style.setProperty("--len", len);
      path.setAttribute("stroke-dasharray", len);
      el("path", { d: route.svg_path, fill: "none", stroke: "#16202A", "stroke-width": 2, "stroke-dasharray": "2 10", "stroke-linecap": "round" }, grp);
      const end = route.waypoints[route.waypoints.length - 1];
      el("circle", { cx: end.x, cy: end.y, r: 11, fill: "#F2B33D", stroke: "#16202A", "stroke-width": 3 }, grp);
      const car = el("g", { class: "route-car" }, grp);
      el("rect", { x: -15, y: -9, width: 30, height: 18, rx: 6, fill: "#1F5FBF", stroke: "#fff", "stroke-width": 2.5 }, car);
      el("rect", { x: 2, y: -5.5, width: 8, height: 11, rx: 2, fill: "#0E1720", opacity: 0.7 }, car);
      el("circle", { cx: 14, cy: -5, r: 2, fill: "#FFF4D0" }, car);
      el("circle", { cx: 14, cy: 5, r: 2, fill: "#FFF4D0" }, car);
      if (reduceMotion()) {
        car.setAttribute("transform", `translate(${end.x} ${end.y})`);
      } else {
        const mo = el("animateMotion", { dur: "2.4s", begin: "indefinite", fill: "freeze", rotate: "auto", path: route.svg_path,
                                         keyPoints: "0;1", keyTimes: "0;1", calcMode: "spline", keySplines: "0.45 0 0.25 1" }, car);
        mo.beginElement();
      }
    }
  }

  window.LotMap = LotMap;
})();
