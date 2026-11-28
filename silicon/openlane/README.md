# Physical design (layout) with OpenLane 2

Turns the verified RTL into a chip layout (GDSII) on SkyWater SKY130 and reports
area, timing after routing (with real wire delays) and power.

This step needs the full OpenROAD toolchain. It was **not** run in the environment
where this project was built, so no layout numbers are claimed yet. Run it on your
own machine:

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

Then copy the key numbers into `silicon/results/summary.json` and the screenshot to
`docs/screenshots/layout.png`, and they appear on the How it works page.
