# Demo Speaking Script (107 Seconds)

- **Video:** `deliverables/output/effai_two_device_live_demo.mp4`
- **Duration:** 107.40 seconds (1m 47.4s — under the 120s limit)
- **Devices:** Apple M1 MacBook Air (8 GB) & realme RMX3930 / C61 (Unisoc T612, Android 14)

---

## 0:00 – 0:18 | Phase 1: Setup & Prompt Provenance (18s)

> "Hi everyone—this is our live two-device benchmarking testbed comparing an Apple M1 MacBook Air against a realme C61 Android phone with a Unisoc T612 chip. Both are pinned to 4 CPU threads running llama.cpp with hardware accelerators turned off, SHA-256-verified Qwen2.5 weights, and exact token-counted prompts from our frozen corpus."

---

## 0:18 – 0:50 | Phase 2: Workload 1 — Interactive Request `256 in / 128 out` (32s)

> "First, we send an interactive 256-token prompt asking for 128 output tokens on Qwen2.5-0.5B Q4_K_M to both devices at once over USB ADB. On the M1, the first token arrives in about a second and the whole request finishes in 2.6 seconds. On the phone, prompt processing takes 11.4 seconds before streaming begins at about 12 tokens per second—while our live telemetry tracks M1 component power and keeps the phone's SoC temperature nominal."

---

## 0:50 – 1:24 | Phase 3: Workload 2 — Context Scaling `512 in / 64 out` (34s)

> "Next, we double the prompt to 512 tokens with 64 outputs to show what happens as context grows. The M1 still finishes prefill in under a second, while the phone's prefill jumps to 24.3 seconds—more than doubling—showing how quickly prompt processing becomes the wait-time bottleneck on mobile CPUs. Notice our resident memory stays flat because the 3,072-token KV cache is pre-allocated."

---

## 1:24 – 1:47 | Phase 4: Audit Ledger & Final `n=3` Findings (23s)

> "At the end, our automated audit verifies every single run—exact token counts, zero prompt-cache reuse, and clean limit stops. Scaling this up to our full n=3 thermally gated studies—72 Android runs and 108 Mac tasks—we found that Q4_K_M wins at 1.5B with only a 3 to 4% WikiText-2 perplexity cost, while Q8_0 actually wins at 0.5B on the phone, and Q8_0 KV-cache compression slowed decode on both CPUs. Everything is reproducible on our GitHub."

---

## Quick Q&A Notes

- **How does the terminal talk to the phone?** USB ADB port forwarding (`127.0.0.1:8091` → `llama-server` running natively on Android under `/data/local/tmp/effai`).
- **Why did `0.5B` and `1.5B` flip on Android?** At `1.5B`, weight memory traffic dominates so `Q4_K_M` wins (`+18.9%` to `+27.1%` decode). At `0.5B`, `Q8_0` maps directly to ARMv8.2 `sdot` instructions while `Q4_K_M` pays unpacking overhead.
- **Why was `Q8_0` KV cache slower?** Unpacking quantized KV entries during attention added CPU overhead (`-16.8%` decode on Android, `-11.0%` decode and `+32.3%` component energy on Mac).
