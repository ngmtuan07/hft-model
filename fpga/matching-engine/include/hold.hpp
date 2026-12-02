// The latency slider: messages from a contestant are held at the exchange for its extra delay, as if
// its cable were longer. No sockets and no clock: times are passed in. Used by src/exchange.cpp;
// unit-tested by tests/test_hold.cpp.
//
// Rules:
//   * with no delay and nothing held, a message is delivered immediately (hold() returns false)
//   * a contestant's messages are never reordered: if anything is held, later messages queue behind it,
//     even when the delay is lowered in between
//   * across contestants, held messages are released in order of release time
//   * the release time is the message's arrival time for judging and latency
#pragma once
#include <cstdint>
#include <cstring>
#include <deque>
#include <vector>

#include "proto.hpp"

namespace hold {

template <class Addr>
struct Held {
    uint64_t release = 0;
    Addr from{};
    unsigned char buf[proto::MSG_SIZE] = {};
};

template <class Addr>
class Queues {
public:
    explicit Queues(size_t lanes) : q_(lanes) {}

    // Returns true if the message was held; false means deliver it now.
    bool hold(size_t lane, int64_t extra_ns, uint64_t t_rx, const Addr& from, const unsigned char* buf) {
        auto& q = q_[lane];
        if (extra_ns <= 0 && q.empty()) return false;
        Held<Addr> h;
        h.release = t_rx + uint64_t(extra_ns > 0 ? extra_ns : 0);
        if (!q.empty() && q.back().release > h.release) h.release = q.back().release;   // keep order
        h.from = from;
        std::memcpy(h.buf, buf, proto::MSG_SIZE);
        q.push_back(h);
        return true;
    }

    // Pops the held message with the earliest release time <= now, across all lanes.
    bool pop_due(uint64_t now, Held<Addr>* out) {
        int best = -1;
        uint64_t bt = ~0ull;
        for (size_t i = 0; i < q_.size(); ++i)
            if (!q_[i].empty() && q_[i].front().release <= now && q_[i].front().release < bt) {
                bt = q_[i].front().release;
                best = int(i);
            }
        if (best < 0) return false;
        *out = q_[size_t(best)].front();
        q_[size_t(best)].pop_front();
        return true;
    }

    size_t held(size_t lane) const { return q_[lane].size(); }

private:
    std::vector<std::deque<Held<Addr>>> q_;
};

}  // namespace hold
