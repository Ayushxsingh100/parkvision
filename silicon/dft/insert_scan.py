"""
Insert a full mux-D scan chain into the synthesised SKY130 netlist.

Every sky130_fd_sc_hd__dfrtp_N / dfstp_N flip-flop becomes the matching scan
flip-flop sdfrtp_N / sdfstp_N (built-in scan mux: SCE selects SCD instead of D).
All of them are chained scan_in -> ... -> scan_out. If a placed DEF is given, the
chain follows the placement in a snake through the rows, so chain wires stay short
(a placement-aware chain order, as commercial DFT tools do).

    python -m silicon.dft.insert_scan synth.v out.v [placed.def]
"""

from __future__ import annotations

import re
import sys

FLOP = re.compile(r"(sky130_fd_sc_hd__(dfrtp|dfstp)_(\d))\s+(\S+)\s*\((.*?)\);", re.S)


def placement(def_path: str) -> dict:
    pos = {}
    if not def_path:
        return pos
    pat = re.compile(r"^\s*-\s+(\S+)\s+sky130_fd_sc_hd__\S+\s+\+\s+(?:PLACED|FIXED)\s+\(\s*(-?\d+)\s+(-?\d+)\s*\)", re.M)
    for m in pat.finditer(open(def_path).read()):
        pos[m.group(1)] = (int(m.group(2)), int(m.group(3)))
    return pos


def insert(src: str, dst: str, def_path: str = "") -> dict:
    text = open(src).read()
    flops = [(m.start(), m.end(), m.group(1), m.group(2), m.group(3), m.group(4), m.group(5))
             for m in FLOP.finditer(text)]
    pos = placement(def_path)
    key_name = lambda f: f[5].lstrip("\\").strip()
    if pos and all(key_name(f) in pos for f in flops):
        rows = sorted({pos[key_name(f)][1] for f in flops})
        rank = {y: i for i, y in enumerate(rows)}
        def order(f):
            x, y = pos[key_name(f)]
            r = rank[y]
            return (r, x if r % 2 == 0 else -x)
        ordered = sorted(flops, key=order)
        how = "placement (row snake)"
    else:
        ordered = sorted(flops, key=key_name)
        how = "instance name"
    prev = "scan_in"
    replacement = {}
    for start, end, cell, kind, size, inst, body in ordered:
        q = re.search(r"\.Q\((.*?)\)\s*(?:,|$)", body.strip() + ",", re.S)
        if not q:
            raise SystemExit(f"{inst}: no Q pin")
        new_body = body.rstrip() + f",\n    .SCD({prev}),\n    .SCE(scan_en)"
        replacement[start] = (end, f"sky130_fd_sc_hd__s{kind}_{size} {inst} ({new_body});")
        prev = q.group(1).strip()
        if prev.startswith("\\"):
            prev += " "          # escaped identifiers end at whitespace
    out, last = [], 0
    for start in sorted(replacement):
        end, new = replacement[start]
        out.append(text[last:start])
        out.append(new)
        last = end
    out.append(text[last:])
    text = "".join(out)
    # new ports
    text = re.sub(r"module bay_engine\s*\(", "module bay_engine (scan_en,\n    scan_in,\n    scan_out,\n    ", text, count=1)
    decl_at = text.index(");", text.index("module bay_engine")) + 2
    text = (text[:decl_at] + "\n  input scan_en;\n  input scan_in;\n  output scan_out;\n" + text[decl_at:])
    end = text.rindex("endmodule")
    text = text[:end] + f"  assign scan_out = {prev};\n" + text[end:]
    open(dst, "w").write(text)
    return {"flip_flops": len(flops), "chain_order": how}


if __name__ == "__main__":
    print(insert(sys.argv[1], sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else ""))
