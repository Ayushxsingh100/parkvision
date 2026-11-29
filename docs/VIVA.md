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
It is the step that touches every pixel: 792,000 per frame. In hardware it costs one clock per pixel, with no CPU, so at its 40 MHz sign-off clock it handles 50 frames per second, twice what a 25 frames/s camera needs, and a camera could ship with it built in. It is also simple and well-defined, which makes it a good first chip.

**Is the chip connected to the parking system, or separate?**
Connected. Verilator compiles the Verilog into C++, I wrap it in a small C API and build a shared library, and Python calls it with ctypes. Each video frame is cleaned up in software, then streamed into the simulated chip one pixel per clock; Python reads the free count and each bay's result from the chip's pins. That object has the same interface as the software detector, so one setting switches the engine. The demo's bay map was generated this way, and the script compared chip and software on every frame: 46,851 bay checks, zero mismatches. The chip also runs its self-test at start-up and the system falls back to Python if it fails or cannot be built.

**How does the chip run in a browser?**
Yosys converts the Verilog into C++ with its cycle-accurate simulator, CXXRTL. I wrap it in a small C API (stream pixels, clock idle cycles, read pins and registers) and compile it with clang to WebAssembly, about 100 KB. JavaScript writes a frame's edge pixels into the module's memory, clocks the chip in chunks between screen refreshes, and reads the 69 counters, the FSM state and the sweep index to draw them. I first tried compiling the Verilator model, but Verilator 5's runtime needs threads, which the WebAssembly C++ library does not have. Using CXXRTL instead gave a second, independent simulator: I ran the same `.wasm` on all 679 frames, with zero mismatches. So Python, Verilator and CXXRTL all agree. In the browser it does a frame in about 0.3 s, against 19.8 ms for the real chip at its 40 MHz sign-off clock.

**Why split the work like that, software cleanup and hardware counting?**
That is how a smart-camera SoC is usually divided: an image signal processor does filtering, a fixed-function block does the per-pixel counting. Moving the adaptive threshold on-chip would need line buffers (a few rows of SRAM); that is listed as future work.

**Walk me through the architecture.**
The pixel stage tracks (x, y) and finds the bay with column comparators, row comparators and a small ROM, all generated from the same JSON the software uses. The count stage has 69 13-bit counters and one shared incrementer. Only one pixel arrives per clock, so 69 adders would waste area. The sweep stage runs after the last pixel, one bay per clock, during the camera's blanking time. It applies threshold and hysteresis and clears the counter. That costs 69 cycles, against 792,000 for the frame.

**How do you know it is correct?**
Three layers. (1) A bit-exact Python model of the chip is checked against the real software detector. (2) The RTL is simulated with Verilator on all 679 video frames: 46,851 bay decisions, zero mismatches with the software. (3) cocotb unit tests hit the edge cases: count exactly at the threshold, hysteresis needing 3 frames, pixels outside bays ignored, overrun, and self-test followed by normal operation.

**Explain the built-in self-test.**
An LFSR generates pseudo-random test frames inside the chip, and a MISR compresses every bay's count and decision into a 32-bit signature. If the signature equals the golden value from the Python model, the chip passes. My first version used one frame at 25% density. Fault injection showed it missed a stuck top counter bit (counts never reached 4,096) and a hysteresis flip stuck at 0 (one frame never triggers a flip). So it now runs 4 frames at 6, 94, 50 and 25% density. That catches all 10 named faults and 82% of 300 random gate-level stuck-at faults.

**Why isn't the self-test enough? How is the chip tested in the factory?**
The self-test never drives the logic that only works in normal mode: the external pixel input, the configurable threshold and the read port. So it catches about 82% of stuck-at faults. I added full scan: every one of the 1,255 flip-flops is a SkyWater scan flip-flop (a mux in front of D), chained in placement order so a tester can shift any state in and the result out. That costs +10.8% logic area. Then I wrote the ATPG myself: random patterns graded by a C++ fault simulator, then a SAT solver for each fault that is left. 908 patterns detect 19,452 of 19,518 stuck-at faults (99.66%). For the other 66 the SAT solver proves no input pattern can ever expose them, so they sit in redundant logic: test coverage of detectable faults is 100%, with nothing aborted. One chip takes about 1.14 million clocks to test, 28.5 ms at 40 MHz.

**How do you know your ATPG is right? You wrote it yourself.**
I checked it against a real scan chain rather than my own model. A script writes the gate netlist with every flip-flop as a mux-D scan flop in one 1,255-long chain, and an Icarus Verilog testbench shifts each pattern in, clocks once, shifts the result out and compares. 24 patterns matched the model exactly. Then I injected 25 stuck-at faults with `force`, 5 of them ones the SAT solver had called undetectable: the tester caught or missed every one exactly as the fault simulator predicted.

**Walk me through the physical design.**
OpenROAD-flow-scripts on SKY130 HD: floorplan at 30% target utilization, power grid, global placement, buffering and sizing, detailed placement, clock-tree synthesis, global and detailed routing, parasitic extraction. The optimiser works with the slow-hot library (ss, 100 °C, 1.60 V) so the layout is built for worst-case silicon, with 40% margins on slew and load so routed wires still meet the limits. The final chip, with scan, is 531 × 531 µm (0.28 mm²), 8,552 cells, 42% utilization, zero routing DRC and antenna violations.

**What does "signed off" mean for your chip?**
Four checks a foundry asks for, all on the final layout. Timing with OpenSTA and the extracted wire parasitics at the standard corners: slow-hot, typical, fast-cold and fast-hot. Setup, hold, max slew and max load are all met, with worst setup slack +4.11 ns on slow silicon and worst hold slack +0.23 ns on fast silicon. Design rules with Magic and SkyWater's full rule deck: 0 violations. Layout versus schematic: Magic extracts the transistors from the GDS and Netgen compares them with the gate netlist plus SkyWater's transistor models of every cell: "Circuits match uniquely", 8,552 cells and 8,695 nets. Antenna: 0. I also checked a fifth corner, slow and cold, where SkyWater 130 is slower still because of temperature inversion. There it runs at 39.6 MHz with 39 slow-switching pins, so I say plainly it is not signed off at that corner.

**What is temperature inversion?**
At low supply voltage, cold transistors can be slower than hot ones. Cooling raises carrier mobility, which speeds a transistor up, but it also raises the threshold voltage, which slows it down. Near 1.6 V there is little overdrive left above the threshold, so the threshold effect wins. So for SKY130 the slowest corner is slow process, low voltage and cold, not hot.

**Something went wrong, what did you do?**
Several times, and each one is a good story. (1) The first routing run failed on congestion: the counter bank had two 69-way read multiplexers, one for counting and one for the sweep. They never work in the same clock, so I merged them into one shared port; area fell 10% and it routed. (2) At sign-off the slow corner missed timing by 1.64 ns, because the layout had been optimised for typical silicon. I re-ran layout with the slow-corner library driving the optimiser, and set the clock at 40 MHz from the requirement (25 frames/s × 792,000 pixels is about 20 MHz) instead of chasing 50 MHz. (3) Magic found 208 DRC errors, all licon.8a, all inside two standard cells (`buf_16` and `a2111oi_0`). I checked every cell type on its own and found the 2022 flow ships an old copy of the SkyWater cell layouts; the current library is fixed, so I merged that. (4) One net was still too slow after routing because its driver was already the biggest size, so I did an ECO: inserted a buffer after clock-tree synthesis and re-routed. (5) LVS failed on net count, with devices equal. The extra nets were floating power pins: buffers added late in the 2022 flow never had their power connections recorded in its database, so the netlist export left those pins unconnected, while in the layout the cells connect to the rails by abutment. Connecting them in the export gave a clean match.

**Pre-layout vs post-layout timing?**
ABC estimated about 5.5 ns of logic delay at the typical corner. After routing with extracted parasitics the typical-corner limit is 80.7 MHz (about 12.4 ns), and on slow silicon 47.9 MHz. Wires roughly doubled the delay, mostly across the wide counter multiplexer, and the slow corner adds another 70%. That's why sign-off timing is done after routing, at every corner.

**What's still missing before tape-out?**
I/O pads and a padframe (or a harness such as an open-source shuttle wrapper), realistic power from simulated switching activity instead of the default, signing off the slow-cold corner too, and running the KLayout manufacturing deck as a second DRC opinion (my KLayout build has no Ruby, which that deck needs). For a small real tape-out I packaged an 8-bay version for Tiny Tapeout: same `bay_engine.v`, about 1,080 cells, two tiles, with cocotb tests passing.

**What would you improve?**
Pipeline the counter read so the chip closes 50 MHz or more at every corner, including slow-cold. Replace the 69 × 13 flip-flop counter bank with an SRAM macro (with memory BIST) to cut area and the big multiplexer. Split the scan chain into several shorter chains to cut test time. Move the adaptive-threshold preprocessing on-chip with line buffers.

## Engineering

**How do pages update live?** Socket.IO (WebSockets) pushes bay changes, speed readings and bookings.

**Two people book the same bay at once?** The reservation is checked and written atomically under a lock at payment time. The second payer gets a clear 409 error and is not charged (`test_race_two_orders_one_bay`).

**Security?** bcrypt password hashes, signed JWTs that expire after 8 hours, rate-limited login and booking, admin-only data endpoints, masked plates on public pages, no secrets in the repo, debug off by default.

**What would you do next?** Real payment gateway with signature verification; PostgreSQL; train the LSTM and ANFIS on logged data; a plate camera at the barrier for ANPR entry and exit; multi-lot support.
