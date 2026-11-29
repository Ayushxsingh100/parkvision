#!/bin/bash
# Reproduce the signed-off layout of bay_engine (with full scan) on SKY130.
#
# Tools used for the committed results:
#   OpenROAD 2.0-3175-gf12e2f474 (litex-hub conda build, March 2022)
#   OpenROAD-flow-scripts commit 552bc27de3105d12b1d93755675cdb1445d08626 (17 Mar 2022)
#   Yosys 0.33, open_pdks sky130A 1.0.471 (cell GDS, corner libraries, Magic/Netgen setup)
#
# What differs from a default ORFS run, and why:
#   * the slow-hot library (ss_100C_1v60) drives synthesis, sizing and timing repair,
#     so the layout is built for worst-case silicon, at a 40 MHz clock (constraint_40mhz.sdc)
#   * repair_design gets 40% slew/capacitance margins and a 500 um wire limit
#     (orfs/resize_margins.patch adds these options to the 2022 scripts), so routed
#     wires still meet the limits at the slow corner
#   * the final GDS merges the current SkyWater cell layouts; the 2022 platform copy has
#     licon.8a errors in buf_16 and a2111oi_0 that Magic flags
#   * the netlist is synthesised once, a mux-D scan chain is inserted
#     (silicon/dft/insert_scan.py), and the scan netlist is placed and routed as-is
#   * one ECO after the clock tree: a buffer on net _01903_ (eco/buffer_01903.tcl);
#     net names come from the committed run, so with a different synthesis result
#     check silicon/results/signoff.json and repeat the ECO for whatever net needs it
#
# Usage:  ORFS=/path/to/OpenROAD-flow-scripts PDK_ROOT=/path/to/pdk silicon/layout/run_orfs.sh
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
SIL="$(dirname "$HERE")"
: "${ORFS:?set ORFS to your OpenROAD-flow-scripts checkout}"
: "${PDK_ROOT:?set PDK_ROOT to the directory containing sky130A}"
FLOW="$ORFS/flow"
D="$FLOW/designs/sky130hd/bay_engine"
PL="$FLOW/platforms/sky130hd/lib"
mkdir -p "$D" "$FLOW/designs/src/bay_engine"
cp "$HERE/orfs/config.mk" "$HERE/orfs/constraint.sdc" "$HERE/orfs/constraint_40mhz.sdc" "$D/"
cp "$SIL/rtl/bay_engine.v" "$SIL/gen/lot_a/bay_map.vh" "$FLOW/designs/src/bay_engine/"
cp "$PDK_ROOT/sky130A/libs.ref/sky130_fd_sc_hd/lib/sky130_fd_sc_hd__ss_100C_1v60.lib" "$PL/"
git -C "$ORFS" apply --check "$HERE/orfs/resize_margins.patch" 2>/dev/null && git -C "$ORFS" apply "$HERE/orfs/resize_margins.patch"
cd "$FLOW"
COMMON=(SHELL=/bin/bash DESIGN_CONFIG=./designs/sky130hd/bay_engine/config.mk
        LIB_FILES="$PL/sky130_fd_sc_hd__ss_100C_1v60.lib $PL/sky130_dummy_io.lib"
        SDC_FILE=./designs/sky130hd/bay_engine/constraint_40mhz.sdc
        GDS_FILES="$PDK_ROOT/sky130A/libs.ref/sky130_fd_sc_hd/gds/sky130_fd_sc_hd.gds"
        SLEW_MARGIN=40 CAP_MARGIN=40 MAX_WIRE_LENGTH=500)
# 1. synthesis only, then insert the scan chain
make "${COMMON[@]}" FLOW_VARIANT=synth synth
python3 -m silicon.dft.insert_scan "results/sky130hd/bay_engine/synth/1_1_yosys.v" "$D/bay_engine_scan_netlist.v" || \
  (cd "$SIL/.." && python3 -m silicon.dft.insert_scan "$FLOW/results/sky130hd/bay_engine/synth/1_1_yosys.v" "$D/bay_engine_scan_netlist.v")
# 2. place and route the scan netlist
make "${COMMON[@]}" FLOW_VARIANT=final CACHED_NETLIST="$D/bay_engine_scan_netlist.v"
echo "GDS: $FLOW/results/sky130hd/bay_engine/final/6_final.gds"
echo "Next: python -m silicon.signoff.signoff $FLOW/results/sky130hd/bay_engine/final"
