"""cocotb unit tests for bay_engine on the tiny 64 x 32 test lot (5 bays).

Run through pytest:  pytest tests/test_silicon.py   (needs iverilog + cocotb)
"""

import os
import sys

import numpy as np
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, ReadOnly, RisingEdge

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))
from silicon.model import BIST_FRAMES, HardwareModel, load_geometry  # noqa: E402

G = load_geometry(os.environ["PV_TINY_JSON"])


async def reset(dut, threshold=None):
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    dut.rst_n.value = 0
    dut.sof.value = 0
    dut.pix_valid.value = 0
    dut.pix.value = 0
    dut.bist_start.value = 0
    dut.rd_bay.value = 0
    dut.cfg_threshold.value = G.threshold if threshold is None else threshold
    await ClockCycles(dut.clk, 3)
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 2)


async def send_frame(dut, mask):
    flat = (np.asarray(mask) != 0).astype(int).ravel()
    for i, p in enumerate(flat):
        dut.sof.value = int(i == 0)
        dut.pix_valid.value = 1
        dut.pix.value = int(p)
        await RisingEdge(dut.clk)
    dut.sof.value = 0
    dut.pix_valid.value = 0
    for _ in range(G.num_bays + 10):
        await RisingEdge(dut.clk)
        await ReadOnly()
        if dut.frame_done.value == 1:
            break
    else:
        raise AssertionError("frame_done never pulsed")
    await RisingEdge(dut.clk)
    occupied = []
    for b in range(G.num_bays):
        dut.rd_bay.value = b
        await ClockCycles(dut.clk, 1)
        await ReadOnly()
        occupied.append(int(dut.rd_occupied.value))
        await RisingEdge(dut.clk)
    return occupied, int(dut.free_count.value)


def frame_with_counts(counts, rng=None):
    """Build a mask where bay i has exactly counts[i] edge pixels, plus noise outside bays."""
    rng = rng or np.random.default_rng(0)
    m = np.zeros((G.height, G.width), dtype=np.uint8)
    bmap = HardwareModel(G).bmap
    m[(bmap < 0) & (rng.random(m.shape) < 0.5)] = 1           # noise outside bays: must be ignored
    for i, c in enumerate(counts):
        ys, xs = np.nonzero(bmap == i)
        pick = rng.choice(len(ys), size=c, replace=False)
        m[ys[pick], xs[pick]] = 1
    return m


@cocotb.test()
async def threshold_boundary_is_exact(dut):
    await reset(dut)
    t = G.threshold
    occ, free = await send_frame(dut, frame_with_counts([t - 1, t, 0, G.bay_w * G.bay_h, t + 1]))
    assert occ == [0, 1, 0, 1, 1], occ
    assert free == 2


@cocotb.test()
async def random_frames_match_python_model(dut):
    await reset(dut)
    model = HardwareModel(G)
    rng = np.random.default_rng(42)
    for _ in range(8):
        counts = [int(rng.integers(0, G.bay_w * G.bay_h + 1)) for _ in range(G.num_bays)]
        mask = frame_with_counts(counts, rng)
        occ, free = await send_frame(dut, mask)
        ref = model.step(mask)
        assert occ == [int(v) for v in ref["occupied"]], (occ, ref["occupied"])
        assert free == ref["free"]


@cocotb.test()
async def hysteresis_needs_three_frames(dut):
    await reset(dut)
    full, empty = G.bay_w * G.bay_h, 0
    occ, _ = await send_frame(dut, frame_with_counts([full] * G.num_bays))
    assert occ == [1] * G.num_bays
    for k in range(2):                               # two empty frames: still occupied
        occ, _ = await send_frame(dut, frame_with_counts([empty] * G.num_bays))
        assert occ == [1] * G.num_bays, f"flipped after {k + 1} frame(s)"
    occ, free = await send_frame(dut, frame_with_counts([empty] * G.num_bays))
    assert occ == [0] * G.num_bays and free == G.num_bays


@cocotb.test()
async def self_test_passes_then_resumes_normal_operation(dut):
    await reset(dut)
    dut.bist_start.value = 1
    await RisingEdge(dut.clk)
    dut.bist_start.value = 0
    for _ in range(BIST_FRAMES * (G.width * G.height + G.num_bays + 50)):
        await RisingEdge(dut.clk)
        await ReadOnly()
        if dut.bist_done.value == 1:
            break
    assert dut.bist_pass.value == 1, f"signature {int(dut.signature.value):08X}"
    await RisingEdge(dut.clk)
    t = G.threshold
    occ, _ = await send_frame(dut, frame_with_counts([t, 0, t, 0, t]))
    assert occ == [1, 0, 1, 0, 1]                    # first real frame starts fresh


@cocotb.test()
async def pixels_during_sweep_raise_overrun(dut):
    await reset(dut)
    flat = np.zeros(G.width * G.height, dtype=int)
    for i, p in enumerate(flat):
        dut.sof.value = int(i == 0)
        dut.pix_valid.value = 1
        dut.pix.value = int(p)
        await RisingEdge(dut.clk)
    await ClockCycles(dut.clk, 2)                    # keep sending: the engine is sweeping
    dut.pix_valid.value = 0
    await ReadOnly()
    assert dut.overrun.value == 1
