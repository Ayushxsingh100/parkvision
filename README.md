# ParkVision

**Smart parking and traffic monitoring with computer vision and soft computing.**

ParkVision watches a car park through two cameras. It works out which of the 69 bays are free, measures how fast cars drive on the entry lane, prices a bay according to demand, recommends the best bay for each driver, plans the route to it and forecasts how busy the lot will be over the next 24 hours.

**Live demo:** _add your Render URL here_ &nbsp;·&nbsp; ![tests](https://github.com/Ayushxsingh100/parkvision/actions/workflows/tests.yml/badge.svg)

![Overview page: live bay map, cameras, tariff board and forecast](docs/screenshots/overview.png)

## What you can do

| Page | What it does |
|---|---|
| **Overview** `/` | Live map of Lot A drawn from the camera's bay calibration, both annotated camera feeds, current tariff, entry-lane speeds and a 24-hour occupancy forecast. Updates in real time over WebSockets. |
| **Book a bay** `/book` | Pick a bay on the map or let the fuzzy allocator choose. See the demand-based price, pay (simulated), get a ticket with a QR code and a route to your bay. |
| **Gate desk** `/gate` | Issue a walk-in ticket, with an explanation of why the price is what it is. Printable A6 PDF with QR code. |
| **How it works** `/how-it-works` | Every algorithm explained, each with a live, interactive demo running the real code. |
| **Admin** `/admin` | Sign-in required. Bookings, tickets, violations, close bays for maintenance, set the weather input, re-tune the allocator with PSO, CSV exports. |
| **Verify** `/verify/<ticket>` | Target of the QR code: shows whether a ticket is genuine, valid, expired or cancelled. |

<p>
  <img src="docs/screenshots/booking.png" width="62%" alt="Booking confirmed with ticket and PSO route drawn on the map">
  <img src="docs/screenshots/mobile.png" width="20%" alt="Overview on a phone">
  <img src="docs/screenshots/ticket.png" width="15%" alt="PDF ticket with QR code">
</p>

## How it works

```
 Cameras ──► Vision pipeline ─────────────► Flask + Socket.IO ──► Browser pages
             • YOLOv8 vehicle detection       • bookings, tickets     (real-time)
             • DeepSORT tracking              • admin, CSV export
             • two-line / displacement speed
             • pixel-counting bay occupancy      Decisions (soft computing)
               with hysteresis                   • Mamdani fuzzy bay recommendation (PSO-tuned)
                                                 • Genetic algorithm batch allocation
                                                 • ANFIS-structured TSK pricing
                                                 • PSO route planning
                                                 • LSTM 24-hour forecast
                                                 • Fuzzy speed-violation classifier
```

| Module | Technique | File | Status |
|---|---|---|---|
| Bay occupancy | Adaptive threshold + pixel count per calibrated bay, 3-frame hysteresis | `detection/parking_slot_detector.py` | 69/69 bays correct on the reference frame (`tests/test_vision.py`) |
| Vehicle detection and tracking | YOLOv8 (COCO car/motorcycle/bus/truck) + DeepSORT | `detection/vehicle_detector.py`, `tracker.py` | Working |
| Speed | Two-line tripwire on video time with sub-frame interpolation; calibrated-displacement fallback for overhead cameras | `detection/speed_detector.py` | Working, unit-tested on synthetic tracks |
| Speed violations | Mamdani fuzzy classifier: amount over the limit × measurement reliability | `soft_computing/violation_evaluator.py` | Working |
| Number plates | EasyOCR on the lower part of the vehicle, overlay masking, Indian-format validation | `detection/plate_detector.py` | Live mode only. The demo cameras look straight down, so no plates are readable there |
| Bay recommendation | Mamdani fuzzy inference (12 rules, centroid), vectorised NumPy | `soft_computing/fuzzy_allocation.py` | Working |
| Fuzzy tuning | PSO minimising driver regret against a time model, on simulated lot states | `soft_computing/pso_tuner.py`, `tools/tune_fuzzy.py` | Held-out regret 4.35 s → 3.03 s |
| Batch allocation | Genetic algorithm (tournament, order crossover, swap mutation, elitism), compared with greedy | `soft_computing/ga_optimizer.py`, `backend/lot.py` | Working |
| Pricing | TSK fuzzy model with ANFIS structure: 4 Gaussian-fuzzified inputs, 8 rules, multiplier clamped to 0.70–2.50× | `soft_computing/anfis_pricing.py` | Working. Parameters are hand-set (no real price data to train on) |
| Routing | PSO over 4 waypoints; cost = length + off-road + aisle congestion + sharp turns, checked every 6 px | `soft_computing/pso_router.py` | 0 off-road samples on all tested bays |
| Forecast | 2-layer LSTM on 6-hour windows, trained in PyTorch, NumPy inference on the server | `soft_computing/occupancy_forecaster.py`, `tools/train_forecaster.py` | Test MAE 2.81 pts vs 4.55 seasonal / 8.02 persistence (synthetic data) |

### Custom silicon: the bay counter as a chip

`silicon/` holds a hardware version of the bay-occupancy stage, written in Verilog and taken all the way to a routed layout on the SkyWater SKY130 process. **The website runs on it:** the bay map you see in the demo was produced by the chip, not by the Python counter.

<p>
  <img src="docs/screenshots/layout.jpg" width="49%" alt="Routed layout of the bay-occupancy chip">
  <img src="docs/screenshots/silicon.png" width="49%" alt="Chip block diagram and results on the How it works page">
</p>

- **Chip mode.** Verilator compiles the RTL into a shared library (`silicon/chipsim/bay_engine_capi.cpp`), and `silicon/chip_engine.py` drives its clock and pins from Python. `ChipBayDetector` has the same interface as the software detector, so the camera pipeline switches with one setting: `"engine": "chip"` in `cameras.json`, or `PARKVISION_BAY_ENGINE=chip|python|auto`. Software does the image clean-up (grey, blur, adaptive threshold); the chip does the counting, threshold and hysteresis, as it would inside a smart camera. The chip runs its self-test at start-up and the system falls back to Python if the chip cannot be built. `tools/chip_timeline.py` regenerated the public demo's bay timeline on the chip, checking every frame against Python on the way (46,851 bay checks, 0 mismatches, about 0.8 million chip clock cycles per frame, about 0.1 s per frame in simulation).
- **Streaming design.** One edge pixel per clock. A bay lookup (comparators and a ROM generated from `config/parking_slots.json`) feeds 69 13-bit counters through a single shared read/write port. During the camera's blanking time, a sweep visits one bay per clock, applies the threshold and 3-frame hysteresis, and clears the counter.
- **Verified bit-for-bit.** All 679 video frames streamed through a Verilator simulation: **46,851 bay decisions, 0 mismatches** with the Python detector. Five cocotb unit tests cover the threshold boundary, hysteresis, overrun and self-test.
- **Built-in self-test.** An LFSR generates 4 test frames (6, 94, 50 and 25% ones, so every counter bit toggles and hysteresis flips). A 32-bit MISR compresses the results against a golden signature from the bit-exact Python model (`silicon/model.py`). All 10 hand-picked stuck-at faults are caught, and 82% of 300 randomly sampled gate-level faults (the rest are mostly normal-mode-only paths such as the read port; see `silicon/results/fault_campaign.json`).
- **Place and route** (OpenROAD-flow-scripts, sky130_fd_sc_hd, 50 MHz target):

  | Metric | Result |
  |---|---|
  | Die | 505 × 505 µm (0.26 mm²), 39% utilization |
  | Logic cells | about 7,800 (1,255 flip-flops) |
  | Setup / hold after routing with extracted parasitics | met, worst slack +8.37 ns; 0 hold violations |
  | Fastest clock this layout supports | about 85 MHz (about 107 frames/s at 1100×720) |
  | Routing DRC / antenna violations | 0 / 0 |
  | Power at 50 MHz (default switching activity) | about 15 mW |

  The first routing attempt failed on congestion. Merging the counting and sweep paths into one shared counter port cut logic area by 10% and the design then routed with zero violations. Pre-layout, ABC estimated about 5.5 ns of logic delay. After routing, the real worst path is about 11.6 ns: wires matter.
- **Not done:** transistor-level LVS, full Magic DRC sign-off and I/O pads. This is a routed core block, not a tape-out-ready chip. The GDS is in `silicon/layout/bay_engine.gds.gz` (open it with KLayout).

```bash
sudo apt install iverilog verilator yosys      # or the equivalent on your OS
pip install -r requirements-live.txt cocotb
cd silicon && make all                          # gen, verify, test, faults, synth
python -m silicon.chip_engine --build           # compile the chip into a library Python can call
python tools/chip_timeline.py                   # regenerate the demo's bay map on the chip
ORFS=/path/to/OpenROAD-flow-scripts silicon/layout/run_orfs.sh   # place and route
```

### Demo mode and live mode

- **Live mode** runs the vision pipeline on the camera sources inside the server. It needs about 1.5 GB of RAM and a decent CPU or a GPU.
- **Demo mode** (the default, used for the public site) runs the *same* pipeline once, offline (`tools/precompute_demo.py`). That saves annotated H.264 videos and a timeline of detected bay states and speed readings. The server replays the timeline in a loop, in step with the videos the browser plays. Everything after the cameras (bookings, pricing, recommendations, routing, forecasts, violations) runs live. Memory use is about 115 MB and the install about 225 MB, so it fits on free hosting.

## Run it

**Demo mode** (Python 3.10–3.12):

```bash
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
ADMIN_PASSWORD=choose-one python run.py                  # Windows: set ADMIN_PASSWORD=choose-one
```

Open http://localhost:5000. Admin user is `admin` with the password you set. If you don't set one, a random password is printed at start-up.

**Live mode** (real-time YOLOv8 + DeepSORT):

```bash
pip install torch torchvision --index-url https://download.pytorch.org/whl/cpu   # CPU build, avoids a multi-GB CUDA download
pip install -r requirements-live.txt
PARKVISION_MODE=live python run.py
```

YOLO weights download automatically into `models/` on first use. To use a real camera, set `"source"` in `cameras.json` to an RTSP URL (for example `rtsp://user:pass@192.168.1.20/stream1`) or a webcam index (`"0"`).

**Offline tools** (need `requirements-live.txt`):

| Command | What it does |
|---|---|
| `python tools/precompute_demo.py` | Re-run the vision pipeline on `videos/` and rebuild the demo videos and timeline |
| `python tools/train_forecaster.py` | Train the LSTM and print its error against two baselines |
| `python tools/tune_fuzzy.py` | PSO-tune the fuzzy allocator; writes `backend/config_optimized.json` |
| `python tools/slot_picker.py` | Click to define bay rectangles for a new camera view |
| `pytest -q` | Run the test suite (36 tests; +2 hardware tests when iverilog and cocotb are installed) |
| `cd silicon && make all` | Chip: verify against Python on every frame, unit and fault tests, SKY130 synthesis |

## Deploy for free (Render)

1. Push this repository to GitHub.
2. On [render.com](https://render.com): **New → Blueprint**, then pick the repository. `render.yaml` sets everything up.
3. When asked, enter an `ADMIN_PASSWORD`. `SECRET_KEY` is generated for you.

Free Render services sleep after 15 minutes without visitors and take about a minute to wake. Their disk is temporary, so demo bookings reset on every restart. A `Dockerfile` is included for any container host.

**Must stay at one worker** (`-w 1`): bookings and camera state live in one process.

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `PARKVISION_MODE` | `demo` | `demo` or `live` |
| `SECRET_KEY` | random per start | Signs admin tokens. Set it in production |
| `ADMIN_USERNAME` / `ADMIN_PASSWORD` | `admin` / random | First admin account |
| `APP_TIMEZONE` | `Asia/Kolkata` | Time zone for prices, tickets and forecasts |
| `SPEED_LIMIT_KMPH` | `10` | Lot speed limit |
| `OVERSTAY_MINUTES` | `240` | Overstay rule, live cameras only |
| `DATA_DIR` | `tmp/data` | Where bookings, tickets and logs are stored |

## Project structure

```
backend/          Flask app, auth, storage, camera runtime (demo replay + live), PDF tickets
detection/        bay occupancy, YOLOv8, DeepSORT, speed, number plates
soft_computing/   fuzzy allocator, PSO tuner, GA, ANFIS pricing, PSO router, LSTM, violation FIS
silicon/          Verilog chip for bay counting: RTL, bit-exact model, Verilator + cocotb tests,
                  BIST fault campaign, SKY130 synthesis, place-and-route config, routed GDS,
                  chip_engine.py (the compiled chip as the system's bay detector)
templates/ static/  the web interface (no build step; vanilla JS + Socket.IO)
config/           bay calibration (parking_slots.json)
demo_data/        timeline produced by tools/precompute_demo.py (bay states: tools/chip_timeline.py)
videos/           source clips          tools/   offline scripts          tests/   pytest suite
```

## Security notes

- Admin endpoints require a signed, 8-hour JWT; passwords are bcrypt-hashed; logins are rate-limited.
- Public pages never show names or phone numbers, and number plates are masked.
- No secrets in the repository; debug mode is off unless `FLASK_DEBUG=1`.
- Payments are **simulated**. A real gateway (such as Razorpay) should confirm payment server-to-server with a signature check before `/api/bookings/<ref>/pay` reserves the bay.

## Limitations

- The LSTM is trained on synthetic demand profiles. With real logged occupancy, re-run `tools/train_forecaster.py`.
- The pricing model has ANFIS structure, but its parameters are set by hand. The online update method exists but isn't connected to real data.
- The demo lane clip is slow car-park traffic (5–13 km/h), so certified fines are rare. Use the classifier on the How it works page to see the full range.
- Storage is JSON files: simple and fine for one lot. For many lots, move to PostgreSQL.
- Bay calibration is per camera view; a new camera needs `tools/slot_picker.py`.

## Credits and licences

- Originally started as a team project with [@Adityasengar18888](https://github.com/Adityasengar18888); rebuilt and extended by Ayush Kumar Singh.
- Entry-lane clip: `car-detection.mp4` from [Intel IoT DevKit sample videos](https://github.com/intel-iot-devkit/sample-videos), CC BY 4.0.
- Lot clip and reference image (`videos/parking_lot.mp4`, `carParkImg.png`): carried over from the original project. They appear to come from the CVZone parking-space-counter tutorial; check the source's terms before commercial use.
- [Overpass](https://github.com/RedHatOfficial/Overpass) typeface, SIL Open Font License. Socket.IO client, MIT.
- SkyWater SKY130 PDK and standard cells (Apache 2.0), via OpenROAD-flow-scripts. Open-source EDA: Icarus Verilog, Verilator, Yosys, cocotb, OpenROAD, KLayout.
- Live mode uses [Ultralytics YOLOv8](https://github.com/ultralytics/ultralytics) (AGPL-3.0), DeepSORT-realtime and EasyOCR. Demo mode does not include them.

Code: MIT licence, see `LICENSE`.
