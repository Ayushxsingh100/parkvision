// Run the browser build of the chip (WebAssembly) on every video frame and
// compare with the Python detector. Usage: node wasm_check.mjs chip.wasm masks.bin software.json
import fs from 'fs';
const [wasmPath, masksPath, softPath] = process.argv.slice(2);
const wasi = { fd_write: () => 0, fd_seek: () => 0, fd_close: () => 0 };
const { instance } = await WebAssembly.instantiate(fs.readFileSync(wasmPath), { wasi_snapshot_preview1: wasi });
const c = instance.exports; c._initialize();
const N = c.num_pixels(), B = c.num_bays();
const masks = fs.readFileSync(masksPath);
const soft = JSON.parse(fs.readFileSync(softPath));
const frames = soft.frames, n = Math.min(frames.length, Math.floor(masks.length / (N / 8)));
c.chip_reset(soft.threshold);
c.chip_bist_start(); while (!c.chip_bist_run(100000)) {}
const sig = (c.chip_signature() >>> 0).toString(16).toUpperCase().padStart(8, '0');
const bistPass = c.chip_bist_pass() === 1;
console.log(`self-test ${bistPass ? 'pass' : 'FAIL'}, signature ${sig}`);
c.chip_reset(soft.threshold);
let mism = 0; const t0 = performance.now();
for (let f = 0; f < n; f++) {
  const px = new Uint8Array(c.memory.buffer, c.px_buffer(), N), base = f * N / 8;
  for (let p = 0; p < N; p++) px[p] = (masks[base + (p >> 3)] >> (7 - (p & 7))) & 1;
  c.chip_stream(0, N);
  if (!c.chip_idle(200)) { console.log(`frame ${f}: chip never finished`); process.exit(1); }
  for (let b = 0; b < B; b++) mism += String(c.chip_occupied(b)) !== frames[f].occupied[b];
  mism += c.chip_free() !== frames[f].free;
  c.chip_idle(4);
}
const s = (performance.now() - t0) / 1000;
console.log(`${n} frames, ${n * B} bay checks, ${mism} mismatches, ${(s / n).toFixed(3)} s/frame`);
process.exit(mism || !bistPass ? 1 : 0);
