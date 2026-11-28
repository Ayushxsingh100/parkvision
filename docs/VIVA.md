# Viva and interview preparation

Short, honest answers to the questions examiners and interviewers usually ask about this project. Every number here can be reproduced with the scripts in `tools/` and `tests/`.

## The big picture

**What problem does it solve?**
Drivers waste time circling for a bay; operators don't know occupancy, can't price by demand and can't enforce lot speed limits without loop sensors or radar. ParkVision does all of it from ordinary CCTV.

**Why soft computing and not just rules?**
The inputs are vague ("near", "busy aisle", "a bit over the limit") and the trade-offs are multi-objective. Fuzzy logic handles vagueness, GA and PSO search spaces too large to enumerate, and the LSTM learns temporal patterns that fixed rules miss.

**Why does the public site replay recorded results?**
Real-time YOLOv8 needs about 1.5 GB of RAM and constant CPU. Free hosting gives a fraction of that. The demo runs the identical pipeline offline and replays its output in sync with the videos. Everything downstream of the cameras runs live. `PARKVISION_MODE=live` runs it all in real time.

## Computer vision

**How is a bay judged free or occupied?**
Adaptive thresholding turns the frame into an edge map. Cars have many edges and empty asphalt few. If more than 17% of a bay's 104×44 px rectangle is edge pixels, it is occupied. On the reference frame the empty bays score at most 0.10 and the occupied at least 0.20, a clear margin.

**What stops flicker when someone walks past?**
Hysteresis: a bay only changes state after 3 consecutive frames agree (`tests/test_vision.py` checks this).

**What was wrong in the first version?**
The bay rectangles were badly calibrated (some sat in the driving aisle, many overlapped, 21/22 covered a hatched no-parking zone), so the count was wrong. They were re-measured against the painted lines: 69 bays, exact on the reference frame.

**How is speed measured, and why video time?**
The time a tracked car's centre crosses line A and line B, interpolated between frames: speed = distance / Δt × 3.6. Wall-clock time would make speed depend on how fast the computer runs YOLO, which the original version got wrong. For the overhead camera, a calibrated px-per-metre fallback measures tracks that don't span both lines.

**Why can't you read number plates in the demo?**
The lane camera looks straight down, so plates are not visible. The original version "read" the CCTV overlay text (CANERA01, ANNKE) as plates. Now OCR reads only the lower part of the car, masks overlay regions and accepts only valid Indian registration formats.

**Why DeepSORT and not just YOLO?**
Speed needs the *same* car in two different frames. DeepSORT keeps a stable ID using a Kalman filter for motion plus appearance features.

## Soft computing

**Fuzzy allocator: inputs, rules, output?**
Walking distance, aisle congestion and room to manoeuvre (from neighbouring bays), plus vehicle size. 12 Mamdani rules, min for AND, max aggregation, centroid defuzzification, giving a score from 0 to 100.

**How did you choose the membership boundaries?**
First by hand, then with PSO. The objective is *driver regret*: in random lot states, the extra seconds lost by taking the fuzzy pick instead of the truly fastest bay (walking at 1.3 m/s, crawling in busy aisles, manoeuvring into tight bays). Held-out regret dropped from 4.35 s to 3.03 s.

**Why a GA for batch allocation if greedy exists?**
Greedy is optimal for one car but not for a group: an early car can take the only roomy bay a later truck needed. The GA optimises the total. The How it works page shows both. When everyone has the same vehicle type they tie, which is expected.

**Is the pricing model really ANFIS?**
It has the five-layer ANFIS/TSK structure (fuzzification, rule firing, normalisation, linear consequents, weighted sum) and an online gradient update. But its parameters are hand-set, because there is no historical pricing data to train on. That is stated openly.

**How does PSO plan a route?**
Each particle is 4 waypoints. The cost is path length plus heavy penalties for points off the aisles (sampled every 6 px), extra cost for busy aisles and for sharp turns. Inertia falls from 0.9 to 0.4, c₁ = c₂ = 1.5. Tests check zero off-road samples for several bays.

**How good is the LSTM?**
Mean absolute error 2.81 percentage points for next-hour occupancy on 4 held-out weeks, against 4.55 for the seasonal baseline and 8.02 for persistence. Honest limitation: the data is synthetic (weekday and weekend profiles with daily variation, noise and event spikes), so these numbers show the method works, not real-world accuracy.

**Why NumPy inference instead of PyTorch on the server?**
PyTorch adds over a gigabyte. The forward pass of a small LSTM is a few matrix multiplications. The training script checks that the NumPy output matches PyTorch (largest difference about 7e-8).

## Custom silicon (for semiconductor / VLSI interviews)

**Why put the bay counter in hardware?**
It is the step that touches every pixel: 792,000 per frame. In hardware it costs one clock per pixel, with no CPU, so a 50 MHz chip handles 63 frames per second, and a camera could ship with it built in. It is also simple and well-defined, which makes it a good first chip.

**Walk me through the architecture.**
The pixel stage tracks (x, y) and finds the bay with column comparators, row comparators and a small ROM, all generated from the same JSON the software uses. The count stage has 69 13-bit counters and one shared incrementer. Only one pixel arrives per clock, so 69 adders would waste area. The sweep stage runs after the last pixel, one bay per clock, during the camera's blanking time. It applies threshold and hysteresis and clears the counter. That costs 69 cycles, against 792,000 for the frame.

**How do you know it is correct?**
Three layers. (1) A bit-exact Python model of the chip is checked against the real software detector. (2) The RTL is simulated with Verilator on all 679 video frames: 46,851 bay decisions, zero mismatches with the software. (3) cocotb unit tests hit the edge cases: count exactly at the threshold, hysteresis needing 3 frames, pixels outside bays ignored, overrun, and self-test followed by normal operation.

**Explain the built-in self-test.**
An LFSR generates pseudo-random test frames inside the chip, and a MISR compresses every bay's count and decision into a 32-bit signature. If the signature equals the golden value from the Python model, the chip passes. My first version used one frame at 25% density. Fault injection showed it missed a stuck top counter bit (counts never reached 4,096) and a hysteresis flip stuck at 0 (one frame never triggers a flip). So it now runs 4 frames at 6, 94, 50 and 25% density. That catches all 10 named faults and about 85% of random gate-level stuck-at faults.

**Why not 100% fault coverage?**
Some logic only works in normal mode: the external pixel input, the configurable threshold and the read port. The self-test never drives those. A production chip would add scan chains and ATPG test patterns on top of BIST to cover them. That's the natural next step.

**What are the synthesis results, and what's missing?**
7,923 SKY130 HD cells, 1,255 flip-flops, 0.079 mm² of cell area, about 5.2 ns of logic delay against a 20 ns clock. These numbers are before layout. Routing adds wire delay and the die is larger than the cell area. The OpenLane flow (config in `silicon/openlane`) does placement, clock-tree synthesis, routing, STA, DRC and LVS to produce the GDS.

**What would you improve?**
Run the full OpenLane flow and close timing at 100 MHz. Add scan insertion for higher coverage. Move the adaptive-threshold preprocessing on-chip with line buffers. Replace the 69-counter register bank with an SRAM macro to cut area.

## Engineering

**How do pages update live?** Socket.IO (WebSockets) pushes bay changes, speed readings and bookings.

**Two people book the same bay at once?** The reservation is checked and written atomically under a lock at payment time. The second payer gets a clear 409 error and is not charged (`test_race_two_orders_one_bay`).

**Security?** bcrypt password hashes, signed JWTs that expire after 8 hours, rate-limited login and booking, admin-only data endpoints, masked plates on public pages, no secrets in the repo, debug off by default.

**What would you do next?** Real payment gateway with signature verification; PostgreSQL; train the LSTM and ANFIS on logged data; a plate camera at the barrier for ANPR entry and exit; multi-lot support.
