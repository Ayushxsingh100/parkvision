"""
The bay_engine chip in the browser.

    python -m silicon.web_chip --build    # Verilog -> C++ (Yosys CXXRTL) -> WebAssembly (clang)
    python -m silicon.web_chip --frames   # demo frames + edge masks + software reference
    python -m silicon.web_chip --check    # run the .wasm in Node on every video frame vs software

Output goes to static/chip/, which the /chip page loads. The browser build uses a
second, independent simulator (CXXRTL) of the same RTL; --check confirms it
agrees with the Python detector bit for bit.

Needs: Yosys with CXXRTL headers, clang with the wasm32-wasi target and wasi
libc/libc++ (Ubuntu: wasi-libc libc++-18-dev-wasm32 libc++abi-18-dev-wasm32
libclang-rt-18-dev-wasm32), and Node for --check.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
OUT = os.path.join(ROOT, "static", "chip")
BUILD = os.path.join(HERE, "build", "wasm")
API = os.path.join(HERE, "chipsim", "bay_engine_web.cpp")
DEMO_FRAMES = [0, 180, 360, 660]          # spread across the Lot A video


def _first(*cands):
    for c in cands:
        if c and (shutil.which(c) or os.path.exists(c)):
            return shutil.which(c) or c
    return None


def _cxxrtl_include(yosys: str) -> str:
    prefix = os.path.dirname(os.path.dirname(os.path.realpath(yosys)))
    for sub, header in (("share/yosys/include/backends/cxxrtl/runtime", "cxxrtl/cxxrtl.h"),
                        ("share/yosys/include", "backends/cxxrtl/cxxrtl.h")):   # Yosys >= 0.36 / older
        p = os.path.join(prefix, sub)
        if os.path.exists(os.path.join(p, header)):
            return p
    raise SystemExit("CXXRTL runtime headers not found next to " + yosys)


def build() -> str:
    yosys = _first(os.getenv("YOSYS"), "/opt/eda-ys/bin/yosys", "yosys")
    clang = _first(os.getenv("WASM_CXX"), "clang++-18", "clang++")
    cc = _first(os.getenv("WASM_CC"), "clang-18", "clang")
    if not (yosys and clang and cc):
        raise SystemExit("needs yosys and clang")
    os.makedirs(BUILD, exist_ok=True)
    os.makedirs(OUT, exist_ok=True)
    gen = os.path.join(BUILD, "bay_engine_cxxrtl.cpp")
    subprocess.run([yosys, "-q", "-p",
                    f"read_verilog -I{HERE}/gen/lot_a {HERE}/rtl/bay_engine.v; "
                    f"hierarchy -top bay_engine; write_cxxrtl -O6 {gen}"], check=True)
    stubs_c = os.path.join(BUILD, "stubs.c")
    with open(stubs_c, "w") as f:   # libc++ references these; the chip code never throws
        f.write("#include <stdlib.h>\n"
                "void* __cxa_allocate_exception(unsigned long n){ (void)n; abort(); }\n"
                "void __cxa_throw(void* a, void* b, void (*c)(void*)){ (void)a;(void)b;(void)c; abort(); }\n")
    stubs_o = os.path.join(BUILD, "stubs.o")
    subprocess.run([cc, "--target=wasm32-wasi", "-O2", "-c", stubs_c, "-o", stubs_o], check=True)
    names = re.findall(r"^EXPORT [\w*]+\s+(\w+)\(", open(API).read(), re.M)
    out = os.path.join(OUT, "bay_engine.wasm")
    subprocess.run([clang, "--target=wasm32-wasi", "-O3", "-std=c++17", "-fno-exceptions",
                    "-fvisibility=hidden", "-mexec-model=reactor", "-I", _cxxrtl_include(yosys),
                    "-I", BUILD, API, stubs_o, "-lc++abi", "-Wl,--strip-all",
                    *[f"-Wl,--export={n}" for n in names], "-o", out], check=True)
    print(f"built {os.path.relpath(out, ROOT)} ({os.path.getsize(out) // 1024} KB, {len(names)} exports)")
    return out


def frames() -> None:
    import cv2
    sys.path.insert(0, ROOT)
    from detection.parking_slot_detector import ParkingSlotDetector, load_slot_config
    from silicon.model import load_geometry

    slots = os.path.join(ROOT, "config", "parking_slots.json")
    cfg = load_slot_config(slots)
    det = ParkingSlotDetector(slots)
    geo = load_geometry(slots)
    hdr = open(os.path.join(HERE, "gen", "lot_a", "bay_map.vh")).read()
    golden = re.search(r"BIST_GOLDEN\s*=\s*32'h([0-9A-Fa-f]+)", hdr).group(1).upper()
    os.makedirs(os.path.join(OUT, "frames"), exist_ok=True)
    cap = cv2.VideoCapture(os.path.join(ROOT, "videos", "parking_lot.mp4"))
    fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
    items, idx = [], 0
    want = set(DEMO_FRAMES)
    while want:
        ok, frame = cap.read()
        if not ok:
            break
        if idx in want:
            mask = det.preprocess(frame)
            raw, counts = det.raw_statuses(frame)
            name = f"f{idx:04d}"
            cv2.imwrite(os.path.join(OUT, "frames", name + ".jpg"), frame, [cv2.IMWRITE_JPEG_QUALITY, 72])
            cv2.imwrite(os.path.join(OUT, "frames", name + "-edges.png"), (mask > 0).astype("uint8") * 255,
                        [cv2.IMWRITE_PNG_BILEVEL, 1, cv2.IMWRITE_PNG_COMPRESSION, 9])
            items.append({"id": name, "video_frame": idx, "t": round(idx / fps, 2),
                          "photo": f"/static/chip/frames/{name}.jpg",
                          "edges": f"/static/chip/frames/{name}-edges.png",
                          "software_counts": counts,
                          "software_raw": "".join("1" if s == "filled" else "0" for s in raw)})
            want.discard(idx)
        idx += 1
    cap.release()
    manifest = {
        "width": geo.width, "height": geo.height, "num_bays": geo.num_bays,
        "slot_w": cfg["slot_width"], "slot_h": cfg["slot_height"], "positions": cfg["positions"],
        "threshold": det.threshold, "confirm_frames": det.confirm_frames,
        "bist_golden": golden, "frames": items,
        "wasm": "/static/chip/bay_engine.wasm",
    }
    with open(os.path.join(OUT, "manifest.json"), "w") as f:
        json.dump(manifest, f, separators=(",", ":"))
    sizes = sum(os.path.getsize(os.path.join(OUT, "frames", n)) for n in os.listdir(os.path.join(OUT, "frames")))
    print(f"wrote {len(items)} frames ({sizes // 1024} KB) and static/chip/manifest.json")


def check() -> int:
    script = os.path.join(HERE, "tests", "wasm_check.mjs")
    masks = os.path.join(HERE, "build", "masks.bin")
    soft = os.path.join(HERE, "build", "software.json")
    if not os.path.exists(masks):
        raise SystemExit("run silicon/export_masks.py first (make verify)")
    return subprocess.run(["node", script, os.path.join(OUT, "bay_engine.wasm"), masks, soft]).returncode


if __name__ == "__main__":
    args = set(sys.argv[1:]) or {"--build", "--frames"}
    if "--build" in args:
        build()
    if "--frames" in args:
        frames()
    if "--check" in args:
        raise SystemExit(check())
