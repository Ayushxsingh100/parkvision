# Physical design (layout) with OpenLane 2

Turns the verified RTL into a chip layout (GDSII) on SkyWater SKY130 and reports
area, timing after routing (with real wire delays) and power.

The committed layout results (`silicon/results/layout.json`, `silicon/layout/bay_engine.gds.gz`)
were produced with OpenROAD-flow-scripts, see `silicon/layout/run_orfs.sh`. OpenLane 2
is an alternative, more automated flow (it also runs Magic DRC and Netgen LVS). To
use it on your own machine:

```bash
# one-time: Docker Desktop (Windows/macOS) or Docker Engine (Linux) must be running
pip install openlane              # OpenLane 2
cd silicon && make gen            # generate gen/lot_a/bay_map.vh first
openlane --dockerized openlane/config.json
```

Results appear under `openlane/runs/<timestamp>/`:
* `final/gds/bay_engine.gds` - the layout; open it with KLayout to take a screenshot
* `final/metrics.json` - die area, worst setup slack, power, wire length
* `reports/` - timing (STA), DRC and LVS reports

Then update `silicon/results/layout.json` and run `python silicon/summarize.py`; the
How it works page reads its numbers from `silicon/results/summary.json`.
