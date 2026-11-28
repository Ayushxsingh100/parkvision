"""
Fault-injection campaign: does the built-in self-test catch manufacturing defects?

A "stuck-at" fault models a wire that is shorted to ground (stuck-at-0) or to the
supply (stuck-at-1), the classic way manufacturing defects are modelled in
chip testing. For each fault we force the wire in simulation, run the chip's
self-test and check whether bist_pass drops to 0 (fault detected).

Two campaigns:
* named faults   - hand-picked wires in the RTL (counter bits, comparator,
                   hysteresis, pattern generator). Used as a regression test.
* gate-level     - Yosys synthesises the design to logic gates, then we sample
                   random stuck-at faults on the gate netlist and report the
                   fraction the self-test detects (estimated fault coverage).

    python silicon/fault_campaign.py [num_gate_faults]      (needs iverilog, yosys)
"""

from __future__ import annotations

import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
from typing import Dict, List, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
SIM_TIMEOUT_S = 20
RTL = os.path.join(HERE, "rtl", "bay_engine.v")

HARNESS = r"""
`timescale 1ns/1ps
module harness;
  reg clk = 0, rst_n = 0, bist_start = 0;
  wire bist_done, bist_pass;
  wire [31:0] signature;
  wire frame_done, busy, overrun, rd_occupied;
  wire [7:0] free_count_w;
  bay_engine dut (
    .clk(clk), .rst_n(rst_n), .sof(1'b0), .pix_valid(1'b0), .pix(1'b0),
    .cfg_threshold({16{1'b0}}), .frame_done(frame_done), .free_count(), .rd_bay({8{1'b0}}),
    .rd_occupied(rd_occupied), .busy(busy), .overrun(overrun),
    .bist_start(bist_start), .bist_done(bist_done), .bist_pass(bist_pass), .signature(signature));
  always #5 clk = ~clk;
  integer i;
  initial begin
`ifdef FAULT_NET
    force harness.dut.`FAULT_NET = `FAULT_VAL;
`endif
    #22 rst_n = 1;
    @(negedge clk) bist_start = 1;
    @(negedge clk) bist_start = 0;
    for (i = 0; i < `MAX_CYCLES; i = i + 1) begin
      @(posedge clk);
      if (bist_done) begin
        #1 $display("RESULT pass=%0d sig=%08h", bist_pass, signature);
        $finish;
      end
    end
    $display("RESULT pass=0 sig=timeout");
    $finish;
  end
endmodule
"""


def _sim(sources: List[str], inc: str, max_cycles: int, fault: Tuple[str, int] | None = None,
         workdir: str | None = None) -> Tuple[bool, str]:
    workdir = workdir or tempfile.mkdtemp(prefix="pv_fault_")
    tb = os.path.join(workdir, "harness.v")
    if not os.path.exists(tb):
        with open(tb, "w") as f:
            f.write(HARNESS)
    out = os.path.join(workdir, "sim.vvp")
    cmd = ["iverilog", "-g2012", "-o", out, "-I", inc, f"-DMAX_CYCLES={max_cycles}"]
    if fault:
        cmd += [f"-DFAULT_NET={fault[0]}", f"-DFAULT_VAL=1'b{fault[1]}"]
    cmd += sources + [tb]
    subprocess.run(cmd, check=True, capture_output=True, text=True)
    try:
        res = subprocess.run(["vvp", "-n", out], capture_output=True, text=True, timeout=SIM_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        # Some faults create a combinational loop that oscillates forever in a
        # zero-delay simulation. On a tester the self-test would never report
        # pass, so the fault counts as detected.
        return False, "hang"
    m = re.search(r"RESULT pass=(\d) sig=(\S+)", res.stdout)
    return (m is not None and m.group(1) == "1"), (m.group(2) if m else "none")


def _max_cycles(inc: str) -> int:
    txt = open(os.path.join(inc, "bay_map.vh")).read()
    w = int(re.search(r"FRAME_W\s*=\s*(\d+)", txt).group(1))
    h = int(re.search(r"FRAME_H\s*=\s*(\d+)", txt).group(1))
    frames = int(re.search(r"BIST_FRAMES\s*=\s*(\d+)", txt).group(1))
    return (w * h + 400) * frames + 1000


NAMED_FAULTS = [
    ("pattern generator output stuck at 0", "src_pix", 0),
    ("pattern generator output stuck at 1", "src_pix", 1),
    ("count LSB stuck at 1", "cnt_idx[0]", 1),
    ("count MSB stuck at 0", "cnt_idx[CNT_MSB]", 0),
    ("threshold comparator stuck at 0", "raw", 0),
    ("threshold comparator stuck at 1", "raw", 1),
    ("hysteresis flip never fires", "flip", 0),
    ("hysteresis flip always fires", "flip", 1),
    ("stable output stuck at 0", "st_new", 0),
    ("bay decoder output bit 0 stuck at 1", "s1_bay[0]", 1),
]


def run_named_faults(inc: str) -> Dict:
    cnt_msb = int(re.search(r"CNTW\s*=\s*(\d+)", open(os.path.join(inc, "bay_map.vh")).read()).group(1)) - 1
    mc = _max_cycles(inc)
    work = tempfile.mkdtemp(prefix="pv_named_")
    ok, sig = _sim([RTL], inc, mc, workdir=work)
    detected, missed = 0, []
    for name, net, val in NAMED_FAULTS:
        passed, _ = _sim([RTL], inc, mc, (net.replace("CNT_MSB", str(cnt_msb)), val), work)
        if passed:
            missed.append(name)
        else:
            detected += 1
    shutil.rmtree(work, ignore_errors=True)
    return {"fault_free_pass": ok, "signature": sig, "injected": len(NAMED_FAULTS),
            "detected": detected, "missed": missed}


def synthesize_gates(inc: str, workdir: str) -> str:
    """Flatten and map to simple gates with Yosys; returns the netlist path."""
    net = os.path.join(workdir, "bay_engine_gates.v")
    script = (f"read_verilog -I{inc} {RTL}; synth -flatten -top bay_engine; "
              f"abc -g AND,NAND,OR,NOR,XOR,XNOR,MUX; opt_clean -purge; "
              f"rename -enumerate; write_verilog -noattr {net}")
    subprocess.run(["yosys", "-q", "-p", script], check=True, capture_output=True, text=True)
    return net


def gate_level_campaign(inc: str, n: int = 200, seed: int = 1) -> Dict:
    work = tempfile.mkdtemp(prefix="pv_gates_")
    net = synthesize_gates(inc, work)
    text = open(net).read()
    wires = []
    for m in re.finditer(r"^\s*wire\s+(\[(\d+):(\d+)\]\s+)?(\S+);", text, re.M):
        name = m.group(4)
        if m.group(1):
            hi, lo = int(m.group(2)), int(m.group(3))
            wires += [f"{name}[{b}]" for b in range(min(lo, hi), max(lo, hi) + 1)]
        else:
            wires.append(name)
    rng = random.Random(seed)
    sample = [(w, rng.randint(0, 1)) for w in rng.sample(wires, min(n, len(wires)))]
    mc = _max_cycles(inc)
    ok, _ = _sim([net], inc, mc, workdir=work)
    detected = 0
    undetected = []
    for w, v in sample:
        passed, _ = _sim([net], inc, mc, (w, v), work)
        if passed:
            undetected.append(f"{w} stuck-at-{v}")
        else:
            detected += 1
    shutil.rmtree(work, ignore_errors=True)
    return {"netlist_wire_bits": len(wires), "sampled_faults": len(sample),
            "detected": detected, "coverage_pct": round(100.0 * detected / max(1, len(sample)), 1),
            "fault_free_pass": ok, "undetected_examples": undetected[:10]}


if __name__ == "__main__":
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 200
    tiny = os.path.join(HERE, "gen", "tiny")
    named = run_named_faults(tiny)
    print("named faults:", json.dumps(named, indent=2))
    gates = gate_level_campaign(tiny, n)
    print("gate-level:", json.dumps(gates, indent=2))
    os.makedirs(os.path.join(HERE, "results"), exist_ok=True)
    with open(os.path.join(HERE, "results", "fault_campaign.json"), "w") as f:
        json.dump({"design": "tiny test lot (same RTL, 5 bays, 64x32 frame)",
                   "named": named, "gate_level": gates}, f, indent=2)
