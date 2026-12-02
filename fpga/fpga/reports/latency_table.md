# Per-message latency, no networking

Golden INTC vectors straight into each engine (`board_contestant --latency-bench`). *Engine* = fabric-only cycles from the cycle counter; *round trip* = packet written -> answer read on the host clock (for the fabric this includes crossing between the ARM and the PL; for software it is the call itself, limited by the clock's resolution).

| engine | messages | bit_exact | burst | engine cycles min/p50/p99/max | engine jitter (max-min) | engine p50 | round trip p50 | round trip p99 | round trip p99.9 | round trip max |
|---|---|---|---|---|---|---|---|---|---|---|
| pl (kv260-mbox) | 100000 | 100,000 / 100,000 | 1 | 11 / 11 / 11 / 11 | 0 cycles | 44.0 ns | 410.0 ns | 670.0 ns | 790.0 ns | 13.23 µs |
| pl (kv260-mbox-burst) | 100000 | 100,000 / 100,000 | 16 | 11 / 11 / 11 / 11 | 0 cycles | 44.0 ns | 165.0 ns | 198.0 ns | 211.0 ns | 726.0 ns |
| pl (kv260-pl) | 100000 | 100,000 / 100,000 | 1 | 11 / 11 / 11 / 11 | 0 cycles | 44.0 ns | 1.27 µs | 1.57 µs | 4.50 µs | 57.87 µs |
| pl (kv260-pl-burst) | 100000 | 100,000 / 100,000 | 16 | 11 / 11 / 11 / 11 | 0 cycles | 44.0 ns | 1.08 µs | 1.09 µs | 1.71 µs | 4.73 µs |
| sw (kv260-arm-sw) | 100000 | 100,000 / 100,000 | 1 | – | – | – | 219.0 ns | 360.0 ns | 490.0 ns | 20.05 µs |
| sw (vl965-172-31-3-29-sw) | 100000 | 100,000 / 100,000 | 1 | – | – | – | 0.0 ns | 42.0 ns | 42.0 ns | 7.17 µs |
