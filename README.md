# Efficiency Profiling of Small Language Models on Edge Hardware

**Team:** Vrushti Patel, Adam Dalwai, Mahean Seam  
**Repository:** https://github.com/addiee13/project_effAI

---

## Overview

This repository contains the reproducible CPU benchmarking testbed, raw telemetry logs, analysis pipelines, and final submission deliverables for profiling **Qwen2.5-0.5B-Instruct** and **Qwen2.5-1.5B-Instruct** (`Q4_K_M` and `Q8_0` GGUF) across two edge devices using a pinned `llama.cpp` (`b6784`, commit `79967ec596c0dacfd2251b085a57e79df292b1cc`) CPU baseline:

- **Apple M1 MacBook Air** (8 GB unified RAM, macOS, Apple Accelerate, 4 threads, Metal disabled)
- **realme RMX3930 / C61** (Unisoc T612, 5.63 GiB OS-visible RAM, Android 14, `armv8.2-a+dotprod+fp16`, 4 threads)

### Key Completed Studies

- **Controlled Android Study (`android-20261206-controlled`):** `106/106` validated tasks (`72/72` main `n=3` runs across 24 configs + KV-cache `F16` vs. `Q8_0` + 0.5 Hz ADB monitor overhead substudy).
- **Controlled Mac Study (`mac-20261206-cpu-v1`):** `108/108` validated tasks (`72/72` main `n=3` runs across 24 configs with `macmon` component-rail energy + KV-cache `F16` vs. `Q8_0` + 1 Hz RSS overhead substudy).
- **Held-Out Quality (`mac-20261206-perplexity-v1`):** WikiText-2 perplexity across 100 chunks (`51,200` tokens, `ctx=512`).
- **Exploratory November Context:** Single-pass (`n=1`) two-device comparison (`mac-20261113-presentation-v2`, `android-20261115-presentation-usb`) and cooled-vs.-uncooled Mac demonstration (`mac-cooled-demo-20261113`).

---

## Final Deliverables

- **Final Report:** [deliverables/report/report.pdf](deliverables/report/report.pdf) (LaTeX source: [deliverables/report/report.tex](deliverables/report/report.tex))
- **Presentation Slides:** [deliverables/slides/effai_slides.pdf](deliverables/slides/effai_slides.pdf) & [effai_slides.pptx](deliverables/slides/effai_slides.pptx)
- **Demo Video (< 2 min):** [deliverables/demo/effai_two_device_live_demo.mp4](deliverables/demo/effai_two_device_live_demo.mp4) & [DEMO_SCRIPT.md](deliverables/demo/DEMO_SCRIPT.md)

---

## Repository Structure

```text
├── analysis/                  # Audit, aggregation, and plotting scripts + outputs
├── configs/                   # Frozen study, model, and pilot configurations
├── deliverables/
│   ├── demo/                  # Final <2-min demo video and speaking script
│   ├── report/                # Final LaTeX report, BibTeX, figures, and PDF
│   └── slides/                # Presentation slides (PDF & PPTX)
├── docs/                      # Protocol, device inventory, findings, and manifest
├── prompts/                   # Frozen technical prompt corpus (corpus-v1.txt)
├── results/                   # Raw per-run JSON/SSE/sensor logs
└── scripts/                   # Model fetch, runtime build, study runners, and verifier
```

---

## Reproduction

Install Python 3.11+ dependencies:

```bash
pip install -r requirements.txt
```

### 1. Verify Raw Evidence & Re-Run Analysis (No Hardware Needed)

```bash
python3 analysis/analyze_android.py --session android-20261206-controlled
python3 analysis/analyze_controlled.py --session mac-20261206-cpu-v1
python3 scripts/verify_evidence.py
```

### 2. Re-Run Hardware Benchmarks (Optional)

```bash
# Fetch pinned GGUF models and build runtimes
python3 scripts/fetch_models.py
bash scripts/build_runtime.sh          # macOS CPU/Accelerate
bash scripts/build_android.sh          # Android armv8.2-a+dotprod+fp16 (requires NDK)

# Run controlled n=3 suites
python3 scripts/run_study.py --config configs/study.json --session mac-20261206-cpu-v1
python3 scripts/run_android_study.py --config configs/study.json --session android-20261206-controlled --target USB
```
