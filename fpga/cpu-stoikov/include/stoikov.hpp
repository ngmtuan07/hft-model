// Avellaneda-Stoikov + Cont-Stoikov-Talreja model for the CPU contestant.
//
// The quote itself is NOT reimplemented here: it is quote_core() from fpga/hls/quote_engine.cpp, the
// exact source the FPGA synthesizes (compiled for the CPU through fpga/hls/hls_compat.hpp). The model's
// parameters come from the same file the FPGA is configured from: the PARAM + LUT packets at the top of
// output/fpga_vectors/stream_in.hex (written by cpu-stoikov/model/scripts/export_fpga_vectors.py).
// Same source + same parameters = bit-identical quotes on both contestants.
#pragma once
#include <cstdint>
#include <cstring>
#include <fstream>
#include <stdexcept>
#include <string>

#include "proto.hpp"
#include "quote_engine.hpp"

namespace stoikov {

constexpr int LUT_SIZE = 1 << (2 * QE_LUT_BITS);

struct Model {
    QuoteParams p{0, 0, 0, 0};
    int32_t lut[LUT_SIZE] = {};
    int lut_entries = 0;
    bool have_params = false;
};

// One hex line = `words` 32-bit words, most significant word first (hftmodel/fpga.py _hexline).
inline bool parse_hex_line(const std::string& line, int32_t* w, int words) {
    if (int(line.size()) < 8 * words) return false;
    for (int i = 0; i < words; ++i)
        w[words - 1 - i] = int32_t(uint32_t(std::stoul(line.substr(size_t(8 * i), 8), nullptr, 16)));
    return true;
}

// Reads the configuration packets (PARAM, LUT) from a stream_in.hex, stopping at the first BOOK packet.
inline Model load_model(const std::string& path) {
    std::ifstream f(path);
    if (!f) throw std::runtime_error("cannot open model parameters " + path +
                                     " (run cpu-stoikov/model/scripts/export_fpga_vectors.py first)");
    Model m;
    std::string line;
    int32_t w[8];
    while (std::getline(f, line)) {
        if (!parse_hex_line(line, w, 8)) continue;
        const int type = w[0] & 0xFF;
        if (type == QE_TYPE_BOOK) break;
        if (type == QE_TYPE_PARAM) {
            m.p = QuoteParams{w[1], w[2], w[3], w[4]};
            m.have_params = true;
        } else if (type == QE_TYPE_LUT) {
            m.lut[w[1] & (LUT_SIZE - 1)] = w[2];
            ++m.lut_entries;
        }
    }
    if (!m.have_params || m.lut_entries != LUT_SIZE)
        throw std::runtime_error(path + ": expected 1 PARAM and " + std::to_string(LUT_SIZE) + " LUT packets, got " +
                                 std::to_string(int(m.have_params)) + " and " + std::to_string(m.lut_entries));
    return m;
}

// Inventory in lots (the model's unit), rounded half away from zero. The FPGA board contestant must use
// the same rule, or the two contestants will quote differently with the same position.
inline int32_t inv_lots(int64_t position_shares, uint32_t lot) {
    const int64_t l = int64_t(lot);
    const int64_t r = position_shares >= 0 ? (position_shares + l / 2) / l : -((-position_shares + l / 2) / l);
    return int32_t(r);
}

inline int32_t clamp_qty(uint32_t q) { return q > uint32_t(INT32_MAX) ? INT32_MAX : int32_t(q); }

// Order management shared by every contestant that runs this model (CPU trader, FPGA board contestant):
// turns the model's desired bid/ask into Cancel/NewOrder messages and tracks fills. No sockets: messages
// are written into caller-provided 32-byte buffers. Unit-tested by tests/test_orders.cpp.
//
//   per side: an order already resting at the desired price is kept (its queue position is the point);
//   otherwise the resting order is cancelled and a post-only GTC order is placed at the desired price.
//   desired = 0 means "don't quote this side" (the model returned -1: gated or inventory limit).
//   stale quote (Flash): one IOC on the opposite side at the flash price; inventory limits don't apply.
struct SideState { uint32_t coid = 0, px = 0, left = 0; bool live = false; };

class OrderManager {
public:
    static constexpr int MAX_OUT = 4;   // cancel + new on each side
    using Msg = unsigned char[proto::MSG_SIZE];

    explicit OrderManager(uint32_t qty) : qty_(qty) {}

    // Returns how many messages were written to out (0..MAX_OUT). client_ts is left 0: the caller
    // stamps it (offset 24 in both NewOrder and Cancel) just before sending.
    int on_quote(uint32_t desired_bid, uint32_t desired_ask, uint32_t seq, Msg* out) {
        int n = 0;
        plan(bid_, proto::SIDE_BUY, desired_bid, seq, out, n);
        plan(ask_, proto::SIDE_SELL, desired_ask, seq, out, n);
        return n;
    }

    // One IOC on the opposite side of the stale order, written to out.
    void snipe(const proto::Flash& f, Msg& out) {
        const uint32_t coid = ++next_coid_;
        const uint8_t side = f.side == proto::SIDE_SELL ? proto::SIDE_BUY : proto::SIDE_SELL;
        side_of_[coid & (SIDE_MAP - 1)] = side;
        proto::NewOrder o{};
        o.type = proto::MSG_NEW; o.len = proto::MSG_SIZE; o.client_order_id = coid; o.trigger_seq = f.seq;
        o.price = f.price; o.qty = f.qty; o.side = side; o.tif = proto::TIF_IOC; o.post_only = 0;
        std::memcpy(out, &o, proto::MSG_SIZE);
        ++snipes_;
    }

    void on_report(const proto::ExecReport& r) {
        const uint8_t side = side_of_[r.client_order_id & (SIDE_MAP - 1)];
        SideState& s = side == proto::SIDE_BUY ? bid_ : ask_;
        const bool current = s.live && s.coid == r.client_order_id;
        switch (r.type) {
            case proto::MSG_FILL:
                ++fills_;
                position_ += (side == proto::SIDE_BUY ? 1 : -1) * int64_t(r.qty);
                if (current) { s.left = r.leaves; if (!r.leaves) s.live = false; }
                break;
            case proto::MSG_REJECT:
                ++rejects_;
                if (current) s.live = false;
                break;
            case proto::MSG_CANCELLED:
                if (current) s.live = false;
                break;
            default: break;
        }
    }

    int64_t position() const { return position_; }
    int32_t inventory_lots() const { return inv_lots(position_, qty_); }
    const SideState& bid() const { return bid_; }
    const SideState& ask() const { return ask_; }
    uint64_t orders() const { return orders_; }
    uint64_t cancels() const { return cancels_; }
    uint64_t fills() const { return fills_; }
    uint64_t rejects() const { return rejects_; }
    uint64_t snipes() const { return snipes_; }

private:
    static constexpr uint32_t SIDE_MAP = 4096;   // coid -> side, for reports on orders no longer tracked

    void plan(SideState& s, uint8_t side, uint32_t desired, uint32_t seq, Msg* out, int& n) {
        if (s.live && desired && s.px == desired) return;
        if (s.live) {
            proto::Cancel x{};
            x.type = proto::MSG_CANCEL; x.len = proto::MSG_SIZE; x.client_order_id = s.coid; x.trigger_seq = seq;
            std::memcpy(out[n++], &x, proto::MSG_SIZE);
            ++cancels_;
            s.live = false;
        }
        if (!desired) return;
        s = SideState{++next_coid_, desired, qty_, true};
        side_of_[s.coid & (SIDE_MAP - 1)] = side;
        proto::NewOrder o{};
        o.type = proto::MSG_NEW; o.len = proto::MSG_SIZE; o.client_order_id = s.coid; o.trigger_seq = seq;
        o.price = desired; o.qty = qty_; o.side = side; o.tif = proto::TIF_GTC; o.post_only = 1;
        std::memcpy(out[n++], &o, proto::MSG_SIZE);
        ++orders_;
    }

    uint32_t qty_;
    uint32_t next_coid_ = 0;
    SideState bid_, ask_;
    uint8_t side_of_[SIDE_MAP] = {};
    int64_t position_ = 0;
    uint64_t orders_ = 0, cancels_ = 0, fills_ = 0, rejects_ = 0, snipes_ = 0;
};

}  // namespace stoikov
