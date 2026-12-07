# Android experiment audit

Session: `android-20261206-controlled`. Validated main observations in this session: 72/72; unique main configurations: 24/24.
Configurations with three observations: 24. Failed/invalid records: 0. The preserved repeated protocol would require 72 main observations; the current presentation scope is 24 once each. Smoke and pilot sessions are separate.

Each observation is rechecked against its saved prompt, request, final SSE event, output stream count, exact token budgets, no-cache and no-truncation conditions, stop type, frozen thermal policy, and runtime rate denominators.

Memory uses sampled process RSS in MiB (KiB / 1024); sample peak is not an OS lifetime maximum. CPU percent uses one core = 100%, so four threads can exceed 100%. Temperature is the HAL SoC proxy. Energy, decode J/token, and tokens/s/W are unavailable.

Context capacity is 3,072 positions; prompt plus returned output is a separate logical budget. The final tokens_cached field reports occupied KV positions, excluding the final returned token if it was not evaluated into KV. F16 KV allocation capacity is fixed across the main matrix. Request wall time starts from an already tokenized prompt and excludes model startup and client template/tokenization preparation; it is not full application launch-to-answer latency.

Host first/inter-token arrivals include USB ADB forward. Runtime prefill and decode are the preferred performance measurements. Charging, screen-off state, stock DVFS, missing ambient measurement, and thermal service limitations accompany conclusions.

Mac comparison must retain the existing n=1 exploratory limitation. Android repeats do not retroactively validate the Mac protocol.

## Plots

![Controlled Decode Throughput (`n=3` means ± SD)](decode_throughput.png)

![Prefill, Request Wall, Sampled RSS, and Peak SoC Temperature (`n=3` means ± SD)](latency_memory_thermal.png)

![Quantization Crossover & DVFS Confounder Resolution](quantization_crossover_and_dvfs.png)

![KV-Cache & Monitor Overhead Substudies](kv_and_overhead_substudies.png)

![Full Controlled Session Telemetry](session_telemetry.png)
