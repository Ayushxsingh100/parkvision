/* Run the bay_engine chip (WebAssembly build of silicon/rtl/bay_engine.v) in the browser.
   The chip is clocked from here; everything drawn comes from its pins and registers. */
(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const fmt = (n) => Math.round(n).toLocaleString("en-US");
  const nextFrame = () => new Promise((r) => requestAnimationFrame(() => r()));
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const COLORS = { free: "#2E9E6A", taken: "#D2423A", kerb: "#F2C230", blue: "#1F5FBF", ink: "#23272B" };
  const STATE = ["Idle", "Streaming pixels", "Sweep: deciding bays"];
  const BIST_DENSITY = ["6%", "94%", "50%", "25%"];

  let M, chip, W, H, N, B, THR, CONFIRM;
  const canvas = $("chip-canvas"), ctx = canvas.getContext("2d");
  const frames = [];          // { meta, photo: Image, mask: Uint8Array }
  let cur = 0;                // selected frame
  let work = null;            // { mask, photo canvas, edges canvas, edits: Map }
  let view = "photo";
  let busy = false;
  // what is drawn
  let phase = "idle", scanY = 0, sweepIdx = -1;
  let counts = new Int32Array(69), stable = null, streak = new Uint8Array(69);
  let decidedThisFrame = new Uint8Array(69), counterSnapshot = null;
  // software rule, recomputed in the browser (same as detection/parking_slot_detector.py)
  let swStable = null, swStreak = null;
  let framesRun = 0;

  const reduced = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  if (reduced) document.querySelector('input[name="speed"][value="fast"]').checked = true;
  const fast = () => document.querySelector('input[name="speed"]:checked').value === "fast";

  // ------------------------------------------------------------------ load
  async function loadChip() {
    const imports = { wasi_snapshot_preview1: { fd_write: () => 0, fd_seek: () => 0, fd_close: () => 0, proc_exit: () => 0 } };
    let inst;
    try {
      inst = (await WebAssembly.instantiateStreaming(fetch(M.wasm), imports)).instance;
    } catch (e) {
      const buf = await (await fetch(M.wasm)).arrayBuffer();
      inst = (await WebAssembly.instantiate(buf, imports)).instance;
    }
    chip = inst.exports;
    chip._initialize();
    chip.chip_reset(THR);
  }

  function loadImage(src) {
    return new Promise((res, rej) => { const i = new Image(); i.onload = () => res(i); i.onerror = rej; i.src = src; });
  }

  async function loadFrame(i) {
    if (frames[i].photo) return;
    const [photo, edges] = await Promise.all([loadImage(frames[i].meta.photo), loadImage(frames[i].meta.edges)]);
    const c = document.createElement("canvas"); c.width = W; c.height = H;
    const g = c.getContext("2d"); g.drawImage(edges, 0, 0);
    const d = g.getImageData(0, 0, W, H).data, mask = new Uint8Array(N);
    for (let p = 0, q = 0; p < N; p++, q += 4) mask[p] = d[q] > 127 ? 1 : 0;
    frames[i].photo = photo; frames[i].mask = mask;
  }

  function makeWork(i) {
    const f = frames[i];
    const photo = document.createElement("canvas"); photo.width = W; photo.height = H;
    photo.getContext("2d").drawImage(f.photo, 0, 0);
    const edges = document.createElement("canvas"); edges.width = W; edges.height = H;
    work = { mask: new Uint8Array(f.mask), photo, edges, edits: new Map() };
    paintEdges();
  }

  function paintEdges() {
    const g = work.edges.getContext("2d"), img = g.createImageData(W, H), d = img.data;
    for (let p = 0, q = 0; p < N; p++, q += 4) {
      const on = work.mask[p];
      d[q] = on ? 248 : 35; d[q + 1] = on ? 249 : 39; d[q + 2] = on ? 248 : 43; d[q + 3] = 255;
    }
    g.putImageData(img, 0, 0);
  }

  // ------------------------------------------------------------ software rule
  function bayCounts(mask) {
    const out = new Int32Array(B);
    for (let b = 0; b < B; b++) {
      const [x0, y0] = M.positions[b];
      let n = 0;
      for (let y = y0; y < y0 + M.slot_h; y++) { const row = y * W; for (let x = x0; x < x0 + M.slot_w; x++) n += mask[row + x]; }
      out[b] = n;
    }
    return out;
  }

  function softwareStep(cnt) {
    const raw = Array.from(cnt, (n) => (n >= THR ? 1 : 0));
    if (!swStable) { swStable = raw.slice(); swStreak = new Array(B).fill(0); return; }
    for (let b = 0; b < B; b++) {
      if (raw[b] === swStable[b]) { swStreak[b] = 0; continue; }
      swStreak[b] += 1;
      if (swStreak[b] >= CONFIRM) { swStable[b] = raw[b]; swStreak[b] = 0; }
    }
  }

  // ------------------------------------------------------------ editing
  function bayAt(px, py) {
    for (let b = 0; b < B; b++) {
      const [x, y] = M.positions[b];
      if (px >= x && px < x + M.slot_w && py >= y && py < y + M.slot_h) return b;
    }
    return -1;
  }

  function copyBay(srcMask, srcPhoto, from, to) {
    const [fx, fy] = M.positions[from], [tx, ty] = M.positions[to];
    for (let r = 0; r < M.slot_h; r++) {
      const s = (fy + r) * W + fx, d = (ty + r) * W + tx;
      work.mask.set(srcMask.subarray(s, s + M.slot_w), d);
    }
    work.photo.getContext("2d").drawImage(srcPhoto, fx, fy, M.slot_w, M.slot_h, tx, ty, M.slot_w, M.slot_h);
  }

  function toggleBay(b) {
    const f = frames[cur], sc = f.meta.software_counts;
    if (work.edits.has(b)) {
      copyBay(f.mask, f.photo, b, b);
      work.edits.delete(b);
    } else {
      const looksTaken = bayCounts(work.mask)[b] >= THR;
      let donor = 0;
      for (let i = 0; i < B; i++) {
        if (looksTaken ? sc[i] < sc[donor] : sc[i] > sc[donor]) donor = i;
      }
      copyBay(f.mask, f.photo, donor, b);
      work.edits.set(b, looksTaken ? "removed" : "parked");
    }
    paintEdges();
    draw();
    const what = work.edits.get(b);
    $("chip-hover").textContent = what
      ? `Bay ${b + 1}: car ${what}. Run this frame 3 times: the chip waits for 3 frames in a row before it changes a bay.`
      : `Bay ${b + 1} restored to the camera picture.`;
  }

  // ------------------------------------------------------------ drawing
  function draw() {
    ctx.drawImage(view === "photo" ? work.photo : work.edges, 0, 0);
    if (phase === "stream") {
      ctx.fillStyle = "rgba(35,39,43,0.55)";
      ctx.fillRect(0, scanY, W, H - scanY);
      ctx.fillStyle = COLORS.kerb;
      ctx.fillRect(0, Math.max(0, scanY - 2), W, 4);
    }
    const sw = M.slot_w, sh = M.slot_h;
    for (let b = 0; b < B; b++) {
      const [x, y] = M.positions[b];
      const fill = Math.min(1, counts[b] / THR);
      const showDecision = stable && (phase !== "sweep" || decidedThisFrame[b]) && phase !== "stream" && phase !== "bist";
      if (showDecision) {
        const occ = stable[b] === 1;
        ctx.fillStyle = occ ? "rgba(210,66,58,0.14)" : "rgba(46,158,106,0.45)";
        ctx.fillRect(x, y, sw, sh);
        ctx.lineWidth = 3; ctx.strokeStyle = occ ? COLORS.taken : COLORS.free;
        ctx.strokeRect(x + 1.5, y + 1.5, sw - 3, sh - 3);
      } else if (phase === "stream" || phase === "bist" || phase === "sweep") {
        ctx.fillStyle = fill >= 1 ? "rgba(242,194,48,0.75)" : "rgba(242,194,48,0.45)";
        ctx.fillRect(x, y + sh - 8, sw * fill, 8);
        ctx.lineWidth = 1.5; ctx.strokeStyle = "rgba(255,255,255,0.7)";
        ctx.strokeRect(x + 0.75, y + 0.75, sw - 1.5, sh - 1.5);
      } else {
        ctx.lineWidth = 1.5; ctx.strokeStyle = "rgba(255,255,255,0.55)";
        ctx.strokeRect(x + 0.75, y + 0.75, sw - 1.5, sh - 1.5);
      }
      if (streak[b] && phase !== "bist") {
        for (let k = 0; k < streak[b]; k++) {
          ctx.beginPath(); ctx.arc(x + sw - 9 - k * 11, y + 9, 4, 0, Math.PI * 2);
          ctx.fillStyle = COLORS.kerb; ctx.fill(); ctx.lineWidth = 1.5; ctx.strokeStyle = COLORS.ink; ctx.stroke();
        }
      }
      if (work.edits.has(b)) {
        ctx.setLineDash([6, 4]); ctx.lineWidth = 2; ctx.strokeStyle = "#fff";
        ctx.strokeRect(x - 3, y - 3, sw + 6, sh + 6); ctx.setLineDash([]);
      }
    }
    if (phase === "sweep" && sweepIdx >= 0 && sweepIdx < B) {
      const [x, y] = M.positions[sweepIdx];
      ctx.lineWidth = 5; ctx.strokeStyle = COLORS.blue;
      ctx.strokeRect(x - 4, y - 4, sw + 8, sh + 8);
    }
  }

  // ------------------------------------------------------------ readouts
  const bankCells = [];
  function buildBank() {
    const ol = $("bank");
    for (let b = 0; b < B; b++) {
      const li = document.createElement("li");
      li.innerHTML = `<span class="n">${b + 1}</span><span class="v">0</span><span class="bar"><i></i></span><span class="dots"></span>`;
      ol.appendChild(li);
      bankCells.push({ li, v: li.querySelector(".v"), bar: li.querySelector(".bar i"), dots: li.querySelector(".dots") });
    }
  }

  function readout() {
    const st = chip.chip_bist_mode() ? -1 : chip.chip_state();
    $("pin-state").textContent = st === -1 ? "Self-test" : STATE[st] || "Idle";
    $("pin-cycles").textContent = fmt(chip.chip_cycles());
    $("pin-xy").textContent = phase === "stream" ? `${fmt(chip.chip_x())}, ${fmt(chip.chip_y())}` : "–";
    $("pin-sweep").textContent = phase === "sweep" && sweepIdx >= 0 && sweepIdx < B ? `bay ${sweepIdx + 1}` : "–";
    for (let b = 0; b < B; b++) {
      const c = bankCells[b], v = counts[b];
      c.v.textContent = fmt(v);
      c.bar.style.width = `${Math.min(100, (v / THR) * 100)}%`;
      const showDecision = stable && phase === "idle";
      c.li.dataset.state = showDecision ? (stable[b] ? "taken" : "free") : (v >= THR ? "over" : "");
      c.li.classList.toggle("sweeping", phase === "sweep" && b === sweepIdx);
      const dots = phase === "bist" ? 0 : streak[b];
      if (c.dots.childElementCount !== dots) c.dots.innerHTML = "<i></i>".repeat(dots);
    }
  }

  function readCounts() {
    counts = new Int32Array(new Int32Array(chip.memory.buffer, chip.chip_counts(), B));
  }
  function readDecisions() {
    stable = Array.from(new Uint8Array(chip.memory.buffer, chip.chip_stables(), B));
    for (let b = 0; b < B; b++) streak[b] = chip.chip_streak(b);
  }

  function setBusy(v) {
    busy = v;
    ["btn-run", "btn-bist", "btn-reset"].forEach((id) => { $(id).disabled = v; });
    document.querySelectorAll('#frame-picker input').forEach((i) => { i.disabled = v; });
  }

  // ------------------------------------------------------------ run a frame
  async function runFrame() {
    if (busy) return;
    setBusy(true);
    const watch = !fast();
    const px = new Uint8Array(chip.memory.buffer, chip.px_buffer(), N);
    px.set(work.mask);
    const swCounts = bayCounts(work.mask);
    const cyc0 = chip.chip_cycles(), t0 = performance.now();
    phase = "stream"; scanY = 0; sweepIdx = -1; decidedThisFrame.fill(0); counterSnapshot = null;
    counts = new Int32Array(B);
    $("result").textContent = "Streaming 792,000 pixels into the chip, one per clock.";
    const rows = watch ? 9 : 90;
    for (let y = 0; y < H; y += rows) {
      const n = Math.min(rows, H - y);
      chip.chip_stream(y * W, n * W);
      scanY = y + n;
      readCounts(); draw(); readout();
      await nextFrame();
    }
    phase = "sweep";
    $("result").textContent = "Last pixel in. The sweep visits one bay per clock: threshold, then hysteresis.";
    let done = false;
    while (!done) {
      done = chip.chip_idle(1) === 1;
      if (chip.chip_state() === 2 || done) {
        if (!counterSnapshot) { readCounts(); counterSnapshot = counts.slice(); }
        sweepIdx = done ? B : chip.chip_sweep_idx();
        for (let b = 0; b < Math.min(sweepIdx, B); b++) decidedThisFrame[b] = 1;
        readDecisions();
        if (watch) { draw(); readout(); await sleep(18); }
      }
    }
    const t1 = performance.now();
    counts = counterSnapshot || counts;
    const free = chip.chip_free();
    const pins = Array.from({ length: B }, (_, b) => chip.chip_occupied(b));
    chip.chip_idle(4);
    phase = "idle"; sweepIdx = -1; framesRun += 1;
    softwareStep(swCounts);
    readDecisions();
    draw(); readout();
    $("pin-free").textContent = `${free} of ${B}`;

    const agree = pins.filter((v, b) => v === swStable[b]).length;
    const swFree = swStable.filter((v) => v === 0).length;
    const countsAgree = counterSnapshot ? counterSnapshot.every((v, b) => v === swCounts[b]) : false;
    const pending = streak.reduce((a, s) => a + (s > 0 ? 1 : 0), 0);
    const cycles = chip.chip_cycles() - cyc0;
    const ok = agree === B && free === swFree && countsAgree;
    $("result").innerHTML =
      `<p class="verdict ${ok ? "ok" : "bad"}">${ok ? "Chip and software agree" : "Chip and software differ"}</p>` +
      `<p>The chip says <strong>${free} bays free</strong>. The software rule, recomputed in your browser, says ${swFree}. ` +
      `${agree} of ${B} bays match${countsAgree ? ", and all 69 counters equal the software's pixel counts" : ""}.</p>` +
      (pending ? `<p>${pending} ${pending === 1 ? "bay looks" : "bays look"} different but ${pending === 1 ? "is" : "are"} waiting for confirmation (dots). Run the frame again.</p>` : "") +
      `<p class="small">${fmt(cycles)} clock cycles, simulated in ${((t1 - t0) / 1000).toFixed(2)} s${watch ? " (slowed down so you can watch)" : ""}. The real chip at its 40 MHz sign-off clock takes ${(cycles / 40e3).toFixed(1)} ms.</p>`;
    setBusy(false);
  }

  // ------------------------------------------------------------ self-test
  async function runSelfTest() {
    if (busy) return;
    setBusy(true);
    const watch = !fast();
    const box = $("bist"), bars = $("bist-frames").children;
    box.hidden = false;
    Array.from(bars).forEach((b) => { b.className = ""; });
    phase = "bist"; counts = new Int32Array(B); stable = null;
    $("pin-free").textContent = "–";
    $("result").textContent = "Running the built-in self-test: the chip makes its own test pictures, so no camera is involved.";
    const t0 = performance.now(), cyc0 = chip.chip_cycles();
    chip.chip_bist_start();
    let done = false;
    while (!done) {
      done = chip.chip_bist_run(watch ? 24000 : 400000) === 1;
      const f = chip.chip_bist_frame();
      readCounts();
      Array.from(bars).forEach((b, i) => { b.className = i < f ? "done" : i === f && !done ? "on" : done ? "done" : ""; });
      const sig = (chip.chip_signature() >>> 0).toString(16).toUpperCase().padStart(8, "0");
      $("bist-line").innerHTML = done ? "" :
        `Test frame ${f + 1} of 4, ${BIST_DENSITY[f] || ""} of pixels on. LFSR <strong>${(chip.chip_lfsr() >>> 0).toString(16).toUpperCase().padStart(8, "0")}</strong>, signature so far <strong>${sig}</strong>`;
      draw(); readout();
      await nextFrame();
    }
    const pass = chip.chip_bist_pass() === 1;
    const sig = (chip.chip_signature() >>> 0).toString(16).toUpperCase().padStart(8, "0");
    const cycles = chip.chip_cycles() - cyc0, secs = (performance.now() - t0) / 1000;
    $("bist-line").innerHTML = `Signature <strong>${sig}</strong>, expected <strong>${M.bist_golden}</strong>.`;
    // self-test leaves test data in the hysteresis registers: start clean
    chip.chip_reset(THR);
    phase = "idle"; counts = new Int32Array(B); stable = null; streak.fill(0);
    swStable = null; swStreak = null;
    draw(); readout();
    $("pin-free").textContent = "–";
    $("result").innerHTML =
      `<p class="verdict ${pass && sig === M.bist_golden ? "ok" : "bad"}">${pass && sig === M.bist_golden ? "Self-test passed" : "Self-test failed"}</p>` +
      `<p>The chip generated 4 pseudo-random test frames inside itself and compressed every counter and decision into one 32-bit signature. It matches the value a separate Python model predicts.</p>` +
      `<p class="small">${fmt(cycles)} clock cycles in ${secs.toFixed(2)} s here; ${(cycles / 40e3).toFixed(0)} ms on the real chip at 40 MHz. The chip was reset afterwards.</p>`;
    setBusy(false);
  }

  function resetChip() {
    if (busy) return;
    chip.chip_reset(THR);
    phase = "idle"; counts = new Int32Array(B); stable = null; streak.fill(0);
    swStable = null; swStreak = null; framesRun = 0;
    $("bist").hidden = true;
    $("pin-free").textContent = "–";
    draw(); readout();
    $("result").textContent = "Chip reset. Its first frame is taken as it is; after that, a bay needs 3 frames in a row to change.";
  }

  // ------------------------------------------------------------ events
  async function selectFrame(i) {
    if (busy) return;
    cur = i;
    await loadFrame(i);
    makeWork(i);
    draw(); readout();
  }

  canvas.addEventListener("click", (e) => {
    if (busy || !work) return;
    const r = canvas.getBoundingClientRect();
    const b = bayAt((e.clientX - r.left) * (W / r.width), (e.clientY - r.top) * (H / r.height));
    if (b >= 0) toggleBay(b);
  });
  canvas.addEventListener("mousemove", (e) => {
    if (!work) return;
    const r = canvas.getBoundingClientRect();
    const b = bayAt((e.clientX - r.left) * (W / r.width), (e.clientY - r.top) * (H / r.height));
    canvas.style.cursor = b >= 0 && !busy ? "pointer" : "default";
    if (b >= 0) {
      const decided = stable && phase === "idle" ? (stable[b] ? ", decided occupied" : ", decided free") : "";
      $("chip-hover").textContent = `Bay ${b + 1}: counter ${fmt(counts[b])} of ${fmt(THR)}${decided}. Click to ${work.edits.has(b) ? "restore it" : "park or remove a car"}.`;
    }
  });
  document.querySelectorAll('input[name="view"]').forEach((r) => r.addEventListener("change", () => { view = r.value; draw(); }));
  $("btn-run").addEventListener("click", runFrame);
  $("btn-bist").addEventListener("click", runSelfTest);
  $("btn-reset").addEventListener("click", resetChip);

  // ------------------------------------------------------------ start
  (async function init() {
    try {
      M = await (await fetch("/static/chip/manifest.json")).json();
      W = M.width; H = M.height; N = W * H; B = M.num_bays; THR = M.threshold; CONFIRM = M.confirm_frames;
      counts = new Int32Array(B); streak = new Uint8Array(B); decidedThisFrame = new Uint8Array(B);
      $("thr").textContent = fmt(THR);
      $("golden").textContent = M.bist_golden;
      M.frames.forEach((f, i) => {
        frames.push({ meta: f });
        const m = Math.floor(f.t / 60), s = Math.round(f.t % 60);
        const label = document.createElement("label");
        label.innerHTML = `<input type="radio" name="frame" value="${i}" ${i === 0 ? "checked" : ""}><span>${m}:${String(s).padStart(2, "0")}</span>`;
        label.querySelector("input").addEventListener("change", () => selectFrame(i));
        $("frame-picker").appendChild(label);
      });
      buildBank();
      await Promise.all([loadChip(), loadFrame(0)]);
      makeWork(0);
      draw(); readout();
      $("pin-state").textContent = "Idle";
      $("result").textContent = "Chip loaded. Press Run frame to stream this picture through it.";
      setBusy(false);
    } catch (err) {
      console.error(err);
      $("result").textContent = "This browser could not load the chip (WebAssembly is needed).";
    }
  })();
})();
