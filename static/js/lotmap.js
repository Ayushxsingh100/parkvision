/* LotMap: a top-down drawing of Lot A, built from the same bay calibration the
   camera uses (config/parking_slots.json, 1100 x 720 px). Occupied bays show a
   parked car, free bays glow green, reserved bays carry a kerb-yellow outline. */
(function () {
  "use strict";
  const NS = "http://www.w3.org/2000/svg";
  const W = 1100, H = 720, BW = 104, BH = 44;
  const PAINT = ["#E9ECEE", "#B9C0C6", "#55606A", "#2F353B", "#8E2F2A", "#2E4F7A", "#C9C3B6", "#3E5A4A"];

  function el(name, attrs = {}, parent) {
    const node = document.createElementNS(NS, name);
    for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
    if (parent) parent.appendChild(node);
    return node;
  }

  function drawGround(svg) {
    const defs = el("defs", {}, svg);
    const hatch = el("pattern", { id: "hatch-y", width: 12, height: 12, patternUnits: "userSpaceOnUse", patternTransform: "rotate(45)" }, defs);
    el("rect", { width: 12, height: 12, fill: "#3A3F44" }, hatch);
    el("rect", { width: 5, height: 12, fill: "#C9A227" }, hatch);
    const hatchG = el("pattern", { id: "hatch-g", width: 10, height: 10, patternUnits: "userSpaceOnUse", patternTransform: "rotate(45)" }, defs);
    el("rect", { width: 10, height: 10, fill: "#4A5157" }, hatchG);
    el("rect", { width: 4, height: 10, fill: "#7C858C" }, hatchG);

    el("rect", { x: 0, y: 0, width: W, height: H, fill: "#2B3035" }, svg);
    const islands = el("g", { fill: "#BFC3BE", stroke: "#9EA39E", "stroke-width": 2 }, svg);
    el("rect", { x: 48, y: 36, width: 220, height: 50, rx: 25 }, islands);
    el("rect", { x: 400, y: 32, width: 220, height: 54, rx: 27 }, islands);
    el("path", { d: "M778 28 H990 a22 22 0 0 1 22 22 V134 H902 V86 H778 a27 27 0 0 1 0 -58 Z" }, islands);
    el("rect", { x: 55, y: 668, width: 213, height: 60, rx: 28 }, islands);
    el("rect", { x: 402, y: 668, width: 218, height: 60, rx: 28 }, islands);
    el("rect", { x: 755, y: 668, width: 257, height: 60, rx: 28 }, islands);

    // Hatched loading zone (middle block, row 9)
    el("rect", { x: 402, y: 473, width: 219, height: 45, fill: "url(#hatch-y)", opacity: 0.85 }, svg);
    const lz = el("text", { x: 511, y: 501, "text-anchor": "middle", fill: "#F2C230", "font-size": 15, "font-weight": 800 }, svg);
    lz.textContent = "LOADING";

    // Aisle markings
    const aisles = el("g", { fill: "#8C949A", "font-size": 16, "font-weight": 800, "text-anchor": "middle" }, svg);
    [[333, "AISLE 1"], [686, "AISLE 2"]].forEach(([x, label]) => {
      const t = el("text", { x, y: 360, transform: `rotate(-90 ${x} 360)`, "letter-spacing": 6 }, aisles);
      t.textContent = label;
    });
    // centre dashes
    el("path", { d: "M333 60 V250 M333 470 V650 M686 60 V250 M686 470 V650", stroke: "#575F66", "stroke-width": 3, "stroke-dasharray": "18 16" }, svg);

    // Entrance
    const gate = el("g", {}, svg);
    el("path", { d: "M333 712 l-14 -2 l14 -26 l14 26 z", fill: "#F2C230" }, gate);
    const gin = el("text", { x: 316, y: 707, fill: "#F2C230", "font-size": 13, "font-weight": 800, "text-anchor": "end" }, gate);
    gin.textContent = "ENTRY";
  }

  function carShape(g, x, y, idx) {
    const paint = PAINT[(idx * 7 + 3) % PAINT.length];
    const body = el("g", { class: "car", "pointer-events": "none" }, g);
    el("rect", { x: x + 9, y: y + 7, width: BW - 18, height: BH - 14, rx: 10, fill: paint, stroke: "rgba(0,0,0,0.35)", "stroke-width": 1.5 }, body);
    // windscreens + roof
    el("rect", { x: x + 33, y: y + 11, width: 38, height: BH - 22, rx: 5, fill: "rgba(20,24,28,0.55)" }, body);
    el("rect", { x: x + 40, y: y + 13, width: 24, height: BH - 26, rx: 3, fill: paint, opacity: 0.9 }, body);
  }

  class LotMap {
    constructor(container, { selectable = false, onSelect = null, label = "Lot A map" } = {}) {
      this.container = container;
      this.selectable = selectable;
      this.onSelect = onSelect;
      this.bays = new Map();
      this.svg = el("svg", { viewBox: `0 0 ${W} ${H}`, role: "group", "aria-label": label });
      drawGround(this.svg);
      this.bayLayer = el("g", {}, this.svg);
      this.overlay = el("g", {}, this.svg);
      container.innerHTML = "";
      container.appendChild(this.svg);
      this.selected = null;
      this.highlighted = new Set();
    }

    render(slots) {
      const lines = el("g", { stroke: "#E6E8E9", "stroke-width": 2.2, opacity: 0.85 });
      this.bayLayer.replaceChildren(lines);
      this.bays.clear();
      for (const s of slots) {
        const g = el("g", { class: "bay", "data-id": s.id }, this.bayLayer);
        const { x, y } = s;
        el("line", { x1: x, y1: y + 1, x2: x + BW, y2: y + 1 }, lines);
        el("line", { x1: x, y1: y + BH + 2, x2: x + BW, y2: y + BH + 2 }, lines);
        this.bays.set(s.id, { g, slot: s });
        this._paint(s);
        if (this.selectable) {
          g.addEventListener("click", () => this._choose(s.id));
          g.addEventListener("keydown", (e) => {
            if (e.key === "Enter" || e.key === " ") { e.preventDefault(); this._choose(s.id); }
          });
        }
      }
    }

    update(slots) {
      if (!this.bays.size) return this.render(slots);
      for (const s of slots) {
        const b = this.bays.get(s.id);
        if (!b) continue;
        if (b.slot.effective_status !== s.effective_status) { b.slot = s; this._paint(s); }
      }
      if (this.selected && this.bays.get(this.selected)?.slot.effective_status !== "available") {
        const id = this.selected;
        this.select(null);
        this.onSelect && this.onSelect(null, id);
      }
    }

    _paint(s) {
      const { g } = this.bays.get(s.id);
      g.replaceChildren();
      const { x, y } = s;
      const status = s.effective_status;
      const free = status === "available";
      const sel = this.selected === s.id;
      const hl = this.highlighted.has(s.id);
      g.classList.toggle("selectable", this.selectable && free);
      if (this.selectable && free) {
        g.setAttribute("tabindex", "0");
        g.setAttribute("role", "button");
        g.setAttribute("aria-pressed", sel ? "true" : "false");
      } else {
        g.removeAttribute("tabindex");
        g.setAttribute("role", "img");
        g.removeAttribute("aria-pressed");
      }
      const word = { available: "free", occupied: "occupied", reserved: "reserved", maintenance: "closed" }[status];
      g.setAttribute("aria-label", `Bay ${s.bay}, ${word}${hl ? ", recommended" : ""}`);

      if (status === "occupied") carShape(g, x, y, s.slot_index);
      if (free) el("rect", { class: "bay-fill", x: x + 4, y: y + 5, width: BW - 8, height: BH - 7, rx: 3, fill: "#2E9E6A", "fill-opacity": sel ? 1 : 0.62 }, g);
      if (status === "maintenance") el("rect", { x: x + 4, y: y + 5, width: BW - 8, height: BH - 7, fill: "url(#hatch-g)" }, g);
      if (status === "reserved") {
        el("rect", { x: x + 5, y: y + 6, width: BW - 10, height: BH - 9, rx: 3, fill: "rgba(242,194,48,0.18)", stroke: "#F2C230", "stroke-width": 3, "stroke-dasharray": "8 5" }, g);
      }
      if (hl && free && !sel) {
        el("rect", { x: x + 2, y: y + 3, width: BW - 4, height: BH - 3, rx: 4, fill: "none", stroke: "#F2C230", "stroke-width": 4 }, g);
      }
      el("rect", { class: "bay-outline", x: x + 2, y: y + 3, width: BW - 4, height: BH - 3, rx: 4, fill: "none", stroke: sel ? "#fff" : "transparent", "stroke-width": 4 }, g);

      if (status !== "occupied") {
        const num = el("text", {
          x: x + BW / 2, y: y + 30, "text-anchor": "middle", "font-size": 18, "font-weight": 800,
          fill: free ? "#fff" : status === "reserved" ? "#F2C230" : "rgba(255,255,255,0.8)",
          "pointer-events": "none",
        }, g);
        num.textContent = status === "reserved" ? `R ${s.bay}` : s.bay;
      }
    }

    _choose(id) {
      const b = this.bays.get(id);
      if (!b || b.slot.effective_status !== "available") return;
      this.select(id);
      this.onSelect && this.onSelect(b.slot);
    }

    select(id) {
      const prev = this.selected;
      this.selected = id;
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

    drawRoute(route) {
      this.overlay.replaceChildren();
      if (!route) return;
      const path = el("path", {
        d: route.svg_path, fill: "none", stroke: "#F2C230", "stroke-width": 7,
        "stroke-linecap": "round", "stroke-linejoin": "round", class: "route-line",
      }, this.overlay);
      const len = path.getTotalLength();
      path.style.setProperty("--len", len);
      path.setAttribute("stroke-dasharray", len);
      el("path", { d: route.svg_path, fill: "none", stroke: "#23272B", "stroke-width": 2, "stroke-dasharray": "2 10", "stroke-linecap": "round" }, this.overlay);
      const end = route.waypoints[route.waypoints.length - 1];
      el("circle", { cx: end.x, cy: end.y, r: 11, fill: "#F2C230", stroke: "#23272B", "stroke-width": 3 }, this.overlay);
    }
  }

  window.LotMap = LotMap;
})();
