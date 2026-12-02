# Pitch results

Data: LOBSTER free sample, 2012-06-21. Calibration 09:35–10:35, overlay selection 10:35–13:15, **test 13:15–15:55 (all numbers below are test-window, out of sample)**. 100-share quotes.


## PnL by latency: No rebate


**AAPL**

| model | 1 µs | 10 µs | 50 µs | 100 µs | 1000 µs | 5000 µs |
|---|---|---|---|---|---|---|
| Avellaneda-Stoikov | -2250 | -2182 | -2069 | -2240 | -2436 | -2919 |
| A-S + CST skew + gate | -2248 | -2180 | -2069 | -2240 | -2436 | -2919 |
| Penny, joins queue | -7123 | -7160 | -6940 | -6364 | -4376 | -2627 |
| Penny, first in line | -7168 | -7144 | -7006 | -6444 | -4552 | -2685 |
| Penny + flow defence | -3014 | -3044 | -2989 | -3041 | -2524 | -1979 |

**INTC**

| model | 1 µs | 10 µs | 50 µs | 100 µs | 1000 µs | 5000 µs |
|---|---|---|---|---|---|---|
| Avellaneda-Stoikov | -108 | -108 | -114 | -122 | -123 | -119 |
| A-S + CST skew + gate | -63 | -63 | -63 | -60 | -61 | -43 |
| Penny, joins queue | -191 | -201 | -205 | -226 | -254 | -185 |
| Penny, first in line | -7 | -13 | -15 | -1 | -26 | -57 |
| Penny + flow defence | +47 | +45 | +43 | +45 | +14 | +6 |

**MSFT**

| model | 1 µs | 10 µs | 50 µs | 100 µs | 1000 µs | 5000 µs |
|---|---|---|---|---|---|---|
| Avellaneda-Stoikov | -170 | -180 | -171 | -190 | -174 | -179 |
| A-S + CST skew + gate | +11 | +11 | +20 | +11 | -2 | -21 |
| Penny, joins queue | -338 | -341 | -327 | -322 | -337 | -325 |
| Penny, first in line | -32 | -34 | -37 | -31 | -70 | -113 |
| Penny + flow defence | +27 | +26 | +31 | +20 | -20 | -59 |

## PnL by latency: With $0.002/share maker rebate


**AAPL**

| model | 1 µs | 10 µs | 50 µs | 100 µs | 1000 µs | 5000 µs |
|---|---|---|---|---|---|---|
| Avellaneda-Stoikov | -2002 | -1933 | -1820 | -1995 | -2186 | -2652 |
| A-S + CST skew + gate | -2000 | -1931 | -1820 | -1995 | -2186 | -2652 |
| Penny, joins queue | -6193 | -6235 | -6027 | -5499 | -3680 | -2028 |
| Penny, first in line | -6245 | -6225 | -6099 | -5587 | -3864 | -2095 |
| Penny + flow defence | -2514 | -2544 | -2493 | -2552 | -2076 | -1529 |

**INTC**

| model | 1 µs | 10 µs | 50 µs | 100 µs | 1000 µs | 5000 µs |
|---|---|---|---|---|---|---|
| Avellaneda-Stoikov | -54 | -54 | -64 | -76 | -80 | -78 |
| A-S + CST skew + gate | -57 | -57 | -57 | -55 | -54 | -33 |
| Penny, joins queue | -23 | -34 | -42 | -69 | -134 | -98 |
| Penny, first in line | +69 | +63 | +59 | +65 | +17 | -25 |
| Penny + flow defence | +93 | +89 | +81 | +79 | +31 | +11 |

**MSFT**

| model | 1 µs | 10 µs | 50 µs | 100 µs | 1000 µs | 5000 µs |
|---|---|---|---|---|---|---|
| Avellaneda-Stoikov | -92 | -104 | -98 | -119 | -108 | -117 |
| A-S + CST skew + gate | +14 | +14 | +22 | +14 | +3 | -14 |
| Penny, joins queue | -90 | -95 | -85 | -93 | -170 | -197 |
| Penny, first in line | +83 | +80 | +72 | +69 | -8 | -63 |
| Penny + flow defence | +102 | +101 | +98 | +89 | +13 | -24 |

## Robustness at 50 µs (10-minute blocks)

| ticker | model | PnL $ | fills | blocks +/− | bootstrap 95% CI $ | P(boot ≤ 0) | 1 s markout (t) | wrong-side placebo $ | shifted-signal placebos beating real |
|---|---|---|---|---|---|---|---|---|---|
| INTC | Avellaneda-Stoikov | -114 | 335 | 0/16 | -159 to -75 | 1.000 | -0.22 (-7.2) | – | – |
| INTC | Penny, first in line | -15 | 394 | 7/9 | -38 to +6 | 0.911 | +0.03 (+1.0) | – | – |
| INTC | Penny + flow defence | +43 | 178 | 12/4 | +10 to +84 | 0.004 | +0.26 (+6.9) | -47 | 0% of 20 |
| MSFT | Avellaneda-Stoikov | -171 | 505 | 0/16 | -224 to -121 | 1.000 | -0.30 (-12.3) | – | – |
| MSFT | Penny, first in line | -37 | 573 | 3/12 | -68 to -7 | 0.993 | -0.03 (-1.3) | – | – |
| MSFT | Penny + flow defence | +31 | 263 | 10/6 | -11 to +74 | 0.077 | +0.14 (+4.2) | -40 | 0% of 20 |

## Measured implementation latencies (round trip as seen by the exchange)

- C++ decision only: 1 µs
- C++ via WSL UDP: 48 µs
- Python via WSL UDP: 69 µs
- FPGA board via Ethernet: 705 µs
- FPGA decision alone (fabric, no I/O): 44 ns
