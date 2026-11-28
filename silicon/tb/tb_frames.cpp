// Verilator testbench: streams real edge-map frames through bay_engine and
// prints the chip's answer for every frame, plus a self-test run.
//
//   tb_frames <masks.bin> <num_frames> <W> <H> <num_bays> <threshold>
// masks.bin: frames of FRAME_W*FRAME_H pixels, 1 bit each, row-major, packed MSB-first.
#include "Vbay_engine.h"
#include "verilated.h"
#include <cstdio>
#include <cstdlib>
#include <vector>

static Vbay_engine* dut;
static unsigned long long cycles = 0;

static void tick() {
    dut->clk = 0; dut->eval();
    dut->clk = 1; dut->eval();
    cycles++;
}

static int wait_done(bool bist) {
    for (int i = 0; i < 5000000; i++) {
        tick();
        if (bist ? dut->bist_done : dut->frame_done) return i;
    }
    return -1;
}

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    if (argc < 7) { fprintf(stderr, "usage: tb_frames masks.bin n W H num_bays threshold\n"); return 2; }
    const char* path = argv[1];
    int n = atoi(argv[2]), W = atoi(argv[3]), H = atoi(argv[4]);
    int nbays = atoi(argv[5]), thr = atoi(argv[6]);
    dut = new Vbay_engine;
    dut->rst_n = 0; dut->sof = 0; dut->pix_valid = 0; dut->pix = 0; dut->bist_start = 0;
    dut->cfg_threshold = thr; dut->rd_bay = 0;
    tick(); tick(); dut->rst_n = 1; tick();

    // self-test before
    dut->bist_start = 1; tick(); dut->bist_start = 0;
    if (wait_done(true) < 0) { printf("BIST TIMEOUT\n"); return 1; }
    printf("BIST before pass=%d signature=%08X\n", dut->bist_pass, dut->signature);

    FILE* f = fopen(path, "rb");
    if (!f) { perror(path); return 1; }
    size_t bytes = ((size_t)W * H + 7) / 8;
    std::vector<unsigned char> buf(bytes);
    for (int fr = 0; fr < n; fr++) {
        if (fread(buf.data(), 1, bytes, f) != bytes) { fprintf(stderr, "short file\n"); return 1; }
        for (long p = 0; p < (long)W * H; p++) {
            dut->sof = (p == 0); dut->pix_valid = 1;
            dut->pix = (buf[p >> 3] >> (7 - (p & 7))) & 1;
            tick();
        }
        dut->sof = 0; dut->pix_valid = 0;
        if (wait_done(false) < 0) { printf("FRAME TIMEOUT\n"); return 1; }
        // read every bay through the read port
        printf("F %d free=%d sig=%08X bays=", fr, dut->free_count, dut->signature);
        for (int b = 0; b < nbays; b++) {
            dut->rd_bay = b; dut->eval();
            putchar(dut->rd_occupied ? '1' : '0');
        }
        putchar('\n');
        for (int i = 0; i < 8; i++) tick();     // blanking
    }
    fclose(f);

    // self-test after real traffic must still pass
    dut->bist_start = 1; tick(); dut->bist_start = 0;
    if (wait_done(true) < 0) { printf("BIST TIMEOUT\n"); return 1; }
    printf("BIST after pass=%d signature=%08X overrun=%d cycles=%llu\n",
           dut->bist_pass, dut->signature, dut->overrun, cycles);
    delete dut;
    return 0;
}
