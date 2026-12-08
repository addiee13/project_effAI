"""Render the report figures in color from the frozen analysis and November session data."""
import csv
import json
import shutil
from pathlib import Path

import matplotlib.pyplot as plt

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
OUT = HERE / "figures_color"
MODELS = ["qwen05_q4", "qwen05_q8", "qwen15_q4", "qwen15_q8"]
LABELS = ["0.5B Q4", "0.5B Q8", "1.5B Q4", "1.5B Q8"]


def read_csv(name):
    with (ROOT / name).open() as source:
        return list(csv.DictReader(source))


def save(fig, name):
    path = OUT / name
    fig.savefig(path, dpi=260, bbox_inches="tight")
    plt.close(fig)


def paired_panels(metrics, series, labels, output):
    fig, axes = plt.subplots(1, 2, figsize=(8, 3.15), layout="constrained")
    colors = ["#0072B2", "#D55E00"]
    for ax, (field, title) in zip(axes, metrics):
        for offset, (name, records), marker, color in zip([-.11, .11], series, ["o", "s"], colors):
            ax.scatter([x + offset for x in range(4)], [float(r[field]) for r in records],
                       marker=marker, facecolor=color, edgecolor="white", linewidth=0.6,
                       s=48, label=name, zorder=3)
        ax.set_xticks(range(4), labels, fontsize=8)
        ax.set_ylabel(title)
        ax.set_ylim(bottom=0)
        ax.grid(axis="y", alpha=.25)
    fig.legend(*axes[0].get_legend_handles_labels(), loc="outside upper center", ncol=2, frameon=False)
    save(fig, output)


def controlled_crossover():
    rows = read_csv("analysis/android-20261206-controlled/aggregates.csv")
    fig, axes = plt.subplots(1, 2, figsize=(8, 3), layout="constrained", sharey=True)
    lengths = [(i, o) for i in (256, 1024, 2048) for o in (128, 512)]
    for ax, size, title in zip(axes, ["05", "15"], ["0.5B", "1.5B"]):
        cells = {(r["model_id"][-2:], int(r["input_tokens"]), int(r["output_tokens"])): r
                 for r in rows if size in r["model_id"] and r["cache_type"] == "f16"}
        for phase, marker, offset, color in [("Decode", "o", -.12, "#0072B2"), ("Prefill", "s", .12, "#D55E00")]:
            key = phase.lower() + "_tokens_per_second_mean"
            gains = [100 * (float(cells["q4", i, o][key]) / float(cells["q8", i, o][key]) - 1)
                     for i, o in lengths]
            ax.scatter([x + offset for x in range(6)], gains, marker=marker,
                       edgecolor="white", facecolor=color, linewidth=0.6, s=46, label=phase, zorder=3)
        ax.set_xticks(range(6), [f"{i}\n{o}" for i, o in lengths], fontsize=8)
        ax.set_xlabel("Input / output tokens")
        ax.axhline(0, color=".3", lw=1)
        ax.set_title(title)
        ax.grid(axis="y", alpha=.25)
    axes[0].set_ylabel("Q4 rate relative to Q8 (%)")
    fig.legend(*axes[0].get_legend_handles_labels(), loc="outside upper center", ncol=2, frameon=False)
    save(fig, "android_controlled_crossover.png")


def controlled_two_device():
    mac_rows = read_csv("analysis/mac-20261206-cpu-v1/aggregates.csv")
    and_rows = read_csv("analysis/android-20261206-controlled/aggregates.csv")
    mac_map = {r["model_id"]: r for r in mac_rows if r["input_tokens"] == "2048" and r["output_tokens"] == "512" and r["cache_type"] == "f16"}
    and_map = {r["model_id"]: r for r in and_rows if r["input_tokens"] == "2048" and r["output_tokens"] == "512" and r["cache_type"] == "f16"}
    fig, axes = plt.subplots(1, 2, figsize=(8.2, 3.25), layout="constrained")
    x = [0, 1, 2, 3]
    width = 0.36
    specs = [
        ("Prefill (tokens/s, log scale)", "prefill_tokens_per_s", "prefill_tokens_per_second"),
        ("Decode (tokens/s, log scale)", "decode_tokens_per_s", "decode_tokens_per_second"),
    ]
    for ax, (ylabel, m_key, a_key) in zip(axes, specs):
        m_vals = [float(mac_map[m][f"{m_key}_mean"]) for m in MODELS]
        m_sds = [float(mac_map[m][f"{m_key}_sd"]) for m in MODELS]
        a_vals = [float(and_map[m][f"{a_key}_mean"]) for m in MODELS]
        a_sds = [float(and_map[m][f"{a_key}_sd"]) for m in MODELS]
        b1 = ax.bar([i - width / 2 for i in x], m_vals, width, yerr=m_sds, capsize=2.5,
                    color="#0072B2", label="Apple M1 (n=3)", zorder=3)
        b2 = ax.bar([i + width / 2 for i in x], a_vals, width, yerr=a_sds, capsize=2.5,
                    color="#D55E00", label="realme RMX3930 (n=3)", zorder=3)
        ax.set_yscale("log")
        ax.set_ylim(1.5, max(m_vals) * 2.1)
        ax.set_xticks(x, LABELS, fontsize=8.5)
        ax.set_ylabel(ylabel)
        ax.grid(axis="y", which="major", alpha=0.25)
        for bars in (b1, b2):
            for bar in bars:
                h = bar.get_height()
                fmt = f"{h:.0f}" if h >= 100 else f"{h:.1f}"
                ax.annotate(fmt, xy=(bar.get_x() + bar.get_width() / 2, h),
                            xytext=(0, 3), textcoords="offset points",
                            ha="center", va="bottom", fontsize=7)
    fig.legend(*axes[0].get_legend_handles_labels(), loc="outside upper center", ncol=2, frameon=False)
    save(fig, "controlled_two_device_comparison.png")


def main():
    OUT.mkdir(exist_ok=True)
    controlled_crossover()
    for stem in ["thermal_stability_timeline", "decode_throughput_n3", "prefill_throughput_n3",
                 "component_request_energy_n3", "kv_cache_comparison"]:
        shutil.copy2(ROOT / "analysis/mac-20261206-cpu-v1" / f"{stem}.png", OUT / f"{stem}.png")
    cool = json.loads((ROOT / "results/mac-cooled-demo-20261113/summary.json").read_text())["runs"]
    warm = json.loads((ROOT / "analysis/mac-20261113-presentation-v2/validated_runs.json").read_text())
    by_id = {r["run_id"]: r for r in warm}
    matched = [by_id[f"presentation-{r['model_id']}-i{r['input_tokens']}-o{r['output_tokens']}-attempt1"] for r in cool]
    paired_panels([("decode_tokens_per_s", "Decode (tokens/s)"), ("cpu_temp_max_c", "Peak CPU temperature (°C)")],
                  [("Cooled start", cool), ("Continuous sweep", matched)],
                  [f"{label}\n{r['input_tokens']}/{r['output_tokens']}" for label, r in zip(LABELS, cool)],
                  "cooled_vs_hot_comparison.png")
    rows = read_csv("analysis/two-device-android-20261115-presentation-usb/matched_observations.csv")
    largest = [r for r in rows if r["input_tokens"] == "2048" and r["output_tokens"] == "512"]
    series = [(device, [{phase: r[f"{device.lower()}_{phase}_tokens_per_second"] for phase in ("prefill", "decode")}
                        for r in largest]) for device in ("Mac", "Android")]
    paired_panels([("prefill", "Prefill (tokens/s)"), ("decode", "Decode (tokens/s)")],
                  series, LABELS, "largest_condition_comparison.png")
    controlled_two_device()
    rows = read_csv("analysis/android-20261115-presentation-usb/aggregates.csv")
    fig, axes = plt.subplots(1, 2, figsize=(8, 3.1), layout="constrained", sharey=True)
    for ax, model, title in zip(axes, ["05", "15"], ["0.5B", "1.5B"]):
        for quant, marker, color in [("q4", "o", "#0072B2"), ("q8", "s", "#D55E00")]:
            for budget, style in [("128", "-"), ("512", "--")]:
                sub = sorted((r for r in rows if r["model_id"] == f"qwen{model}_{quant}" and r["output_tokens"] == budget),
                             key=lambda r: int(r["input_tokens"]))
                ax.plot([int(r["input_tokens"]) for r in sub], [float(r["decode_tokens_per_second_mean"]) for r in sub],
                        marker=marker, markersize=5, linestyle=style, color=color, label=f"{quant.upper()}, {budget} out")
        ax.set_title(title)
        ax.set_xticks([256, 1024, 2048])
        ax.set_xlabel("Input tokens")
        ax.grid(axis="y", alpha=.25)
    axes[0].set_ylabel("Decode (tokens/s)")
    fig.legend(*axes[0].get_legend_handles_labels(), loc="outside upper center", ncol=4, frameon=False)
    save(fig, "decode_throughput.png")


if __name__ == "__main__":
    main()
