// Unit tests for include/proto.hpp: the wire layout every contestant (CPU and FPGA) depends on.
//
//   test_proto [fixtures/messages.hex]            check offsets + compare against the golden byte dump
//   test_proto --write fixtures/messages.hex      regenerate the golden file (only when the protocol
//                                                 changes on purpose; then update the FPGA side too)
//
// messages.hex holds one example of each message, one per line: name, then the 32 bytes in wire order
// (byte 0 first) as hex. The FPGA board contestant's tests reuse it to check its parser/builder.
#include <cstddef>
#include <cstring>
#include <fstream>
#include <map>
#include <sstream>
#include <string>
#include <vector>

#include "check.hpp"
#include "proto.hpp"

using namespace proto;

namespace {

// Offsets as documented in proto.hpp and matching-engine/README.md. The FPGA hard-codes these.
void offsets_match_documentation() {
    CHECK(offsetof(Hello, md_port) == 4 && offsetof(Hello, name) == 6);
    CHECK(offsetof(NewOrder, client_order_id) == 4 && offsetof(NewOrder, trigger_seq) == 8 && offsetof(NewOrder, price) == 12);
    CHECK(offsetof(NewOrder, qty) == 16 && offsetof(NewOrder, side) == 20 && offsetof(NewOrder, tif) == 21);
    CHECK(offsetof(NewOrder, post_only) == 22 && offsetof(NewOrder, client_ts) == 24);
    CHECK(offsetof(Cancel, client_order_id) == 4 && offsetof(Cancel, trigger_seq) == 8 && offsetof(Cancel, client_ts) == 24);
    CHECK(offsetof(Tob, seq) == 4 && offsetof(Tob, exch_ts) == 8 && offsetof(Tob, bid) == 16);
    CHECK(offsetof(Tob, bid_qty) == 20 && offsetof(Tob, ask) == 24 && offsetof(Tob, ask_qty) == 28);
    CHECK(offsetof(Flash, seq) == 4 && offsetof(Flash, exch_ts) == 8 && offsetof(Flash, price) == 16);
    CHECK(offsetof(Flash, qty) == 20 && offsetof(Flash, flash_id) == 24 && offsetof(Flash, side) == 28);
    CHECK(offsetof(ExecReport, client_order_id) == 4 && offsetof(ExecReport, price) == 8 && offsetof(ExecReport, qty) == 12);
    CHECK(offsetof(ExecReport, leaves) == 16 && offsetof(ExecReport, reason) == 20 && offsetof(ExecReport, exch_ts) == 24);
    CHECK(offsetof(Timing, trigger_seq) == 4 && offsetof(Timing, in_ns) == 8 && offsetof(Timing, compute_ns) == 12);
    CHECK(offsetof(Timing, out_ns) == 16 && offsetof(Timing, total_ns) == 20 && offsetof(Timing, compute_cycles) == 24);
    CHECK(offsetof(Timing, clk_khz) == 28);
}

void type_codes_are_stable() {
    CHECK(MSG_HELLO == 0x01 && MSG_NEW == 0x02 && MSG_CANCEL == 0x03 && MSG_TIMING == 0x04);
    CHECK(MSG_TOB == 0x10 && MSG_TOB_CONTESTANT == 0x11 && MSG_FLASH == 0x12);
    CHECK(MSG_ACK == 0x81 && MSG_REJECT == 0x82 && MSG_FILL == 0x83 && MSG_CANCELLED == 0x84 && MSG_HELLO_ACK == 0x85);
    CHECK(SIDE_BUY == 1 && SIDE_SELL == 2 && TIF_GTC == 0 && TIF_IOC == 1);
}

void little_endian_on_the_wire() {
    NewOrder o{};
    o.type = MSG_NEW;
    o.price = 0x01020304;
    unsigned char b[MSG_SIZE];
    std::memcpy(b, &o, MSG_SIZE);
    CHECK(b[0] == 0x02 && b[1] == 0x00);
    CHECK(b[12] == 0x04 && b[13] == 0x03 && b[14] == 0x02 && b[15] == 0x01);
}

// One example of each message with every field set to a recognisable value.
std::vector<std::pair<std::string, std::vector<unsigned char>>> examples() {
    std::vector<std::pair<std::string, std::vector<unsigned char>>> v;
    auto add = [&](const char* name, const void* p) {
        const auto* b = static_cast<const unsigned char*>(p);
        v.emplace_back(name, std::vector<unsigned char>(b, b + MSG_SIZE));
    };
    Hello h{}; h.type = MSG_HELLO; h.len = MSG_SIZE; h.md_port = 40001; std::memcpy(h.name, "fpga", 4);
    add("hello", &h);
    NewOrder o{}; o.type = MSG_NEW; o.len = MSG_SIZE; o.client_order_id = 17; o.trigger_seq = 123456; o.price = 2759;
    o.qty = 100; o.side = SIDE_BUY; o.tif = TIF_GTC; o.post_only = 1; o.client_ts = 0x1122334455667788ull;
    add("new_order", &o);
    Cancel x{}; x.type = MSG_CANCEL; x.len = MSG_SIZE; x.client_order_id = 17; x.trigger_seq = 123457; x.client_ts = 99;
    add("cancel", &x);
    Timing t{MSG_TIMING, uint16_t(MSG_SIZE), 123456, 250, 20, 900, 1200, 6, 299997};
    add("timing", &t);
    Tob b{}; b.type = MSG_TOB; b.len = MSG_SIZE; b.seq = 123456; b.exch_ts = 0x0102030405060708ull; b.bid = 2758;
    b.bid_qty = 4500; b.ask = 2759; b.ask_qty = 12000;
    add("tob", &b);
    Tob bc = b; bc.type = MSG_TOB_CONTESTANT; bc.seq = 123457;
    add("tob_contestant", &bc);
    Flash f{}; f.type = MSG_FLASH; f.len = MSG_SIZE; f.seq = 123458; f.exch_ts = 5; f.price = 2758; f.qty = 100;
    f.flash_id = 3; f.side = SIDE_SELL;
    add("flash", &f);
    ExecReport r{}; r.type = MSG_FILL; r.len = MSG_SIZE; r.client_order_id = 17; r.price = 2759; r.qty = 60; r.leaves = 40;
    r.exch_ts = 77;
    add("fill", &r);
    ExecReport k = r; k.type = MSG_HELLO_ACK; k.client_order_id = 0; k.price = 0; k.qty = 0; k.leaves = 0; k.reason = 2;
    add("hello_ack", &k);
    return v;
}

std::string hex(const std::vector<unsigned char>& b) {
    static const char* d = "0123456789abcdef";
    std::string s;
    for (unsigned char c : b) { s += d[c >> 4]; s += d[c & 15]; }
    return s;
}

}  // namespace

int main(int argc, char** argv) {
    offsets_match_documentation();
    std::printf("  ok  offsets_match_documentation\n");
    type_codes_are_stable();
    std::printf("  ok  type_codes_are_stable\n");
    little_endian_on_the_wire();
    std::printf("  ok  little_endian_on_the_wire\n");

    const bool write = argc > 2 && std::string(argv[1]) == "--write";
    const std::string path = write ? argv[2] : (argc > 1 ? argv[1] : "tests/fixtures/messages.hex");
    const auto ex = examples();
    if (write) {
        std::ofstream f(path);
        CHECK(f.good());
        for (const auto& [name, bytes] : ex) f << name << ' ' << hex(bytes) << '\n';
        std::printf("wrote %s\n", path.c_str());
        return 0;
    }
    std::ifstream f(path);
    if (!f) { std::fprintf(stderr, "FAIL: missing golden file %s\n", path.c_str()); return 1; }
    std::map<std::string, std::string> golden;
    std::string line;
    while (std::getline(f, line)) {
        std::istringstream ss(line);
        std::string name, h;
        if (ss >> name >> h) golden[name] = h;
    }
    CHECK(golden.size() == ex.size());
    for (const auto& [name, bytes] : ex) {
        if (golden[name] != hex(bytes)) {
            std::fprintf(stderr, "FAIL: %s bytes changed\n  golden %s\n  now    %s\n", name.c_str(), golden[name].c_str(),
                         hex(bytes).c_str());
            return 1;
        }
    }
    std::printf("  ok  golden_bytes (%zu messages)\nall protocol tests passed\n", ex.size());
    return 0;
}
