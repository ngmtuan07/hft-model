// Minimal test helper shared by the unit tests (no framework): a failed check prints and exits 1.
#pragma once
#include <cstdio>
#include <cstdlib>

#define CHECK(c) do { if (!(c)) { std::fprintf(stderr, "FAIL %s:%d: %s\n", __FILE__, __LINE__, #c); std::exit(1); } } while (0)
#define RUN(t) do { t(); std::printf("  ok  %s\n", #t); } while (0)
