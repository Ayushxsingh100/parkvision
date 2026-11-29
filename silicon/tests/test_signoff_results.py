"""The committed sign-off and test results must describe a clean, testable chip."""

import json
import os

import pytest

RES = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "results")
STANDARD = ["ss_100C_1v60", "tt_025C_1v80", "ff_n40C_1v95", "ff_100C_1v95"]


def load(name):
    path = os.path.join(RES, name)
    if not os.path.exists(path):
        pytest.skip(f"{name} not generated")
    return json.load(open(path))


def test_timing_clean_at_standard_corners():
    t = load("signoff.json")["timing"]
    for c in STANDARD:
        assert t[c]["setup_worst_slack_ns"] >= 0, c
        assert t[c]["hold_worst_slack_ns"] >= 0, c
        assert t[c]["max_slew_violations"] == 0, c
        assert t[c]["max_cap_violations"] == 0, c


def test_drc_and_lvs_clean():
    s = load("signoff.json")
    assert s["drc_magic"]["violations"] == 0
    lvs = s["lvs"]
    assert lvs["result"].startswith("Circuits match uniquely")
    assert lvs["devices_layout"] == lvs["devices_netlist"]
    assert lvs["nets_layout"] == lvs["nets_netlist"]
    assert lvs["pin_mismatches"] == 0


def test_layout_summary_matches_signoff():
    lay = load("layout.json")
    s = load("signoff.json")
    assert lay["routing_drc_violations"] == 0 and lay["antenna_violations"] == 0
    assert lay["scan_flip_flops"] == 1255
    assert lay["standard_cells_logic"] == s["lvs"]["devices_layout"]
    assert lay["setup"]["worst_slack_ns"] == s["timing"]["ss_100C_1v60"]["setup_worst_slack_ns"]


def test_atpg_results_consistent():
    d = load("dft.json")
    f = d["faults"]
    assert f["detected"] + f["undetected"] == f["total"]
    assert f["undetected"] == f["redundant_proven"]          # every missed fault is proven undetectable
    assert f["aborted"] == 0
    assert d["test_coverage_pct"] == 100.0
    assert d["fault_coverage_pct"] >= 99.0
    chk = d["scan_chain_check"]
    assert chk["good_chip_mismatches"] == 0
    assert chk["fault_predictions_confirmed"] == chk["faults_injected"]
