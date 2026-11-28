# ParkVision silicon: bay-occupancy detector chip
#   make gen       generate the lot geometry headers from config/parking_slots.json
#   make verify    stream every video frame through the RTL and compare with Python
#   make test      cocotb unit tests + named fault injection (tiny lot)
#   make faults    sampled gate-level stuck-at campaign (BIST coverage estimate)
#   make synth     synthesise to SkyWater SKY130 standard cells (Yosys + ABC)
#   make all       everything above
# Needs: iverilog, verilator, yosys (apt install iverilog verilator yosys),
#        Python with requirements-live.txt + cocotb.

PY      ?= python
LIB_DIR := build/sky130hd
LIB     := $(LIB_DIR)/sky130_fd_sc_hd__tt_025C_1v80.lib
VFLAGS  := --cc --exe --build -O3 --x-assign fast --x-initial fast --no-timing \
           -Wall -Wno-WIDTHEXPAND -Wno-WIDTHTRUNC -Wno-UNUSEDPARAM -Wno-DECLFILENAME

.PHONY: all gen verify test faults synth clean

all: gen verify test faults synth

gen:
	$(PY) gen_bay_map.py --tiny

build/masks.bin build/software.json:
	$(PY) export_masks.py

build/obj/tb_frames: rtl/bay_engine.v tb/tb_frames.cpp gen/lot_a/bay_map.vh
	verilator $(VFLAGS) -Igen/lot_a --top-module bay_engine -Mdir build/obj \
	  rtl/bay_engine.v $(CURDIR)/tb/tb_frames.cpp -o tb_frames

verify: gen build/obj/tb_frames build/masks.bin
	./build/obj/tb_frames build/masks.bin 679 1100 720 69 777 > build/hw.txt
	$(PY) compare.py build/hw.txt build/software.json

test: gen
	$(PY) -m pytest -q tests/test_silicon.py

faults: gen
	$(PY) fault_campaign.py 300

$(LIB):
	rm -rf build/orfs
	git clone -q --depth 1 --filter=blob:none --sparse \
	  https://github.com/The-OpenROAD-Project/OpenROAD-flow-scripts.git build/orfs
	cd build/orfs && git sparse-checkout set flow/platforms/sky130hd/lib
	mkdir -p $(LIB_DIR) && cp build/orfs/flow/platforms/sky130hd/lib/sky130_fd_sc_hd__tt_025C_1v80.lib $(LIB)

synth: gen $(LIB)
	mkdir -p results
	yosys -q -l build/synth.log -p "read_verilog -Igen/lot_a rtl/bay_engine.v; \
	  synth -flatten -top bay_engine; dfflibmap -liberty $(LIB); abc -liberty $(LIB) -D 20000; \
	  opt_clean -purge; tee -o results/synth_stat.txt stat -liberty $(LIB); \
	  write_verilog -noattr build/bay_engine_sky130.v"
	@grep -E "Number of cells|Chip area" results/synth_stat.txt | tail -2

clean:
	rm -rf build
