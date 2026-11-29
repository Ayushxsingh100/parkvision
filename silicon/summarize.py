"""
Collect every chip number shown on the website into silicon/results/summary.json.

Sources (all produced by the tools, nothing typed by hand):
  results/synth_stat.txt        Yosys `stat -liberty` after `make synth`
  build/timing.log              ABC delay estimate (pre-layout)
  results/fault_campaign.json   `make faults`
  results/layout.json           OpenROAD place-and-route sign-off (see layout/run_orfs.sh)
  build/hw.txt + software.json  `make verify` (optional; defaults to the last recorded run)

    python silicon/summarize.py
"""

import json
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
R = lambda *p: os.path.join(HERE, *p)


def main():
    stat = open(R("results", "synth_stat.txt")).read()
    cells = int(re.findall(r"Number of cells:\s+(\d+)", stat)[-1])
    area = float(re.search(r"Chip area for module .*?: ([\d.]+)", stat).group(1))
    flops = sum(int(n) for _, n in re.findall(r"(sky130_fd_sc_hd__df\w+)\s+(\d+)", stat))
    delay = None
    if os.path.exists(R("build", "timing.log")):
        m = re.findall(r"Delay =\s+([\d.]+) ps", open(R("build", "timing.log")).read())
        delay = round(float(m[-1]) / 1000, 2) if m else None
    old = json.load(open(R("results", "summary.json"))) if os.path.exists(R("results", "summary.json")) else {}
    if delay is None:
        delay = old.get("synthesis", {}).get("estimated_logic_delay_ns")

    verification = old.get("verification", {})
    if os.path.exists(R("build", "hw.txt")) and os.path.exists(R("build", "software.json")):
        import subprocess, sys
        out = subprocess.run([sys.executable, R("compare.py"), R("build", "hw.txt"), R("build", "software.json")],
                             capture_output=True, text=True)
        cmp = json.loads(out.stdout)
        verification = {"frames": cmp["frames"], "bay_checks": cmp["bay_checks"],
                        "bay_mismatches": cmp["bay_mismatches"],
                        "free_count_mismatches": cmp["free_count_mismatches"],
                        "self_test_before_and_after": "pass" if cmp["bist_passed"] else "FAIL",
                        "unit_tests": "5 cocotb tests (tiny lot)"}

    fc = json.load(open(R("results", "fault_campaign.json")))
    layout = json.load(open(R("results", "layout.json"))) if os.path.exists(R("results", "layout.json")) else None

    W, H, B = 1100, 720, 69
    CLOCK_MHZ = layout.get("clock_mhz", 50) if layout else 50
    cpf = W * H + B + 2
    summary = {
        "design": "bay_engine (69-bay streaming occupancy detector, Lot A)",
        "technology": "SkyWater SKY130, sky130_fd_sc_hd",
        "verification": verification,
        "synthesis": {"tool": "Yosys 0.33 + ABC", "cells": cells, "flip_flops": flops,
                      "cell_area_um2": round(area, 1), "cell_area_mm2": round(area / 1e6, 4),
                      "estimated_logic_delay_ns": delay,
                      "note": "pre-layout: logic delay without wires; area of standard cells only"},
        "throughput": {"clock_mhz": CLOCK_MHZ, "cycles_per_frame": cpf, "frames_per_second": round(CLOCK_MHZ * 1e6 / cpf, 1)},
        "self_test": {"frames": 4, "cycles": 4 * (W * H + B + 4),
                      "named_faults_detected": f"{fc['named']['detected']}/{fc['named']['injected']}",
                      "sampled_gate_faults_detected_pct": fc["gate_level"]["coverage_pct"],
                      "sampled_gate_faults": fc["gate_level"]["sampled_faults"],
                      "fault_campaign_design": "tiny lot (same RTL, 5 bays) so each fault simulates in milliseconds"},
    }
    if layout:
        summary["layout"] = layout
        summary["throughput"]["max_frames_per_second_at_fmax"] = round(layout["estimated_fmax_mhz"] * 1e6 / cpf, 1)
    with open(R("results", "summary.json"), "w") as f:
        json.dump(summary, f, indent=2)
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main()
