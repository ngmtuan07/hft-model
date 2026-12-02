// Race judging and the self-reported timing join, with no sockets and no clock: times are passed in.
// Used by src/exchange.cpp; unit-tested by tests/test_judge.cpp.
//
// Every market update (Tob) and every stale quote (Flash) gets a sequence number. For each one the
// judge remembers when it was sent to each contestant and which contestants reacted:
//   * reaction latency = arrival of the contestant's FIRST message carrying that trigger_seq - the time
//     that update was sent to that contestant (exchange clock only)
//   * quote race: the first contestant to react wins once a second one reacts to the same update
//   * stale-quote race: the winner is decided by the fill (exchange.cpp), the judge only records
//     latency and who arrived first
// A contestant's Timing message (proto::Timing) is joined with its measured reaction to the same seq:
//   network_ns = measured reaction - the contestant's own total_ns
#pragma once
#include <cstdint>
#include <vector>

#include "proto.hpp"

namespace judge {

constexpr uint32_t RING = 1u << 16;     // sequence numbers remembered (older reactions are ignored)
constexpr uint32_t MAX_ID = 31;         // contestant ids 1..31 (one bit each in SeqInfo::mask)

struct SeqInfo {
    uint32_t seq = 0;      // which seq this ring slot currently holds
    uint32_t mask = 0;     // bit id set once contestant id has reacted
    uint32_t first = 0;    // id of the first contestant to react (0 = nobody yet)
    bool raced = false;    // a second contestant reacted: the race has been scored
    bool flash = false;    // stale quote, not a market update
};

// Per-contestant state the judge needs. Large (~1.3 MB): allocate it inside a heap-allocated object.
struct Lane {
    uint64_t sent_ts[RING] = {};       // when seq was sent to this contestant
    uint32_t sent_seq[RING] = {};      // which seq sent_ts[slot] belongs to
    uint64_t reaction_ns[RING] = {};   // measured reaction to seq (first message only)
    uint32_t reaction_seq[RING] = {};  // which seq reaction_ns[slot] belongs to
};

// What one incoming order/cancel meant for judging.
struct Reaction {
    bool counted = false;       // first message from this contestant for a live seq
    bool flash = false;         // the seq is a stale quote
    bool has_latency = false;   // the seq was sent to this contestant and arrived after the send
    uint64_t latency_ns = 0;
    bool in_race = false;       // quote race: this contestant joined a race (it reacted second or later)
    uint32_t new_race_winner = 0;  // quote race: id of the winner if this reaction just created the race
};

enum class TimingStatus { OK, INVALID, UNMATCHED };

struct TimingJoin {
    TimingStatus status = TimingStatus::UNMATCHED;
    uint64_t reaction_ns = 0;   // exchange-measured reaction to that seq
    int64_t network_ns = 0;     // reaction - total_ns (negative only when INVALID)
    bool first = false;         // this contestant arrived first for that seq
    bool flash = false;
};

class Judge {
public:
    Judge() : seqs_(RING) {}

    uint32_t seq() const { return seq_; }

    // A new market update or stale quote; returns its sequence number.
    uint32_t open(bool flash) {
        ++seq_;
        seqs_[seq_ % RING] = SeqInfo{seq_, 0, 0, false, flash};
        return seq_;
    }

    // Record that seq s was sent to this contestant at time t (call once per contestant per seq).
    static void sent(Lane& lane, uint32_t s, uint64_t t) {
        lane.sent_ts[s % RING] = t;
        lane.sent_seq[s % RING] = s;
    }

    // The SeqInfo for s if it is still in the window, else nullptr.
    const SeqInfo* info(uint32_t s) const {
        if (s == 0 || s > seq_ || seq_ - s >= RING) return nullptr;
        const SeqInfo& si = seqs_[s % RING];
        return si.seq == s ? &si : nullptr;
    }

    bool is_flash(uint32_t s) const {
        const SeqInfo* si = info(s);
        return si && si->flash;
    }

    // Contestant `id` (1..MAX_ID) sent a message with trigger_seq s that arrived at t_rx.
    Reaction react(uint32_t id, Lane& lane, uint32_t s, uint64_t t_rx) {
        Reaction r;
        if (id == 0 || id > MAX_ID || !info(s)) return r;
        SeqInfo& si = seqs_[s % RING];
        const uint32_t bit = 1u << id;
        if (si.mask & bit) return r;                       // only the first reaction counts
        r.counted = true;
        r.flash = si.flash;
        const size_t k = s % RING;
        if (lane.sent_seq[k] == s && t_rx > lane.sent_ts[k]) {
            r.has_latency = true;
            r.latency_ns = t_rx - lane.sent_ts[k];
            lane.reaction_ns[k] = r.latency_ns;
            lane.reaction_seq[k] = s;
        }
        if (si.mask == 0) si.first = id;
        else if (!si.flash) {                              // quote race: scored when the second one arrives
            r.in_race = true;
            if (!si.raced) { si.raced = true; r.new_race_winner = si.first; }
        }
        si.mask |= bit;
        return r;
    }

    // Join a contestant's self-reported Timing with its measured reaction to the same seq.
    TimingJoin join(uint32_t id, const Lane& lane, const proto::Timing& m) const {
        TimingJoin j;
        const uint32_t s = m.trigger_seq;
        const size_t k = s % RING;
        if (s == 0 || lane.reaction_seq[k] != s) return j;            // UNMATCHED
        j.reaction_ns = lane.reaction_ns[k];
        j.network_ns = int64_t(j.reaction_ns) - int64_t(m.total_ns);
        if (const SeqInfo* si = info(s)) { j.first = si->first == id; j.flash = si->flash; }
        j.status = m.total_ns <= j.reaction_ns ? TimingStatus::OK : TimingStatus::INVALID;
        return j;
    }

private:
    std::vector<SeqInfo> seqs_;
    uint32_t seq_ = 0;
};

// ---- self-reported engine-time race (exchange run --judge reported) --------------------------------------
// Scores each market update on the time each contestant says its quote engine took, instead of on which
// order arrived first: as if every contestant had the same cable, so the network drops out entirely.
//   engine time = compute_cycles / clk_khz when the contestant has a cycle counter (FPGA: the probe counts
//                 from the update entering the engine to the quote leaving it, exact to the cycle),
//                 else compute_ns (CPU: measured around quote_core with the host clock)
// Only Timing messages that passed the join (TimingStatus::OK: the contestant claims no more time than the
// exchange saw) and that answer a market update (not a stale quote) are scored. Two engine times closer
// than tie_ps are a tie (use the coarser clock's tick, e.g. 42 ns for a CPU contestant on macOS).
inline uint64_t engine_ps(const proto::Timing& m) {
    if (m.compute_cycles && m.clk_khz)
        return (uint64_t(m.compute_cycles) * 1000000000ull + m.clk_khz / 2) / m.clk_khz;   // cycles / kHz in ps
    return uint64_t(m.compute_ns) * 1000ull;
}

struct ReportedOutcome {
    uint32_t other = 0;   // the contestant this one was compared with
    int result = 0;       // +1 this contestant's engine was faster, -1 slower, 0 tie
};

class ReportedRaces {
public:
    static constexpr int PER_SEQ = 4;     // engine times remembered per update (later reporters are ignored)

    explicit ReportedRaces(uint64_t tie_ps = 0) : tie_ps_(tie_ps), slots_(RING) {}

    // Contestant `id` reported engine time `ps` for update `seq`. Compares it with every contestant that
    // already reported for that update; writes one outcome per comparison and returns how many.
    int add(uint32_t id, uint32_t seq, uint64_t ps, ReportedOutcome out[PER_SEQ]) {
        if (id == 0 || seq == 0) return 0;
        Slot& s = slots_[seq % RING];
        if (s.seq != seq) s = Slot{seq};
        for (int i = 0; i < s.n; ++i)
            if (s.id[i] == id) return 0;                  // one report per contestant per update
        int k = 0;
        for (int i = 0; i < s.n; ++i) {
            const uint64_t d = ps > s.ps[i] ? ps - s.ps[i] : s.ps[i] - ps;
            out[k].other = s.id[i];
            out[k].result = d <= tie_ps_ ? 0 : (ps < s.ps[i] ? 1 : -1);
            ++k;
        }
        if (s.n < PER_SEQ) { s.id[s.n] = id; s.ps[s.n] = ps; ++s.n; }
        return k;
    }

private:
    struct Slot {
        uint32_t seq = 0;
        int n = 0;
        uint32_t id[PER_SEQ] = {};
        uint64_t ps[PER_SEQ] = {};
    };
    uint64_t tie_ps_;
    std::vector<Slot> slots_;
};

}  // namespace judge
