/*
 * Copyright (c) 2026 Ayush Kumar Singh
 * SPDX-License-Identifier: Apache-2.0
 *
 * ParkVision bay_engine, Tiny Tapeout edition.
 * The same bay_engine.v as the full 69-bay chip, compiled for an 8-bay lot
 * (64 x 32 pixel frame, 2 rows x 4 bays). Pixels of a thresholded camera frame
 * are streamed in one per clock; the chip counts edge pixels per bay, applies a
 * threshold and 3-frame hysteresis, and drives one output pin per bay.
 */

`default_nettype none

module tt_um_ayushxsingh100_bay_engine (
    input  wire [7:0] ui_in,    // Dedicated inputs
    output wire [7:0] uo_out,   // Dedicated outputs
    input  wire [7:0] uio_in,   // IOs: Input path
    output wire [7:0] uio_out,  // IOs: Output path
    output wire [7:0] uio_oe,   // IOs: Enable path (active high: 0=input, 1=output)
    input  wire       ena,      // always 1 when the design is powered, so you can ignore it
    input  wire       clk,      // clock
    input  wire       rst_n     // reset_n - low to reset
);
  // ---- constants ----
  localparam integer CNTW = 6;          // from bay_map.vh
  localparam integer IDW  = 4;
  localparam [CNTW-1:0] DEFAULT_THRESHOLD = 6'd8;
  // ---- end constants ----

  wire pix         = ui_in[0];
  wire pix_valid   = ui_in[1];
  wire sof         = ui_in[2];
  wire bist_start  = ui_in[3];
  wire show_status = ui_in[4];
  // uio[5:0] = occupancy threshold in edge pixels; 0 selects the built-in default
  wire [CNTW-1:0] threshold = (uio_in[CNTW-1:0] == {CNTW{1'b0}}) ? DEFAULT_THRESHOLD : uio_in[CNTW-1:0];

  wire            frame_done, busy, overrun, bist_done, bist_pass, rd_occupied;
  wire [IDW-1:0]  free_count;
  wire [31:0]     signature;
  reg  [2:0]      scan_bay;
  reg  [7:0]      lights;
  reg             frame_toggle;

  bay_engine core (
      .clk(clk), .rst_n(rst_n),
      .sof(sof), .pix_valid(pix_valid), .pix(pix), .cfg_threshold(threshold),
      .frame_done(frame_done), .free_count(free_count),
      .rd_bay({{(IDW-3){1'b0}}, scan_bay}), .rd_occupied(rd_occupied),
      .busy(busy), .overrun(overrun),
      .bist_start(bist_start), .bist_done(bist_done), .bist_pass(bist_pass), .signature(signature));

  // Read the 8 bay results through the chip's read port, one per clock, into a
  // register that drives the output pins (one LED per bay).
  always @(posedge clk or negedge rst_n) begin
    if (!rst_n) begin
      scan_bay <= 3'd0;
      lights <= 8'd0;
      frame_toggle <= 1'b0;
    end else begin
      lights[scan_bay] <= rd_occupied;
      scan_bay <= scan_bay + 3'd1;
      if (frame_done) frame_toggle <= ~frame_toggle;
    end
  end

  assign uo_out  = show_status ? {bist_pass, bist_done, frame_toggle, busy, free_count[3:0]} : lights;
  assign uio_out = 8'd0;
  assign uio_oe  = 8'd0;

  wire _unused = &{ena, uio_in[7:CNTW], ui_in[7:5], overrun, signature, 1'b0};

endmodule
