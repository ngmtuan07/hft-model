// FPGA board contestant (KV260, runs on the ARM under Linux): the same contestant as cpu-stoikov, with the
// quote computed by the quote engine in the fabric.
//
//   sudo ./board_contestant --engine pl --name fpga --exchange 10.0.0.1:9000 --params params.hex
//   sudo ./board_contestant --engine pl --selftest vectors/        bring-up: bit-exact + timing + cycle counter
//   sudo ./board_contestant --engine pl --latency-bench vectors/ --csv fpga.csv [--burst 16]
//                                       per-message latency with no networking: engine cycles (cycle counter),
//                                       ARM->fabric->ARM round trip; also --engine sw / model for comparison
//        ./board_contestant --engine model ...                     same packets through the HLS C model (any machine)
//        ./board_contestant --engine sw ...                        quote_core on the ARM: the "software only" baseline
//
// Engines:
//   pl     the fabric. --pl-path mailbox (default): AXI4 mailbox at --mbox-base (default 0xB0000000, HPM1_FPD)
//          -> quote_engine, one 32-byte store in and one 16-byte load out (fpga/mailbox, fpga/vivado/kv260_bd.tcl).
//          --pl-path fifo: LEGACY AXI4-Stream FIFO at --fifo-base (default 0xA0000000), overlay from
//          kv260_bd_fifo.tcl. --mbox-ack: the mailbox's ACK mode (fallback, see pl_transport.hpp).
//          Cycle counter at --probe-base (default 0xA0010000; --no-probe to run without it) on both paths.
//          Needs root (/dev/mem) and the matching overlay loaded (fpga/board/load_overlay.py).
//   model  the HLS C model (fpga/hls/quote_engine.cpp) behind the same packet code: tests everything but the
//          hardware, on a laptop.
//   sw     quote_core on this CPU (exactly what cpu-stoikov runs).
// Everything else (socket loop, order management, stale-quote sniping, Timing reports) is
// cpu-stoikov/include/contestant.hpp, shared with the CPU contestant.
#include <csignal>
#include <cstdio>
#include <cstdlib>
#include <memory>
#include <string>
#include <type_traits>
#include <vector>

#include "contestant.hpp"
#include "pl_backend.hpp"
#include "quote_engine.cpp"   // quote_core (sw engine) and the C model (model engine)

namespace {

volatile std::sig_atomic_t g_stop = 0;
void on_signal(int) { g_stop = 1; }

struct BoardConfig {
    std::string engine = "pl", mem = "/dev/mem", selftest;
    uint64_t fifo_base = 0xA0000000ull, probe_base = 0xA0010000ull, mbox_base = 0xB0000000ull;
    std::string pl_path = "mailbox";   // mailbox (fast) | fifo (legacy)
    bool mbox_ack = false;
    bool overlay_check = true;            // --no-overlay-check skips check_overlay()
    bool probe = true;
    size_t selftest_max = 0;     // 0 = all
    std::string bench, csv;      // --latency-bench vector dir, per-message CSV output
    int burst = 1;               // packets in flight per group (1 = one at a time)
};

// Refuses to touch the fabric unless load_overlay.py has loaded an overlay since boot and it is the one this
// --pl-path needs. Reading an address on a PS port the loaded design does not use (or reading the fabric before
// any bitstream is loaded) hangs the whole board until a power cycle (error-log E14).
void check_overlay(const BoardConfig& bc) {
    if (!bc.overlay_check) return;
    const char* state = "/run/kv260-overlay";
    std::ifstream f(state);
    if (!f) throw std::runtime_error(std::string("no overlay loaded since boot (") + state + " missing): run "
                                     "`sudo python3 load_overlay.py overlay/quote_engine.bit` first. Touching the fabric now could hang "
                                     "the board (--no-overlay-check to override)");
    std::string line, path, bit;
    while (std::getline(f, line)) {
        if (line.rfind("path=", 0) == 0) path = line.substr(5);
        else if (line.rfind("bit=", 0) == 0) bit = line.substr(4);
    }
    if (path != bc.pl_path)
        throw std::runtime_error("the loaded overlay (" + bit + ") is the " + (path.empty() ? std::string("unknown") : path) +
                                 " design, but --pl-path is " + bc.pl_path + ": use --pl-path " + path +
                                 " or load the other overlay. Its addresses would hang the board (--no-overlay-check to override)");
}

// Golden vectors: BOOK packets and their expected answers.
struct Vec { uint32_t in[8]; uint32_t exp[4]; };
std::vector<Vec> load_vectors(const std::string& dir, size_t max) {
    std::ifstream fin(dir + "/stream_in.hex"), fout(dir + "/stream_out.hex");
    if (!fin || !fout) throw std::runtime_error("missing " + dir + "/stream_in.hex or stream_out.hex");
    std::vector<Vec> v;
    std::string li, lo;
    int32_t wi[8], wo[4];
    while (std::getline(fin, li) && std::getline(fout, lo)) {
        if (!stoikov::parse_hex_line(li, wi, 8) || !stoikov::parse_hex_line(lo, wo, 4)) continue;
        if ((wi[0] & 0xFF) != QE_TYPE_BOOK) continue;
        Vec x;
        for (int k = 0; k < 8; ++k) x.in[k] = uint32_t(wi[k]);
        for (int k = 0; k < 4; ++k) x.exp[k] = uint32_t(wo[k]);
        v.push_back(x);
        if (max && v.size() >= max) break;
    }
    if (v.empty()) throw std::runtime_error("no book packets in " + dir);
    return v;
}

// Where the ARM -> fabric -> ARM round trip goes, per message, all on the fabric's cycle counter:
//
//   c0 = counter read by the ARM         ...ARM writes 8 words + length to the FIFO...
//   tin  = packet enters the engine      (probe LAST_TIN)
//   tout = answer leaves the engine      (probe LAST_TOUT)
//   cs = counter read once the ARM sees the answer in the receive FIFO
//   c1 = counter read after the ARM has read the answer out
//
//   to_fabric = tin - c0    ARM register writes, FIFO store-and-forward, 32->256 bit width converter
//   engine    = tout - tin  the quote engine alone (11 cycles)
//   to_arm    = cs - tout   128->32 bit converter, receive FIFO, the ARM's polling loop noticing
//   arm_read  = c1 - cs     the ARM reading the length and 4 answer words
//
// Each counter read samples the counter when the request reaches the fabric, so a stage that starts or ends
// with one includes about half of a register read's round trip (printed as read_rtt so it can be accounted for).
// Writes <csv>-stages.csv. Returns the number of messages that were not bit-exact or not attributable.
//
// On the mailbox path the read that sees the answer also takes it, so "fabric -> ARM sees it" includes reading
// it and "ARM reads answer" is only copying it out of a register (~0).
template <class Transport>
static size_t stage_pass(const BoardConfig&, Transport& tr, board::Probe& probe, const std::vector<Vec>& vec,
                         const std::string& csv_path) {
    using board::Mmio;
    const double cyc_ns = 1e6 / probe.clk_khz();
    util::Histogram rr;
    for (int k = 0; k < 10000; ++k) { const uint32_t a = probe.cnt_lo(); Mmio::fence(); rr.add(probe.cnt_lo() - a); }
    const uint64_t read_rtt = rr.percentile(50);
    std::string path = csv_path;
    const size_t dot = path.rfind(".csv");
    path = (dot == std::string::npos ? path : path.substr(0, dot)) + "-stages.csv";
    FILE* f = std::fopen(path.c_str(), "w");
    if (!f) throw std::runtime_error("cannot write " + path);
    std::fprintf(f, "msg,seq,to_fabric_cycles,engine_cycles,to_arm_cycles,arm_read_cycles,total_cycles,read_rtt_cycles,clk_khz,bit_exact\n");
    util::Histogram h[5];
    size_t bad = 0, no_regs = 0;
    for (size_t i = 0; i < vec.size(); ++i) {
        uint32_t out[4];
        const uint32_t c0 = probe.cnt_lo();
        Mmio::fence();                                   // the writes start only after c0 is sampled
        tr.send(vec[i].in);
        bool ok = tr.wait();
        Mmio::fence();
        const uint32_t cs = probe.cnt_lo();
        Mmio::fence();
        ok = ok && tr.read(out);
        Mmio::fence();
        const uint32_t c1 = probe.cnt_lo();
        const uint32_t tin = probe.last_tin(), tout = probe.last_tout();
        bool exact = ok && probe.last_seq() == (vec[i].in[0] >> 8);
        for (int w = 0; w < 4; ++w) exact = exact && out[w] == vec[i].exp[w];
        if (tin == 0 && tout == 0) { ++no_regs; continue; }
        if (!exact) { ++bad; continue; }
        const uint32_t s[5] = {tin - c0, tout - tin, cs - tout, c1 - cs, c1 - c0};
        for (int k = 0; k < 5; ++k) h[k].add(s[k]);
        std::fprintf(f, "%zu,%u,%u,%u,%u,%u,%u,%llu,%u,1\n", i, vec[i].in[0] >> 8, s[0], s[1], s[2], s[3], s[4],
                     (unsigned long long)read_rtt, probe.clk_khz());
    }
    std::fclose(f);
    if (no_regs == vec.size()) {
        std::printf("stage breakdown: skipped (this bitstream's cycle counter has no LAST_TIN/LAST_TOUT; rebuild the overlay)\n");
        return 0;
    }
    std::printf("stage breakdown, %llu messages (fabric cycles, %.1f ns each; one register read round trip = %llu cycles) -> %s\n",
                (unsigned long long)h[4].count(), cyc_ns, (unsigned long long)read_rtt, path.c_str());
    const char* names[5] = {"ARM -> fabric (writes, FIFO, width conv)", "engine", "fabric -> ARM sees it (conv, FIFO, poll)",
                            "ARM reads answer", "total"};
    for (int k = 0; k < 5; ++k)
        std::printf("  %-42s p50 %5llu (%8.1f ns)  p99 %5llu  max %llu\n", names[k], (unsigned long long)h[k].percentile(50),
                    double(h[k].percentile(50)) * cyc_ns, (unsigned long long)h[k].percentile(99), (unsigned long long)h[k].max());
    if (bad) std::printf("  %zu messages not bit-exact or not attributable\n", bad);
    return bad;
}

// Per-message latency with no networking at all: every golden vector goes straight into the engine.
//   engine_cycles     fabric only, from the cycle counter (LAST_LAT one at a time; the per-message log in bursts)
//   roundtrip_ns      ARM clock: packet written -> answer read (in bursts: the group's time / its size)
//   roundtrip_cycles  the same in fabric cycles, minus the cost of reading the counter (single mode only)
template <class Transport>
int latency_bench(const BoardConfig& bc, Transport& tr, board::Probe* probe, const char* engine) {
    board::PacketBackend<Transport> be(tr, probe);
    be.configure(bc.bench + "/stream_in.hex");
    const std::vector<Vec> vec = load_vectors(bc.bench, bc.selftest_max);
    const std::string csv_path = bc.csv.empty() ? std::string("latency_") + engine + ".csv" : bc.csv;
    FILE* csv = std::fopen(csv_path.c_str(), "w");
    if (!csv) throw std::runtime_error("cannot write " + csv_path);
    std::fprintf(csv, "msg,seq,engine,engine_cycles,engine_ns,roundtrip_ns,roundtrip_cycles,burst,bit_exact\n");
    const double cyc_ns = probe ? 1e6 / probe->clk_khz() : 0.0;
    uint64_t pair = 0;                                         // cost of one counter read pair, in cycles
    if (probe) {
        util::Histogram h;
        for (int k = 0; k < 10000; ++k) { const uint64_t a = probe->counter(); h.add(probe->counter() - a); }
        pair = h.percentile(50);
        probe->clear();
    }
    util::Histogram eng, rt, rtc;
    size_t bad = 0, unattributed = 0, log_disagree = 0;
    const int burst = bc.burst < 1 ? 1 : bc.burst;
    std::vector<uint32_t> last_lat_seen;                       // single mode: LAST_LAT per message, to cross-check the log
    for (size_t i = 0; i < vec.size(); i += size_t(burst)) {
        const size_t n = std::min(size_t(burst), vec.size() - i);
        uint32_t out[64][4];
        bool ok[64];
        int64_t lat[64];
        uint64_t rt_ns, rt_cyc = 0;
        const uint32_t log0 = probe ? probe->log_count() : 0;
        if (n == 1 && burst == 1) {
            const uint64_t c0 = probe ? probe->counter() : 0;
            const uint64_t t0 = util::now_ns();
            ok[0] = tr.xfer(vec[i].in, out[0]);
            const uint64_t t1 = util::now_ns();
            const uint64_t c1 = probe ? probe->counter() : 0;
            rt_ns = t1 - t0;
            if (probe) rt_cyc = c1 - c0 > pair ? c1 - c0 - pair : 0;
            lat[0] = -1;
            if (probe) {
                if (probe->last_seq() == (vec[i].in[0] >> 8)) { lat[0] = probe->last_lat(); last_lat_seen.push_back(uint32_t(lat[0])); }
                else { ++unattributed; last_lat_seen.push_back(0xFFFFFFFFu); }
            }
        } else {
            const uint64_t t0 = util::now_ns();
            for (size_t k = 0; k < n; ++k) tr.send(vec[i + k].in);
            for (size_t k = 0; k < n; ++k) ok[k] = tr.recv(out[k]);
            rt_ns = (util::now_ns() - t0) / n;
            for (size_t k = 0; k < n; ++k) {
                lat[k] = -1;
                if (probe) {
                    if (probe->log_seq(log0 + uint32_t(k)) == (vec[i + k].in[0] >> 8)) lat[k] = probe->log_lat(log0 + uint32_t(k));
                    else ++unattributed;
                }
            }
        }
        for (size_t k = 0; k < n; ++k) {
            const Vec& x = vec[i + k];
            bool exact = ok[k];
            for (int w = 0; w < 4; ++w) exact = exact && out[k][w] == x.exp[w];
            bad += !exact;
            rt.add(rt_ns);
            if (n == 1 && burst == 1 && probe) rtc.add(rt_cyc);
            if (lat[k] >= 0) eng.add(uint64_t(lat[k]));
            char ec[24] = "", en[24] = "", rc[24] = "";
            if (lat[k] >= 0) { std::snprintf(ec, sizeof(ec), "%lld", (long long)lat[k]); std::snprintf(en, sizeof(en), "%.2f", double(lat[k]) * cyc_ns); }
            if (n == 1 && burst == 1 && probe) std::snprintf(rc, sizeof(rc), "%llu", (unsigned long long)rt_cyc);
            std::fprintf(csv, "%zu,%u,%s,%s,%s,%llu,%s,%d,%d\n", i + k, x.in[0] >> 8, engine, ec, en, (unsigned long long)rt_ns, rc,
                         burst, int(exact));
        }
    }
    std::fclose(csv);
    // the hardware log must agree with LAST_LAT for every message it still holds
    if (probe && burst == 1 && !last_lat_seen.empty()) {
        const uint32_t total = probe->log_count();
        const uint32_t first = total > board::Probe::LOG_N ? total - board::Probe::LOG_N : 0;
        for (uint32_t k = first; k < total && k < last_lat_seen.size(); ++k)
            log_disagree += probe->log_lat(k) != last_lat_seen[k];
    }
    auto ns = [](uint64_t v) { return util::fmt_ns(double(v)); };
    std::printf("%s: %zu messages%s, %zu not bit-exact -> %s\n", tr.name(), vec.size(),
                burst > 1 ? (" in bursts of " + std::to_string(burst)).c_str() : "", bad, csv_path.c_str());
    std::printf("round trip, ARM clock (packet written -> answer read%s): p50 %s p99 %s p99.9 %s max %s\n",
                burst > 1 ? ", per message in a burst" : "", ns(rt.percentile(50)).c_str(), ns(rt.percentile(99)).c_str(),
                ns(rt.percentile(99.9)).c_str(), ns(rt.max()).c_str());
    if (probe) {
        std::printf("engine only (cycle counter, %u kHz): min %llu p50 %llu p99 %llu max %llu cycles = %.2f ns at p50; "
                    "%zu messages not attributable\n", probe->clk_khz(), (unsigned long long)(eng.count() ? eng.percentile(0) : 0),
                    (unsigned long long)eng.percentile(50), (unsigned long long)eng.percentile(99), (unsigned long long)eng.max(),
                    double(eng.percentile(50)) * cyc_ns, unattributed);
        if (rtc.count())
            std::printf("round trip in fabric cycles: p50 %llu (%.0f ns) p99 %llu (counter read pair %llu cycles subtracted)\n",
                        (unsigned long long)rtc.percentile(50), double(rtc.percentile(50)) * cyc_ns,
                        (unsigned long long)rtc.percentile(99), (unsigned long long)pair);
        if (burst == 1) std::printf("per-message log vs LAST_LAT: %zu disagreements\n", log_disagree);
    }
    if constexpr (std::is_same_v<Transport, board::SwTransport>) {
        // the model alone, timed in bulk: a per-call clock read costs more than quote_core itself
        volatile int64_t sink = 0;
        const int reps = 20;
        const uint64_t t0 = util::now_ns();
        for (int r = 0; r < reps; ++r)
            for (const Vec& x : vec) {
                const Quote q = quote_core(int32_t(x.in[1]), int32_t(x.in[2]), int32_t(x.in[3]), int32_t(x.in[4]), int32_t(x.in[5]),
                                           tr.params(), tr.lut());
                sink = sink + q.bid + q.ask;
            }
        std::printf("quote_core alone, bulk-timed on this CPU: %.2f ns per message\n",
                    double(util::now_ns() - t0) / double(vec.size() * size_t(reps)));
    }
    if constexpr (std::is_same_v<Transport, board::AxisFifoTransport> || std::is_same_v<Transport, board::MailboxTransport>)
        if (probe && burst == 1) bad += stage_pass(bc, tr, *probe, vec, csv_path);
    return (bad || log_disagree) ? 1 : 0;
}

template <class Backend>
int race(const stoikov::ContestantConfig& c, Backend& be) {
    using C = stoikov::Contestant<Backend>;
    std::signal(SIGINT, [](int) { C::request_stop(); });
    std::signal(SIGTERM, [](int) { C::request_stop(); });
    stoikov::setup_process(c);
    C t(c, be);
    if (!t.login()) { std::fprintf(stderr, "%s: no answer from exchange\n", c.name.c_str()); return 1; }
    t.run();
    return 0;
}

// Streams golden vectors through the engine: every answer must match stream_out.hex bit for bit.
template <class Transport>
int selftest(const BoardConfig& bc, Transport& tr, board::Probe* probe) {
    const std::string dir = bc.selftest;
    board::PacketBackend<Transport> be(tr, probe);
    be.configure(dir + "/stream_in.hex");                          // PARAM + LUT, as the FPGA vectors were made
    std::ifstream fin(dir + "/stream_in.hex"), fout(dir + "/stream_out.hex");
    if (!fin || !fout) { std::fprintf(stderr, "missing %s/stream_in.hex or stream_out.hex\n", dir.c_str()); return 2; }
    std::string li, lo;
    int32_t wi[8], wo[4];
    size_t books = 0, bad = 0, pack_bad = 0;
    util::Histogram rt;
    while (std::getline(fin, li) && std::getline(fout, lo)) {
        if (!stoikov::parse_hex_line(li, wi, 8) || !stoikov::parse_hex_line(lo, wo, 4)) continue;
        if ((wi[0] & 0xFF) != QE_TYPE_BOOK) continue;
        if (bc.selftest_max && books >= bc.selftest_max) break;
        ++books;
        uint32_t in[8], out[4] = {}, packed[8];
        for (int k = 0; k < 8; ++k) in[k] = uint32_t(wi[k]);
        // the race packs packets itself: it must produce exactly the vector's words
        board::pack_book(uint32_t(wi[0]) >> 8, wi[1], wi[2], wi[3], wi[4], wi[5], packed);
        for (int k = 0; k < 8; ++k) pack_bad += packed[k] != in[k];
        const uint64_t t0 = util::now_ns();
        const bool ok = tr.xfer(in, out);
        rt.add(util::now_ns() - t0);
        bool same = ok;
        for (int k = 0; k < 4; ++k) same = same && out[k] == uint32_t(wo[k]);
        if (!same && bad++ < 10)
            std::printf("MISMATCH book %zu: in (%d,%d,%d,%d,inv %d) got (%d,%d) expected (%d,%d)%s\n", books, wi[1], wi[2], wi[3],
                        wi[4], wi[5], int32_t(out[1]), int32_t(out[2]), wo[1], wo[2], ok ? "" : " [transport timeout]");
    }
    auto fs = [&](double p) { return util::fmt_ns(double(rt.percentile(p))); };
    const std::string p50 = fs(50), p99 = fs(99), p999 = fs(99.9);
    auto f = [&](double p) { return p == 50 ? p50.c_str() : p == 99 ? p99.c_str() : p999.c_str(); };
    std::printf("%s: %zu book updates, %zu mismatches, %zu packing differences\n", tr.name(), books, bad, pack_bad);
    std::printf("round trip (this CPU's clock, write packet -> answer read): p50 %s p99 %s p99.9 %s max %s\n", f(50), f(99), f(99.9),
                util::fmt_ns(double(rt.max())).c_str());
    if (probe) {
        const uint32_t n = probe->count();
        std::printf("cycle counter at %u kHz: %u BOOK packets, engine latency min %u max %u mean %.2f cycles (%.2f ns)\n",
                    probe->clk_khz(), n, probe->min(), probe->max(), n ? double(probe->sum()) / n : 0.0,
                    n ? double(probe->sum()) / n * 1e6 / probe->clk_khz() : 0.0);
        std::printf("histogram (cycles: packets):");
        for (int b = 0; b < board::Probe::HIST_BINS; ++b)
            if (const uint32_t h = probe->hist(b)) std::printf(" %s%d: %u", b == board::Probe::HIST_BINS - 1 ? ">=" : "", b, h);
        std::printf("\n");
        // PS -> PL -> PS round trip in fabric cycles: counter read before and after one transfer, minus
        // the cost of a counter read pair (measured back to back)
        util::Histogram pair, trip;
        uint32_t in[8], out[4];
        board::pack_book(1, 2758, 2759, 1000, 1000, 0, in);
        for (int k = 0; k < 10000; ++k) { const uint64_t a = probe->counter(); pair.add(probe->counter() - a); }
        for (int k = 0; k < 10000; ++k) { const uint64_t a = probe->counter(); tr.xfer(in, out); trip.add(probe->counter() - a); }
        const double cyc_ns = 1e6 / probe->clk_khz();
        std::printf("PS->PL->PS in fabric cycles: p50 %llu (%.0f ns), p99 %llu; counter read pair p50 %llu cycles (subtract it)\n",
                    (unsigned long long)trip.percentile(50), double(trip.percentile(50)) * cyc_ns,
                    (unsigned long long)trip.percentile(99), (unsigned long long)pair.percentile(50));
    }
    return (bad || pack_bad) ? 1 : 0;
}

}  // namespace

int main(int argc, char** argv) {
    std::signal(SIGINT, on_signal);
    stoikov::ContestantConfig c;
    c.name = "fpga";
    BoardConfig bc;
    for (int i = 1; i < argc; ++i) {
        const std::string k = argv[i];
        auto v = [&]() -> std::string { if (i + 1 >= argc) { std::fprintf(stderr, "missing value for %s\n", k.c_str()); std::exit(2); } return argv[++i]; };
        if (k == "--help" || k == "-h") {
            std::printf("usage: board_contestant [--engine pl|model|sw] [--pl-path mailbox|fifo] [--mbox-base ADDR] [--mbox-ack]\n"
                        "                        [--no-overlay-check]\n"
                        "                        [--fifo-base ADDR] [--probe-base ADDR] [--no-probe]\n"
                        "                        [--mem /dev/mem] [--selftest VECTOR_DIR [--max N]]\n"
                        "                        [--latency-bench VECTOR_DIR [--csv FILE] [--burst K] [--max N]] [options]\n%s",
                        stoikov::COMMON_USAGE);
            return 0;
        }
        if (k == "--engine") bc.engine = v();
        else if (k == "--fifo-base") bc.fifo_base = std::strtoull(v().c_str(), nullptr, 0);
        else if (k == "--mbox-base") bc.mbox_base = std::strtoull(v().c_str(), nullptr, 0);
        else if (k == "--pl-path") bc.pl_path = v();
        else if (k == "--mbox-ack") bc.mbox_ack = true;
        else if (k == "--no-overlay-check") bc.overlay_check = false;
        else if (k == "--probe-base") bc.probe_base = std::strtoull(v().c_str(), nullptr, 0);
        else if (k == "--no-probe") bc.probe = false;
        else if (k == "--mem") bc.mem = v();
        else if (k == "--selftest") bc.selftest = v();
        else if (k == "--selftest-max" || k == "--max") bc.selftest_max = std::strtoull(v().c_str(), nullptr, 10);
        else if (k == "--latency-bench") bc.bench = v();
        else if (k == "--csv") bc.csv = v();
        else if (k == "--burst") bc.burst = std::atoi(v().c_str());
        else if (!stoikov::parse_common(c, k, v)) { std::fprintf(stderr, "unknown option %s\n", k.c_str()); return 2; }
    }
    if (!c.qty) { std::fprintf(stderr, "--qty must be > 0\n"); return 2; }
    if (bc.burst < 1 || bc.burst > 32) { std::fprintf(stderr, "--burst must be 1..32 (the mailbox holds 32 answers)\n"); return 2; }
    try {
        if (bc.engine == "sw") {
            if (!bc.selftest.empty() || !bc.bench.empty()) {
                board::SwTransport tr;
                if (bc.burst > 1) { std::fprintf(stderr, "--burst is for --engine pl or model\n"); return 2; }
                return bc.bench.empty() ? selftest(bc, tr, nullptr) : latency_bench(bc, tr, nullptr, "sw");
            }
            stoikov::CpuBackend be(stoikov::load_model(c.params));
            return race(c, be);
        }
        if (bc.engine == "model") {
            board::HlsModelTransport tr;
            if (!bc.selftest.empty()) return selftest(bc, tr, nullptr);
            if (!bc.bench.empty()) return latency_bench(bc, tr, nullptr, "model");
            board::PacketBackend<board::HlsModelTransport> be(tr, nullptr);
            be.configure(c.params);
            return race(c, be);
        }
        if (bc.engine == "pl") {
            if (bc.pl_path != "mailbox" && bc.pl_path != "fifo") {
                std::fprintf(stderr, "unknown --pl-path %s (mailbox, fifo)\n", bc.pl_path.c_str());
                return 2;
            }
            check_overlay(bc);                 // before the first fabric access (the probe below reads registers)
            std::unique_ptr<board::Probe> probe;
            if (bc.probe) probe = std::make_unique<board::Probe>(bc.probe_base, bc.mem);
            auto run_pl = [&](auto& tr) -> int {
                using T = std::decay_t<decltype(tr)>;
                std::printf("PS<->PL path: %s\n", tr.name());
                if (!bc.selftest.empty()) return selftest(bc, tr, probe.get());
                if (!bc.bench.empty()) return latency_bench(bc, tr, probe.get(), "pl");
                board::PacketBackend<T> be(tr, probe.get());
                be.configure(c.params);
                std::printf("%s: model loaded into the fabric%s\n", c.name.c_str(),
                            probe ? (", cycle counter at " + std::to_string(probe->clk_khz()) + " kHz").c_str() : "");
                const int rc = race(c, be);
                if (be.errors()) std::printf("%s: %llu quote engine errors (no quote sent for those updates)\n", c.name.c_str(),
                                             (unsigned long long)be.errors());
                return rc;
            };
            if (bc.pl_path == "mailbox") { board::MailboxTransport tr(bc.mbox_base, bc.mem, bc.mbox_ack); return run_pl(tr); }
            if (bc.pl_path == "fifo") { board::AxisFifoTransport tr(bc.fifo_base, bc.mem); return run_pl(tr); }
            std::fprintf(stderr, "unknown --pl-path %s (mailbox, fifo)\n", bc.pl_path.c_str());
            return 2;
        }
        std::fprintf(stderr, "unknown --engine %s (pl, model, sw)\n", bc.engine.c_str());
        return 2;
    } catch (const std::exception& e) {
        std::fprintf(stderr, "board_contestant: %s\n", e.what());
        return 1;
    }
}
