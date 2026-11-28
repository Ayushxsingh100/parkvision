export DESIGN_NICKNAME = bay_engine
export DESIGN_NAME     = bay_engine
export PLATFORM        = sky130hd

export VERILOG_FILES        = ./designs/src/bay_engine/bay_engine.v
export VERILOG_INCLUDE_DIRS = ./designs/src/bay_engine
export SDC_FILE             = ./designs/$(PLATFORM)/$(DESIGN_NICKNAME)/constraint.sdc

export CORE_UTILIZATION = 30
export CORE_ASPECT_RATIO = 1
export CORE_MARGIN = 4
export PLACE_DENSITY = 0.45

export PWR_NETS_VOLTAGES  = "VDD 1.8"
export GND_NETS_VOLTAGES  = "VSS 0.0"
