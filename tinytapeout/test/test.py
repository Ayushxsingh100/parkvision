# SPDX-License-Identifier: Apache-2.0
"""cocotb tests for the Tiny Tapeout bay_engine: self-test, then frames with cars."""

import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles

W, H, BW, BH = 64, 32, 8, 6
BAYS = [(x, y) for y in (5, 21) for x in (4, 20, 36, 52)]
THRESHOLD = 8
CONFIRM = 3


def make_frame(occupied, rng):
    """Edge map: cars give many edge pixels in their bay, empty bays only a few."""
    px = [0] * (W * H)
    for i in range(W * H):
        px[i] = 1 if rng.random() < 0.03 else 0          # background noise
    for b, (x0, y0) in enumerate(BAYS):
        dens = 0.45 if occupied[b] else 0.02
        for y in range(y0, y0 + BH):
            for x in range(x0, x0 + BW):
                px[y * W + x] = 1 if rng.random() < dens else 0
    counts = [sum(px[y * W + x] for y in range(y0, y0 + BH) for x in range(x0, x0 + BW)) for x0, y0 in BAYS]
    return px, counts


async def reset(dut):
    dut.ena.value = 1
    dut.ui_in.value = 0
    dut.uio_in.value = 0
    dut.rst_n.value = 0
    await ClockCycles(dut.clk, 5)
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 2)


async def stream(dut, px):
    for i, p in enumerate(px):
        dut.ui_in.value = (1 if p else 0) | 0b10 | (0b100 if i == 0 else 0)
        await ClockCycles(dut.clk, 1)
    dut.ui_in.value = 0
    await ClockCycles(dut.clk, len(BAYS) + 20)          # sweep + refresh the output register


@cocotb.test()
async def test_self_test(dut):
    cocotb.start_soon(Clock(dut.clk, 100, units="ns").start())   # 10 MHz
    await reset(dut)
    dut.ui_in.value = 0b11000                                     # bist_start + show_status
    await ClockCycles(dut.clk, 1)
    dut.ui_in.value = 0b10000
    for _ in range(20000):
        await ClockCycles(dut.clk, 1)
        if int(dut.uo_out.value) & 0x40:
            break
    status = int(dut.uo_out.value)
    assert status & 0x40, "self-test never finished"
    assert status & 0x80, "self-test failed"


@cocotb.test()
async def test_frames_match_software_rule(dut):
    cocotb.start_soon(Clock(dut.clk, 100, units="ns").start())
    await reset(dut)
    rng = random.Random(42)
    occupied = [rng.random() < 0.5 for _ in BAYS]
    stable, streak = None, [0] * len(BAYS)
    for frame in range(10):
        if frame in (4, 7):                                       # a car arrives or leaves
            k = rng.randrange(len(BAYS))
            occupied[k] = not occupied[k]
        px, counts = make_frame(occupied, rng)
        raw = [c >= THRESHOLD for c in counts]
        if stable is None:
            stable = raw[:]
        else:
            for b in range(len(BAYS)):
                if raw[b] == stable[b]:
                    streak[b] = 0
                    continue
                streak[b] += 1
                if streak[b] >= CONFIRM:
                    stable[b], streak[b] = raw[b], 0
        await stream(dut, px)
        lights = int(dut.uo_out.value)
        expect = sum(1 << b for b in range(len(BAYS)) if stable[b])
        assert lights == expect, f"frame {frame}: lights {lights:08b}, expected {expect:08b}"
        dut.ui_in.value = 0b10000
        await ClockCycles(dut.clk, 1)
        free = int(dut.uo_out.value) & 0x0F
        assert free == stable.count(False), f"frame {frame}: free {free}, expected {stable.count(False)}"
        dut.ui_in.value = 0
