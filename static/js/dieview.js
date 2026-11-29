/* DieView: the bay_engine layout render with its flip-flops lit up in place.
   static/chip/flops.json lists all 1,255 scan flip-flops in scan-chain order,
   each as [x, y, register, bay] with x and y as fractions of the 530.98 um die
   (made by silicon/render/flop_positions.py from the signed-off DEF and netlist).

   Overlays:
     sweep  - the 13 counter flops of each bay flash as the end-of-frame sweep visits it
     chain  - the scan chain in its real order, with test data shifting through
     bist   - the 32 LFSR flops of the self-test pattern generator
   plus one selected bay: its 16 flops (13 counter, 2 streak, 1 stable), boxed. */
(function () {
  "use strict";
  const DIE_UM = 530.98;
  const reduceMotion = () => window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  class DieView {
    constructor(box, { flopsUrl = "/static/chip/flops.json", closeup = null, signature = 0x1077179d } = {}) {
      this.box = box;
      this.canvas = box.querySelector("canvas");
      this.ctx = this.canvas.getContext("2d");
      this.show = { sweep: true, chain: true, bist: true };
      this.sel = null;
      this.closeup = closeup;                // [x0, y0, x1, y1] in um, drawn as a dashed box
      this.lfsr = signature >>> 0;
      this.lfsrT = 0;
      this.reduce = reduceMotion();
      this.visible = true;
      this.ready = fetch(flopsUrl).then((r) => r.json()).then((f) => this._load(f));
      if ("IntersectionObserver" in window) {
        new IntersectionObserver((es) => { this.visible = es[0].isIntersecting; if (this.visible) this._kick(); }, { rootMargin: "100px" }).observe(box);
      }
      window.addEventListener("resize", () => this._kick());
    }

    _load(f) {
      this.flops = f;
      this.glow = new Float32Array(f.length);
      this.counters = Array.from({ length: 69 }, () => []);
      this.own = Array.from({ length: 69 }, () => []);
      this.lfsrIdx = [];
      f.forEach((p, i) => {
        const [, , kind, bay] = p;
        if (kind === "cnt" && bay >= 0 && bay < 69) { this.counters[bay].push(i); this.own[bay].push(i); }
        else if ((kind === "streak" || kind === "stable") && bay >= 0 && bay < 69) this.own[bay].push(i);
        else if (kind === "lfsr") this.lfsrIdx.push(i);
      });
      this._kick();
      return this;
    }

    set(name, on) { this.show[name] = !!on; this._kick(); }
    select(bay) { this.sel = bay; this._kick(); }

    /** Where on the die a bay's own flip-flops sit, in micrometres. */
    bayInfo(bay) {
      if (!this.own || !this.own[bay] || !this.own[bay].length) return null;
      const xs = this.own[bay].map((i) => this.flops[i][0] * DIE_UM);
      const ys = this.own[bay].map((i) => (1 - this.flops[i][1]) * DIE_UM);
      const mean = (a) => a.reduce((s, v) => s + v, 0) / a.length;
      return {
        flops: this.own[bay].length,
        x: Math.round(mean(xs)), y: Math.round(mean(ys)),
        w: Math.round(Math.max(...xs) - Math.min(...xs)), h: Math.round(Math.max(...ys) - Math.min(...ys)),
      };
    }

    /** One end-of-frame sweep: bay 1 to 69, each bay's counter flops flash in turn. */
    sweep(duration = 1500) {
      if (!this.glow) return;
      if (this.reduce) { this.counters.flat().forEach((i) => (this.glow[i] = 0.6)); this._kick(); return; }
      this.sweepT0 = performance.now();
      this.sweepDur = duration;
      this.sweepLast = -1;
      this._kick();
    }

    _kick() {
      if (this.raf || !this.flops) return;
      this.raf = requestAnimationFrame((t) => this._frame(t));
    }

    _frame(now) {
      this.raf = null;
      if (!this.visible) return;
      const c = this.canvas, dpr = Math.min(2, window.devicePixelRatio || 1);
      const w = Math.round(c.clientWidth * dpr), h = Math.round(c.clientHeight * dpr);
      if (!w || !h) return;
      if (c.width !== w || c.height !== h) { c.width = w; c.height = h; }
      const ctx = this.ctx, f = this.flops, n = f.length, sc = dpr;
      ctx.setTransform(1, 0, 0, 1, 0, 0);
      ctx.clearRect(0, 0, w, h);
      ctx.globalCompositeOperation = "source-over";
      let busy = false;

      if (this.closeup) {
        const [x0, y0, x1, y1] = this.closeup;
        ctx.setLineDash([4 * sc, 4 * sc]); ctx.lineWidth = sc; ctx.strokeStyle = "rgba(255,255,255,.7)";
        ctx.strokeRect((x0 / DIE_UM) * w, (1 - y1 / DIE_UM) * h, ((x1 - x0) / DIE_UM) * w, ((y1 - y0) / DIE_UM) * h);
        ctx.setLineDash([]);
      }

      // advance the sweep
      if (this.sweepT0 != null) {
        const p = (now - this.sweepT0) / this.sweepDur;
        const bay = Math.min(68, Math.floor(p * 69));
        for (let b = this.sweepLast + 1; b <= bay; b++) this.counters[b].forEach((i) => (this.glow[i] = 1));
        this.sweepLast = bay;
        if (p >= 1) this.sweepT0 = null;
        busy = true;
      }

      if (this.show.chain) {
        ctx.beginPath();
        for (let i = 0; i < n; i++) { const x = f[i][0] * w, y = f[i][1] * h; if (i) ctx.lineTo(x, y); else ctx.moveTo(x, y); }
        ctx.lineWidth = 0.7 * sc; ctx.strokeStyle = "rgba(190,225,255,.2)"; ctx.stroke();
        const head = this.reduce ? n - 1 : Math.floor((now / 1000) * 220) % n, len = 140;
        ctx.globalCompositeOperation = "lighter";
        for (let j = 1; j < len; j++) {
          const i1 = head - j + 1, i0 = head - j;
          if (i0 < 0) break;
          const a = 1 - j / len;
          ctx.beginPath(); ctx.moveTo(f[i0][0] * w, f[i0][1] * h); ctx.lineTo(f[i1][0] * w, f[i1][1] * h);
          ctx.lineWidth = (0.8 + 1.8 * a) * sc; ctx.strokeStyle = `rgba(170,215,255,${(0.8 * a).toFixed(3)})`; ctx.stroke();
        }
        const hx = f[head][0] * w, hy = f[head][1] * h, r = 14 * sc;
        const g = ctx.createRadialGradient(hx, hy, 0, hx, hy, r);
        g.addColorStop(0, "rgba(230,245,255,.95)"); g.addColorStop(1, "rgba(170,215,255,0)");
        ctx.fillStyle = g; ctx.fillRect(hx - r, hy - r, 2 * r, 2 * r);
        ctx.globalCompositeOperation = "source-over";
        busy = busy || !this.reduce;
      }

      if (this.show.bist && this.lfsrIdx.length) {
        if (!this.reduce && now - this.lfsrT > 110) {
          this.lfsrT = now;
          const lsb = this.lfsr & 1;
          this.lfsr >>>= 1;
          if (lsb) this.lfsr = (this.lfsr ^ 0x80200003) >>> 0;
        }
        ctx.globalCompositeOperation = "lighter";
        this.lfsrIdx.forEach((i, k) => {
          const on = (this.lfsr >>> (k % 32)) & 1, x = f[i][0] * w, y = f[i][1] * h;
          ctx.fillStyle = on ? "rgba(255,255,255,.95)" : "rgba(170,215,255,.3)";
          ctx.fillRect(x - 2 * sc, y - 2 * sc, 4 * sc, 4 * sc);
          if (on) { ctx.fillStyle = "rgba(170,215,255,.25)"; ctx.fillRect(x - 5 * sc, y - 5 * sc, 10 * sc, 10 * sc); }
        });
        ctx.globalCompositeOperation = "source-over";
        busy = busy || !this.reduce;
      }

      if (this.show.sweep) {
        ctx.globalCompositeOperation = "lighter";
        const decay = this.reduce ? 1 : 0.955;
        for (let i = 0; i < n; i++) {
          const gl = this.glow[i];
          if (gl < 0.02) continue;
          const x = f[i][0] * w, y = f[i][1] * h, r = (3 + 9 * gl) * sc;
          const g = ctx.createRadialGradient(x, y, 0, x, y, r);
          g.addColorStop(0, `rgba(255,218,140,${(0.95 * gl).toFixed(3)})`);
          g.addColorStop(0.35, `rgba(242,179,61,${(0.55 * gl).toFixed(3)})`);
          g.addColorStop(1, "rgba(242,179,61,0)");
          ctx.fillStyle = g; ctx.fillRect(x - r, y - r, 2 * r, 2 * r);
          this.glow[i] = gl * decay;
          if (!this.reduce) busy = true;
        }
        ctx.globalCompositeOperation = "source-over";
      }

      if (this.sel != null && this.own[this.sel] && this.own[this.sel].length) {
        let x0 = 1e9, y0 = 1e9, x1 = -1e9, y1 = -1e9;
        const pulse = this.reduce ? 1 : 0.65 + 0.35 * Math.sin(now / 260);
        this.own[this.sel].forEach((i) => {
          const x = f[i][0] * w, y = f[i][1] * h;
          x0 = Math.min(x0, x); y0 = Math.min(y0, y); x1 = Math.max(x1, x); y1 = Math.max(y1, y);
          ctx.beginPath(); ctx.arc(x, y, 4.5 * sc, 0, Math.PI * 2);
          ctx.lineWidth = 1.5 * sc; ctx.strokeStyle = `rgba(255,255,255,${(0.95 * pulse).toFixed(3)})`; ctx.stroke();
          ctx.fillStyle = "#FFFFFF"; ctx.fillRect(x - 1.3 * sc, y - 1.3 * sc, 2.6 * sc, 2.6 * sc);
        });
        const pad = 10 * sc;
        ctx.lineWidth = sc; ctx.strokeStyle = "rgba(255,255,255,.85)";
        ctx.strokeRect(x0 - pad, y0 - pad, x1 - x0 + 2 * pad, y1 - y0 + 2 * pad);
        const label = `Bay ${this.sel + 1} counter`;
        ctx.font = `600 ${Math.round(13 * sc)}px "Instrument Sans", system-ui, sans-serif`;
        const tw = ctx.measureText(label).width + 14 * sc;
        const lx = Math.min(w - tw - 4 * sc, Math.max(4 * sc, x0 - pad));
        const ly = y0 - pad - 24 * sc < 4 * sc ? y1 + pad + 4 * sc : y0 - pad - 24 * sc;
        ctx.fillStyle = "rgba(255,255,255,.96)"; ctx.fillRect(lx, ly, tw, 20 * sc);
        ctx.fillStyle = "#16202A"; ctx.textBaseline = "middle"; ctx.fillText(label, lx + 7 * sc, ly + 10.5 * sc);
        busy = busy || !this.reduce;
      }

      if (busy) this.raf = requestAnimationFrame((t) => this._frame(t));
    }
  }

  window.DieView = DieView;
})();
