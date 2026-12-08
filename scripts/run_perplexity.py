#!/usr/bin/env python3
"""Run WikiText-2 perplexity across all 4 pinned Qwen2.5 models on CPU."""
import json
import os
import re
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COMMIT = '79967ec596c0dacfd2251b085a57e79df292b1cc'
BIN = Path.home() / '.cache/effai/runtime' / f'llama.cpp-{COMMIT}' / 'build-cpu/bin/llama-perplexity'
MODEL_DIR = Path.home() / '.cache/effai/models'
CORPUS = Path.home() / '.cache/effai/corpora/wikitext-2/wiki.test.raw'
OUT = ROOT / 'results/mac-20261206-perplexity-v1'
OUT.mkdir(parents=True, exist_ok=True)

CHUNKS = 100
CTX = 512

models = json.loads((ROOT / 'configs/models.json').read_text())
env = dict(os.environ, VECLIB_MAXIMUM_THREADS='4', OMP_NUM_THREADS='4')
results = []

for m in models:
    log_path = OUT / f"{m['id']}.txt"
    if log_path.exists() and 'Final estimate: PPL =' in log_path.read_text():
        text = log_path.read_text()
        elapsed = None
    else:
        cmd = [
            str(BIN),
            '-m', str(MODEL_DIR / m['filename']),
            '-f', str(CORPUS),
            '-c', str(CTX),
            '-b', '512',
            '-ub', '128',
            '-t', '4',
            '-tb', '4',
            '-ngl', '0',
            '-fa', 'on',
            '-ctk', 'f16',
            '-ctv', 'f16',
            '--chunks', str(CHUNKS),
        ]
        t0 = time.monotonic()
        proc = subprocess.run(cmd, env=env, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=True)
        elapsed = time.monotonic() - t0
        text = proc.stdout
        log_path.write_text(text)

    match = re.search(r'Final estimate:\s*PPL\s*=\s*([0-9.]+)\s*\+/-\s*([0-9.]+)', text)
    if not match:
        raise RuntimeError(f"Could not parse PPL from {log_path}")
    ppl = float(match.group(1))
    ppl_err = float(match.group(2))
    results.append({
        'model_id': m['id'],
        'checkpoint': m['checkpoint'],
        'quant': 'Q4_K_M' if 'q4_k_m' in m['filename'].lower() else 'Q8_0',
        'chunks': CHUNKS,
        'ctx_size': CTX,
        'tokens_evaluated': CHUNKS * CTX,
        'ppl': ppl,
        'ppl_err': ppl_err,
        'elapsed_seconds': elapsed,
        'log_file': str(log_path.relative_to(ROOT)),
    })

(OUT / 'perplexity_summary.json').write_text(json.dumps(results, indent=2) + '\n')
print(json.dumps(results, indent=2))
