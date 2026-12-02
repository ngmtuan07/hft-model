// Bit-exact check of the CPU contestant's quote path against the golden model.
//
//   test_parity <vector dir>      (default ../output/fpga_vectors)
//
// Loads the model exactly as stoikov_trader does (stoikov::load_model on stream_in.hex), runs every BOOK
// packet through quote_core compiled with the trader's flags (-O3 -march=native), and compares with
// stream_out.hex, the Python golden model's answers. The FPGA's C-simulation (make -C fpga/hls csim)
// checks the same file, so passing both means the CPU and the FPGA quote identically.
// Also reports the CPU's compute time per update, the number that goes next to the FPGA's cycle count.
#include <algorithm>
#include <chrono>
#include <cstdio>
#include <fstream>
#include <string>
#include <vector>

#include "stoikov.hpp"
#include "quote_engine.cpp"

int main(int argc, char** argv) {
    const std::string dir = argc > 1 ? argv[1] : "../output/fpga_vectors";
    stoikov::Model m;
    try {
        m = stoikov::load_model(dir + "/stream_in.hex");
    } catch (const std::exception& e) {
        std::fprintf(stderr, "%s\n", e.what());
        return 2;
    }
    std::ifstream fin(dir + "/stream_in.hex"), fout(dir + "/stream_out.hex");
    std::string li, lo;
    struct Book { int32_t bb, ba, bq, aq, inv, exp_bid, exp_ask; };
    std::vector<Book> books;
    int32_t wi[8], wo[4];
    while (std::getline(fin, li) && std::getline(fout, lo)) {
        if (!stoikov::parse_hex_line(li, wi, 8) || !stoikov::parse_hex_line(lo, wo, 4)) continue;
        if ((wi[0] & 0xFF) != QE_TYPE_BOOK) continue;
        books.push_back({wi[1], wi[2], wi[3], wi[4], wi[5], wo[1], wo[2]});
    }
    if (books.empty()) { std::fprintf(stderr, "no book packets in %s\n", dir.c_str()); return 2; }

    size_t bad = 0;
    for (size_t i = 0; i < books.size(); ++i) {
        const Book& b = books[i];
        const Quote q = quote_core(b.bb, b.ba, b.bq, b.aq, b.inv, m.p, m.lut);
        if (q.bid != b.exp_bid || q.ask != b.exp_ask) {
            if (bad < 10)
                std::printf("MISMATCH book %zu: (%d,%d) inv %d -> got (%d,%d) expected (%d,%d)\n", i, b.bb, b.ba, b.inv,
                            q.bid, q.ask, b.exp_bid, b.exp_ask);
            ++bad;
        }
    }
    // inventory rounding rule shared with the FPGA board contestant
    const bool inv_ok = stoikov::inv_lots(0, 100) == 0 && stoikov::inv_lots(149, 100) == 1 && stoikov::inv_lots(150, 100) == 2 &&
                        stoikov::inv_lots(-150, 100) == -2 && stoikov::inv_lots(-149, 100) == -1 && stoikov::inv_lots(-500, 100) == -5;

    // compute time per update, timed in bulk (a per-call clock read would cost more than the call)
    volatile int64_t sink = 0;
    const int reps = 20;
    const auto t0 = std::chrono::steady_clock::now();
    for (int r = 0; r < reps; ++r)
        for (const Book& b : books) {
            const Quote q = quote_core(b.bb, b.ba, b.bq, b.aq, b.inv, m.p, m.lut);
            sink = sink + q.bid + q.ask;
        }
    const auto t1 = std::chrono::steady_clock::now();
    const double ns = std::chrono::duration<double, std::nano>(t1 - t0).count() / double(books.size() * reps);

    std::printf("%zu book updates, %zu mismatches, inventory rounding %s, CPU quote_core %.2f ns/update\n", books.size(), bad,
                inv_ok ? "ok" : "WRONG", ns);
    return (bad || !inv_ok) ? 1 : 0;
}
