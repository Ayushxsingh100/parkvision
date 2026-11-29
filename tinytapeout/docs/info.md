## How it works

This is the bay-counting chip from [ParkVision](https://github.com/Ayushxsingh100/parkvision), a smart parking
system, cut down to fit Tiny Tapeout: an 8-bay lot instead of 69, a 64 x 32 pixel frame instead of 1100 x 720.
The Verilog is the same `bay_engine.v`; only the generated bay map differs.

A camera's frame, already thresholded to edge pixels (1 = edge), is streamed in one pixel per clock in
raster order. For each pixel the chip finds which bay it belongs to (comparators and a small ROM) and adds
edge pixels to that bay's counter. After the last pixel it visits the 8 bays, one per clock: a bay looks
occupied when its count reaches the threshold, and it only changes its reported state after 3 frames in a
row disagree (hysteresis, so a person walking past does not flip a bay). The 8 results drive `uo[7:0]`,
one LED per bay.

A built-in self-test makes its own pseudo-random frames with an LFSR, folds every counter and decision
into a 32-bit signature (MISR) and compares it with the value predicted by a bit-exact Python model
(`0x54AD69CE`).

Bay layout in the 64 x 32 frame (each bay 8 x 6 pixels): bays 0 to 3 at x = 4, 20, 36, 52 on row y = 5,
bays 4 to 7 at the same x on row y = 21.

## How to test

1. Reset. Leave `uio[5:0]` at 0 to use the default threshold (8 edge pixels per bay).
2. Self-test: set `SHOW_STATUS` (ui[4]) = 1 and pulse `BIST_START` (ui[3]) for one clock. About 8,200
   clocks later `BIST_DONE` (uo[6]) goes high; `BIST_PASS` (uo[7]) must be 1. Reset afterwards.
3. Stream a frame: for 2,048 clocks drive `PIX_VALID` = 1 and `PIX` = the pixel, with `SOF` = 1 on the
   first pixel. Wait about 30 clocks. With `SHOW_STATUS` = 0, `uo[7:0]` shows which bays are occupied;
   with `SHOW_STATUS` = 1, `uo[3:0]` is the number of free bays and `uo[5]` toggles once per frame.
4. The first frame after reset is taken as it is; after that a bay changes only after 3 frames in a row.

The RP2040 on the demo board can generate the pixel stream; `test/test.py` shows the protocol.

## External hardware

None needed. Optional: 8 LEDs on the output PMOD to see the bays.
