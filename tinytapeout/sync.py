"""Refresh src/ from the main chip: same bay_engine.v, with the 8-bay map inlined.

    python silicon/gen_bay_map.py --tt8 && python tinytapeout/sync.py

Tiny Tapeout compiles every listed source file on its own, so the generated
header is pasted into the module instead of being a separate include file.
"""
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
SIL = os.path.join(os.path.dirname(HERE), "silicon")
hdr = open(os.path.join(SIL, "gen", "tt8", "bay_map.vh")).read()
rtl = open(os.path.join(SIL, "rtl", "bay_engine.v")).read()
assert '`include "bay_map.vh"' in rtl
out = rtl.replace('`include "bay_map.vh"', "// ---- bay map for the 8-bay Tiny Tapeout lot (silicon/gen/tt8/bay_map.vh) ----\n"
                  + hdr + "// ---- end of bay map ----")
out = "// Copied from silicon/rtl/bay_engine.v by tinytapeout/sync.py. Edit the original.\n" + out
open(os.path.join(HERE, "src", "bay_engine.v"), "w").write(out)
get = lambda name: re.search(rf"localparam\s+(?:integer|\[[^\]]+\])\s+{name}\s*=\s*([^;]+);", hdr).group(1).strip()
consts = (f"  localparam integer CNTW = {get('CNTW')};          // from bay_map.vh\n"
          f"  localparam integer IDW  = {get('IDW')};\n"
          f"  localparam [CNTW-1:0] DEFAULT_THRESHOLD = {get('DEFAULT_THRESHOLD')};\n")
top = open(os.path.join(HERE, "src", "project.v")).read()
top = re.sub(r"(  // ---- constants ----\n).*?(  // ---- end constants ----\n)", lambda m: m.group(1) + consts + m.group(2), top, flags=re.S)
open(os.path.join(HERE, "src", "project.v"), "w").write(top)
print("synced src/bay_engine.v and src/project.v")
