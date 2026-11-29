// Parallel-pattern single-fault-propagation (PPSFP) stuck-at fault simulator.
//
// Input (text, from silicon/dft/atpg.py):
//   N                      number of nodes, topologically ordered
//   N lines: type a b c    type: 0=input 1=const0 2=const1 3=buf 4=not 5=and 6=nand
//                          7=or 8=nor 9=xor 10=xnor 11=andnot(a&~b) 12=ornot(a|~b)
//                          13=mux(c ? b : a)
//   K + K node ids         observation points (outputs and scan-flop inputs)
//   F + F lines: node v    faults (stuck-at v on node)
// Modes:
//   fsim net.txt random <seed> <max_batches> <stall_batches>   random patterns, 64 per batch
//   fsim net.txt file <patterns.txt>                           patterns: one line per pattern,
//                                                              one char per input (0/1/x)
// Output: "DET <fault_index> <pattern_global_index>" per detected fault, then "PATTERN"
// lines for the random patterns that first detected something (for the test set), then
// "UNDETECTED <count>".
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <queue>
#include <random>
#include <string>
#include <vector>

struct Node { int type, a, b, c; };
static std::vector<Node> nodes;
static std::vector<std::vector<int>> fanout;
static std::vector<int> inputs, obs;
static std::vector<char> is_obs;
static std::vector<uint64_t> good, fval;
static std::vector<uint32_t> stamp;
static uint32_t cur_stamp = 0;

static inline uint64_t ev(int t, uint64_t a, uint64_t b, uint64_t c) {
    switch (t) {
        case 3: return a;
        case 4: return ~a;
        case 5: return a & b;
        case 6: return ~(a & b);
        case 7: return a | b;
        case 8: return ~(a | b);
        case 9: return a ^ b;
        case 10: return ~(a ^ b);
        case 11: return a & ~b;
        case 12: return a | ~b;
        case 13: return (c & b) | (~c & a);
    }
    return 0;
}

static void simulate_good() {
    for (size_t i = 0; i < nodes.size(); i++) {
        const Node& n = nodes[i];
        if (n.type == 0) continue;
        if (n.type == 1) { good[i] = 0; continue; }
        if (n.type == 2) { good[i] = ~0ULL; continue; }
        good[i] = ev(n.type, n.a >= 0 ? good[n.a] : 0, n.b >= 0 ? good[n.b] : 0, n.c >= 0 ? good[n.c] : 0);
    }
}

static inline uint64_t val(int i) { return stamp[i] == cur_stamp ? fval[i] : good[i]; }

// Returns a mask of patterns (bits) that detect the fault.
static uint64_t fault_sim(int node, int sv) {
    uint64_t forced = sv ? ~0ULL : 0ULL;
    if ((good[node] ^ forced) == 0) return 0;
    cur_stamp++;
    stamp[node] = cur_stamp;
    fval[node] = forced;
    uint64_t detected = 0;
    if (is_obs[node]) detected |= good[node] ^ forced;
    std::priority_queue<int, std::vector<int>, std::greater<int>> q;
    std::vector<char>* queued = nullptr;
    static std::vector<uint32_t> qstamp;
    if (qstamp.size() != nodes.size()) qstamp.assign(nodes.size(), 0);
    (void)queued;
    for (int f : fanout[node]) if (qstamp[f] != cur_stamp) { qstamp[f] = cur_stamp; q.push(f); }
    while (!q.empty()) {
        int i = q.top(); q.pop();
        const Node& n = nodes[i];
        uint64_t v = ev(n.type, n.a >= 0 ? val(n.a) : 0, n.b >= 0 ? val(n.b) : 0, n.c >= 0 ? val(n.c) : 0);
        if (v == good[i]) continue;
        stamp[i] = cur_stamp;
        fval[i] = v;
        if (is_obs[i]) detected |= v ^ good[i];
        for (int f : fanout[i]) if (qstamp[f] != cur_stamp) { qstamp[f] = cur_stamp; q.push(f); }
    }
    return detected;
}

int main(int argc, char** argv) {
    if (argc < 3) { fprintf(stderr, "usage\n"); return 2; }
    FILE* f = fopen(argv[1], "r");
    int n; if (fscanf(f, "%d", &n) != 1) return 1;
    nodes.resize(n); fanout.resize(n);
    for (int i = 0; i < n; i++) {
        Node& x = nodes[i];
        if (fscanf(f, "%d %d %d %d", &x.type, &x.a, &x.b, &x.c) != 4) return 1;
        if (x.type == 0) inputs.push_back(i);
        for (int in : {x.a, x.b, x.c}) if (in >= 0) fanout[in].push_back(i);
    }
    int k; if (fscanf(f, "%d", &k) != 1) return 1;
    is_obs.assign(n, 0);
    for (int i = 0; i < k; i++) { int o; if (fscanf(f, "%d", &o) != 1) return 1; obs.push_back(o); is_obs[o] = 1; }
    int nf; if (fscanf(f, "%d", &nf) != 1) return 1;
    std::vector<int> fnode(nf), fv(nf);
    for (int i = 0; i < nf; i++) if (fscanf(f, "%d %d", &fnode[i], &fv[i]) != 2) return 1;
    fclose(f);
    good.assign(n, 0); fval.assign(n, 0); stamp.assign(n, 0);
    std::vector<char> done(nf, 0);
    int remaining = nf;
    std::string mode = argv[2];
    std::mt19937_64 rng(mode == "random" ? strtoull(argv[3], 0, 10) : 12345);
    const int npi = (int)inputs.size();

    auto run_batch = [&](long long base, int count, std::vector<uint64_t>& useful) {
        uint64_t valid = count == 64 ? ~0ULL : ((1ULL << count) - 1);
        simulate_good();
        uint64_t used = 0;
        for (int i = 0; i < nf; i++) {
            if (done[i]) continue;
            uint64_t m = fault_sim(fnode[i], fv[i]) & valid;
            if (m) {
                done[i] = 1; remaining--;
                int bit = __builtin_ctzll(m);
                used |= 1ULL << bit;
                printf("DET %d %lld\n", i, base + bit);
            }
        }
        useful.push_back(used);
        return used;
    };

    if (mode == "random") {
        int max_batches = atoi(argv[4]), stall = atoi(argv[5]);
        int since = 0;
        for (int b = 0; b < max_batches && remaining > 0 && since < stall; b++) {
            for (int i : inputs) good[i] = rng();
            std::vector<uint64_t> pis(npi);
            for (int j = 0; j < npi; j++) pis[j] = good[inputs[j]];
            std::vector<uint64_t> useful;
            int before = remaining;
            uint64_t used = run_batch((long long)b * 64, 64, useful);
            since = (remaining < before) ? 0 : since + 1;
            for (int bit = 0; bit < 64; bit++) if (used >> bit & 1) {
                std::string s(npi, '0');
                for (int j = 0; j < npi; j++) s[j] = (pis[j] >> bit & 1) ? '1' : '0';
                printf("PATTERN %s\n", s.c_str());
            }
            fprintf(stderr, "batch %d: %d undetected\n", b, remaining);
        }
    } else {
        FILE* pf = fopen(argv[3], "r");
        std::vector<std::string> pats;
        char buf[1 << 16];
        while (fgets(buf, sizeof buf, pf)) { std::string s(buf); while (!s.empty() && (s.back() == '\n' || s.back() == '\r')) s.pop_back(); if (!s.empty()) pats.push_back(s); }
        fclose(pf);
        for (size_t base = 0; base < pats.size(); base += 64) {
            int count = (int)std::min<size_t>(64, pats.size() - base);
            for (int j = 0; j < npi; j++) {
                uint64_t w = 0;
                for (int p = 0; p < count; p++) {
                    char ch = pats[base + p][j];
                    uint64_t bit = ch == '1' ? 1 : ch == '0' ? 0 : (rng() & 1);
                    w |= bit << p;
                }
                good[inputs[j]] = w;
            }
            std::vector<uint64_t> useful;
            run_batch((long long)base, count, useful);
        }
    }
    for (int i = 0; i < nf; i++) if (!done[i]) printf("UNDET %d\n", i);
    printf("UNDETECTED %d\n", remaining);
    return 0;
}
