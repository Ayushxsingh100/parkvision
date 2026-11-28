"""
Compare the chip simulation with the software detector, bay by bay, frame by frame.

    python silicon/compare.py silicon/build/hw.txt silicon/build/software.json
Exit code 0 only if every bay in every frame matches and both self-tests passed.
"""

import json
import re
import sys


def main(hw_path, sw_path):
    sw = json.load(open(sw_path))["frames"]
    hw, bist = [], []
    for line in open(hw_path):
        m = re.match(r"F (\d+) free=(\d+) sig=\w+ bays=([01]+)", line)
        if m:
            hw.append((int(m.group(2)), m.group(3)))
        elif line.startswith("BIST"):
            bist.append("pass=1" in line)
    checks = mismatches = free_mismatch = 0
    first_bad = None
    for i, (free, bays) in enumerate(hw):
        ref = sw[i]
        for b, (h, s) in enumerate(zip(bays, ref["occupied"])):
            checks += 1
            if h != s:
                mismatches += 1
                first_bad = first_bad or (i, b + 1, h, s)
        free_mismatch += free != ref["free"]
    result = {
        "frames": len(hw), "bays_per_frame": len(hw[0][1]) if hw else 0,
        "bay_checks": checks, "bay_mismatches": mismatches,
        "free_count_mismatches": free_mismatch, "bist_passed": all(bist) and len(bist) == 2,
        "first_mismatch": first_bad,
    }
    print(json.dumps(result, indent=2))
    return 0 if mismatches == 0 and free_mismatch == 0 and result["bist_passed"] and hw else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2]))
