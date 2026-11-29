"""
Full-scan stuck-at ATPG for bay_engine.

With full scan, every flip-flop can be loaded and read through the scan chain,
so the test problem becomes combinational: the flip-flop outputs act as extra
inputs and their next-state inputs as extra outputs. This script

  1. synthesises bay_engine.v to simple gates with Yosys,
  2. builds that combinational test model (1,255 scan flip-flops),
  3. lists every single stuck-at-0/1 fault on every gate output and every
     primary or scan input,
  4. finds patterns: random patterns graded by a C++ fault simulator (fsim.cpp),
     then a SAT solver for each remaining fault, which either finds a pattern or
     proves the fault cannot be detected by any pattern (redundant logic),
  5. re-grades the final pattern set from scratch and writes results/dft.json.

    python -m silicon.dft.atpg            (needs yosys, g++, python-sat)

Clock and asynchronous reset nets are left out of the fault list: they are
tested by the scan-chain integrity (flush) test, as is standard.
"""

from __future__ import annotations

import json
import os
import random
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SIL = os.path.dirname(HERE)
ROOT = os.path.dirname(SIL)
BUILD = os.path.join(HERE, "build")

T_IN, T_C0, T_C1, T_BUF, T_NOT, T_AND, T_NAND, T_OR, T_NOR, T_XOR, T_XNOR, T_ANDNOT, T_ORNOT, T_MUX = range(14)
GATE = {"$_BUF_": T_BUF, "$_NOT_": T_NOT, "$_AND_": T_AND, "$_NAND_": T_NAND, "$_OR_": T_OR, "$_NOR_": T_NOR,
        "$_XOR_": T_XOR, "$_XNOR_": T_XNOR, "$_ANDNOT_": T_ANDNOT, "$_ORNOT_": T_ORNOT, "$_MUX_": T_MUX}
NOT_IN_TEST = ("clk", "rst_n")


def synthesize() -> dict:
    os.makedirs(BUILD, exist_ok=True)
    out = os.path.join(BUILD, "gates.json")
    subprocess.run(["yosys", "-q", "-p",
                    f"read_verilog -I{SIL}/gen/lot_a {SIL}/rtl/bay_engine.v; synth -flatten -top bay_engine; "
                    "abc -g AND,NAND,OR,NOR,XOR,XNOR,ANDNOT,ORNOT,MUX; opt_clean -purge; "
                    f"write_json {out}"], check=True)
    return json.load(open(out))["modules"]["bay_engine"]


class Model:
    """Combinational full-scan test model, nodes in topological order."""

    def __init__(self, mod: dict):
        ports, cells = mod["ports"], mod["cells"]
        rst_bits = set(ports["rst_n"]["bits"])
        self.pi_names, self.po_names = [], []
        driver = {}                     # bit -> ("pi"|"ppi"|"cell", ...)
        for name, p in ports.items():
            if p["direction"] == "input" and name not in NOT_IN_TEST:
                for i, b in enumerate(p["bits"]):
                    driver[b] = ("pi", f"{name}[{i}]")
        self.flops = []
        for cname, c in cells.items():
            t = c["type"]
            if t.startswith("$_DFF"):
                q = c["connections"]["Q"][0]
                driver[q] = ("ppi", cname)
                self.flops.append((cname, c))
            elif t in GATE:
                driver[c["connections"]["Y"][0]] = ("cell", cname)
            else:
                raise SystemExit(f"unexpected cell {t}")
        self.cells = cells
        self.driver = driver
        self.nodes = []                 # [type, a, b, c]
        self.kind = []                  # "pi" | "ppi" | "gate" | "next" | "const"
        self.label = []
        self.bit2node = {}
        self.const = {}
        # inputs first (PIs then PPIs) so the input order is stable
        for b, (k, ref) in sorted(driver.items(), key=lambda kv: (kv[1][0] != "pi", str(kv[1][1]))):
            if k in ("pi", "ppi"):
                self.bit2node[b] = self._add([T_IN, -1, -1, -1], k, ref)
        sys.setrecursionlimit(100000)
        for b, (k, ref) in driver.items():
            if k == "cell":
                self._node_for(b)
        # observation points: primary outputs and next-state of every flop
        self.obs = []
        for name, p in ports.items():
            if p["direction"] == "output":
                for i, b in enumerate(p["bits"]):
                    self.obs.append(self._node_for(b))
                    self.po_names.append(f"{name}[{i}]")
        for cname, c in self.flops:
            con = c["connections"]
            d, q = self._node_for(con["D"][0]), self.bit2node[con["Q"][0]]
            t = c["type"]
            if t.startswith("$_DFFE_"):
                e = self._node_for(con["E"][0])
                pol = t[-2]           # P or N: enable polarity
                nxt = [T_MUX, q, d, e] if pol == "P" else [T_MUX, d, q, e]
                n = self._add(nxt, "next", cname)
            else:
                n = d
            self.obs.append(n)
            for pin in ("R", "S"):
                if pin in con and con[pin][0] not in rst_bits:
                    raise SystemExit(f"{cname}: asynchronous {pin} is driven by logic, not rst_n")
        self.inputs = [i for i, k in enumerate(self.kind) if k in ("pi", "ppi")]

    def _add(self, node, kind, label):
        self.nodes.append(node)
        self.kind.append(kind)
        self.label.append(label)
        return len(self.nodes) - 1

    def _node_for(self, b):
        if b in ("0", "1", "x", "z"):
            v = "1" if b == "1" else "0"
            if v not in self.const:
                self.const[v] = self._add([T_C1 if v == "1" else T_C0, -1, -1, -1], "const", v)
            return self.const[v]
        if b in self.bit2node:
            return self.bit2node[b]
        k, ref = self.driver[b]
        c = self.cells[ref]
        con = c["connections"]
        t = GATE[c["type"]]
        a = self._node_for(con["A"][0])
        bb = self._node_for(con["B"][0]) if "B" in con else -1
        s = self._node_for(con["S"][0]) if "S" in con else -1
        n = self._add([t, a, bb, s], "gate", ref)
        self.bit2node[b] = n
        return n

    def faults(self):
        """Stuck-at 0/1 on every gate output and every scan/primary input."""
        out = []
        for i, k in enumerate(self.kind):
            if k in ("pi", "ppi", "gate"):
                out += [(i, 0), (i, 1)]
        return out

    def write(self, path, faults):
        with open(path, "w") as f:
            f.write(f"{len(self.nodes)}\n")
            for t, a, b, c in self.nodes:
                f.write(f"{t} {a} {b} {c}\n")
            f.write(f"{len(self.obs)}\n" + " ".join(map(str, self.obs)) + "\n")
            f.write(f"{len(faults)}\n")
            for n, v in faults:
                f.write(f"{n} {v}\n")


def build_fsim() -> str:
    exe = os.path.join(BUILD, "fsim")
    src = os.path.join(HERE, "fsim.cpp")
    if not os.path.exists(exe) or os.path.getmtime(exe) < os.path.getmtime(src):
        subprocess.run(["g++", "-O2", "-std=c++17", src, "-o", exe], check=True)
    return exe


def run_fsim(exe, net, *args):
    out = subprocess.run([exe, net, *args], capture_output=True, text=True, check=True).stdout.split("\n")
    det = {}
    pats, undet = [], []
    for line in out:
        if line.startswith("DET "):
            _, fi, pi = line.split()
            det[int(fi)] = int(pi)
        elif line.startswith("PATTERN "):
            pats.append(line.split()[1])
        elif line.startswith("UNDET "):
            undet.append(int(line.split()[1]))
    return det, pats, undet


# ------------------------------------------------------------------- SAT ATPG
def sat_pattern(model: Model, fanout, node: int, sv: int, budget: int = 20000):
    """Return a 0/1/x string over model.inputs, 'REDUNDANT', or None (aborted)."""
    from pysat.solvers import Cadical153

    nodes = model.nodes
    # forward cone of the fault and the observation points it reaches
    fo, stack = set([node]), [node]
    while stack:
        for m in fanout[stack.pop()]:
            if m not in fo:
                fo.add(m)
                stack.append(m)
    obs_set = set(model.obs)
    reach = [o for o in fo if o in obs_set]
    if not reach:
        return "REDUNDANT"
    # backward cone (good circuit) of everything the faulty circuit depends on
    need, stack = set(), list(fo)
    while stack:
        i = stack.pop()
        if i in need:
            continue
        need.add(i)
        for j in nodes[i][1:]:
            if j >= 0 and j not in need:
                stack.append(j)
    var = {}
    nv = [0]

    def v(key):
        if key not in var:
            nv[0] += 1
            var[key] = nv[0]
        return var[key]

    cl = []

    def gate(t, y, a, b, c):
        if t == T_C0: cl.append([-y]); return
        if t == T_C1: cl.append([y]); return
        if t == T_BUF: cl.extend([[-y, a], [y, -a]]); return
        if t == T_NOT: cl.extend([[-y, -a], [y, a]]); return
        if t in (T_ANDNOT, T_ORNOT):
            b = -b
            t = T_AND if t == T_ANDNOT else T_OR
        if t in (T_AND, T_NAND):
            yy = y if t == T_AND else -y
            cl.extend([[-yy, a], [-yy, b], [yy, -a, -b]]); return
        if t in (T_OR, T_NOR):
            yy = y if t == T_OR else -y
            cl.extend([[yy, -a], [yy, -b], [-yy, a, b]]); return
        if t in (T_XOR, T_XNOR):
            yy = y if t == T_XOR else -y
            cl.extend([[-yy, a, b], [-yy, -a, -b], [yy, -a, b], [yy, a, -b]]); return
        if t == T_MUX:   # y = c ? b : a
            cl.extend([[-c, -b, y], [-c, b, -y], [c, -a, y], [c, a, -y], [-a, -b, y], [a, b, -y]]); return
        raise ValueError(t)

    for i in need:
        t, a, b, c = nodes[i]
        if t == T_IN:
            continue
        gate(t, v(("g", i)), v(("g", a)) if a >= 0 else 0, v(("g", b)) if b >= 0 else 0, v(("g", c)) if c >= 0 else 0)
    fv = lambda i: v(("f", i)) if i in fo else v(("g", i))
    for i in fo:
        if i == node:
            cl.append([v(("f", i))] if sv else [-v(("f", i))])
            continue
        t, a, b, c = nodes[i]
        gate(t, v(("f", i)), fv(a) if a >= 0 else 0, fv(b) if b >= 0 else 0, fv(c) if c >= 0 else 0)
    # the fault must be activated, and at least one reached output must differ
    cl.append([-v(("g", node))] if sv else [v(("g", node))])
    diffs = []
    for o in reach:
        d = v(("d", o))
        g, f = v(("g", o)), v(("f", o))
        cl.extend([[-d, g, f], [-d, -g, -f]])
        diffs.append(d)
    cl.append(diffs)
    with Cadical153(bootstrap_with=cl) as s:
        s.conf_budget(budget)
        r = s.solve_limited()
        if r is None:
            return None
        if r is False:
            return "REDUNDANT"
        model_set = set(x for x in s.get_model() if x > 0)
    pat = []
    for i in model.inputs:
        key = ("g", i)
        pat.append(("1" if var[key] in model_set else "0") if key in var else "x")
    return "".join(pat)


def main() -> int:
    t0 = time.time()
    mod = synthesize()
    model = Model(mod)
    faults = model.faults()
    net = os.path.join(BUILD, "net.txt")
    model.write(net, faults)
    exe = build_fsim()
    n_pi = sum(1 for k in model.kind if k == "pi")
    n_ff = len(model.flops)
    gates = sum(1 for k in model.kind if k == "gate")
    print(f"test model: {gates} gates, {n_ff} scan flip-flops, {n_pi} primary inputs, "
          f"{len(model.obs)} observation points, {len(faults)} stuck-at faults")

    # 1) random patterns
    det, rand_pats, undet = run_fsim(exe, net, "random", "1", "400", "25")
    print(f"random patterns: {len(det)} faults detected by {len(rand_pats)} useful patterns, {len(undet)} left")

    # 2) SAT for the rest
    fanout = [[] for _ in model.nodes]
    for i, (t, a, b, c) in enumerate(model.nodes):
        for j in (a, b, c):
            if j >= 0:
                fanout[j].append(i)
    rng = random.Random(7)
    sat_pats, redundant, aborted = [], [], []
    remaining = list(undet)
    while remaining:
        fi = remaining.pop(0)
        node, sv = faults[fi]
        p = sat_pattern(model, fanout, node, sv)
        if p == "REDUNDANT":
            redundant.append(fi)
            continue
        if p is None:
            aborted.append(fi)
            continue
        p = "".join(ch if ch != "x" else rng.choice("01") for ch in p)
        sat_pats.append(p)
        # drop every other remaining fault this pattern also detects
        if remaining:
            sub = [faults[i] for i in remaining]
            tmp = os.path.join(BUILD, "sub.txt")
            model.write(tmp, sub)
            pf = os.path.join(BUILD, "one.txt")
            open(pf, "w").write(p + "\n")
            d2, _, _ = run_fsim(exe, tmp, "file", pf)
            remaining = [remaining[i] for i in range(len(remaining)) if i not in d2]
    print(f"SAT: {len(sat_pats)} patterns, {len(redundant)} faults proved redundant, {len(aborted)} aborted")

    # 3) grade the final pattern set from scratch
    final = rand_pats + sat_pats
    pf = os.path.join(BUILD, "patterns.txt")
    with open(pf, "w") as f:
        f.write("\n".join(final) + "\n")
    det_all, _, undet_all = run_fsim(exe, net, "file", pf)
    red = set(redundant)
    detected = len(det_all)
    total = len(faults)
    testable = total - len(red)
    fc = 100.0 * detected / total
    tc = 100.0 * detected / testable
    chain = n_ff
    cycles = len(final) * (chain + 1) + chain
    res = {
        "netlist": {"gates": gates, "scan_flip_flops": n_ff, "primary_inputs": n_pi,
                    "observation_points": len(model.obs)},
        "faults": {"total": total, "detected": detected, "redundant_proven": len(red),
                   "aborted": len(aborted), "undetected": len(undet_all)},
        "fault_coverage_pct": round(fc, 2),
        "test_coverage_pct": round(tc, 2),
        "patterns": {"random": len(rand_pats), "deterministic_sat": len(sat_pats), "total": len(final)},
        "scan_chain_length": chain,
        "test_cycles_single_chain": cycles,
        "test_time_ms_at_40mhz_single_chain": round(cycles / 40e6 * 1e3, 1),
        "fault_model": "single stuck-at 0/1 on every gate output and every primary/scan input "
                       "(clock and async reset nets excluded; covered by the chain flush test)",
        "seconds": round(time.time() - t0, 1),
    }
    os.makedirs(os.path.join(SIL, "results"), exist_ok=True)
    with open(os.path.join(SIL, "results", "dft.json"), "w") as f:
        json.dump(res, f, indent=2)
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
