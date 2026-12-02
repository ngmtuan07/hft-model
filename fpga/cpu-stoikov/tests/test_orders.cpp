// Unit tests for stoikov::OrderManager (include/stoikov.hpp): the order management shared by the CPU
// trader and the FPGA board contestant.
#include <cstdint>
#include <cstring>

#include "../../matching-engine/tests/check.hpp"
#include "stoikov.hpp"

using namespace proto;
using stoikov::OrderManager;

namespace {

NewOrder as_new(const OrderManager::Msg& m) { NewOrder o; std::memcpy(&o, m, sizeof(o)); return o; }
Cancel as_cancel(const OrderManager::Msg& m) { Cancel x; std::memcpy(&x, m, sizeof(x)); return x; }
uint16_t type_of(const OrderManager::Msg& m) { uint16_t t; std::memcpy(&t, m, 2); return t; }

ExecReport report(uint16_t type, uint32_t coid, uint32_t qty = 0, uint32_t leaves = 0) {
    ExecReport r{};
    r.type = type; r.len = MSG_SIZE; r.client_order_id = coid; r.qty = qty; r.leaves = leaves;
    return r;
}

void first_quote_posts_both_sides() {
    OrderManager om(100);
    OrderManager::Msg out[OrderManager::MAX_OUT];
    CHECK(om.on_quote(2758, 2760, 11, out) == 2);
    const NewOrder b = as_new(out[0]), a = as_new(out[1]);
    CHECK(b.type == MSG_NEW && b.side == SIDE_BUY && b.price == 2758 && b.qty == 100 && b.trigger_seq == 11);
    CHECK(b.tif == TIF_GTC && b.post_only == 1 && b.client_ts == 0);
    CHECK(a.side == SIDE_SELL && a.price == 2760 && a.client_order_id != b.client_order_id);
    CHECK(om.bid().live && om.ask().live && om.orders() == 2);
}

void unchanged_quote_sends_nothing() {
    OrderManager om(100);
    OrderManager::Msg out[OrderManager::MAX_OUT];
    om.on_quote(2758, 2760, 1, out);
    CHECK(om.on_quote(2758, 2760, 2, out) == 0);         // keep queue priority
}

void moved_side_is_cancelled_and_replaced() {
    OrderManager om(100);
    OrderManager::Msg out[OrderManager::MAX_OUT];
    om.on_quote(2758, 2760, 1, out);
    const uint32_t old_bid = om.bid().coid, ask = om.ask().coid;
    CHECK(om.on_quote(2759, 2760, 2, out) == 2);
    CHECK(type_of(out[0]) == MSG_CANCEL && as_cancel(out[0]).client_order_id == old_bid && as_cancel(out[0]).trigger_seq == 2);
    CHECK(type_of(out[1]) == MSG_NEW && as_new(out[1]).price == 2759 && as_new(out[1]).side == SIDE_BUY);
    CHECK(om.ask().coid == ask && om.cancels() == 1);    // the ask was not touched
}

void gated_side_is_only_cancelled() {
    OrderManager om(100);
    OrderManager::Msg out[OrderManager::MAX_OUT];
    om.on_quote(2758, 2760, 1, out);
    const uint32_t ask = om.ask().coid;
    CHECK(om.on_quote(2758, 0, 2, out) == 1);            // model returned -1 for the ask
    CHECK(type_of(out[0]) == MSG_CANCEL && as_cancel(out[0]).client_order_id == ask);
    CHECK(!om.ask().live);
    CHECK(om.on_quote(2758, 0, 3, out) == 0);            // nothing to cancel any more
}

void both_sides_move_gives_four_messages() {
    OrderManager om(100);
    OrderManager::Msg out[OrderManager::MAX_OUT];
    om.on_quote(2758, 2760, 1, out);
    CHECK(om.on_quote(2757, 2761, 2, out) == OrderManager::MAX_OUT);
    CHECK(type_of(out[0]) == MSG_CANCEL && type_of(out[1]) == MSG_NEW && type_of(out[2]) == MSG_CANCEL && type_of(out[3]) == MSG_NEW);
}

void fills_update_position_and_state() {
    OrderManager om(100);
    OrderManager::Msg out[OrderManager::MAX_OUT];
    om.on_quote(2758, 2760, 1, out);
    const uint32_t bid = om.bid().coid, ask = om.ask().coid;
    om.on_report(report(MSG_FILL, bid, 60, 40));         // partial: still live
    CHECK(om.position() == 60 && om.bid().live && om.bid().left == 40);
    om.on_report(report(MSG_FILL, bid, 40, 0));          // complete: gone
    CHECK(om.position() == 100 && !om.bid().live && om.inventory_lots() == 1);
    om.on_report(report(MSG_FILL, ask, 100, 0));
    CHECK(om.position() == 0 && !om.ask().live && om.fills() == 3);
}

void reject_and_cancel_clear_the_side() {
    OrderManager om(100);
    OrderManager::Msg out[OrderManager::MAX_OUT];
    om.on_quote(2758, 2760, 1, out);
    om.on_report(report(MSG_REJECT, om.ask().coid));
    CHECK(!om.ask().live && om.rejects() == 1 && om.bid().live);
    om.on_report(report(MSG_CANCELLED, om.bid().coid));
    CHECK(!om.bid().live);
    CHECK(om.on_quote(2758, 2760, 2, out) == 2);         // both re-posted
}

void late_fill_on_replaced_order_counts_but_keeps_new_order() {
    OrderManager om(100);
    OrderManager::Msg out[OrderManager::MAX_OUT];
    om.on_quote(2758, 2760, 1, out);
    const uint32_t old_bid = om.bid().coid;
    om.on_quote(2759, 2760, 2, out);                     // cancel sent, but the old order filled first
    om.on_report(report(MSG_FILL, old_bid, 100, 0));
    CHECK(om.position() == 100);                         // a real fill: position counts it
    CHECK(om.bid().live && om.bid().px == 2759);         // the replacement is still tracked
    om.on_report(report(MSG_REJECT, old_bid));           // then the cancel bounces: no effect
    CHECK(om.bid().live);
}

void snipe_is_ioc_on_the_other_side() {
    OrderManager om(100);
    OrderManager::Msg m;
    Flash f{}; f.type = MSG_FLASH; f.seq = 77; f.price = 2758; f.qty = 300; f.side = SIDE_SELL;
    om.snipe(f, m);
    NewOrder o = as_new(m);
    CHECK(o.side == SIDE_BUY && o.tif == TIF_IOC && o.post_only == 0 && o.price == 2758 && o.qty == 300 && o.trigger_seq == 77);
    om.on_report(report(MSG_FILL, o.client_order_id, 300, 0));
    CHECK(om.position() == 300 && om.snipes() == 1);
    f.side = SIDE_BUY;
    om.snipe(f, m);
    CHECK(as_new(m).side == SIDE_SELL);
}

void coids_unique_across_many_orders() {
    OrderManager om(100);
    OrderManager::Msg out[OrderManager::MAX_OUT];
    uint32_t last = 0;
    for (uint32_t k = 0; k < 6000; ++k) {                // past the 4096-entry side map
        const int n = om.on_quote(2000 + (k % 2), 0, k + 1, out);
        for (int i = 0; i < n; ++i)
            if (type_of(out[i]) == MSG_NEW) { CHECK(as_new(out[i]).client_order_id > last); last = as_new(out[i]).client_order_id; }
    }
    om.on_report(report(MSG_FILL, om.bid().coid, 100, 0));   // the newest order still maps to the right side
    CHECK(om.position() == 100 && !om.bid().live);
}

void inventory_lots_rounding() {
    CHECK(stoikov::inv_lots(0, 100) == 0 && stoikov::inv_lots(149, 100) == 1 && stoikov::inv_lots(150, 100) == 2);
    CHECK(stoikov::inv_lots(-150, 100) == -2 && stoikov::inv_lots(-149, 100) == -1 && stoikov::inv_lots(-500, 100) == -5);
}

}  // namespace

int main() {
    RUN(first_quote_posts_both_sides);
    RUN(unchanged_quote_sends_nothing);
    RUN(moved_side_is_cancelled_and_replaced);
    RUN(gated_side_is_only_cancelled);
    RUN(both_sides_move_gives_four_messages);
    RUN(fills_update_position_and_state);
    RUN(reject_and_cancel_clear_the_side);
    RUN(late_fill_on_replaced_order_counts_but_keeps_new_order);
    RUN(snipe_is_ioc_on_the_other_side);
    RUN(coids_unique_across_many_orders);
    RUN(inventory_lots_rounding);
    std::printf("all order-manager tests passed\n");
    return 0;
}
