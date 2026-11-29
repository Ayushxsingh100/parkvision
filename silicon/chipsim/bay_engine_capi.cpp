// C interface to the Verilator-compiled bay_engine chip, so Python can drive the
// real RTL (cycle by cycle) as the parking system's bay-occupancy engine.
//
// Every call below toggles the chip's actual clock and pins; nothing is modelled
// in C++. Build with:  python -m silicon.chip_engine --build
#include "Vbay_engine.h"
#include "verilated.h"

#include <cstdint>

namespace {

struct Chip {
    VerilatedContext* ctx;
    Vbay_engine* top;
    uint64_t cycles;
};

inline void tick(Chip* c) {
    c->top->clk = 0;
    c->top->eval();
    c->top->clk = 1;
    c->top->eval();
    c->cycles++;
}

}  // namespace

extern "C" {

void* chip_new() {
    Chip* c = new Chip;
    c->ctx = new VerilatedContext;
    c->top = new Vbay_engine{c->ctx};
    c->cycles = 0;
    return c;
}

void chip_free(void* h) {
    Chip* c = static_cast<Chip*>(h);
    c->top->final();
    delete c->top;
    delete c->ctx;
    delete c;
}

// Pulse reset and set the occupancy threshold (edge pixels per bay).
void chip_reset(void* h, int threshold) {
    Chip* c = static_cast<Chip*>(h);
    Vbay_engine* t = c->top;
    t->rst_n = 0; t->sof = 0; t->pix_valid = 0; t->pix = 0; t->bist_start = 0; t->rd_bay = 0;
    t->cfg_threshold = threshold;
    tick(c); tick(c);
    t->rst_n = 1;
    tick(c);
}

// Stream one frame (n_pixels bytes, 0 or non-zero, raster order) through the chip,
// wait for the end-of-frame sweep and read every bay through the read port.
// Returns the chip's free_count, or -1 if the chip never signalled frame_done.
int chip_frame(void* h, const uint8_t* pixels, int n_pixels, uint8_t* occupied, int n_bays) {
    Chip* c = static_cast<Chip*>(h);
    Vbay_engine* t = c->top;
    for (int p = 0; p < n_pixels; p++) {
        t->sof = (p == 0);
        t->pix_valid = 1;
        t->pix = pixels[p] ? 1 : 0;
        tick(c);
    }
    t->sof = 0;
    t->pix_valid = 0;
    bool done = false;
    for (int i = 0; i < n_bays + 64; i++) {
        tick(c);
        if (t->frame_done) { done = true; break; }
    }
    if (!done) return -1;
    for (int b = 0; b < n_bays; b++) {
        t->rd_bay = b;
        t->eval();
        occupied[b] = t->rd_occupied;
    }
    for (int i = 0; i < 4; i++) tick(c);   // blanking before the next frame
    return t->free_count;
}

// Run the chip's built-in self-test. Returns 1 on pass, 0 on fail, -1 on timeout.
int chip_bist(void* h, uint32_t* signature) {
    Chip* c = static_cast<Chip*>(h);
    Vbay_engine* t = c->top;
    t->bist_start = 1; tick(c); t->bist_start = 0;
    for (long i = 0; i < 50000000L; i++) {
        tick(c);
        if (t->bist_done) {
            if (signature) *signature = t->signature;
            return t->bist_pass ? 1 : 0;
        }
    }
    return -1;
}

uint64_t chip_cycles(void* h) { return static_cast<Chip*>(h)->cycles; }

}  // extern "C"
