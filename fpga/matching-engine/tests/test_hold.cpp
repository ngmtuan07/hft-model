// Unit tests for include/hold.hpp: the latency slider's hold queues.
#include <cstdint>
#include <cstring>

#include "check.hpp"
#include "hold.hpp"

namespace {

using Q = hold::Queues<int>;   // the address type is opaque to the queue; an int tags the sender

struct Msg { unsigned char b[proto::MSG_SIZE]; };
Msg msg(unsigned char tag) { Msg m; std::memset(m.b, tag, sizeof(m.b)); return m; }

void no_delay_delivers_immediately() {
    Q q(2);
    const Msg m = msg(1);
    CHECK(!q.hold(0, 0, 100, 7, m.b));
    CHECK(!q.hold(0, -5, 100, 7, m.b));                  // negative delay is no delay
    hold::Held<int> h;
    CHECK(!q.pop_due(1u << 30, &h));
}

void delay_releases_at_arrival_plus_delay() {
    Q q(2);
    const Msg m = msg(9);
    CHECK(q.hold(1, 1000, 500, 42, m.b));
    hold::Held<int> h;
    CHECK(!q.pop_due(1499, &h));                         // not yet
    CHECK(q.pop_due(1500, &h));
    CHECK(h.release == 1500 && h.from == 42 && std::memcmp(h.buf, m.b, sizeof(m.b)) == 0);
    CHECK(q.held(1) == 0);
}

void own_order_kept_when_delay_lowered() {
    Q q(1);
    const Msg m1 = msg(1), m2 = msg(2);
    CHECK(q.hold(0, 1000, 0, 0, m1.b));                  // release at 1000
    CHECK(q.hold(0, 0, 10, 0, m2.b));                    // slider set to 0 meanwhile: still queued behind m1
    hold::Held<int> h;
    CHECK(q.pop_due(1000, &h) && h.buf[0] == 1);
    CHECK(q.pop_due(1000, &h) && h.buf[0] == 2 && h.release == 1000);
    CHECK(!q.hold(0, 0, 2000, 0, m2.b));                 // queue empty again: immediate
}

void lanes_released_by_release_time() {
    Q q(3);
    const Msg a = msg('a'), b = msg('b'), c = msg('c');
    q.hold(0, 500, 0, 0, a.b);                           // release 500
    q.hold(1, 300, 0, 1, b.b);                           // release 300
    q.hold(2, 400, 0, 2, c.b);                           // release 400
    hold::Held<int> h;
    CHECK(q.pop_due(1000, &h) && h.from == 1);
    CHECK(q.pop_due(1000, &h) && h.from == 2);
    CHECK(q.pop_due(1000, &h) && h.from == 0);
    CHECK(!q.pop_due(1000, &h));
}

void timing_message_stays_behind_its_orders() {
    Q q(1);
    Msg order = msg(0), timing = msg(0);
    const uint16_t t_new = proto::MSG_NEW, t_timing = proto::MSG_TIMING;
    std::memcpy(order.b, &t_new, 2);
    std::memcpy(timing.b, &t_timing, 2);
    q.hold(0, 2000, 100, 0, order.b);
    q.hold(0, 2000, 101, 0, timing.b);
    hold::Held<int> h;
    uint16_t type;
    CHECK(q.pop_due(10000, &h)); std::memcpy(&type, h.buf, 2); CHECK(type == proto::MSG_NEW);
    CHECK(q.pop_due(10000, &h)); std::memcpy(&type, h.buf, 2); CHECK(type == proto::MSG_TIMING);
}

}  // namespace

int main() {
    RUN(no_delay_delivers_immediately);
    RUN(delay_releases_at_arrival_plus_delay);
    RUN(own_order_kept_when_delay_lowered);
    RUN(lanes_released_by_release_time);
    RUN(timing_message_stays_behind_its_orders);
    std::printf("all hold-queue tests passed\n");
    return 0;
}
