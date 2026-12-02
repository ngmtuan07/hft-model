// A race contestant running the A-S/CST model, generic over where the quote is computed.
//
//   Contestant<CpuBackend>   cpu-stoikov/src/stoikov_trader.cpp: quote_core on this CPU
//   Contestant<PlBackend>    fpga/board/board_contestant.cpp:    quote_core in the KV260 fabric
//
// Everything else is shared, so the two behave identically except for the quote path:
//   * decides only on market-flow updates (Tob 0x10); 0x11 only refreshes the book (race rule)
//   * inventory in lots from fills (stoikov::inv_lots), the model's desired bid/ask -> OrderManager
//   * stale quote (Flash 0x12): IOC immediately, before anything else in the batch
//   * after sending, one Timing message (proto::Timing): in / compute / out / total, plus the backend's
//     engine cycle count if it has one
//
// A Backend provides:
//   const char* name() const;
//   Quote quote(int32_t bb, int32_t ba, int32_t bq, int32_t aq, int32_t inv, uint32_t seq);
//   uint32_t last_cycles();      // engine-only cycles for the last quote, 0 if unknown (read after sending)
//   uint32_t clk_khz() const;    // engine clock, 0 if none
// compute_ns in the Timing message is measured around quote(): for the FPGA it includes the PS<->PL
// round trip, so the stages add up; compute_cycles carries the engine-only time from the cycle counter.
#pragma once
#include <algorithm>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>

#include "net.hpp"
#include "proto.hpp"
#include "stoikov.hpp"
#include "util.hpp"

namespace stoikov {

struct ContestantConfig {
    std::string name = "cpu-stoikov", host = "127.0.0.1", params = "params/INTC_2012-06-21.hex";
    uint16_t port = 9000;
    uint64_t delay_ns = 0;
    uint32_t qty = 100, timing_every = 1;
    double duration = 70;
    double idle_exit = 0;          // > 0: exit once nothing has arrived for this many seconds (after trading started)
    int core = -1, rt = 0, busy_poll = 0;
    bool mlock = false, kernel_ts = false, no_mm = false;
};

// Parses one common option; returns false if `k` isn't one (the caller handles its own options).
// `v` fetches the option's value.
template <class ValueFn>
bool parse_common(ContestantConfig& c, const std::string& k, ValueFn v) {
    if (k == "--name") c.name = v();
    else if (k == "--exchange") { const std::string s = v(); const auto p = s.find(':'); c.host = s.substr(0, p); if (p != std::string::npos) c.port = uint16_t(std::atoi(s.c_str() + p + 1)); }
    else if (k == "--params") c.params = v();
    else if (k == "--delay-ns") c.delay_ns = std::strtoull(v().c_str(), nullptr, 10);
    else if (k == "--qty") c.qty = uint32_t(std::atoi(v().c_str()));
    else if (k == "--duration") c.duration = std::atof(v().c_str());
    else if (k == "--timing-every") c.timing_every = uint32_t(std::atoi(v().c_str()));
    else if (k == "--core") c.core = std::atoi(v().c_str());
    else if (k == "--rt") c.rt = std::atoi(v().c_str());
    else if (k == "--mlock") c.mlock = true;
    else if (k == "--busy-poll") c.busy_poll = std::atoi(v().c_str());
    else if (k == "--kernel-ts") c.kernel_ts = true;
    else if (k == "--no-mm") c.no_mm = true;
    else if (k == "--idle-exit") c.idle_exit = std::atof(v().c_str());
    else return false;
    return true;
}

constexpr const char* COMMON_USAGE =
    "  --name NAME --exchange IP:PORT --params FILE --qty 100 --duration S --delay-ns N --timing-every N\n"
    "  --no-mm (stale quotes only)  --idle-exit S (quit when the exchange has been silent S seconds)\n"
    "  latency: --core N --rt PRIO --mlock --busy-poll US --kernel-ts\n";

// Applies the process-wide latency settings (clock, pinning, real-time, mlock). Call once before run().
inline void setup_process(const ContestantConfig& c) {
    if (c.kernel_ts) util::use_realtime_clock(true);
    if (c.core >= 0)
        std::printf("%s: %s\n", c.name.c_str(),
                    util::pin_to_core(c.core) ? ("pinned to core " + std::to_string(c.core)).c_str() : "core pinning unavailable (Linux only)");
    const std::string rt = util::realtime_setup(c.rt, c.mlock);
    if (!rt.empty()) std::printf("%s: %s\n", c.name.c_str(), rt.c_str());
}

template <class Backend>
class Contestant {
public:
    Contestant(const ContestantConfig& c, Backend& be)
        : c_(c), be_(be), om_(c.qty), ex_(util::make_addr(c.host, c.port)) {
        fd_ = util::udp_socket("0.0.0.0", 0, 4 << 20, c.busy_poll);
        connected_ = net::connect_udp(fd_, ex_);
        if (c.kernel_ts && !net::enable_rx_timestamps(fd_))
            std::fprintf(stderr, "%s: kernel timestamps unavailable\n", c.name.c_str());
    }

    bool login(double timeout_s = 60.0) {
        proto::Hello h{};
        h.type = proto::MSG_HELLO;
        h.len = proto::MSG_SIZE;
        h.md_port = util::bound_port(fd_);
        std::memcpy(h.name, c_.name.data(), std::min(c_.name.size(), sizeof(h.name)));
        const uint64_t until = util::now_ns() + uint64_t(timeout_s * 1e9);
        uint64_t next_send = 0;
        while (util::now_ns() < until && !stop_requested()) {
            if (util::now_ns() >= next_send) {
                const void* p = &h;
                net::send_batch(fd_, &p, sizeof(h), 1, connected_ ? nullptr : &ex_);
                next_send = util::now_ns() + 200000000ull;
            }
            proto::ExecReport r;
            if (::recv(fd_, &r, sizeof(r), MSG_DONTWAIT) == ssize_t(sizeof(r)) && r.type == proto::MSG_HELLO_ACK) {
                std::printf("%s: registered as contestant %u (quote engine: %s)\n", c_.name.c_str(), r.reason, be_.name());
                std::fflush(stdout);
                return true;
            }
        }
        return false;
    }

    void run() {
        const uint64_t end = util::now_ns() + uint64_t(c_.duration * 1e9);
        const uint64_t idle_ns = uint64_t(c_.idle_exit * 1e9);
        uint64_t last_rx = util::now_ns();
        bool got_any = false;
        proto::Tob latest{};
        while (!stop_requested()) {
            const int n = rx_.recv_batch(fd_, buf_, net::MAX_BATCH);
            if (n > 0) {
                const uint64_t t_user = util::now_ns();
                last_rx = t_user;
                got_any = true;
                uint64_t t_in = 0;
                bool act = false;
                for (int i = 0; i < n; ++i) {
                    if (buf_[i].len != ssize_t(proto::MSG_SIZE)) continue;
                    uint16_t type;
                    std::memcpy(&type, buf_[i].buf, sizeof(type));
                    if (type == proto::MSG_FLASH) {          // stale quote: fire first, think later
                        proto::Flash f;
                        std::memcpy(&f, buf_[i].buf, sizeof(f));
                        snipe(f, buf_[i].kernel_ts ? buf_[i].kernel_ts : t_user);
                        continue;
                    }
                    if (type >= proto::MSG_ACK) {
                        proto::ExecReport r;
                        std::memcpy(&r, buf_[i].buf, sizeof(r));
                        om_.on_report(r);
                        continue;
                    }
                    proto::Tob t;
                    std::memcpy(&t, buf_[i].buf, sizeof(t));
                    if ((t.type != proto::MSG_TOB && t.type != proto::MSG_TOB_CONTESTANT) || t.seq < latest.seq) continue;
                    latest = t;
                    if (t.type == proto::MSG_TOB) {
                        act = true;
                        t_in = buf_[i].kernel_ts ? buf_[i].kernel_ts : t_user;
                    }
                }
                if (act && !c_.no_mm) {
                    ++md_count_;
                    on_tob(latest, t_in);
                }
            }
            if (((++loops_) & 0xFFF) == 0) {
                const uint64_t now = util::now_ns();
                if (now >= end) break;
                if (idle_ns && got_any && now - last_rx > idle_ns) {
                    std::printf("%s: exchange silent for %.0f s, exiting\n", c_.name.c_str(), c_.idle_exit);
                    break;
                }
            }
        }
        report();
    }

    static void request_stop() { stop_flag() = 1; }

private:
    static volatile int& stop_flag() { static volatile int f = 0; return f; }
    static bool stop_requested() { return stop_flag() != 0; }

    // ---- hot path ------------------------------------------------------------------------------
    void on_tob(const proto::Tob& t, uint64_t t_in) {
        if (t.bid == proto::NO_PRICE || t.ask == proto::NO_PRICE || t.ask <= t.bid) return;
        const int32_t inv = om_.inventory_lots();
        const uint64_t t0 = util::now_ns();
        const Quote q = be_.quote(int32_t(t.bid), int32_t(t.ask), clamp_qty(t.bid_qty), clamp_qty(t.ask_qty), inv, t.seq);
        const uint64_t t1 = util::now_ns();
        compute_.add(t1 - t0);
        ++quotes_;
        const int n = om_.on_quote(q.bid > 0 ? uint32_t(q.bid) : 0, q.ask > 0 ? uint32_t(q.ask) : 0, t.seq, out_);
        if (!n) return;
        util::spin_ns(c_.delay_ns);
        const uint64_t t_out = util::now_ns();
        const void* ptrs[OrderManager::MAX_OUT];
        for (int i = 0; i < n; ++i) {
            std::memcpy(out_[i] + 24, &t_out, sizeof(t_out));    // client_ts at offset 24 in NewOrder and Cancel
            ptrs[i] = out_[i];
        }
        net::send_batch(fd_, ptrs, proto::MSG_SIZE, n, connected_ ? nullptr : &ex_);
        const uint64_t t_sent = util::now_ns();
        t2t_.add(t_sent - t_in);
        if (t_in != t0) in_.add(t0 - t_in);
        out_h_.add(t_sent - t1);
        const uint32_t cycles = be_.last_cycles();                 // after the send: off the hot path
        if (cycles) cycles_.add(cycles);
        send_timing(t.seq, t0 - t_in, t1 - t0, t_sent - t1, t_sent - t_in, cycles);
    }

    void snipe(const proto::Flash& f, uint64_t t_in) {
        const uint64_t t0 = util::now_ns();
        OrderManager::Msg m;
        om_.snipe(f, m);
        util::spin_ns(c_.delay_ns);
        const uint64_t ts = util::now_ns();
        std::memcpy(m + 24, &ts, sizeof(ts));
        const void* p = m;
        net::send_batch(fd_, &p, proto::MSG_SIZE, 1, connected_ ? nullptr : &ex_);
        const uint64_t t_sent = util::now_ns();
        snipe_t2t_.add(t_sent - t_in);
        send_timing(f.seq, t0 - t_in, 0, t_sent - t0, t_sent - t_in, 0);
    }

    void send_timing(uint32_t seq, uint64_t in_ns, uint64_t compute_ns, uint64_t out_ns, uint64_t total_ns, uint32_t cycles) {
        if (!c_.timing_every || (++timing_n_ % c_.timing_every) != 0) return;
        auto u32 = [](uint64_t v) { return v > 0xFFFFFFFFull ? 0xFFFFFFFFu : uint32_t(v); };
        proto::Timing m{proto::MSG_TIMING, uint16_t(proto::MSG_SIZE), seq, u32(in_ns), u32(compute_ns), u32(out_ns),
                        u32(total_ns), cycles, cycles ? be_.clk_khz() : 0};
        const void* p = &m;
        net::send_batch(fd_, &p, proto::MSG_SIZE, 1, connected_ ? nullptr : &ex_);
    }

    void report() const {
        auto f = [](const util::Histogram& h, double p) { return util::fmt_ns(double(h.percentile(p))); };
        std::printf("%s: md %llu, quotes %llu, orders %llu, cancels %llu, rejects %llu, fills %llu, position %+lld\n",
                    c_.name.c_str(), (unsigned long long)md_count_, (unsigned long long)quotes_, (unsigned long long)om_.orders(),
                    (unsigned long long)om_.cancels(), (unsigned long long)om_.rejects(), (unsigned long long)om_.fills(),
                    (long long)om_.position());
        std::printf("%s: compute (%s) p50 %s p99 %s p99.9 %s max %s\n", c_.name.c_str(), be_.name(), f(compute_, 50).c_str(),
                    f(compute_, 99).c_str(), f(compute_, 99.9).c_str(), util::fmt_ns(double(compute_.max())).c_str());
        if (cycles_.count())
            std::printf("%s: engine cycles p50 %llu p99 %llu max %llu at %u kHz\n", c_.name.c_str(),
                        (unsigned long long)cycles_.percentile(50), (unsigned long long)cycles_.percentile(99),
                        (unsigned long long)cycles_.max(), be_.clk_khz());
        std::printf("%s: tick-to-trade in process (%s -> orders handed to kernel): p50 %s p99 %s p99.9 %s (n=%llu)\n",
                    c_.name.c_str(), c_.kernel_ts ? "kernel rx timestamp" : "user rx", f(t2t_, 50).c_str(), f(t2t_, 99).c_str(),
                    f(t2t_, 99.9).c_str(), (unsigned long long)t2t_.count());
        std::printf("%s: stages p50: in %s, compute %s, out %s\n", c_.name.c_str(), f(in_, 50).c_str(), f(compute_, 50).c_str(),
                    f(out_h_, 50).c_str());
        if (om_.snipes())
            std::printf("%s: stale quotes answered %llu, tick-to-trade p50 %s p99 %s\n", c_.name.c_str(),
                        (unsigned long long)om_.snipes(), f(snipe_t2t_, 50).c_str(), f(snipe_t2t_, 99).c_str());
    }

    ContestantConfig c_;
    Backend& be_;
    OrderManager om_;
    sockaddr_in ex_;
    int fd_ = -1;
    bool connected_ = false;
    net::Receiver rx_;
    net::Rx buf_[net::MAX_BATCH];
    alignas(64) OrderManager::Msg out_[OrderManager::MAX_OUT];
    uint64_t loops_ = 0, timing_n_ = 0, md_count_ = 0, quotes_ = 0;
    util::Histogram compute_, t2t_, in_, out_h_, snipe_t2t_, cycles_;
};

// quote_core on this CPU, with parameters from a params/stream_in.hex file.
struct CpuBackend {
    explicit CpuBackend(const Model& m) : m_(m) {}
    const char* name() const { return "cpu quote_core"; }
    Quote quote(int32_t bb, int32_t ba, int32_t bq, int32_t aq, int32_t inv, uint32_t) const {
        return quote_core(bb, ba, bq, aq, inv, m_.p, m_.lut);
    }
    uint32_t last_cycles() const { return 0; }
    uint32_t clk_khz() const { return 0; }
    Model m_;
};

}  // namespace stoikov
