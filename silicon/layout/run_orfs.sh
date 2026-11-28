#!/bin/bash
# Reproduce the place-and-route run that produced silicon/results/layout.json.
#
# Tools used for the committed results:
#   OpenROAD 2.0-3175-gf12e2f474 (litex-hub conda build, March 2022)
#   OpenROAD-flow-scripts commit 552bc27de3105d12b1d93755675cdb1445d08626 (17 Mar 2022)
#   Yosys 0.33, KLayout 0.30
# Newer OpenROAD / ORFS versions also work; results will differ slightly.
#
# Usage:  ORFS=/path/to/OpenROAD-flow-scripts  silicon/layout/run_orfs.sh
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
: "${ORFS:?set ORFS to your OpenROAD-flow-scripts checkout}"
FLOW="$ORFS/flow"
mkdir -p "$FLOW/designs/sky130hd/bay_engine" "$FLOW/designs/src/bay_engine"
cp "$HERE/orfs/config.mk" "$HERE/orfs/constraint.sdc" "$FLOW/designs/sky130hd/bay_engine/"
cp "$HERE/../rtl/bay_engine.v" "$HERE/../gen/lot_a/bay_map.vh" "$FLOW/designs/src/bay_engine/"
cd "$FLOW"
make SHELL=/bin/bash DESIGN_CONFIG=./designs/sky130hd/bay_engine/config.mk
echo "GDS: $FLOW/results/sky130hd/bay_engine/base/6_final.gds"
