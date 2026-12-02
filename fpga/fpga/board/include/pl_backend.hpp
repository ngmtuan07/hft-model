// Quote backend that sends the book to the quote engine as packets (fpga/hls/quote_engine.hpp stream
// protocol) through a transport: the real fabric (AxisFifoTransport) or the HLS C model.
// Plugs into stoikov::Contestant (cpu-stoikov/include/contestant.hpp) in place of CpuBackend.
#pragma once
#include <cstdint>
#include <fstream>
#include <stdexcept>
#include <string>
#include <vector>

#include "pl_transport.hpp"
#include "quote_engine.hpp"
#include "stoikov.hpp"

namespace board {

// Packet words (hftmodel/fpga.py): w0 = {seq[23:0], type[7:0]}; BOOK: w1 bid, w2 ask, w3 bid qty, w4 ask qty, w5 inv.
inline void pack_book(uint32_t seq, int32_t bb, int32_t ba, int32_t bq, int32_t aq, int32_t inv, uint32_t w[8]) {
    w[0] = ((seq & 0xFFFFFFu) << 8) | uint32_t(QE_TYPE_BOOK);
    w[1] = uint32_t(bb); w[2] = uint32_t(ba); w[3] = uint32_t(bq); w[4] = uint32_t(aq); w[5] = uint32_t(inv);
    w[6] = w[7] = 0;
}

// The PARAM + LUT packets of a params file (cpu-stoikov/params/*.hex or the top of stream_in.hex), as raw words.
inline std::vector<std::vector<uint32_t>> load_config_packets(const std::string& path) {
    std::ifstream f(path);
    if (!f) throw std::runtime_error("cannot open model parameters " + path);
    std::vector<std::vector<uint32_t>> pk;
    std::string line;
    int32_t w[8];
    while (std::getline(f, line)) {
        if (!stoikov::parse_hex_line(line, w, 8)) continue;
        if ((w[0] & 0xFF) == QE_TYPE_BOOK) break;
        pk.emplace_back(w, w + 8);
    }
    if (pk.size() != 1 + stoikov::LUT_SIZE)
        throw std::runtime_error(path + ": expected " + std::to_string(1 + stoikov::LUT_SIZE) + " config packets, got " + std::to_string(pk.size()));
    return pk;
}

template <class Transport>
class PacketBackend {
public:
    PacketBackend(Transport& t, Probe* probe) : t_(t), probe_(probe) {}

    // Loads the model into the engine. Every config packet must come back as {header, 0, 0, 0}.
    void configure(const std::string& params_path) {
        uint32_t out[4];
        for (const auto& p : load_config_packets(params_path)) {
            if (!t_.xfer(p.data(), out)) throw std::runtime_error("quote engine did not answer a config packet");
            if (out[0] != p[0] || out[1] != 0 || out[2] != 0)
                throw std::runtime_error("quote engine answered a config packet wrongly (header " + std::to_string(out[0]) + ")");
        }
        if (probe_) probe_->clear();
    }

    const char* name() const { return t_.name(); }

    Quote quote(int32_t bb, int32_t ba, int32_t bq, int32_t aq, int32_t inv, uint32_t seq) {
        uint32_t in[8], out[4];
        pack_book(seq, bb, ba, bq, aq, inv, in);
        last_seq_ = seq & 0xFFFFFFu;
        if (!t_.xfer(in, out) || out[0] != in[0]) { ++errors_; return Quote{-1, -1}; }   // don't quote on a bad answer
        return Quote{int32_t(out[1]), int32_t(out[2])};
    }

    // Engine-only cycles for the last quote, from the cycle counter; 0 without a probe or if it saw a
    // different packet (then the measurement can't be attributed).
    uint32_t last_cycles() {
        if (!probe_ || probe_->last_seq() != last_seq_) return 0;
        return probe_->last_lat();
    }
    uint32_t clk_khz() const { return probe_ ? probe_->clk_khz() : 0; }
    uint64_t errors() const { return errors_; }
    Transport& transport() { return t_; }

private:
    Transport& t_;
    Probe* probe_;
    uint32_t last_seq_ = 0;
    uint64_t errors_ = 0;
};

}  // namespace board
