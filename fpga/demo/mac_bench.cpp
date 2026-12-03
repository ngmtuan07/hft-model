// Mac side of the decision-time demo. Same quote_core and parameters as the FPGA.
//   mac_bench PARAMS VECTOR_DIR          measure repeatedly, one JSON line per window, until the reader goes away
//   mac_bench PARAMS VECTOR_DIR --make   write synthetic vectors (when the real ones aren't available) and exit
//
// macOS's timer ticks at 24 MHz (41.7 ns), longer than one decision. So:
//   average: time a chain of 1000 decisions, each waiting for the previous answer, and divide.
//   tail:    time every decision alone; only readings of 3+ ticks count as "certainly slower than the FPGA".
#include <mach/mach_time.h>
#include <unistd.h>
#include <pthread/qos.h>
#include <algorithm>
#include <cstdio>
#include <fstream>
#include <random>
#include <string>
#include <vector>

#include "stoikov.hpp"
#include "quote_engine.cpp"

struct Book { int32_t bb, ba, bq, aq, inv; };

static void hexline(std::ofstream& f, const uint32_t* w, int n) {   // most significant word first
    char s[9];
    for (int i = n - 1; i >= 0; --i) { std::snprintf(s, sizeof s, "%08x", w[i]); f << s; }
    f << '\n';
}

static void make_vectors(const std::string& params, const std::string& dir, const stoikov::Model& m) {
    std::ifstream p(params);
    std::ofstream in(dir + "/stream_in.hex"), out(dir + "/stream_out.hex");
    std::string line;
    int32_t w[8];
    while (std::getline(p, line)) {
        if (!stoikov::parse_hex_line(line, w, 8)) continue;
        in << line << '\n';
        const uint32_t o[4] = {uint32_t(w[0]), 0, 0, 0};
        hexline(out, o, 4);
    }
    std::mt19937 rng(1);
    auto pick = [&](int lo, int hi) { return lo + int(rng() % unsigned(hi - lo + 1)); };
    int bb = 2700;
    for (uint32_t i = 0; i < 100000; ++i) {
        bb += pick(-1, 1);
        const Book b{bb, bb + (pick(0, 9) ? 1 : 2), pick(1, 300) * 100, pick(1, 300) * 100, pick(-5, 5)};
        const Quote q = quote_core(b.bb, b.ba, b.bq, b.aq, b.inv, m.p, m.lut);
        const uint32_t h = (i + 1025) << 8;
        const uint32_t iw[8] = {h, uint32_t(b.bb), uint32_t(b.ba), uint32_t(b.bq), uint32_t(b.aq), uint32_t(b.inv), 0, 0};
        const uint32_t ow[4] = {h, uint32_t(q.bid), uint32_t(q.ask), 0};
        hexline(in, iw, 8);
        hexline(out, ow, 4);
    }
}

// CPU clock, measured: a chain of dependent XORs runs at one per cycle.
static double measure_ghz(double tick_ns) {
    double best = 0;
    for (int r = 0; r < 3; ++r) {
        uint64_t x = 0, one = 1;
        const uint64_t n = 1000000, t0 = mach_absolute_time();
        for (uint64_t i = 0; i < n; ++i)
            asm volatile(".rept 64\n eor %0, %0, %1\n .endr" : "+r"(x) : "r"(one));
        best = std::max(best, double(n * 64) / (double(mach_absolute_time() - t0) * tick_ns));
    }
    return best;
}

int main(int argc, char** argv) {
    if (argc < 3) { std::fprintf(stderr, "usage: mac_bench PARAMS VECTOR_DIR [--make]\n"); return 2; }
    pthread_set_qos_class_self_np(QOS_CLASS_USER_INTERACTIVE, 0);   // prefer a performance core
    const stoikov::Model m = stoikov::load_model(argv[1]);
    const std::string dir = argv[2];
    if (argc > 3) { make_vectors(argv[1], dir, m); return 0; }

    std::ifstream fin(dir + "/stream_in.hex"), fout(dir + "/stream_out.hex");
    std::vector<Book> v;
    std::string li, lo;
    int32_t w[8], o[4];
    size_t bad = 0;
    while (std::getline(fin, li) && std::getline(fout, lo)) {
        if (!stoikov::parse_hex_line(li, w, 8) || !stoikov::parse_hex_line(lo, o, 4) || (w[0] & 0xFF) != QE_TYPE_BOOK) continue;
        v.push_back({w[1], w[2], w[3], w[4], w[5]});
        const Quote q = quote_core(w[1], w[2], w[3], w[4], w[5], m.p, m.lut);
        bad += q.bid != o[1] || q.ask != o[2];
    }
    if (v.empty()) { std::fprintf(stderr, "no vectors in %s\n", dir.c_str()); return 1; }

    mach_timebase_info_data_t tb;
    mach_timebase_info(&tb);
    const double tick = double(tb.numer) / tb.denom;
    volatile int32_t zero_v = 0;
    const int32_t zero = zero_v;   // unknown to the compiler, so the chain below can't be removed
    int32_t carry = 0;
    volatile int32_t sink = 0;
    const size_t chunk = 1000;
    while (getppid() != 1) {
        // the core slows down during the pause below: spin until it is back at full speed
        for (const uint64_t t0 = mach_absolute_time(); double(mach_absolute_time() - t0) * tick < 5e7;) measure_ghz(tick);
        const double ghz = measure_ghz(tick);
        std::vector<double> avg;
        for (int r = 0; r < 3; ++r)
            for (size_t i = 0; i + chunk <= v.size(); i += chunk) {
                const uint64_t t0 = mach_absolute_time();
                for (size_t k = i; k < i + chunk; ++k) {
                    const Book& b = v[k];
                    const Quote q = quote_core(b.bb ^ (carry & zero), b.ba, b.bq, b.aq, b.inv, m.p, m.lut);
                    carry = q.bid ^ q.ask;
                }
                avg.push_back(double(mach_absolute_time() - t0) * tick / chunk);
            }
        sink = carry;
        std::sort(avg.begin(), avg.end());

        uint64_t total = 0, slow = 0, worst = 0;
        for (int r = 0; r < 20; ++r)
            for (const Book& b : v) {
                const uint64_t t0 = mach_absolute_time();
                asm volatile("" ::: "memory");
                const Quote q = quote_core(b.bb, b.ba, b.bq, b.aq, b.inv, m.p, m.lut);
                sink = q.bid ^ q.ask;
                const uint64_t d = mach_absolute_time() - t0;
                ++total; slow += d >= 3; worst = std::max(worst, d);
            }

        std::printf("{\"mismatches\": %zu, \"vectors\": %zu, \"ghz\": %.3f, \"ns\": %.3f, \"decisions\": %llu, "
                    "\"slow\": %llu, \"worst\": %.1f}\n", bad, v.size(), ghz, avg[avg.size() / 2],
                    (unsigned long long)total, (unsigned long long)slow, double(worst) * tick);
        if (std::fflush(stdout)) break;
        usleep(400000);
    }
}
