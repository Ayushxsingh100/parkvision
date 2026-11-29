"""
Summarise the final place-and-route run into silicon/results/layout.json.

    python -m silicon.signoff.layout_report <orfs_results_dir> <orfs_logs_dir>

Run silicon/signoff/signoff.py first: corner timing comes from results/signoff.json.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SIL = os.path.dirname(HERE)
PDK = os.path.join(os.getenv("PDK_ROOT", "/opt/eda-mg/share/pdk"), "sky130A")
PHYSICAL = ("fill_", "tapvpwrvgnd", "decap")


def main():
    results, logs = map(os.path.abspath, sys.argv[1:3])
    so = json.load(open(os.path.join(SIL, "results", "signoff.json")))
    deff = open(os.path.join(results, "6_final.def")).read()
    units = int(re.search(r"UNITS DISTANCE MICRONS (\d+)", deff).group(1))
    x0, y0, x1, y1 = map(int, re.search(r"DIEAREA \( (-?\d+) (-?\d+) \) \( (-?\d+) (-?\d+) \)", deff).groups())
    die = [round((x1 - x0) / units, 2), round((y1 - y0) / units, 2)]
    rep = open(os.path.join(logs, "6_report.log")).read()
    area, util = re.findall(r"Design area (\d+) u\^2 (\d+)% utilization", rep)[-1]
    v = open(os.path.join(results, "6_final.v")).read()
    cells = re.findall(r"^\s*(sky130_fd_sc_hd__\w+)\s+\S+\s*\(", v, re.M)
    logic = [c for c in cells if not any(p in c for p in PHYSICAL)]
    scan = [c for c in logic if re.search(r"__sdf", c)]
    route = open(os.path.join(logs, "5_2_TritonRoute.log")).read()
    ant_log = os.path.normpath(os.path.join(logs, "..", "..", "..", "..", "reports", "sky130hd", "bay_engine",
                                            os.path.basename(logs), "antenna.log"))
    antenna = int(re.findall(r"Number of nets violated: (\d+)", open(ant_log).read())[-1]) if os.path.exists(ant_log) else None
    drc = int(re.findall(r"Number of violations = (\d+)", route)[-1])
    period = float(re.search(r"-period\s+([\d.]+)", open(os.path.join(results, "6_final.sdc")).read()).group(1))
    # clock skew at the typical corner
    tcl = os.path.join(SIL, "build", "signoff", "skew.tcl")
    os.makedirs(os.path.dirname(tcl), exist_ok=True)
    open(tcl, "w").write(f"""read_liberty {PDK}/libs.ref/sky130_fd_sc_hd/lib/sky130_fd_sc_hd__tt_025C_1v80.lib
read_verilog {results}/6_final.v
link_design bay_engine
read_sdc {results}/6_final.sdc
read_spef {results}/6_final.spef
set_propagated_clock [all_clocks]
report_clock_skew
exit
""")
    out = subprocess.run(["/opt/eda-or/bin/sta", "-no_splash", "-exit", tcl], capture_output=True, text=True).stdout
    skew = re.findall(r"^\s+[\d.]+\s+[\d.]+\s+([\d.]+)\s*$", out, re.M)
    t = so["timing"]
    std = ["ss_100C_1v60", "tt_025C_1v80", "ff_n40C_1v95", "ff_100C_1v95"]
    layout = {
        "flow": "OpenROAD-flow-scripts: floorplan, placement, clock tree, global + detailed routing, "
                "parasitic extraction; sign-off with OpenSTA (5 corners), Magic DRC (full deck), Magic + Netgen LVS",
        "tools": {"openroad": "2.0-3175-gf12e2f474", "orfs_commit": "552bc27de3105d12b1d93755675cdb1445d08626",
                  "yosys": "0.33", "klayout": "0.30.14", "magic": "8.3.464", "netgen": "1.5.272",
                  "pdk": "open_pdks sky130A 1.0.471"},
        "technology": "SkyWater SKY130, sky130_fd_sc_hd",
        "clock_period_ns": period,
        "clock_mhz": round(1e3 / period, 1),
        "optimised_at_corner": "ss_100C_1v60",
        "die_um": die,
        "die_area_mm2": round(die[0] * die[1] / 1e6, 4),
        "placed_cell_area_um2": int(area),
        "core_utilization_pct": int(util),
        "standard_cells_logic": len(logic),
        "scan_flip_flops": len(scan),
        "setup": {"worst_slack_ns": t["ss_100C_1v60"]["setup_worst_slack_ns"],
                  "violations_standard_corners": sum(1 for c in std if t[c]["setup_worst_slack_ns"] < 0)},
        "hold": {"worst_slack_ns": min(t[c]["hold_worst_slack_ns"] for c in t),
                 "violations": sum(1 for c in t if t[c]["hold_worst_slack_ns"] < 0)},
        "estimated_fmax_mhz": t["ss_100C_1v60"]["fmax_mhz"],
        "fmax_typical_mhz": t["tt_025C_1v80"]["fmax_mhz"],
        "clock_skew_ns": float(skew[0]) if skew else None,
        "power_mw": {"total": t["tt_025C_1v80"]["power_mw"],
                     "note": f"typical corner, OpenSTA default switching activity at {round(1e3 / period)} MHz"},
        "routing_drc_violations": drc,
        "antenna_violations": antenna,
        "not_done": "no I/O pads or padframe (a core block); power uses default switching activity, not a workload",
    }
    json.dump(layout, open(os.path.join(SIL, "results", "layout.json"), "w"), indent=2)
    print(json.dumps(layout, indent=1))


if __name__ == "__main__":
    main()
