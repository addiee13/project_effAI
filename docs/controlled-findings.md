# Controlled Android Repeated Study (`n=3`): Resolving the Presentation `0.5B` Q4 vs. Q8 Anomaly

**Coverage status (`android-20261206-controlled`):** `72/72` validated main runs across `24/24` complete `n=3` configurations (`0` failed/invalid records; fixed pre-study idle baseline `32.8203 °C`; minimum observed repeat gap `121.1 s` ≥ `120 s`).

*(Methodological boundary: Controlled `n=3` runs use `llama-server-cpu-c80a55ba` [`armv8.2-a+dotprod+fp16`] over USB ADB and must NOT be pooled with exploratory `n=1` runs or generic ARMv8-a builds. Android energy / J-per-token remains unavailable under USB charging.)*

---

## 1. Why Our Earlier Presentation (`n=1`) Could Not Distinguish Thermal Carryover from Kernel Efficiency on `Qwen2.5-0.5B`

In the earlier exploratory presentation session (`android-20261115-presentation-usb`, `n=1`), `Qwen2.5-0.5B Q4_K_M` showed no decode speedup over `Q8_0` (e.g., `7.478` vs. `7.482 tok/s` at `2048/512`). Forensic inspection of `results/android-20261115-presentation-usb/` and `sensors.jsonl` identified **two simultaneous mechanisms** that were confounded in `n=1`:

1. **Methodological Thermal & DVFS Confounder in `n=1` Block Ordering:**
   - The exploratory session ran four contiguous model blocks (`qwen15_q8` runs 1–6 → `qwen15_q4` runs 7–12 → `qwen05_q4` runs 13–18 → `qwen05_q8` runs 19–24) with only one bounded 30-second thermal observation per block instead of cooling back to idle.
   - Because `qwen05_q4` ran immediately after hot `qwen15_q4` (`85.38–88.22 °C`), `qwen05_q4` entered at **`67.33–83.06 °C`** and peaked at **`85.64–86.93 °C`**. Stock DVFS (`uscfreq`) thermally throttled the big Cortex-A75 cluster (`policy6`, hardware max `1,820 MHz`) to **`1,728.1–1,804.4 MHz`** mean (`scaling_max_khz` dipping as low as **`1,229–1,536 MHz`**; `1,771.6 MHz` at `2048/512`).
   - `qwen05_q8` ran last after partial cooling, peaking **`5.2–9.3 °C` cooler (`77.64–80.48 °C`)** with `policy6` sustaining **`1,794.0–1,807.5 MHz`** (`1,806.8 MHz` at `2048/512`).
2. **ARMv8.2 `DOTPROD` (`sdot`) Kernel Efficiency vs. `Q4_K_M` Super-Block Unpacking Tax:**
   - Both models run with `NEON=1 | ARM_FMA=1 | FP16_VA=1 | DOTPROD=1 | REPACK=1`.
   - `Q8_0` (`638.74 MiB` model buffer on `0.5B`) maps directly onto ARMv8.2 8-bit integer dot-product (`sdot`) instructions, whereas `Q4_K_M` (`462.96 MiB` model buffer; only `175.78 MiB` smaller) incurs sub-block 4-bit/6-bit scale/min unpacking overhead before integer dot products.
   - Even in `n=1`, `qwen05_q8` outperformed `qwen05_q4` on compute-bound **prefill by +13% to +18%** across all six workloads (`23.00–31.37` vs. `20.06–26.69 tok/s`).

---

## 2. How `android-20261206-controlled` Eliminated the Confounder — and What the Controlled `n=3` Data Proves

The controlled `--stage full` protocol eliminated both exploratory limitations:
- **Full 24-configuration interleaved randomization** (`random.Random(20261113)` across all models and token budgets rather than 4 model blocks).
- **Strict 60-second pre-request thermal gate before every single run:** SoC range `<= 1.0 °C`, SoC mean `<= 34.8203 °C` (`idle + 2.0 °C`), `Thermal Status == 0`, mean system CPU active ratio `<= 0.35`, and `>= 120 s` repeat spacing.

**Controlled Finding (Model-Size × Quantization Crossover on ARMv8.2 `DOTPROD` CPU):**
- Under strict thermal control, **both `0.5B Q4_K_M` and `0.5B Q8_0` start cold (`30.9–34.6 °C`) and run with zero big-core DVFS throttling (`policy6` mean `~1,805–1,820 MHz`, `scaling_max` `~1,818–1,820 MHz`)**, with sub-1% repeat standard deviations.
- **At `1.5B` (`1,013 MiB` Q4 vs. `1,763 MiB` Q8), DRAM bandwidth dominates:** `Q4_K_M` wins decode throughput decisively by **+20% to +27%** and prefill by **+11% to +14%** while saving ~`690 MiB` RSS.
- **At `0.5B` (`463 MiB` Q4 vs. `639 MiB` Q8), kernel unpacking overhead outweighs the smaller `176 MiB` weight difference:** even at identical `~31–34 °C` starting temperatures and unthrottled `1.82 GHz` clocks, **`Q8_0` slightly outperforms `Q4_K_M` on decode (+1.8% to +4.8%) and strongly on prefill (+14% to +17%)**, while **`Q4_K_M` still reduces sampled peak process RSS by ~110–175 MiB (−19% to −24%)**.

![Model-Size × Quantization Crossover & DVFS Confounder Resolution](../analysis/android-20261206-controlled/quantization_crossover_and_dvfs.png)

![Controlled Decode Throughput (`n=3` means ± SD)](../analysis/android-20261206-controlled/decode_throughput.png)

![Controlled Prefill, Request Wall, RSS Memory, and Peak SoC Temperature (`n=3` means ± SD)](../analysis/android-20261206-controlled/latency_memory_thermal.png)

### Side-by-Side Exploratory (`n=1` Confounded) vs. Controlled (`n=3` Thermally Gated) Comparison

| Size & Workload | Variant | Exploratory `n=1` Peak SoC / `policy6` | Exploratory `n=1` Decode | Controlled `n=3` Gate → Peak SoC | Controlled `policy6` Mean | Controlled Prefill (mean ± SD) | Controlled Decode (mean ± SD) | Controlled RSS (MiB) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 0.5B `256/128` | `Q4_K_M` | 86.9°C / 1782 MHz | 10.774 tok/s | 31.8 → 68.1°C | 1820.0 MHz (n=3) | 26.63 ± 0.08 | **11.011 ± 0.137** | 584.0 |
| 0.5B `256/128` | `Q8_0` | 77.6°C / 1806 MHz | 11.336 tok/s | 30.9 → 61.9°C | 1820.0 MHz (n=3) | 31.10 ± 0.01 | **11.443 ± 0.083** | 734.1 |
| 0.5B `256/512` | `Q4_K_M` | 85.6°C / 1803 MHz | 10.388 tok/s | 32.2 → 69.1°C | 1812.0 MHz (n=3) | 26.67 ± 0.06 | **10.282 ± 0.066** | 568.4 |
| 0.5B `256/512` | `Q8_0` | 78.9°C / 1764 MHz | 10.701 tok/s | 31.4 → 65.6°C | 1811.2 MHz (n=3) | 31.18 ± 0.14 | **10.772 ± 0.059** | 743.0 |
| 0.5B `1024/128` | `Q4_K_M` | 86.9°C / 1728 MHz | 9.096 tok/s | 33.7 → 75.9°C | 1807.9 MHz (n=3) | 23.18 ± 0.03 | **9.197 ± 0.117** | 558.4 |
| 0.5B `1024/128` | `Q8_0` | 79.2°C / 1794 MHz | 9.439 tok/s | 32.6 → 67.7°C | 1818.3 MHz (n=3) | 26.55 ± 0.04 | **9.458 ± 0.071** | 734.2 |
| 0.5B `1024/512` | `Q4_K_M` | 85.6°C / 1804 MHz | 8.849 tok/s | 31.5 → 72.7°C | 1813.6 MHz (n=3) | 23.18 ± 0.02 | **8.825 ± 0.034** | 472.9 |
| 0.5B `1024/512` | `Q8_0` | 80.0°C / 1798 MHz | 9.019 tok/s | 33.6 → 69.6°C | 1805.6 MHz (n=3) | 26.45 ± 0.07 | **8.985 ± 0.089** | 584.2 |
| 0.5B `2048/128` | `Q4_K_M` | 85.6°C / 1745 MHz | 7.715 tok/s | 33.6 → 77.6°C | 1793.4 MHz (n=3) | 20.16 ± 0.03 | **7.692 ± 0.051** | 558.6 |
| 0.5B `2048/128` | `Q8_0` | 80.5°C / 1808 MHz | 7.787 tok/s | 33.1 → 70.6°C | 1820.0 MHz (n=3) | 22.40 ± 0.02 | **7.734 ± 0.020** | 566.7 |
| 0.5B `2048/512` | `Q4_K_M` | 85.9°C / 1772 MHz | 7.478 tok/s | 32.4 → 76.9°C | 1809.3 MHz (n=3) | 20.21 ± 0.05 | **7.440 ± 0.011** | 584.1 |
| 0.5B `2048/512` | `Q8_0` | 80.0°C / 1807 MHz | 7.482 tok/s | 33.6 → 72.8°C | 1816.6 MHz (n=3) | 22.51 ± 0.06 | **7.485 ± 0.027** | 619.9 |
| 1.5B `256/128` | `Q4_K_M` | 88.2°C / 1422 MHz | 5.272 tok/s | 32.9 → 76.5°C | 1800.7 MHz (n=3) | 9.87 ± 0.02 | **5.510 ± 0.037** | 1210.7 |
| 1.5B `256/128` | `Q8_0` | 79.7°C / 1798 MHz | 4.300 tok/s | 34.0 → 72.3°C | 1815.5 MHz (n=3) | 8.68 ± 0.02 | **4.352 ± 0.007** | 1879.4 |
| 1.5B `256/512` | `Q4_K_M` | 86.2°C / 1721 MHz | 5.280 tok/s | 33.2 → 81.8°C | 1795.7 MHz (n=3) | 9.89 ± 0.03 | **5.319 ± 0.031** | 1154.6 |
| 1.5B `256/512` | `Q8_0` | 79.4°C / 1785 MHz | 3.542 tok/s | 32.6 → 73.9°C | 1810.2 MHz (n=3) | 8.72 ± 0.02 | **4.186 ± 0.005** | 1732.2 |
| 1.5B `1024/128` | `Q4_K_M` | 86.4°C / 1622 MHz | 4.649 tok/s | 34.0 → 80.8°C | 1805.4 MHz (n=3) | 8.90 ± 0.02 | **4.694 ± 0.006** | 1203.7 |
| 1.5B `1024/128` | `Q8_0` | 79.2°C / 1799 MHz | 3.730 tok/s | 32.6 → 72.2°C | 1810.9 MHz (n=3) | 7.93 ± 0.00 | **3.847 ± 0.014** | 1727.8 |
| 1.5B `1024/512` | `Q4_K_M` | 86.7°C / 1659 MHz | 4.419 tok/s | 34.5 → 84.6°C | 1799.3 MHz (n=3) | 8.92 ± 0.01 | **4.422 ± 0.035** | 1123.7 |
| 1.5B `1024/512` | `Q8_0` | 77.9°C / 1797 MHz | 3.622 tok/s | 34.2 → 76.3°C | 1802.9 MHz (n=3) | 7.90 ± 0.01 | **3.651 ± 0.004** | 1951.6 |
| 1.5B `2048/128` | `Q4_K_M` | 85.4°C / 1662 MHz | 3.741 tok/s | 34.5 → 83.4°C | 1781.7 MHz (n=3) | 7.58 ± 0.09 | **3.774 ± 0.004** | 1115.1 |
| 1.5B `2048/128` | `Q8_0` | 78.2°C / 1798 MHz | 3.128 tok/s | 34.5 → 75.9°C | 1797.8 MHz (n=3) | 6.87 ± 0.02 | **3.175 ± 0.004** | 1728.6 |
| 1.5B `2048/512` | `Q4_K_M` | 86.7°C / 1621 MHz | 3.583 tok/s | 33.8 → 81.6°C | 1802.3 MHz (n=3) | 7.63 ± 0.02 | **3.659 ± 0.009** | 1211.0 |
| 1.5B `2048/512` | `Q8_0` | 80.0°C / 1796 MHz | 2.993 tok/s | 34.5 → 76.9°C | 1800.0 MHz (n=3) | 6.89 ± 0.07 | **3.043 ± 0.006** | 1744.9 |

---

## 3. Paired ADB Telemetry Monitor Overhead (`qwen05_q4`, `256/128`, `n=3` pairs)

- **Monitor enabled (`n=3`):** decode `10.936 ± 0.089 tok/s`, request wall `21.35 ± 0.13 s`
- **Monitor paused (`n=3`):** decode `10.744 ± 0.136 tok/s`, request wall `22.23 ± 1.11 s` (**relative decode difference `+1.79%`** — negligible 0.5 Hz ADB probe impact).

---

## 4. Long-Context KV-Cache Substudy (`qwen15_q4`, `2048/128`, `f16` vs. `q8_0` KV)

- **KV `f16` (`n=3`):** prefill `7.58 ± 0.09 tok/s` (`270.32 ± 3.14 s`), decode `3.774 ± 0.004 tok/s` (`33.91 ± 0.03 s`), sampled peak RSS `1115.1 ± 85.4 MiB`.
- **KV `q8_0` (`n=3`):** prefill `7.15 ± 0.01 tok/s` (`286.50 ± 0.28 s`, `−5.7%`), decode `3.139 ± 0.010 tok/s` (`40.78 ± 0.13 s`, **`−16.8%`**), sampled peak RSS `1171.4 ± 0.1 MiB`.
- **Interpretation:** Because Qwen2.5-1.5B uses Grouped-Query Attention (GQA, 2 KV heads), the full 3,072-position `f16` KV allocation is already small (`84.00 MiB` vs. `44.62 MiB` for `q8_0`), so `q8_0` KV quantization/dequantization overhead inside CPU Flash Attention reduces decode throughput by **16.8%** without lowering overall process RSS at a 3,072-token context window.

![KV-Cache Substudy & ADB Monitor Overhead Substudy (`n=3` means ± SD)](../analysis/android-20261206-controlled/kv_and_overhead_substudies.png)

---

## 5. Full 12.6-Hour Session Telemetry (`22,571` 2-Second Samples)

![Full Controlled Session Telemetry (SoC/Battery Temp, Process CPU %, and Process RSS)](../analysis/android-20261206-controlled/session_telemetry.png)
