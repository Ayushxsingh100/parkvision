// ============================================================================
// bay_engine: streaming parking-bay occupancy detector
//
// Hardware version of detection/parking_slot_detector.py (the counting stage).
//
// Input  : a binary edge map, one pixel per clock, in raster order
//          (1 = edge pixel, produced by the camera's thresholding stage).
// Output : free / occupied for every bay, the number of free bays, and a
//          read port to query any single bay.
//
// How it works
//   1. Pixel stage   - track (x, y); look up which bay the pixel belongs to
//                      with comparators + a small ROM (bay_map.vh), register it.
//   2. Count stage   - if the pixel is an edge inside a bay, add 1 to that
//                      bay's counter (one shared incrementer, no per-bay adders).
//                      Counting and the sweep never overlap, so the counter
//                      bank has a single read port and a single write port.
//   3. Sweep stage   - after the last pixel of a frame, visit the bays one per
//                      clock (uses the camera's blanking time):
//                        raw      = count >= threshold
//                        stable   = 3-frame hysteresis on raw
//                        count    = 0 for the next frame
//                      and fold every result into a 32-bit signature (MISR).
//   4. Built-in self-test (BIST) - on request, an internal LFSR generates
//      BIST_FRAMES pseudo-random frames (so the hysteresis logic is exercised
//      too) and every sweep is folded into one signature. The final signature
//      must equal BIST_GOLDEN, computed by the bit-exact Python model. A stuck
//      bit, broken counter or wrong comparison changes the signature.
//
// The lot geometry is a compile-time include generated from
// config/parking_slots.json by silicon/gen_bay_map.py.
// ============================================================================
`default_nettype none

module bay_engine (
    input  wire              clk,
    input  wire              rst_n,

    // pixel stream
    input  wire              sof,          // first pixel of a frame (with pix_valid)
    input  wire              pix_valid,
    input  wire              pix,          // 1 = edge pixel
    input  wire [CNTW-1:0]   cfg_threshold,

    // results
    output reg               frame_done,   // 1-cycle pulse: results updated
    output reg  [IDW-1:0]    free_count,
    input  wire [IDW-1:0]    rd_bay,
    output wire              rd_occupied,
    output wire              busy,
    output reg               overrun,      // pixels arrived during the sweep

    // built-in self-test
    input  wire              bist_start,
    output reg               bist_done,
    output reg               bist_pass,
    output reg  [31:0]       signature
);
`include "bay_map.vh"

    localparam [1:0] S_IDLE = 2'd0, S_STREAM = 2'd1, S_SWEEP = 2'd2;
    localparam [XW-1:0] X_LAST = FRAME_W - 1;
    localparam [YW-1:0] Y_LAST = FRAME_H - 1;
    localparam [IDW-1:0] LAST_BAY = NUM_BAYS - 1;

    reg  [1:0]            state;
    reg  [XW-1:0]         x;
    reg  [YW-1:0]         y;
    reg                   in_frame;
    reg                   first_frame;

    // per-bay state, kept in flat vectors (synthesises to plain flip-flops)
    reg  [NUM_BAYS*CNTW-1:0] cnt;
    reg  [NUM_BAYS-1:0]      stable;
    reg  [NUM_BAYS*2-1:0]    streak;

    // BIST
    reg                   bist_mode;
    reg  [31:0]           lfsr;
    reg  [XW-1:0]         bx;
    reg  [YW-1:0]         by;
    reg                   bist_gen_done;
    reg                   bist_wait;      // pattern generator paused during a sweep
    reg  [1:0]            bist_frame;

    // ---------------------------------------------------------------- source
    // Normal mode: external pixels. BIST mode: internal pseudo-random frame.
    wire bist_running = bist_mode && !bist_wait && !bist_gen_done && state != S_SWEEP;
    wire src_valid = bist_mode ? bist_running : pix_valid;
    wire src_sof   = bist_mode ? (bist_running && bx == 0 && by == 0) : sof;
    // Each self-test frame has a different density of ones: 6 %, 94 %, 50 %, 25 %.
    // Frame 0 makes every bay "free"; frames 1-3 disagree with that, so by
    // frame 3 about half the bays have disagreed 3 times and flip, the rest
    // do not. Frame 1 also drives every counter bit, including the top one.
    reg  bist_pix;
    always @(*) begin
        case (bist_frame)
            2'd0:    bist_pix = lfsr[0] & lfsr[1] & lfsr[2] & lfsr[3];
            2'd1:    bist_pix = lfsr[0] | lfsr[1] | lfsr[2] | lfsr[3];
            2'd2:    bist_pix = lfsr[0];
            default: bist_pix = lfsr[0] & lfsr[1];
        endcase
    end
    wire src_pix   = bist_mode ? bist_pix : pix;
    wire [CNTW-1:0] threshold = bist_mode ? BIST_THRESHOLD : cfg_threshold;

    // pixel coordinates of the current sample
    wire [XW-1:0] cur_x = src_sof ? {XW{1'b0}} : x;
    wire [YW-1:0] cur_y = src_sof ? {YW{1'b0}} : y;
    wire accept = src_valid && (src_sof || in_frame) && state != S_SWEEP;
    wire last_px = (cur_x == X_LAST) && (cur_y == Y_LAST);

    // ---------------------------------------------------------- pixel stage
    reg              s1_valid, s1_pix, s1_last;
    reg  [IDW-1:0]   s1_bay;

    // ---------------------------------------------------------- sweep stage
    reg  [IDW-1:0]   idx;
    reg  [IDW-1:0]   free_acc;
    // single shared port into the counter bank
    wire             sweeping   = (state == S_SWEEP);
    wire [IDW-1:0]   port_addr  = sweeping ? idx : s1_bay;
    wire [CNTW-1:0]  port_rd    = cnt[port_addr*CNTW +: CNTW];
    wire             port_we    = sweeping || (s1_valid && s1_pix && s1_bay != NO_BAY);
    wire [CNTW-1:0]  port_wd    = sweeping ? {CNTW{1'b0}} : port_rd + 1'b1;
    wire [CNTW-1:0]  cnt_idx    = port_rd;
    wire             raw        = cnt_idx >= threshold;
    wire             st_old     = stable[idx];
    wire [1:0]       sk_old     = streak[idx*2 +: 2];
    wire [1:0]       sk_inc     = sk_old + 2'd1;
    wire             flip       = !first_frame && (raw != st_old) && (sk_inc >= CONFIRM);
    wire             st_new     = first_frame ? raw : (flip ? raw : st_old);
    wire [1:0]       sk_new     = (first_frame || raw == st_old || flip) ? 2'd0 : sk_inc;
    wire [31:0]      misr_in    = {{(30-CNTW){1'b0}}, cnt_idx, raw, st_new};
    wire [31:0]      misr_next  = {signature[30:0], 1'b0} ^ (signature[31] ? MISR_POLY : 32'd0) ^ misr_in;

    assign rd_occupied = (rd_bay < NUM_BAYS) ? stable[rd_bay] : 1'b0;
    assign busy = (state == S_SWEEP) || bist_mode || s1_valid;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            state <= S_IDLE; x <= 0; y <= 0; in_frame <= 1'b0; first_frame <= 1'b1;
            cnt <= 0; stable <= 0; streak <= 0;
            s1_valid <= 1'b0; s1_pix <= 1'b0; s1_last <= 1'b0; s1_bay <= NO_BAY;
            idx <= 0; free_acc <= 0; free_count <= 0; frame_done <= 1'b0; overrun <= 1'b0;
            signature <= MISR_SEED;
            bist_mode <= 1'b0; bist_done <= 1'b0; bist_pass <= 1'b0; bist_gen_done <= 1'b0;
            bist_wait <= 1'b0; bist_frame <= 2'd0;
            lfsr <= LFSR_SEED; bx <= 0; by <= 0;
        end else begin
            frame_done <= 1'b0;

            // ---- start self-test (only when idle)
            if (bist_start && !bist_mode && state != S_SWEEP && !s1_valid) begin
                bist_mode <= 1'b1; bist_done <= 1'b0; bist_pass <= 1'b0; bist_gen_done <= 1'b0;
                bist_wait <= 1'b0; bist_frame <= 2'd0; signature <= MISR_SEED;
                lfsr <= LFSR_SEED; bx <= 0; by <= 0;
                cnt <= 0; streak <= 0; first_frame <= 1'b1; in_frame <= 1'b0;
                state <= S_IDLE;
            end else begin
                // ---- BIST pattern generator: one pixel per clock
                if (bist_running) begin
                    lfsr <= lfsr[0] ? ((lfsr >> 1) ^ LFSR_TAPS) : (lfsr >> 1);
                    if (bx == X_LAST) begin
                        bx <= 0;
                        if (by == Y_LAST) begin
                            by <= 0;
                            bist_wait <= 1'b1;                       // wait for the sweep
                            if (bist_frame == BIST_FRAMES - 1) bist_gen_done <= 1'b1;
                            else bist_frame <= bist_frame + 1'b1;
                        end else by <= by + 1'b1;
                    end else bx <= bx + 1'b1;
                end

                // ---- pixel stage
                s1_valid <= accept;
                if (accept) begin
                    s1_pix  <= src_pix;
                    s1_bay  <= bay_of(col_of(cur_x), row_of(cur_y));
                    s1_last <= last_px;
                    in_frame <= !last_px;
                    if (cur_x == X_LAST) begin x <= 0; y <= cur_y + 1'b1; end
                    else begin x <= cur_x + 1'b1; y <= cur_y; end
                    if (src_sof) state <= S_STREAM;
                end
                if (src_valid && state == S_SWEEP) overrun <= 1'b1;

                // ---- counter bank: one write per clock (count, or clear during sweep)
                if (port_we)
                    cnt[port_addr*CNTW +: CNTW] <= port_wd;

                // ---- count stage
                if (s1_valid) begin
                    if (s1_last) begin
                        state <= S_SWEEP; idx <= 0; free_acc <= 0;
                        if (!bist_mode) signature <= MISR_SEED;   // BIST chains frames
                    end
                end

                // ---- sweep stage: one bay per clock
                if (state == S_SWEEP) begin
                    stable[idx]            <= st_new;
                    streak[idx*2 +: 2]     <= sk_new;
                    signature              <= misr_next;
                    if (idx == LAST_BAY) begin
                        state       <= S_IDLE;
                        first_frame <= 1'b0;
                        free_count  <= free_acc + (st_new ? 1'b0 : 1'b1);
                        frame_done  <= 1'b1;
                        if (bist_mode) begin
                            bist_wait <= 1'b0;
                            if (bist_gen_done) begin
                                bist_mode   <= 1'b0;
                                bist_done   <= 1'b1;
                                bist_pass   <= (misr_next == BIST_GOLDEN);
                                first_frame <= 1'b1;  // next real frame re-initialises
                            end
                        end
                    end else begin
                        idx      <= idx + 1'b1;
                        free_acc <= free_acc + (st_new ? 1'b0 : 1'b1);
                    end
                end
            end
        end
    end
endmodule

`default_nettype wire
