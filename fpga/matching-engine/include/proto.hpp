// Wire protocol shared by the exchange, the CPU contestant and (later) the FPGA contestant.
//
// Every message is exactly 32 bytes, little-endian, fixed layout, one message per UDP
// datagram. Fixed offsets keep the hardware parser trivial: no length walking, no varints.
// Prices are integer ticks ($0.01), quantities are shares.
//
//   contestant -> exchange (order entry port)
//     Hello      register: name + the UDP port to receive market data on
//     NewOrder   limit order; tif GTC or IOC; post_only rejects instead of crossing
//     Cancel     cancel by client order id
//   exchange -> contestant
//     Tob        market data: top of book after every change, with a sequence number.
//                Type 0x10 = the change came from market flow, 0x11 = from a contestant. The race
//                rule: contestants trade only on 0x10 events and just track the book on 0x11, so
//                every race is a reaction to the same market event (no feedback loops between
//                contestants). An FPGA checks one byte to apply it.
//     Flash      stale-quote race (0x12): the exchange posts a mispriced order ("qty shares at price,
//                on side") outside the replayed book. Every contestant wants it; the first
//                NewOrder IOC on the opposite side, at that price or better, with trigger_seq =
//                Flash.seq gets it. Later arrivals are cancelled. Tells speed apart cleanly
//                because the opportunity does not depend on a contestant's own position/orders.
//     ExecReport ack / reject / fill / cancelled, for that contestant's orders only
//
// trigger_seq on NewOrder/Cancel is the Tob sequence number the contestant reacted to.
// The exchange uses it to measure reaction latency on ITS OWN clock (send time of that Tob
// to this contestant -> arrival of the order) and to judge races: when two contestants react
// to the same update, the earlier arrival wins.
#pragma once
#include <cstddef>
#include <cstdint>
#include <cstring>

namespace proto {

constexpr uint16_t MSG_HELLO = 0x01;
constexpr uint16_t MSG_NEW = 0x02;
constexpr uint16_t MSG_CANCEL = 0x03;
constexpr uint16_t MSG_TIMING = 0x04;          // contestant's self-reported stage timings (never used for judging)
constexpr uint16_t MSG_TOB = 0x10;             // top of book changed by market (historical) flow
constexpr uint16_t MSG_TOB_CONTESTANT = 0x11;  // same layout; changed by a contestant's order or cancel
constexpr uint16_t MSG_FLASH = 0x12;           // stale-quote race: a mispriced order, first IOC to hit it wins
constexpr uint16_t MSG_ACK = 0x81;
constexpr uint16_t MSG_REJECT = 0x82;
constexpr uint16_t MSG_FILL = 0x83;
constexpr uint16_t MSG_CANCELLED = 0x84;
constexpr uint16_t MSG_HELLO_ACK = 0x85;

constexpr uint8_t SIDE_BUY = 1;
constexpr uint8_t SIDE_SELL = 2;
constexpr uint8_t TIF_GTC = 0;
constexpr uint8_t TIF_IOC = 1;

constexpr uint32_t REJ_POST_ONLY_CROSS = 1;
constexpr uint32_t REJ_UNKNOWN_ORDER = 2;
constexpr uint32_t REJ_BAD_ORDER = 3;
constexpr uint32_t REJ_DUPLICATE_ID = 4;
constexpr uint32_t REJ_NOT_REGISTERED = 5;

constexpr uint32_t NO_PRICE = 0;  // empty side in Tob

#pragma pack(push, 1)
struct Hello {            // 32 bytes
    uint16_t type;        // MSG_HELLO
    uint16_t len;         // 32
    uint16_t md_port;     // UDP port on the sender's address for market data
    char name[26];        // NUL-padded
};

struct NewOrder {         // 32 bytes
    uint16_t type;        // MSG_NEW
    uint16_t len;
    uint32_t client_order_id;
    uint32_t trigger_seq;
    uint32_t price;       // ticks
    uint32_t qty;         // shares
    uint8_t side;
    uint8_t tif;
    uint8_t post_only;
    uint8_t pad;
    uint64_t client_ts;   // contestant's own clock, echoed nowhere; for its own logs
};

struct Cancel {           // 32 bytes
    uint16_t type;        // MSG_CANCEL
    uint16_t len;
    uint32_t client_order_id;
    uint32_t trigger_seq;
    uint8_t pad[12];
    uint64_t client_ts;
};

// Self-reported timing, sent by a contestant AFTER the orders it describes (so it never delays them).
// Durations only, measured on the contestant's own clock: no clock sync between machines is needed.
// The exchange joins it with its own measured reaction for (contestant, trigger_seq):
//   network_ns = exchange-measured reaction - total_ns   (both network legs + exchange send/receive)
struct Timing {           // 32 bytes
    uint16_t type;        // MSG_TIMING
    uint16_t len;         // 32
    uint32_t trigger_seq; // the Tob/Flash seq the orders reacted to
    uint32_t in_ns;       // kernel rx timestamp -> strategy input ready (FPGA: update written to the PL)
    uint32_t compute_ns;  // the decision itself (CPU: around quote_core; FPGA: probe cycles / clock)
    uint32_t out_ns;      // decision ready -> orders handed to the kernel
    uint32_t total_ns;    // kernel rx -> orders handed to the kernel, measured end to end (not a sum)
    uint32_t compute_cycles;  // FPGA: raw engine cycles from the probe; CPU: 0
    uint32_t clk_khz;     // FPGA: pl_clk0 in kHz; CPU: 0
};

struct Tob {              // 32 bytes
    uint16_t type;        // MSG_TOB or MSG_TOB_CONTESTANT
    uint16_t len;
    uint32_t seq;         // increments by 1 per update, per exchange run
    uint64_t exch_ts;     // exchange clock, ns
    uint32_t bid;         // ticks, NO_PRICE if empty
    uint32_t bid_qty;
    uint32_t ask;
    uint32_t ask_qty;
};

struct Flash {            // 32 bytes
    uint16_t type;        // MSG_FLASH
    uint16_t len;
    uint32_t seq;         // shares the Tob sequence space; use it as trigger_seq
    uint64_t exch_ts;
    uint32_t price;       // ticks
    uint32_t qty;
    uint32_t flash_id;
    uint8_t side;         // side of the STALE order: SIDE_SELL = you can buy, SIDE_BUY = you can sell
    uint8_t pad[3];
};

struct ExecReport {       // 32 bytes
    uint16_t type;        // MSG_ACK / REJECT / FILL / CANCELLED / HELLO_ACK
    uint16_t len;
    uint32_t client_order_id;
    uint32_t price;       // fill price (FILL), order price otherwise
    uint32_t qty;         // fill qty (FILL), else 0
    uint32_t leaves;      // remaining open qty after this event
    uint32_t reason;      // reject reason; for HELLO_ACK the assigned participant id
    uint64_t exch_ts;
};
#pragma pack(pop)

static_assert(sizeof(Hello) == 32, "Hello must be 32 bytes");
static_assert(sizeof(NewOrder) == 32, "NewOrder must be 32 bytes");
static_assert(sizeof(Cancel) == 32, "Cancel must be 32 bytes");
static_assert(sizeof(Tob) == 32, "Tob must be 32 bytes");
static_assert(sizeof(ExecReport) == 32, "ExecReport must be 32 bytes");
static_assert(sizeof(Flash) == 32, "Flash must be 32 bytes");
static_assert(sizeof(Timing) == 32, "Timing must be 32 bytes");
constexpr size_t MSG_SIZE = 32;

}  // namespace proto
