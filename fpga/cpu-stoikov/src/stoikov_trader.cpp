// CPU contestant running the Avellaneda-Stoikov + Cont-Stoikov-Talreja market maker.
//
//   stoikov_trader --name cpu --exchange 127.0.0.1:9000 [--params params/INTC_2012-06-21.hex]
//                  [--qty 100] [--duration 70] [--delay-ns 0] [--no-mm] [--timing-every 1]
//                  [--core N] [--rt PRIO] [--mlock] [--busy-poll US] [--kernel-ts]   (latency tuning, Linux)
//
// The contestant logic (socket loop, order management, stale-quote sniping, Timing reports) is shared
// with the FPGA board contestant: include/contestant.hpp. Here the quote is quote_core from
// fpga/hls/quote_engine.cpp (included below so the compiler can inline it), the same source the FPGA
// synthesizes, so the CPU and the FPGA compute bit-identical quotes from the same parameters.
#include <csignal>
#include <cstdio>
#include <string>

#include "contestant.hpp"
#include "quote_engine.cpp"   // unity build: lets quote_core inline into the hot path

namespace {
using Trader = stoikov::Contestant<stoikov::CpuBackend>;
void on_signal(int) { Trader::request_stop(); }
}  // namespace

int main(int argc, char** argv) {
    std::signal(SIGINT, on_signal);
    std::signal(SIGTERM, on_signal);
    stoikov::ContestantConfig c;
    for (int i = 1; i < argc; ++i) {
        const std::string k = argv[i];
        auto v = [&]() -> std::string { if (i + 1 >= argc) { std::fprintf(stderr, "missing value for %s\n", k.c_str()); std::exit(2); } return argv[++i]; };
        if (k == "--help" || k == "-h") { std::printf("usage: stoikov_trader [options]\n%s", stoikov::COMMON_USAGE); return 0; }
        if (!stoikov::parse_common(c, k, v)) { std::fprintf(stderr, "unknown option %s\n", k.c_str()); return 2; }
    }
    if (!c.qty) { std::fprintf(stderr, "--qty must be > 0\n"); return 2; }
    try {
        const stoikov::Model m = stoikov::load_model(c.params);
        std::printf("%s: model C_INV %d C_HALF %d Q_RECIP %d MAX_POS %d lots (%u shares/lot), LUT %d entries\n",
                    c.name.c_str(), m.p.c_inv, m.p.c_half, m.p.q_recip, m.p.max_pos, c.qty, m.lut_entries);
        stoikov::setup_process(c);
        stoikov::CpuBackend be(m);
        Trader t(c, be);
        if (!t.login()) { std::fprintf(stderr, "%s: no answer from exchange\n", c.name.c_str()); return 1; }
        t.run();
    } catch (const std::exception& e) {
        std::fprintf(stderr, "stoikov_trader: %s\n", e.what());
        return 1;
    }
    return 0;
}
