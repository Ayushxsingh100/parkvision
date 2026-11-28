"""Hardware tests. Skipped automatically if iverilog / cocotb / OpenCV are missing.

* cocotb unit tests on a tiny 5-bay lot (iverilog)
* injected-fault tests: the self-test must catch every injected fault (iverilog)
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
SIL = os.path.dirname(HERE)
ROOT = os.path.dirname(SIL)
sys.path.insert(0, ROOT)

needs_iverilog = pytest.mark.skipif(shutil.which("iverilog") is None, reason="iverilog not installed")


@pytest.fixture(scope="module")
def tiny():
    from silicon.gen_bay_map import TINY, generate
    path = os.path.join(tempfile.gettempdir(), "parkvision_tiny_slots.json")
    with open(path, "w") as f:
        json.dump(TINY, f)
    generate("tiny", path)
    return path


@needs_iverilog
def test_cocotb_unit_tests(tiny):
    pytest.importorskip("cocotb")
    from cocotb_tools.runner import get_runner
    runner = get_runner("icarus")
    build = os.path.join(SIL, "build", "cocotb")
    runner.build(sources=[os.path.join(SIL, "rtl", "bay_engine.v")], hdl_toplevel="bay_engine",
                 includes=[os.path.join(SIL, "gen", "tiny")], build_dir=build, always=True,
                 timescale=("1ns", "1ps"))
    results = runner.test(hdl_toplevel="bay_engine", test_module="cocotb_bay_engine",
                          test_dir=HERE, build_dir=build, extra_env={"PV_TINY_JSON": tiny})
    from cocotb_tools.runner import get_results
    total, failed = get_results(results)
    assert total >= 5 and failed == 0


@needs_iverilog
def test_self_test_catches_injected_faults(tiny):
    from silicon.fault_campaign import run_named_faults
    res = run_named_faults(os.path.join(SIL, "gen", "tiny"))
    assert res["fault_free_pass"], "self-test must pass on a healthy chip"
    assert res["detected"] == res["injected"], res["missed"]
