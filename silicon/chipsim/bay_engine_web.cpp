// The bay_engine chip for the browser.
//
// Yosys turns silicon/rtl/bay_engine.v into C++ (CXXRTL, a cycle-accurate
// simulator); this file wraps it in a small C API, and clang compiles both to
// WebAssembly. JavaScript writes a frame's edge pixels into px_buffer(), then
// clocks the chip and reads its pins and internal registers to draw them.
//
// Build: python -m silicon.web_chip --build   (writes static/chip/bay_engine.wasm)
#include "bay_engine_cxxrtl.cpp"

#include <stdint.h>

#ifndef NUM_PIXELS
#define NUM_PIXELS (1100 * 720)
#endif
#ifndef NUM_BAYS_C
#define NUM_BAYS_C 69
#endif
#define CNT_BITS 13

#define EXPORT extern "C" __attribute__((visibility("default")))

static cxxrtl_design::p_bay__engine top;
static uint8_t pixels[NUM_PIXELS];
static double cycles = 0;
static int frame_done_seen = 0;

static inline void tick() {
    top.p_clk.set<bool>(false);
    top.step();
    top.p_clk.set<bool>(true);
    top.step();
    cycles += 1;
    if (top.p_frame__done.get<bool>()) frame_done_seen = 1;
}

template <size_t W>
static inline uint32_t bits(const value<W>& v, size_t lo, size_t n) {
    uint32_t out = 0;
    for (size_t i = 0; i < n; i++) {
        size_t b = lo + i;
        out |= ((v.data[b / 32] >> (b % 32)) & 1u) << i;
    }
    return out;
}

EXPORT uint8_t* px_buffer() { return pixels; }
EXPORT int num_pixels() { return NUM_PIXELS; }
EXPORT int num_bays() { return NUM_BAYS_C; }

EXPORT void chip_reset(int threshold) {
    top.p_rst__n.set<bool>(false);
    top.p_sof.set<bool>(false);
    top.p_pix__valid.set<bool>(false);
    top.p_pix.set<bool>(false);
    top.p_bist__start.set<bool>(false);
    top.p_rd__bay.set<uint32_t>(0);
    top.p_cfg__threshold.set<uint32_t>((uint32_t)threshold);
    tick(); tick();
    top.p_rst__n.set<bool>(true);
    tick();
    cycles = 0;
    frame_done_seen = 0;
}

// Stream pixels [start, start+count) of the frame in px_buffer(), one per clock.
EXPORT void chip_stream(int start, int count) {
    int end = start + count;
    if (end > NUM_PIXELS) end = NUM_PIXELS;
    top.p_pix__valid.set<bool>(true);
    for (int p = start; p < end; p++) {
        top.p_sof.set<bool>(p == 0);
        top.p_pix.set<bool>(pixels[p] != 0);
        if (p == 0) frame_done_seen = 0;
        tick();
    }
    top.p_sof.set<bool>(false);
    top.p_pix__valid.set<bool>(false);
}

// Clock the chip with no pixels for up to n cycles; returns 1 once frame_done has pulsed.
EXPORT int chip_idle(int n) {
    top.p_sof.set<bool>(false);
    top.p_pix__valid.set<bool>(false);
    for (int i = 0; i < n && !frame_done_seen; i++) tick();
    return frame_done_seen;
}

EXPORT void chip_bist_start() {
    top.p_bist__start.set<bool>(true);
    tick();
    top.p_bist__start.set<bool>(false);
}

// Clock up to n cycles of self-test; returns 1 once bist_done is high.
EXPORT int chip_bist_run(int n) {
    for (int i = 0; i < n; i++) {
        if (top.p_bist__done.get<bool>()) return 1;
        tick();
    }
    return top.p_bist__done.get<bool>() ? 1 : 0;
}

// ---- pins
EXPORT int chip_free() { return (int)top.p_free__count.get<uint32_t>(); }
EXPORT int chip_occupied(int bay) {          // read port, as the system reads it
    top.p_rd__bay.set<uint32_t>((uint32_t)bay);
    top.step();
    return top.p_rd__occupied.get<bool>() ? 1 : 0;
}
EXPORT int chip_overrun() { return top.p_overrun.get<bool>() ? 1 : 0; }
EXPORT int chip_bist_done() { return top.p_bist__done.get<bool>() ? 1 : 0; }
EXPORT int chip_bist_pass() { return top.p_bist__pass.get<bool>() ? 1 : 0; }
EXPORT uint32_t chip_signature() { return top.p_signature.get<uint32_t>(); }
EXPORT double chip_cycles() { return cycles; }

// ---- inside the chip (for the visualisation)
EXPORT int chip_state() { return (int)top.p_state.get<uint32_t>(); }   // 0 idle, 1 stream, 2 sweep
EXPORT int chip_sweep_idx() { return (int)top.p_idx.get<uint32_t>(); }
EXPORT int chip_x() { return (int)top.p_x.get<uint32_t>(); }
EXPORT int chip_y() { return (int)top.p_y.get<uint32_t>(); }
EXPORT int chip_bist_mode() { return top.p_bist__mode.get<bool>() ? 1 : 0; }
EXPORT int chip_bist_frame() { return (int)top.p_bist__frame.get<uint32_t>(); }
EXPORT uint32_t chip_lfsr() { return top.p_lfsr.get<uint32_t>(); }
EXPORT int chip_count(int bay) { return (int)bits(top.p_cnt.curr, (size_t)bay * CNT_BITS, CNT_BITS); }
EXPORT int chip_stable(int bay) { return (int)bits(top.p_stable.curr, (size_t)bay, 1); }
EXPORT int chip_streak(int bay) { return (int)bits(top.p_streak.curr, (size_t)bay * 2, 2); }

// Copy all 69 counters / decisions at once (fewer JS<->wasm calls per animation frame).
static int32_t counts_out[NUM_BAYS_C];
static uint8_t stable_out[NUM_BAYS_C];
EXPORT int32_t* chip_counts() {
    for (int b = 0; b < NUM_BAYS_C; b++) counts_out[b] = (int32_t)chip_count(b);
    return counts_out;
}
EXPORT uint8_t* chip_stables() {
    for (int b = 0; b < NUM_BAYS_C; b++) stable_out[b] = (uint8_t)chip_stable(b);
    return stable_out;
}
