#!/usr/bin/env python3
"""Validate and aggregate controlled Mac study (n=3, pilot, overhead, KV substudy)."""
import argparse
import collections
import csv
import gzip
import json
import math
import statistics
import sys
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

ROOT = Path(__file__).resolve().parents[1]


def load_sensor(path: Path):
    out = []
    text = gzip.open(path, 'rt', encoding='utf-8').read() if path.suffix == '.gz' else path.read_text()
    for line in text.splitlines():
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out


def during(samples, start, end, field):
    pairs = []
    for sample in samples:
        t = sample.get('received_unix')
        if t is None or not start <= t <= end:
            continue
        value = sample
        for part in field.split('.'):
            value = value.get(part) if isinstance(value, dict) else None
        if isinstance(value, (int, float)) and math.isfinite(value):
            pairs.append((t, float(value)))
    return pairs


def integrate_component(samples, start, end):
    """Integrate macmon estimated CPU+GPU+ANE watts over [start, end] when bracketed."""
    rows = []
    for s in samples:
        t = s.get('received_unix')
        vals = [s.get(k) for k in ('cpu_power', 'gpu_power', 'ane_power')]
        if t is not None and all(isinstance(x, (int, float)) for x in vals):
            rows.append((t, sum(vals)))
    rows.sort()
    left = max((i for i, r in enumerate(rows) if r[0] <= start), default=None)
    right = min((i for i, r in enumerate(rows) if r[0] >= end), default=None)
    if left is None or right is None:
        return None
    selected = rows[left:right + 1]
    if (
        len(selected) < 2
        or selected[0][0] > start
        or selected[-1][0] < end
        or any(b[0] - a[0] > 3 for a, b in zip(selected, selected[1:]))
    ):
        return None
    clipped = []
    for a, b in zip(selected, selected[1:]):
        if b[0] < start or a[0] > end:
            continue
        t0 = max(a[0], start)
        t1 = min(b[0], end)
        if t1 <= t0:
            continue

        def interp(t):
            return a[1] + (b[1] - a[1]) * (t - a[0]) / (b[0] - a[0])

        clipped.append((t0, interp(t0)))
        clipped.append((t1, interp(t1)))
    compact = []
    for r in clipped:
        if compact and compact[-1][0] == r[0]:
            compact[-1] = r
        else:
            compact.append(r)
    if len(compact) < 2 or compact[0][0] > start + 1 or compact[-1][0] < end - 1:
        return None
    return sum((b[0] - a[0]) * (a[1] + b[1]) / 2 for a, b in zip(compact, compact[1:]))


def mean_sd(vals):
    clean = [v for v in vals if v is not None]
    if not clean:
        return None, None
    m = statistics.mean(clean)
    s = statistics.stdev(clean) if len(clean) >= 2 else None
    return m, s


def validate_record(r, expected_ids):
    task = r.get('task', {})
    reasons = []
    if r.get('status') != 'ok':
        reasons.append('status_not_ok')
    if task.get('id') not in expected_ids:
        reasons.append('not_in_frozen_plan')
    if r.get('input_tokens_actual') != task.get('input_tokens'):
        reasons.append('input_count_mismatch')
    if r.get('output_tokens_actual') != task.get('output_tokens'):
        reasons.append('output_count_mismatch')
    if r.get('context_truncated'):
        reasons.append('truncated')
    if r.get('runtime_timings', {}).get('cache_n') != 0:
        reasons.append('prompt_cache_reuse')
    if r.get('stream_token_count') != task.get('output_tokens'):
        reasons.append('stream_count_mismatch')
    if r.get('stop_type') != 'limit':
        reasons.append('unexpected_stop_type')
    return reasons


def extract_row(r, path, models, sensor):
    task = r['task']
    start = r['request_start_unix']
    end = r['request_end_unix']
    temps = during(sensor, start, end, 'temp.cpu_temp_avg')
    cpu = during(sensor, start, end, 'cpu_power')
    gpu = during(sensor, start, end, 'gpu_power')
    ane = during(sensor, start, end, 'ane_power')
    task_model = models[task['model_id']]
    quant = 'Q4_K_M' if 'q4_k_m' in task_model['filename'].lower() else 'Q8_0'
    gate = r.get('thermal_gate') or {}
    req_gate = r.get('request_thermal_gate') or {}
    # Prefer request_thermal_gate when server was freshly loaded, else thermal_gate
    active_gate = req_gate if req_gate.get('minimum') is not None else gate
    gate_range = (
        active_gate['maximum'] - active_gate['minimum']
        if active_gate.get('minimum') is not None and active_gate.get('maximum') is not None
        else None
    )
    return {
        'run_id': r.get('run_id', path.parent.name),
        'task_id': task['id'],
        'phase': task['phase'],
        'repetition': task.get('repetition'),
        'instrumentation': task.get('instrumentation', True),
        'record_path': str(path.relative_to(ROOT)),
        'model_id': task['model_id'],
        'model': task_model['checkpoint'],
        'weight_quant': quant,
        'input_tokens': task['input_tokens'],
        'output_tokens': task['output_tokens'],
        'cache_type': task['cache_type'],
        'request_start_unix': start,
        'request_end_unix': end,
        'input_tokens_actual': r['input_tokens_actual'],
        'output_tokens_actual': r['output_tokens_actual'],
        'stop_type': r['stop_type'],
        'startup_ready_s': r.get('startup_ready_seconds'),
        'runtime_prompt_s': r['runtime_timings']['prompt_ms'] / 1000.0,
        'prefill_tokens_per_s': r['runtime_timings']['prompt_per_second'],
        'runtime_decode_s': r['runtime_timings']['predicted_ms'] / 1000.0,
        'decode_tokens_per_s': r['runtime_timings']['predicted_per_second'],
        'request_wall_s': r['request_wall_seconds'],
        'ttft_arrival_proxy_s': r['ttft_seconds'],
        'itl_arrival_proxy_median_s': r.get('itl_median_seconds'),
        'sampled_peak_rss_mib': r['sampled_peak_rss_kib'] / 1024.0 if r.get('sampled_peak_rss_kib') is not None else None,
        'cpu_temp_mean_c': statistics.mean(x[1] for x in temps) if temps else None,
        'cpu_temp_min_c': min((x[1] for x in temps), default=None),
        'cpu_temp_max_c': max((x[1] for x in temps), default=None),
        'cpu_power_mean_w': statistics.mean(x[1] for x in cpu) if cpu else None,
        'gpu_power_mean_w': statistics.mean(x[1] for x in gpu) if gpu else None,
        'ane_power_mean_w': statistics.mean(x[1] for x in ane) if ane else None,
        'estimated_component_request_j': integrate_component(sensor, start, end),
        'thermal_window_range_c': gate_range,
        'thermal_gate_wait_s': active_gate.get('wait_seconds'),
        'thermal_gate_accepted': bool(active_gate.get('accepted', False)),
        'sensor_log': r.get('sensor_log'),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--session', required=True)
    args = ap.parse_args()

    session = ROOT / 'results' / args.session
    if not (session / 'provenance.json').exists():
        raise SystemExit('session lacks frozen provenance')

    manifest = json.loads((session / 'models.json').read_text())
    models = {m['id']: m for m in manifest}
    plan = json.loads((session / 'plan.json').read_text())
    expected_ids = {t['id']: t for t in plan}
    baseline = json.loads((session / 'idle-baseline.json').read_text())

    paths = sorted((session / 'runs').glob('*/result.json'))
    sensor_cache = {}
    for p in sorted(list(session.glob('sensors-*.jsonl')) + list(session.glob('sensors-*.jsonl.gz'))):
        key = p.name[:-3] if p.name.endswith('.gz') else p.name
        sensor_cache[key] = load_sensor(p)

    all_rows = []
    issues = []
    valid_task_ids = set()

    for path in paths:
        r = json.loads(path.read_text())
        reasons = validate_record(r, expected_ids)
        if reasons:
            issues.append({'run_id': r.get('run_id', path.parent.name), 'reasons': reasons})
            continue
        sensor = sensor_cache.get(r.get('sensor_log'), [])
        row = extract_row(r, path, models, sensor)
        all_rows.append(row)
        valid_task_ids.add(row['task_id'])

    missing = sorted(set(expected_ids) - valid_task_ids)
    out = ROOT / 'analysis' / args.session
    out.mkdir(parents=True, exist_ok=True)

    # Aggregate n=3 main configurations
    main_rows = [x for x in all_rows if x['phase'] == 'main']
    grouped = collections.defaultdict(list)
    for x in main_rows:
        grouped[(x['model_id'], x['input_tokens'], x['output_tokens'], x['cache_type'])].append(x)

    metrics = [
        'prefill_tokens_per_s',
        'decode_tokens_per_s',
        'runtime_prompt_s',
        'runtime_decode_s',
        'request_wall_s',
        'ttft_arrival_proxy_s',
        'itl_arrival_proxy_median_s',
        'sampled_peak_rss_mib',
        'cpu_temp_mean_c',
        'cpu_temp_max_c',
        'cpu_power_mean_w',
        'estimated_component_request_j',
    ]

    aggregates = []
    for key in sorted(grouped):
        items = grouped[key]
        m_id, inp, outp, ctype = key
        agg = {
            'model_id': m_id,
            'model': items[0]['model'],
            'weight_quant': items[0]['weight_quant'],
            'input_tokens': inp,
            'output_tokens': outp,
            'cache_type': ctype,
            'n': len(items),
        }
        for m in metrics:
            mean_v, sd_v = mean_sd([it[m] for it in items])
            agg[f'{m}_mean'] = mean_v
            agg[f'{m}_sd'] = sd_v
        aggregates.append(agg)

    # Pilot summary
    pilot_rows = [x for x in all_rows if x['phase'] == 'pilot']

    # Overhead paired summary
    overhead_rows = [x for x in all_rows if x['phase'] == 'overhead']
    oh_off = [x for x in overhead_rows if not x['instrumentation']]
    oh_on = [x for x in overhead_rows if x['instrumentation']]
    overhead_summary = {
        'n_pairs': min(len(oh_off), len(oh_on)),
        'rss_off_wall_mean_s': mean_sd([x['request_wall_s'] for x in oh_off])[0],
        'rss_off_wall_sd_s': mean_sd([x['request_wall_s'] for x in oh_off])[1],
        'rss_on_wall_mean_s': mean_sd([x['request_wall_s'] for x in oh_on])[0],
        'rss_on_wall_sd_s': mean_sd([x['request_wall_s'] for x in oh_on])[1],
        'rss_off_decode_mean_tps': mean_sd([x['decode_tokens_per_s'] for x in oh_off])[0],
        'rss_on_decode_mean_tps': mean_sd([x['decode_tokens_per_s'] for x in oh_on])[0],
    }

    # KV substudy summary (qwen15_q4, 2048/128: f16 vs q8_0)
    kv_q8_rows = [x for x in all_rows if x['phase'] == 'kv']
    kv_f16_rows = [x for x in main_rows if x['model_id'] == 'qwen15_q4' and x['input_tokens'] == 2048 and x['output_tokens'] == 128]
    kv_summary = {}
    for label, subset in [('f16', kv_f16_rows), ('q8_0', kv_q8_rows)]:
        kv_summary[label] = {
            'n': len(subset),
            'prefill_tps_mean': mean_sd([x['prefill_tokens_per_s'] for x in subset])[0],
            'prefill_tps_sd': mean_sd([x['prefill_tokens_per_s'] for x in subset])[1],
            'decode_tps_mean': mean_sd([x['decode_tokens_per_s'] for x in subset])[0],
            'decode_tps_sd': mean_sd([x['decode_tokens_per_s'] for x in subset])[1],
            'request_wall_mean_s': mean_sd([x['request_wall_s'] for x in subset])[0],
            'request_wall_sd_s': mean_sd([x['request_wall_s'] for x in subset])[1],
            'sampled_peak_rss_mean_mib': mean_sd([x['sampled_peak_rss_mib'] for x in subset])[0],
            'sampled_peak_rss_sd_mib': mean_sd([x['sampled_peak_rss_mib'] for x in subset])[1],
            'energy_mean_j': mean_sd([x['estimated_component_request_j'] for x in subset])[0],
            'energy_sd_j': mean_sd([x['estimated_component_request_j'] for x in subset])[1],
        }

    # Write outputs
    (out / 'validated_runs.json').write_text(json.dumps(all_rows, indent=2) + '\n')
    with open(out / 'validated_runs.csv', 'w', newline='') as f:
        w = csv.DictWriter(f, fieldnames=list(all_rows[0]))
        w.writeheader()
        w.writerows(all_rows)

    (out / 'aggregates.json').write_text(json.dumps(aggregates, indent=2) + '\n')
    with open(out / 'aggregates.csv', 'w', newline='') as f:
        w = csv.DictWriter(f, fieldnames=list(aggregates[0]))
        w.writeheader()
        w.writerows(aggregates)

    audit = {
        'session': args.session,
        'planned_total_tasks': len(expected_ids),
        'validated_total_tasks': len(valid_task_ids),
        'planned_main_tasks': sum(1 for t in plan if t['phase'] == 'main'),
        'validated_main_tasks': len(main_rows),
        'validated_main_configs': len(aggregates),
        'idle_baseline_c': baseline['mean'],
        'thermal_gates_accepted_count': sum(1 for x in all_rows if x['thermal_gate_accepted']),
        'missing_or_invalid_tasks': missing,
        'invalid_records': issues,
        'pilot_runs': pilot_rows,
        'overhead_summary': overhead_summary,
        'kv_summary': kv_summary,
    }
    (out / 'audit.json').write_text(json.dumps(audit, indent=2) + '\n')

    # Plots
    # 1. Decode throughput (2x2 grid with SD error bars)
    fig, axes = plt.subplots(2, 2, figsize=(12, 8), sharex=True)
    for row_idx, output in enumerate([128, 512]):
        for col_idx, model_prefix in enumerate(['qwen05', 'qwen15']):
            ax = axes[row_idx, col_idx]
            for quant, marker, color in [('Q4_K_M', 'o', '#2563eb'), ('Q8_0', 's', '#dc2626')]:
                sub = [x for x in aggregates if x['model_id'].startswith(model_prefix) and x['output_tokens'] == output and x['weight_quant'] == quant]
                sub.sort(key=lambda x: x['input_tokens'])
                if sub:
                    ax.errorbar(
                        [x['input_tokens'] for x in sub],
                        [x['decode_tokens_per_s_mean'] for x in sub],
                        yerr=[x['decode_tokens_per_s_sd'] or 0 for x in sub],
                        marker=marker, color=color, linewidth=2, capsize=4, label=quant
                    )
            ax.set_title(f'{"Qwen2.5-0.5B" if model_prefix=="qwen05" else "Qwen2.5-1.5B"} · {output} output tokens')
            ax.set_ylabel('Decode throughput (tokens/s)')
            ax.set_xlabel('Actual input tokens')
            ax.grid(alpha=0.25)
            ax.legend()
    fig.suptitle('Apple M1 MacBook Air (CPU/Accelerate): Controlled Decode Throughput (n=3, mean ± SD)')
    fig.tight_layout()
    fig.savefig(out / 'decode_throughput_n3.png', dpi=300, bbox_inches='tight')
    plt.close(fig)

    # 2. Prefill throughput (2x2 grid with SD error bars)
    fig, axes = plt.subplots(2, 2, figsize=(12, 8), sharex=True)
    for row_idx, output in enumerate([128, 512]):
        for col_idx, model_prefix in enumerate(['qwen05', 'qwen15']):
            ax = axes[row_idx, col_idx]
            for quant, marker, color in [('Q4_K_M', 'o', '#2563eb'), ('Q8_0', 's', '#dc2626')]:
                sub = [x for x in aggregates if x['model_id'].startswith(model_prefix) and x['output_tokens'] == output and x['weight_quant'] == quant]
                sub.sort(key=lambda x: x['input_tokens'])
                if sub:
                    ax.errorbar(
                        [x['input_tokens'] for x in sub],
                        [x['prefill_tokens_per_s_mean'] for x in sub],
                        yerr=[x['prefill_tokens_per_s_sd'] or 0 for x in sub],
                        marker=marker, color=color, linewidth=2, capsize=4, label=quant
                    )
            ax.set_title(f'{"Qwen2.5-0.5B" if model_prefix=="qwen05" else "Qwen2.5-1.5B"} · {output} output tokens')
            ax.set_ylabel('Prefill throughput (tokens/s)')
            ax.set_xlabel('Actual input tokens')
            ax.grid(alpha=0.25)
            ax.legend()
    fig.suptitle('Apple M1 MacBook Air (CPU/Accelerate): Controlled Prefill Throughput (n=3, mean ± SD)')
    fig.tight_layout()
    fig.savefig(out / 'prefill_throughput_n3.png', dpi=300, bbox_inches='tight')
    plt.close(fig)

    # 3. Request wall time & sampled peak RSS at 512 output tokens
    fig, axes = plt.subplots(1, 2, figsize=(12.5, 4.8))
    for ax, metric, label in [
        (axes[0], 'request_wall_s', 'Request wall time (s)'),
        (axes[1], 'sampled_peak_rss_mib', 'Sampled peak process RSS (MiB)'),
    ]:
        for model_prefix, ls, mname in [('qwen05', '-', '0.5B'), ('qwen15', '--', '1.5B')]:
            for quant, marker in [('Q4_K_M', 'o'), ('Q8_0', 's')]:
                sub = [x for x in aggregates if x['model_id'].startswith(model_prefix) and x['output_tokens'] == 512 and x['weight_quant'] == quant]
                sub.sort(key=lambda x: x['input_tokens'])
                if sub:
                    ax.errorbar(
                        [x['input_tokens'] for x in sub],
                        [x[f'{metric}_mean'] for x in sub],
                        yerr=[x[f'{metric}_sd'] or 0 for x in sub],
                        linestyle=ls, marker=marker, capsize=3, label=f'{mname} {quant}'
                    )
        ax.set_xlabel('Actual input tokens')
        ax.set_ylabel(label)
        ax.grid(alpha=0.25)
        ax.legend(fontsize=8, loc='center right' if ax is axes[1] else 'upper left')
    fig.suptitle('Apple M1 Controlled Study at 512 Output Tokens (n=3, mean ± SD)')
    fig.tight_layout()
    fig.savefig(out / 'request_memory_n3.png', dpi=300, bbox_inches='tight')
    plt.close(fig)

    # 4. Component request energy at 512 output tokens
    fig, axes = plt.subplots(1, 2, figsize=(12, 4.5), sharey=True)
    for ax, model_prefix, title in [(axes[0], 'qwen05', 'Qwen2.5-0.5B'), (axes[1], 'qwen15', 'Qwen2.5-1.5B')]:
        for quant, marker, color in [('Q4_K_M', 'o', '#2563eb'), ('Q8_0', 's', '#dc2626')]:
            sub = [x for x in aggregates if x['model_id'].startswith(model_prefix) and x['output_tokens'] == 512 and x['weight_quant'] == quant]
            sub.sort(key=lambda x: x['input_tokens'])
            if sub:
                ax.errorbar(
                    [x['input_tokens'] for x in sub],
                    [x['estimated_component_request_j_mean'] for x in sub],
                    yerr=[x['estimated_component_request_j_sd'] or 0 for x in sub],
                    marker=marker, color=color, linewidth=2, capsize=4, label=quant
                )
        ax.set_title(title)
        ax.set_xlabel('Actual input tokens')
        ax.grid(alpha=0.25)
        ax.legend()
    axes[0].set_ylabel('Estimated CPU+GPU+ANE request energy (J)')
    fig.suptitle('Apple M1 Component-Rail Request Energy at 512 Output Tokens (n=3, mean ± SD)')
    fig.tight_layout()
    fig.savefig(out / 'component_request_energy_n3.png', dpi=300, bbox_inches='tight')
    plt.close(fig)

    # 5. KV cache comparison (f16 vs q8_0 on qwen15_q4 2048/128)
    fig, axes = plt.subplots(1, 3, figsize=(12, 4.2))
    labels = ['F16 KV', 'Q8_0 KV']
    for ax, k, ylabel in [
        (axes[0], 'decode_tps', 'Decode throughput (tok/s)'),
        (axes[1], 'sampled_peak_rss', 'Sampled peak RSS (MiB)'),
        (axes[2], 'energy', 'Request component energy (J)'),
    ]:
        if k == 'sampled_peak_rss':
            mkey, skey = 'sampled_peak_rss_mean_mib', 'sampled_peak_rss_sd_mib'
        elif k == 'energy':
            mkey, skey = 'energy_mean_j', 'energy_sd_j'
        else:
            mkey, skey = f'{k}_mean', f'{k}_sd'
        means = [kv_summary['f16'][mkey], kv_summary['q8_0'][mkey]]
        sds = [kv_summary['f16'][skey] or 0, kv_summary['q8_0'][skey] or 0]
        ax.bar(labels, means, yerr=sds, capsize=5, color=['#2563eb', '#16a34a'], width=0.5)
        ax.set_ylabel(ylabel)
        ax.grid(axis='y', alpha=0.25)
    fig.suptitle('KV Cache Quantization Substudy: Qwen2.5-1.5B Q4_K_M @ 2048/128 (n=3, mean ± SD)')
    fig.tight_layout()
    fig.savefig(out / 'kv_cache_comparison.png', dpi=300, bbox_inches='tight')
    plt.close(fig)

    # 6. Thermal stability across all 108 runs
    ordered = sorted(all_rows, key=lambda x: x['request_start_unix'])
    fig, ax = plt.subplots(figsize=(12, 4.2))
    xs = list(range(1, len(ordered) + 1))
    ax.plot(xs, [x['cpu_temp_mean_c'] for x in ordered], label='Request mean CPU temp (°C)', color='#2563eb', linewidth=1.3)
    ax.plot(xs, [x['cpu_temp_max_c'] for x in ordered], label='Request peak CPU temp (°C)', color='#dc2626', alpha=0.7, linewidth=1.0)
    ax.axhline(baseline['mean'], color='#16a34a', linestyle='--', linewidth=1.2, label=f"Idle baseline ({baseline['mean']:.2f} °C)")
    ax.axhline(baseline['mean'] + 2.0, color='#f59e0b', linestyle=':', linewidth=1.2, label=f"Gate ceiling ({baseline['mean']+2.0:.2f} °C)")
    ax.set_xlabel('Chronological validated run index (1–108)')
    ax.set_ylabel('CPU temperature (°C)')
    ax.set_title('Controlled Study Thermal Profile Across All 108 Runs (Strict 60s Gate + 120s Repeat Gap)')
    ax.grid(alpha=0.25)
    ax.legend(fontsize=8, ncol=2)
    fig.tight_layout()
    fig.savefig(out / 'thermal_stability_timeline.png', dpi=300, bbox_inches='tight')
    plt.close(fig)

    # Write SUMMARY.md
    summary_lines = [
        f"# Controlled Mac Study Summary: `{args.session}`",
        "",
        f"- **Planned tasks:** {len(expected_ids)} | **Validated tasks:** {len(valid_task_ids)} | **Invalid/Missing:** {len(issues)} / {len(missing)}",
        f"- **Idle baseline:** {baseline['mean']:.3f} °C (60s range {baseline['maximum']-baseline['minimum']:.3f} °C)",
        f"- **Thermal gates accepted:** {audit['thermal_gates_accepted_count']} / {len(all_rows)}",
        "",
        "## Main Matrix Aggregates (n=3, mean ± SD)",
        "",
        "| Model | Quant | In | Out | Prefill (tok/s) | Decode (tok/s) | Wall (s) | Peak RSS (MiB) | Energy (J) |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for a in aggregates:
        summary_lines.append(
            f"| {a['model']} | {a['weight_quant']} | {a['input_tokens']} | {a['output_tokens']} | "
            f"{a['prefill_tokens_per_s_mean']:.2f} ± {a['prefill_tokens_per_s_sd']:.2f} | "
            f"{a['decode_tokens_per_s_mean']:.2f} ± {a['decode_tokens_per_s_sd']:.2f} | "
            f"{a['request_wall_s_mean']:.2f} ± {a['request_wall_s_sd']:.2f} | "
            f"{a['sampled_peak_rss_mib_mean']:.1f} ± {a['sampled_peak_rss_mib_sd']:.1f} | "
            f"{a['estimated_component_request_j_mean']:.1f} ± {a['estimated_component_request_j_sd']:.1f} |"
        )
    summary_lines.extend([
        "",
        "## KV Cache Substudy (Qwen2.5-1.5B Q4_K_M @ 2048/128, n=3)",
        f"- **F16 KV:** Decode {kv_summary['f16']['decode_tps_mean']:.2f} ± {kv_summary['f16']['decode_tps_sd']:.2f} tok/s | RSS {kv_summary['f16']['sampled_peak_rss_mean_mib']:.1f} ± {kv_summary['f16']['sampled_peak_rss_sd_mib']:.1f} MiB | Energy {kv_summary['f16']['energy_mean_j']:.1f} ± {kv_summary['f16']['energy_sd_j']:.1f} J",
        f"- **Q8_0 KV:** Decode {kv_summary['q8_0']['decode_tps_mean']:.2f} ± {kv_summary['q8_0']['decode_tps_sd']:.2f} tok/s | RSS {kv_summary['q8_0']['sampled_peak_rss_mean_mib']:.1f} ± {kv_summary['q8_0']['sampled_peak_rss_sd_mib']:.1f} MiB | Energy {kv_summary['q8_0']['energy_mean_j']:.1f} ± {kv_summary['q8_0']['energy_sd_j']:.1f} J",
        "",
        "## Monitoring Overhead Paired Substudy (Qwen2.5-0.5B Q4_K_M @ 256/128, 3 pairs)",
        f"- **RSS Off:** Wall {overhead_summary['rss_off_wall_mean_s']:.3f} ± {overhead_summary['rss_off_wall_sd_s']:.3f} s | Decode {overhead_summary['rss_off_decode_mean_tps']:.2f} tok/s",
        f"- **RSS On (1 Hz):** Wall {overhead_summary['rss_on_wall_mean_s']:.3f} ± {overhead_summary['rss_on_wall_sd_s']:.3f} s | Decode {overhead_summary['rss_on_decode_mean_tps']:.2f} tok/s",
    ])
    (out / 'SUMMARY.md').write_text('\n'.join(summary_lines) + '\n')
    print(json.dumps({
        'planned': len(expected_ids),
        'validated': len(valid_task_ids),
        'missing': missing,
        'invalid': issues,
        'output': str(out.relative_to(ROOT)),
    }, indent=2))
    if missing or issues:
        sys.exit(2)


if __name__ == '__main__':
    main()
