"""
Sign-off checks for the routed bay_engine.

    python -m silicon.signoff.signoff <orfs_results_dir> [--skip-drc] [--skip-lvs]

  * Static timing (OpenSTA) at five SKY130 corners with the extracted parasitics:
    setup, hold, max slew, max capacitance.
  * Magic DRC, full rule deck (drc(full)) on the final GDS.
  * KLayout DRC with SkyWater's manufacturing deck (sky130A_mr.drc), as a second opinion
    (needs a KLayout build with Ruby; recorded as skipped otherwise).
  * LVS: Magic extracts the transistor netlist from the GDS, Netgen compares it
    with the gate-level netlist plus the cell library's transistor models.

Needs: OpenROAD/OpenSTA, Magic, Netgen, KLayout and the sky130A PDK (open_pdks).
Set PDK_ROOT if the PDK is not under /opt/eda-mg/share/pdk.
Writes silicon/results/signoff.json.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SIL = os.path.dirname(HERE)
PDK = os.path.join(os.getenv("PDK_ROOT", "/opt/eda-mg/share/pdk"), "sky130A")
LIB = os.path.join(PDK, "libs.ref", "sky130_fd_sc_hd", "lib")
CORNERS = [  # name, role
    ("ss_100C_1v60", "slow process, hot, low voltage (standard worst-case setup corner)"),
    ("tt_025C_1v80", "typical"),
    ("ff_n40C_1v95", "fast process, cold, high voltage (standard worst-case hold corner)"),
    ("ff_100C_1v95", "fast process, hot, high voltage"),
    ("ss_n40C_1v60", "slow process, cold, low voltage (temperature inversion; extra corner)"),
]


def tool(name, *fallbacks):
    for c in (name, *fallbacks):
        if shutil.which(c) or os.path.exists(c):
            return shutil.which(c) or c
    raise SystemExit(f"{name} not found")


def run(cmd, cwd, log, timeout=7200):
    with open(os.path.join(cwd, log), "w") as f:
        subprocess.run(cmd, cwd=cwd, stdout=f, stderr=subprocess.STDOUT, timeout=timeout, check=False)
    return open(os.path.join(cwd, log)).read()


def sta(results, work):
    sta_bin = tool("sta", "/opt/eda-or/bin/sta")
    out = {}
    for corner, role in CORNERS:
        tcl = os.path.join(work, f"sta_{corner}.tcl")
        with open(tcl, "w") as f:
            f.write(f"""read_liberty {LIB}/sky130_fd_sc_hd__{corner}.lib
read_verilog {results}/6_final.v
link_design bay_engine
read_sdc {results}/6_final.sdc
read_spef {results}/6_final.spef
set_propagated_clock [all_clocks]
puts "RES [sta::worst_slack_cmd max] [sta::total_negative_slack_cmd max] [sta::worst_slack_cmd min] [sta::total_negative_slack_cmd min] [sta::max_slew_violation_count] [sta::max_capacitance_violation_count]"
report_power
exit
""")
        log = run([sta_bin, "-no_splash", "-exit", tcl], work, f"sta_{corner}.log", 1800)
        r = re.search(r"^RES (\S+) (\S+) (\S+) (\S+) (\d+) (\d+)", log, re.M)
        p = re.search(r"^Total\s+\S+\s+\S+\s+\S+\s+(\S+)", log, re.M)
        ws, tns, wh, tnh = (float(x) * 1e9 for x in r.groups()[:4])
        period = float(re.search(r"-period\s+([\d.]+)", open(f"{results}/6_final.sdc").read()).group(1))
        out[corner] = {
            "role": role,
            "setup_worst_slack_ns": round(ws, 3), "setup_tns_ns": round(tns, 3),
            "hold_worst_slack_ns": round(wh, 3), "hold_tns_ns": round(tnh, 3),
            "max_slew_violations": int(r.group(5)), "max_cap_violations": int(r.group(6)),
            "power_mw": round(float(p.group(1)) * 1e3, 2) if p else None,
            "fmax_mhz": round(1e3 / (period - ws), 1),
        }
    return out


def magic_drc(gds, work):
    magic = tool("magic", "/opt/eda-mg/bin/magic")
    tcl = os.path.join(work, "drc.tcl")
    with open(tcl, "w") as f:
        f.write("""gds read [lindex $argv end]
load bay_engine
select top cell
drc euclidean on
drc style drc(full)
drc check
drc catchup
set total 0
set f [open "magic_drc.txt" w]
foreach {why boxes} [drc listall why] { puts $f "[llength $boxes]\\t$why"; incr total [llength $boxes] }
close $f
puts "DRC_TOTAL $total"
quit -noprompt
""")
    log = run([magic, "-dnull", "-noconsole", "-rcfile", f"{PDK}/libs.tech/magic/sky130A.magicrc", tcl, gds],
              work, "magic_drc.log")
    total = int(re.search(r"DRC_TOTAL (\d+)", log).group(1))
    rules = [l.split("\t", 1)[1].strip() for l in open(os.path.join(work, "magic_drc.txt")) if l.strip()]
    return {"violations": total, "rules_violated": rules, "deck": "Magic sky130A drc(full)"}


def klayout_drc(gds, work):
    kl = tool("klayout", "/opt/eda-kl/bin/klayout")
    deck = f"{PDK}/libs.tech/klayout/drc/sky130A_mr.drc"
    report = os.path.join(work, "klayout_drc.lyrdb")
    run([kl, "-b", "-r", deck, "-rd", f"input={gds}", "-rd", "top_cell=bay_engine", "-rd", f"report={report}",
         "-rd", "feol=true", "-rd", "beol=true", "-rd", "offgrid=true", "-rd", "seal=false", "-rd", "floating_met=false"],
        work, "klayout_drc.log")
    if not os.path.exists(report):
        log = open(os.path.join(work, "klayout_drc.log")).read()
        why = ("this KLayout build has no Ruby interpreter, which the SkyWater DRC deck needs"
               if "no interpreter" in log else "KLayout produced no report")
        return {"skipped": why, "violations": None, "deck": "KLayout sky130A_mr.drc"}
    txt = open(report).read()
    items = len(re.findall(r"<item>", txt))
    cats = {}
    for m in re.finditer(r"<item>.*?<category>'?([^<']+)'?</category>", txt, re.S):
        cats[m.group(1)] = cats.get(m.group(1), 0) + 1
    return {"violations": items, "by_rule": cats, "deck": "KLayout sky130A_mr.drc (FEOL, BEOL, off-grid)"}


def lvs(results, gds, work):
    openroad = tool("openroad", "/opt/eda-or/bin/openroad")
    magic = tool("magic", "/opt/eda-mg/bin/magic")
    netgen = tool("netgen", "/opt/eda-mg/bin/netgen")
    # Powered netlist. Cells added by the optimiser after the power grid was built have no power-pin
    # connections in the 2022 database; they connect to the rails by abutment, so connect them here.
    pv = os.path.join(work, "pv.tcl")
    with open(pv, "w") as f:
        f.write(f"""read_db {results}/6_1_fill.odb
set block [ord::get_db_block]
set vdd [$block findNet VDD]
set vss [$block findNet VSS]
foreach inst [$block getInsts] {{
  foreach it [$inst getITerms] {{
    set p [[$it getMTerm] getName]
    if {{[$it getNet] ne "NULL"}} continue
    if {{$p eq "VPWR" || $p eq "VPB"}} {{ odb::dbITerm_connect $it $vdd }}
    if {{$p eq "VGND" || $p eq "VNB"}} {{ odb::dbITerm_connect $it $vss }}
  }}
}}
write_verilog -include_pwr_gnd powered.v
exit
""")
    run([openroad, "-no_splash", "-exit", pv], work, "powered_netlist.log")
    ext = os.path.join(work, "ext.tcl")
    with open(ext, "w") as f:
        f.write("""gds read [lindex $argv end]
load bay_engine
select top cell
extract do local
extract no capacitance
extract no coupling
extract no resistance
extract no adjust
extract unique
extract all
ext2spice lvs
ext2spice -o layout.spice
quit -noprompt
""")
    run([magic, "-dnull", "-noconsole", "-rcfile", f"{PDK}/libs.tech/magic/sky130A.magicrc", ext, gds], work, "extract.log")
    tcl = os.path.join(work, "lvs.tcl")
    with open(tcl, "w") as f:
        f.write(f"""set c1 [readnet spice layout.spice]
set c2 [readnet spice {PDK}/libs.ref/sky130_fd_sc_hd/spice/sky130_fd_sc_hd.spice]
readnet verilog powered.v $c2
lvs "$c1 bay_engine" "$c2 bay_engine" {PDK}/libs.tech/netgen/sky130A_setup.tcl lvs_report.txt
""")
    log = run([netgen, "-batch", "source", tcl], work, "lvs.log")
    dev = re.findall(r"Circuit 1 contains (\d+) devices, Circuit 2 contains (\d+) devices", log)[-1]
    net = re.findall(r"Circuit 1 contains (\d+) nets,\s+Circuit 2 contains (\d+) nets", log)[-1]
    rep = open(os.path.join(work, "lvs_report.txt")).read()
    final = re.findall(r"Final result:\s*\n?\s*(.+)", rep)
    return {"result": final[-1].strip() if final else "unknown",
            "devices_layout": int(dev[0]), "devices_netlist": int(dev[1]),
            "nets_layout": int(net[0]), "nets_netlist": int(net[1]),
            "pin_mismatches": rep.count("(no matching pin)")}


def main():
    results = os.path.abspath(sys.argv[1])
    work = os.path.join(SIL, "build", "signoff")
    os.makedirs(work, exist_ok=True)
    gds = os.path.join(results, "6_final.gds")
    t0 = time.time()
    out = {"design": "bay_engine", "results_dir": results}
    out["timing"] = sta(results, work)
    print(json.dumps(out["timing"], indent=1))
    if "--skip-drc" not in sys.argv:
        out["drc_magic"] = magic_drc(gds, work)
        print("magic drc", out["drc_magic"])
        out["drc_klayout"] = klayout_drc(gds, work)
        print("klayout drc", {k: v for k, v in out["drc_klayout"].items() if k != "by_rule"})
    if "--skip-lvs" not in sys.argv:
        out["lvs"] = lvs(results, gds, work)
        print("lvs", out["lvs"])
    out["seconds"] = round(time.time() - t0)
    with open(os.path.join(SIL, "results", "signoff.json"), "w") as f:
        json.dump(out, f, indent=2)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
