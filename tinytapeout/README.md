# ParkVision bay_engine for Tiny Tapeout

An 8-bay version of ParkVision's bay-counting chip, packaged for [Tiny Tapeout](https://tinytapeout.com)
(SkyWater 130 nm shuttles). Same `bay_engine.v` as the full chip, different generated bay map.

- `src/project.v` - the Tiny Tapeout top module `tt_um_ayushxsingh100_bay_engine`
- `src/bay_engine.v` - copied from `silicon/rtl/` with the 8-bay map inlined (`python silicon/gen_bay_map.py --tt8 && python tinytapeout/sync.py`)
- `test/` - cocotb tests: self-test passes, and 10 frames with cars arriving and leaving match the software rule
- `info.yaml`, `docs/info.md` - project info and datasheet text

Size: about 1,080 SKY130 cells (10,800 um2), so it is set to 1x2 tiles.

## Run the tests

    cd test && make        # needs cocotb and Icarus Verilog

## Submit it (your decision; shuttles cost money)

1. On GitHub, create a new repository from the template `TinyTapeout/ttsky-verilog-template`
   ("Use this template"). The template brings the GitHub Actions that build the chip layout.
2. Copy `info.yaml`, `docs/info.md`, `src/` and `test/test.py` from this folder into it. In the template's
   `test/Makefile`, set `PROJECT_SOURCES = project.v bay_engine.v`.
3. Push. In the repository's Actions tab the `gds` workflow hardens the design with LibreLane and
   checks it; `test` runs the cocotb tests. Both must be green. (Enable GitHub Pages to see the layout.)
4. When a shuttle is open, sign in at app.tinytapeout.com, add the repository and pay for the tiles
   (check the current price and any free-tile offers, for example for IEEE members or competitions).
