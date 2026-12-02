// Moving one quote-engine packet into the fabric and its answer back out.
//
//   MailboxTransport   the fast path on the KV260 (default, --pl-path mailbox): fpga/mailbox/axi_mailbox.v on
//                      M_AXI_HPM1_FPD, no interconnect. One 32-byte store (STP q0,q1) sends a packet, one 16-byte
//                      load (LDR q) polls for and takes the answer.
//   AxisFifoTransport  LEGACY path (--pl-path fifo, overlay from fpga/vivado/kv260_bd_fifo.tcl): AXI4-Stream FIFO IP (axi_fifo_mm_s, PG080) driven by
//                      memory-mapped register writes/reads. 8 words in (256-bit BOOK/PARAM/LUT packet),
//                      4 words out (128-bit answer). Width converters in the block design join/split the
//                      32-bit FIFO stream into the engine's 256/128-bit packets (word 0 = bits 31:0).
//   HlsModelTransport  the same packets through the HLS C model (quote_engine() from fpga/hls), so the
//                      packing code is tested on any machine without the board.
//   SwTransport        the same packets answered by quote_core on this CPU: the software baseline, measured
//                      with exactly the same tools as the fabric.
// Every transport has xfer() (one packet in, its answer out) and send()/recv() (several packets in flight:
// bursts, where the per-message latencies come from the cycle counter's log).
//   Probe              the cycle counter (fpga/probe/latency_probe.v): engine-only latency per packet.
//
// Register maps: AXI4-Stream FIFO per AMD PG080 (AXI4-Lite data interface); probe per fpga/PLAN.md s.4.
#pragma once
#include <cstdint>
#include <stdexcept>

#include "mmio.hpp"
#include "quote_engine.hpp"

namespace board {

// ---- AXI4-Stream FIFO (axi_fifo_mm_s) -----------------------------------------------------------
class AxisFifoTransport {
public:
    // Register offsets (PG080, "Register Space")
    static constexpr uint32_t ISR = 0x00, IER = 0x04, TDFR = 0x08, TDFV = 0x0C, TDFD = 0x10, TLR = 0x14;
    static constexpr uint32_t RDFR = 0x18, RDFO = 0x1C, RDFD = 0x20, RLR = 0x24, SRR = 0x28;
    static constexpr uint32_t RESET_KEY = 0xA5;

    AxisFifoTransport(uint64_t base, const std::string& dev = "/dev/mem", uint32_t spin_limit = 1u << 20)
        : io_(base, 0x1000, dev), spin_limit_(spin_limit) {
        io_.wr(TDFR, RESET_KEY);          // reset both FIFOs, clear interrupts, no interrupts used
        io_.wr(RDFR, RESET_KEY);
        io_.wr(ISR, 0xFFFFFFFFu);
        io_.wr(IER, 0);
        if (io_.rd(TDFV) < 8) throw std::runtime_error("AXI-Stream FIFO: transmit FIFO too small or not present at this address");
    }

    // One packet in, one packet out. Returns false on timeout or a malformed answer.
    bool xfer(const uint32_t in[8], uint32_t out[4]) { send(in); return recv(out); }

    // Queue one packet (the transmit FIFO holds 512 words = 64 packets; keep bursts at or below 32).
    void send(const uint32_t in[8]) {
        for (int i = 0; i < 8; ++i) io_.wr(TDFD, in[i]);
        io_.wr(TLR, 32);                  // bytes: starts the transmit, TLAST on the last beat
    }

    // Wait for the next answer. Returns false on timeout or a malformed answer.
    bool recv(uint32_t out[4]) { return wait() && read(out); }

    // recv() in two halves, so the latency bench can read the cycle counter between them:
    // wait() returns once the answer is in the receive FIFO, read() takes it out.
    bool wait() {
        uint32_t n = 0;
        while (io_.rd(RDFO) == 0)
            if (++n > spin_limit_) return false;
        return true;
    }
    bool read(uint32_t out[4]) {
        const uint32_t bytes = io_.rd(RLR) & 0x7FFFFFu;     // must be read before RDFD
        if (bytes != 16) {                // drain whatever arrived, then report
            for (uint32_t i = 0; i < (bytes + 3) / 4; ++i) (void)io_.rd(RDFD);
            return false;
        }
        for (int i = 0; i < 4; ++i) out[i] = io_.rd(RDFD);
        return true;
    }

    const char* name() const { return "fpga (AXI-Stream FIFO)"; }

private:
    Mmio io_;
    uint32_t spin_limit_;
};

// ---- AXI4 mailbox (fpga/mailbox/axi_mailbox.v): the fast path -----------------------------------------
// Register map (see the RTL): 0x00/0x10 packet halves (the write that covers byte 0x1F launches it), 0x20 OUT
// (words 0-2 = answer, word 3 = {valid, waiting}), 0x30 STATUS / CTRL (word 2 = "MBOX").
// The mapping is Device memory (/dev/mem, O_SYNC), where aligned 16-byte LDR/STR q accesses are allowed.
// ack = true selects the mailbox's ACK mode (reads only peek; a posted write to OUT pops): the fallback if this
// port ever splits a 16-byte load into narrower reads, in which case no read would pop (see the RTL header).
class MailboxTransport {
public:
    static constexpr uint32_t IN = 0x00, OUT = 0x20, STATUS = 0x30, CTRL = 0x30;
    static constexpr uint32_t MAGIC = 0x4D424F58u;   // "MBOX"

    MailboxTransport(uint64_t base, const std::string& dev = "/dev/mem", bool ack = false, uint32_t spin_limit = 1u << 20)
        : io_(base, 0x1000, dev), ack_(ack), spin_limit_(spin_limit) {
#if !defined(__aarch64__)
        ack_ = true;                      // no 16-byte accesses off the A53: 32-bit reads peek, so pop by write
#endif
        if (io_.rd(STATUS + 8) != MAGIC)
            throw std::runtime_error("AXI4 mailbox not found at this address (STATUS word 2 is not \"MBOX\"): "
                                     "is the legacy FIFO overlay loaded? Then use --pl-path fifo");
        io_.wr(CTRL, ack_ ? 1u : 0u);
        Mmio::fence();
        uint32_t stale[4];
        for (int n = 0; n < 64 && peek(stale); ++n) pop();   // answers left over from an earlier run
    }

    bool xfer(const uint32_t in[8], uint32_t out[4]) { send(in); return recv(out); }

    // Queue one packet (the mailbox holds 16 packets on the way in and 32 answers on the way out).
    void send(const uint32_t in[8]) {
        volatile uint8_t* p = io_.ptr(IN);
#if defined(__aarch64__)
        asm volatile("ldp q0, q1, [%1]\n\tstp q0, q1, [%0]" :: "r"(p), "r"(in) : "v0", "v1", "memory");
#else
        for (int i = 0; i < 8; ++i) io_.wr(IN + 4u * uint32_t(i), in[i]);   // word 7 last: it launches the packet
        (void)p;
#endif
    }

    // Wait for the next answer and take it. Returns false on timeout.
    bool recv(uint32_t out[4]) { return wait() && read(out); }

    // recv() in two halves, like AxisFifoTransport, for the latency bench's stage pass. With the mailbox the
    // read that sees the answer is the read that takes it, so wait() does both and read() only copies (and, in
    // ACK mode, pops).
    bool wait() {
        uint32_t n = 0;
        while (!peek(pending_))
            if (++n > spin_limit_) return false;
        return true;
    }
    bool read(uint32_t out[4]) {
        for (int k = 0; k < 3; ++k) out[k] = pending_[k];
        out[3] = 0;                       // the engine's word 3 is always 0; the mailbox put its status there
        if (ack_) pop();
        return true;
    }

    const char* name() const { return ack_ ? "fpga (AXI4 mailbox, ack mode)" : "fpga (AXI4 mailbox)"; }

private:
    // One 16-byte read of OUT; true if it held an answer (in pop-on-read mode, that read also removed it).
    bool peek(uint32_t w[4]) {
        volatile uint8_t* p = io_.ptr(OUT);
#if defined(__aarch64__)
        asm volatile("ldr q0, [%1]\n\tst1 {v0.4s}, [%0]" :: "r"(w), "r"(p) : "v0", "memory");
#else
        for (int k = 0; k < 4; ++k) w[k] = io_.rd(OUT + 4u * uint32_t(k));
        (void)p;
#endif
        return (w[3] >> 31) != 0;
    }
    void pop() { io_.wr(OUT, 0); }

    Mmio io_;
    bool ack_;
    uint32_t spin_limit_;
    uint32_t pending_[4] = {};
};

// ---- the HLS C model, same packets ---------------------------------------------------------------
class HlsModelTransport {
public:
    bool xfer(const uint32_t in[8], uint32_t out[4]) { send(in); return recv(out); }
    void send(const uint32_t in[8]) {
        pkt_in_t p;
        for (int k = 0; k < 8; ++k) set_w(p.data, k, int32_t(in[k]));
        p.last = true;
        s_in_.write(p);
        quote_engine(s_in_, s_out_);      // ap_ctrl_none engine: one call = one packet
    }
    bool recv(uint32_t out[4]) {
        if (s_out_.empty()) return false;
        const pkt_out_t o = s_out_.read();
        for (int k = 0; k < 4; ++k) out[k] = uint32_t(get_w(o.data, k));
        return true;
    }
    const char* name() const { return "fpga C model"; }

private:
    hls::stream<pkt_in_t> s_in_;
    hls::stream<pkt_out_t> s_out_;
};

// ---- quote_core on this CPU, same packets ----------------------------------------------------------
// Mirrors quote_engine(): PARAM/LUT packets configure it and are answered {header, 0, 0, 0}.
class SwTransport {
public:
    bool xfer(const uint32_t in[8], uint32_t out[4]) { send(in); return recv(out); }
    void send(const uint32_t in[8]) {
        const int type = int(in[0] & 0xFF);
        int32_t bid = 0, ask = 0;
        if (type == QE_TYPE_PARAM) p_ = QuoteParams{int32_t(in[1]), int32_t(in[2]), int32_t(in[3]), int32_t(in[4])};
        else if (type == QE_TYPE_LUT) lut_[in[1] & ((1u << (2 * QE_LUT_BITS)) - 1)] = int32_t(in[2]);
        else {
            const Quote q = quote_core(int32_t(in[1]), int32_t(in[2]), int32_t(in[3]), int32_t(in[4]), int32_t(in[5]), p_, lut_);
            bid = q.bid; ask = q.ask;
        }
        pending_[0] = in[0]; pending_[1] = uint32_t(bid); pending_[2] = uint32_t(ask); pending_[3] = 0;
        has_ = true;
    }
    bool recv(uint32_t out[4]) {
        if (!has_) return false;
        for (int k = 0; k < 4; ++k) out[k] = pending_[k];
        has_ = false;
        return true;
    }
    const char* name() const { return "cpu quote_core (packets)"; }
    const QuoteParams& params() const { return p_; }
    const int32_t* lut() const { return lut_; }

private:
    QuoteParams p_{0, 0, 0, 0};
    int32_t lut_[1 << (2 * QE_LUT_BITS)] = {};
    uint32_t pending_[4] = {};
    bool has_ = false;            // one answer buffered: bursts are not supported for sw
};

// ---- cycle counter (fpga/probe/latency_probe.v) --------------------------------------------------
class Probe {
public:
    static constexpr uint32_t CTRL = 0x00, CNT_LO = 0x04, CNT_HI = 0x08, LAST_LAT = 0x0C, LAST_SEQ = 0x10, COUNT = 0x14;
    static constexpr uint32_t MIN = 0x18, MAX = 0x1C, SUM_LO = 0x20, SUM_HI = 0x24, CLK_KHZ = 0x28, LOG_COUNT = 0x2C;
    static constexpr uint32_t LAST_TIN = 0x30, LAST_TOUT = 0x34;   // counter[31:0] at the last BOOK packet's engine in / out
    static constexpr uint32_t HIST = 0x80, LOG = 0x2000;
    static constexpr uint32_t LOG_N = 1024;   // per-message log entries (ring), latency_probe LOG_LG = 10
    static constexpr int HIST_BINS = 33;   // 0..31 cycles, bin 32 = 32 or more
    static constexpr uint32_t CTRL_CLEAR = 1, CTRL_ENABLE = 2;

    Probe(uint64_t base, const std::string& dev = "/dev/mem") : io_(base, 0x4000, dev) {
        clk_khz_ = io_.rd(CLK_KHZ);
        if (clk_khz_ == 0 || clk_khz_ > 1000000) throw std::runtime_error("cycle counter not found (CLK_KHZ = " + std::to_string(clk_khz_) + ")");
        clear();
    }
    void clear() { io_.wr(CTRL, CTRL_CLEAR | CTRL_ENABLE); io_.wr(CTRL, CTRL_ENABLE); }
    uint32_t clk_khz() const { return clk_khz_; }
    uint32_t last_seq() const { return io_.rd(LAST_SEQ); }
    uint32_t last_lat() const { return io_.rd(LAST_LAT); }
    uint32_t count() const { return io_.rd(COUNT); }
    uint32_t min() const { return io_.rd(MIN); }
    uint32_t max() const { return io_.rd(MAX); }
    uint64_t sum() const { const uint64_t lo = io_.rd(SUM_LO); return lo | (uint64_t(io_.rd(SUM_HI)) << 32); }
    uint32_t hist(int bin) const { return io_.rd(HIST + 4u * uint32_t(bin)); }
    // Per-message log: messages since the last clear, and message k's seq / latency (valid for the newest LOG_N).
    uint32_t log_count() const { return io_.rd(LOG_COUNT); }
    uint32_t log_seq(uint32_t k) const { return io_.rd(LOG + 8u * (k % LOG_N)); }
    uint32_t log_lat(uint32_t k) const { return io_.rd(LOG + 8u * (k % LOG_N) + 4u); }
    // Stage timestamps (32-bit, wrap every ~17 s at 250 MHz: only differences are used). A bitstream from before
    // these registers existed reads 0 for both.
    uint32_t cnt_lo() const { return io_.rd(CNT_LO); }
    uint32_t last_tin() const { return io_.rd(LAST_TIN); }
    uint32_t last_tout() const { return io_.rd(LAST_TOUT); }
    uint64_t counter() const { const uint64_t lo = io_.rd(CNT_LO); return lo | (uint64_t(io_.rd(CNT_HI)) << 32); }   // LO latches HI

private:
    Mmio io_;
    uint32_t clk_khz_ = 0;
};

}  // namespace board
