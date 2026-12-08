#!/usr/bin/env python3
"""Run a dedicated cooled demonstration benchmark suite with strict thermal cooling waiting.

Preserves complete telemetry, exact prompt token matching, live streaming SSE,
per-second RSS memory, macmon CPU/GPU/ANE power and CPU temperature.
Every run is preceded by thermal cooling to ensure the laptop cools down
to baseline before inference begins.
"""
import collections
import datetime as dt
import json
import os
from pathlib import Path
import signal
import statistics
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
COMMIT = '79967ec596c0dacfd2251b085a57e79df292b1cc'
RUNTIME_DIR = Path.home() / '.cache/effai/runtime' / f'llama.cpp-{COMMIT}'
BIN_DIR = RUNTIME_DIR / 'build-cpu/bin'
SERVER_BIN = BIN_DIR / 'llama-server'
MODEL_DIR = Path.home() / '.cache/effai/models'
CORPUS_PATH = ROOT / 'prompts/corpus-v1.txt'

MODELS = {
    'qwen05_q4': {
        'checkpoint': 'Qwen2.5-0.5B-Instruct',
        'quant': 'Q4_K_M',
        'file': 'qwen2.5-0.5b-instruct-q4_k_m.gguf'
    },
    'qwen05_q8': {
        'checkpoint': 'Qwen2.5-0.5B-Instruct',
        'quant': 'Q8_0',
        'file': 'qwen2.5-0.5b-instruct-q8_0.gguf'
    },
    'qwen15_q4': {
        'checkpoint': 'Qwen2.5-1.5B-Instruct',
        'quant': 'Q4_K_M',
        'file': 'qwen2.5-1.5b-instruct-q4_k_m.gguf'
    },
    'qwen15_q8': {
        'checkpoint': 'Qwen2.5-1.5B-Instruct',
        'quant': 'Q8_0',
        'file': 'qwen2.5-1.5b-instruct-q8_0.gguf'
    }
}

PORT = 8088
BASE_URL = f'http://127.0.0.1:{PORT}'

def utc():
    return dt.datetime.now(dt.timezone.utc).isoformat()

def log(msg):
    print(f"[{utc()}] {msg}", flush=True)

class SensorLogger:
    """Continuously logs macmon pipe JSON samples to file and in-memory window."""
    def __init__(self, log_path):
        self.log_path = Path(log_path)
        self.samples = collections.deque(maxlen=3600)
        self.lock = threading.Lock()
        self.proc = None
        self.stop_event = threading.Event()
        self.thread = None

    def start(self):
        cmd = ['/opt/homebrew/bin/macmon', 'pipe', '--soc-info', '--interval', '1000']
        self.proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            bufsize=1
        )
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        with open(self.log_path, 'a', buffering=1) as f:
            for line in self.proc.stdout:
                if self.stop_event.is_set():
                    break
                line = line.strip()
                if not line:
                    continue
                try:
                    data = json.loads(line)
                    data['logged_unix'] = time.time()
                    data['logged_monotonic'] = time.monotonic()
                    f.write(json.dumps(data) + '\n')
                    with self.lock:
                        self.samples.append(data)
                except Exception:
                    continue

    def stop(self):
        self.stop_event.set()
        if self.proc:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
            self.proc = None

    def latest(self):
        with self.lock:
            return self.samples[-1] if self.samples else None

    def window(self, seconds=30):
        now = time.monotonic()
        with self.lock:
            return [s for s in self.samples if now - s['logged_monotonic'] <= seconds]

def sample_rss_loop(pid, stop_event, output_path):
    with open(output_path, 'w', buffering=1) as f:
        while not stop_event.is_set():
            res = subprocess.run(['/bin/ps', '-o', 'rss=,%cpu=', '-p', str(pid)], text=True, capture_output=True)
            parts = res.stdout.split()
            if len(parts) == 2:
                f.write(json.dumps({
                    'unix': time.time(),
                    'rss_kib': int(parts[0]),
                    'cpu_pct': float(parts[1])
                }) + '\n')
            stop_event.wait(1.0)

def wait_for_cooling(sensor, target_max_temp=42.0, min_cooldown_seconds=20, timeout_seconds=600):
    """Wait until CPU temperature drops below target_max_temp and low CPU activity."""
    t0 = time.monotonic()
    log(f"Thermal cooldown gate activated: target CPU temp <= {target_max_temp:.1f}°C, min wait {min_cooldown_seconds}s")
    history = []
    while time.monotonic() - t0 < timeout_seconds:
        elapsed = time.monotonic() - t0
        latest = sensor.latest()
        if latest and latest.get('temp', {}).get('cpu_temp_avg') is not None:
            cur_temp = latest['temp']['cpu_temp_avg']
            cur_power = latest.get('cpu_power', 0.0)
            cur_cpu_active = latest.get('cpu_active_ratio', 0.0)
            history.append({
                'elapsed_seconds': round(elapsed, 2),
                'cpu_temp_c': round(cur_temp, 2),
                'cpu_power_w': round(cur_power, 2),
                'cpu_active_ratio': round(cur_cpu_active, 4)
            })
            log(f"  [COOLING] Elapsed: {elapsed:.1f}s | CPU Temp: {cur_temp:.1f}°C (target: <={target_max_temp:.1f}°C) | CPU Power: {cur_power:.2f}W")
            if elapsed >= min_cooldown_seconds and cur_temp <= target_max_temp and cur_cpu_active <= 0.25:
                log(f"Thermal cooldown condition satisfied: {cur_temp:.1f}°C at {elapsed:.1f}s")
                return {
                    'cooling_satisfied': True,
                    'wait_seconds': elapsed,
                    'final_cpu_temp_c': cur_temp,
                    'history': history
                }
        time.sleep(2.0)
    log(f"WARNING: Cooldown wait reached timeout ({timeout_seconds}s). Proceeding with current temperature.")
    return {
        'cooling_satisfied': False,
        'wait_seconds': time.monotonic() - t0,
        'final_cpu_temp_c': sensor.latest().get('temp', {}).get('cpu_temp_avg') if sensor.latest() else None,
        'history': history
    }

def launch_server(model_path):
    cmd = [
        str(SERVER_BIN),
        '-m', str(model_path),
        '-c', '3072',
        '-t', '4',
        '-tb', '4',
        '-b', '512',
        '-ub', '128',
        '-ngl', '0',
        '-np', '1',
        '-fa', 'on',
        '-ctk', 'f16',
        '-ctv', 'f16',
        '--host', '127.0.0.1',
        '--port', str(PORT),
        '--no-webui'
    ]
    env = dict(os.environ, VECLIB_MAXIMUM_THREADS='4', OMP_NUM_THREADS='4')
    t0 = time.monotonic()
    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)
    
    # Wait for /health
    ready = False
    for _ in range(300):
        if proc.poll() is not None:
            raise RuntimeError("llama-server exited prematurely during startup")
        try:
            req = urllib.request.Request(f"{BASE_URL}/health")
            with urllib.request.urlopen(req, timeout=1) as resp:
                if resp.status == 200:
                    ready = True
                    break
        except Exception:
            time.sleep(0.1)
            
    if not ready:
        proc.terminate()
        raise RuntimeError("llama-server timed out waiting for /health")
    
    startup_duration = time.monotonic() - t0
    log(f"llama-server ready on port {PORT} in {startup_duration:.2f}s (PID: {proc.pid})")
    return proc, startup_duration

def stop_server(proc):
    if proc and proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        log(f"llama-server terminated cleanly (PID: {proc.pid})")

def build_exact_prompt(n_tokens, corpus_path):
    corpus = corpus_path.read_text()
    body = 'Explain and summarize the following technical passage in detail. Continue until the requested generation limit.\n' + corpus * 20
    
    # Apply chat template
    req_body = json.dumps({
        'messages': [
            {'role': 'system', 'content': 'You are a helpful assistant.'},
            {'role': 'user', 'content': body}
        ]
    }).encode()
    req = urllib.request.Request(f"{BASE_URL}/apply-template", req_body, {'Content-Type': 'application/json'})
    with urllib.request.urlopen(req) as resp:
        formatted = json.load(resp)['prompt']
        
    # Tokenize
    req_tok = json.dumps({'content': formatted, 'add_special': True, 'parse_special': True}).encode()
    req = urllib.request.Request(f"{BASE_URL}/tokenize", req_tok, {'Content-Type': 'application/json'})
    with urllib.request.urlopen(req) as resp:
        tokens = json.load(resp)['tokens']
        
    # Preserve terminal assistant suffix
    ending = '<|im_end|>\n<|im_start|>assistant\n'
    req_suf = json.dumps({'content': ending, 'add_special': False, 'parse_special': True}).encode()
    req = urllib.request.Request(f"{BASE_URL}/tokenize", req_suf, {'Content-Type': 'application/json'})
    with urllib.request.urlopen(req) as resp:
        suffix = json.load(resp)['tokens']
        
    assert tokens[-len(suffix):] == suffix, "Suffix token mismatch"
    exact_tokens = tokens[:n_tokens - len(suffix)] + suffix
    assert len(exact_tokens) == n_tokens, f"Expected {n_tokens} tokens, got {len(exact_tokens)}"
    
    # Detokenize and verify exact roundtrip
    req_detok = json.dumps({'tokens': exact_tokens}).encode()
    req = urllib.request.Request(f"{BASE_URL}/detokenize", req_detok, {'Content-Type': 'application/json'})
    with urllib.request.urlopen(req) as resp:
        text = json.load(resp)['content']
        
    req_check = json.dumps({'content': text, 'add_special': True, 'parse_special': True}).encode()
    req = urllib.request.Request(f"{BASE_URL}/tokenize", req_check, {'Content-Type': 'application/json'})
    with urllib.request.urlopen(req) as resp:
        check_tokens = json.load(resp)['tokens']
        
    if check_tokens != exact_tokens:
        raise RuntimeError("Prompt token detokenize/tokenize roundtrip mismatch")
        
    return {
        'n_tokens': n_tokens,
        'tokens': exact_tokens,
        'text': text
    }

def stream_request(tokens, n_predict, stream_log_path):
    req_payload = {
        'prompt': tokens,
        'n_predict': n_predict,
        'temperature': 0,
        'seed': 113,
        'ignore_eos': True,
        'cache_prompt': False,
        'stream': True,
        'return_tokens': True,
        'timings_per_token': False
    }
    
    req = urllib.request.Request(
        f"{BASE_URL}/completion",
        json.dumps(req_payload).encode(),
        {'Content-Type': 'application/json'}
    )
    
    t0 = time.monotonic()
    start_unix = time.time()
    events = []
    final_event = None
    first_token_arrival = None
    arrival_times = []
    
    with urllib.request.urlopen(req, timeout=1800) as response, open(stream_log_path, 'w', buffering=1) as f_stream:
        for line in response:
            rec_mono = time.monotonic()
            rec_unix = time.time()
            if not line.startswith(b'data: '):
                continue
            ev = json.loads(line[6:])
            ev_record = {
                'elapsed_seconds': rec_mono - t0,
                'unix': rec_unix,
                'event': ev
            }
            f_stream.write(json.dumps(ev_record) + '\n')
            events.append(ev_record)
            if ev.get('stop'):
                final_event = ev
            else:
                tok_count = len(ev.get('tokens', []))
                if tok_count > 0:
                    if first_token_arrival is None:
                        first_token_arrival = rec_mono - t0
                    arrival_times.extend([rec_mono - t0] * tok_count)
                    
    wall_duration = time.monotonic() - t0
    end_unix = time.time()
    
    if final_event is None:
        raise RuntimeError("SSE stream closed without final event")
        
    itls = [b - a for a, b in zip(arrival_times, arrival_times[1:])]
    
    return {
        'request_start_unix': start_unix,
        'request_end_unix': end_unix,
        'request_wall_seconds': wall_duration,
        'ttft_seconds': first_token_arrival,
        'itl_mean_seconds': statistics.mean(itls) if itls else None,
        'itl_median_seconds': statistics.median(itls) if itls else None,
        'stream_token_count': len(arrival_times),
        'final': final_event
    }

def integrate_component_energy(sensor_samples, start_unix, end_unix):
    """Integrates macmon CPU+GPU+ANE power (Watts) across the request interval."""
    # Find samples inside or bracketed by the window
    bracketed = [s for s in sensor_samples if start_unix - 1.5 <= s['logged_unix'] <= end_unix + 1.5]
    if len(bracketed) < 2:
        return None
    bracketed.sort(key=lambda s: s['logged_unix'])
    total_joules = 0.0
    for s1, s2 in zip(bracketed, bracketed[1:]):
        dt_s = s2['logged_unix'] - s1['logged_unix']
        if dt_s <= 0 or dt_s > 3.0:
            continue
        p1 = (s1.get('cpu_power', 0.0) + s1.get('gpu_power', 0.0) + s1.get('ane_power', 0.0))
        p2 = (s2.get('cpu_power', 0.0) + s2.get('gpu_power', 0.0) + s2.get('ane_power', 0.0))
        total_joules += 0.5 * (p1 + p2) * dt_s
    return total_joules

def main():
    session_id = 'mac-cooled-demo-20261113'
    session_dir = ROOT / 'results' / session_id
    session_dir.mkdir(parents=True, exist_ok=True)
    
    log(f"================================================================")
    log(f"STARTING COOLED DEMONSTRATION BENCHMARK SUITE")
    log(f"Session: {session_id}")
    log(f"Session directory: {session_dir}")
    log(f"================================================================")
    
    # Start macmon sensor
    sensor_log = session_dir / 'sensors.jsonl'
    sensor = SensorLogger(sensor_log)
    sensor.start()
    time.sleep(3) # Allow macmon to produce first samples
    
    # 1. Establish measured idle baseline
    log("Measuring idle baseline for 20 seconds...")
    idle_samples = []
    t_idle_start = time.monotonic()
    while time.monotonic() - t_idle_start < 20:
        latest = sensor.latest()
        if latest and latest.get('temp', {}).get('cpu_temp_avg') is not None:
            idle_samples.append(latest)
        time.sleep(1.0)
        
    idle_temps = [s['temp']['cpu_temp_avg'] for s in idle_samples]
    idle_powers = [s.get('cpu_power', 0.0) for s in idle_samples]
    baseline_record = {
        'measured_at': utc(),
        'sample_count': len(idle_samples),
        'idle_cpu_temp_mean_c': statistics.mean(idle_temps),
        'idle_cpu_temp_min_c': min(idle_temps),
        'idle_cpu_temp_max_c': max(idle_temps),
        'idle_cpu_power_mean_w': statistics.mean(idle_powers)
    }
    with open(session_dir / 'idle-baseline.json', 'w') as f:
        json.dump(baseline_record, f, indent=2)
    log(f"Idle baseline established: Mean CPU Temp = {baseline_record['idle_cpu_temp_mean_c']:.2f}°C (Min: {baseline_record['idle_cpu_temp_min_c']:.2f}°C, Max: {baseline_record['idle_cpu_temp_max_c']:.2f}°C), Mean Power = {baseline_record['idle_cpu_power_mean_w']:.2f}W")
    
    # Define the 4 target demonstration configurations
    configs = [
        {
            'run_id': 'cooled-demo-qwen05_q4-i1024-o128',
            'model_id': 'qwen05_q4',
            'input_tokens': 1024,
            'output_tokens': 128,
            'desc': 'Interactive baseline: Qwen2.5-0.5B Q4_K_M (1024 in / 128 out)'
        },
        {
            'run_id': 'cooled-demo-qwen05_q8-i1024-o128',
            'model_id': 'qwen05_q8',
            'input_tokens': 1024,
            'output_tokens': 128,
            'desc': 'Quantization comparison: Qwen2.5-0.5B Q8_0 (1024 in / 128 out)'
        },
        {
            'run_id': 'cooled-demo-qwen15_q4-i1024-o128',
            'model_id': 'qwen15_q4',
            'input_tokens': 1024,
            'output_tokens': 128,
            'desc': 'Model scale comparison: Qwen2.5-1.5B Q4_K_M (1024 in / 128 out)'
        },
        {
            'run_id': 'cooled-demo-qwen15_q8-i2048-o512',
            'model_id': 'qwen15_q8',
            'input_tokens': 2048,
            'output_tokens': 512,
            'desc': 'Heavy workload condition: Qwen2.5-1.5B Q8_0 (2048 in / 512 out)'
        }
    ]
    
    results = []
    
    try:
        for idx, cfg in enumerate(configs, 1):
            run_dir = session_dir / 'runs' / cfg['run_id']
            run_dir.mkdir(parents=True, exist_ok=True)
            log(f"\n--- [RUN {idx}/{len(configs)}] {cfg['desc']} ---")
            
            # Step A: Thermal Cooldown Gate before launching workload
            # Target is idle baseline + 3.0°C or 42.0°C, whichever is higher
            target_cooling_temp = max(42.0, baseline_record['idle_cpu_temp_mean_c'] + 3.0)
            cooldown_res = wait_for_cooling(sensor, target_max_temp=target_cooling_temp, min_cooldown_seconds=15)
            with open(run_dir / 'cooldown.json', 'w') as f:
                json.dump(cooldown_res, f, indent=2)
                
            # Step B: Launch llama-server
            model_info = MODELS[cfg['model_id']]
            model_file = MODEL_DIR / model_info['file']
            log(f"Launching llama-server for {cfg['model_id']} ({model_file.name})...")
            proc, startup_duration = launch_server(model_file)
            server_pid = proc.pid
            
            try:
                # Step C: Generate exact prompt with verification
                log(f"Tokenizing and verifying prompt for {cfg['input_tokens']} tokens...")
                prompt_data = build_exact_prompt(cfg['input_tokens'], CORPUS_PATH)
                with open(run_dir / 'prompt.json', 'w') as f:
                    json.dump(prompt_data, f, indent=2)
                    
                # Step D: Warmup run (small prompt evaluation)
                log("Running warmup request...")
                warmup_stream = stream_request(prompt_data['tokens'][:128], 16, run_dir / 'warmup-stream.jsonl')
                log(f"Warmup completed. TTFT={warmup_stream['ttft_seconds']:.3f}s")
                
                # Cooldown after warmup
                log("Brief post-warmup cooling wait...")
                wait_for_cooling(sensor, target_max_temp=target_cooling_temp, min_cooldown_seconds=10)
                
                # Step E: Start RSS memory monitoring
                rss_stop = threading.Event()
                rss_thread = threading.Thread(
                    target=sample_rss_loop,
                    args=(server_pid, rss_stop, run_dir / 'memory.jsonl'),
                    daemon=True
                )
                rss_thread.start()
                
                # Step F: Measured timed request
                log(f"Firing measured request: {cfg['input_tokens']} prompt tokens -> {cfg['output_tokens']} tokens to predict...")
                stream_res = stream_request(prompt_data['tokens'], cfg['output_tokens'], run_dir / 'stream.jsonl')
                
                rss_stop.set()
                rss_thread.join(timeout=3)
                
                # Step G: Process and verify results
                final = stream_res['final']
                timings = final['timings']
                tokens_eval = final['tokens_evaluated']
                tokens_pred = final['tokens_predicted']
                stop_type = final.get('stop_type')
                truncated = final.get('truncated', False)
                cache_n = timings.get('cache_n', 0)
                
                log(f"Request complete in {stream_res['request_wall_seconds']:.2f}s:")
                log(f"  - Tokens Evaluated (Prefill): {tokens_eval} tokens in {timings['prompt_ms']/1000:.2f}s ({timings['prompt_per_second']:.2f} tok/s)")
                log(f"  - Tokens Predicted (Decode):  {tokens_pred} tokens in {timings['predicted_ms']/1000:.2f}s ({timings['predicted_per_second']:.2f} tok/s)")
                log(f"  - Time to First Token (TTFT): {stream_res['ttft_seconds']:.3f}s")
                log(f"  - Stop Reason: {stop_type} | Prompt Cache Reuse: {cache_n} | Truncated: {truncated}")
                
                # Assert data integrity
                assert tokens_eval == cfg['input_tokens'], f"Prompt token mismatch: expected {cfg['input_tokens']}, got {tokens_eval}"
                assert tokens_pred == cfg['output_tokens'], f"Output token mismatch: expected {cfg['output_tokens']}, got {tokens_pred}"
                assert stop_type == 'limit', f"Expected stop_type 'limit', got '{stop_type}'"
                assert cache_n == 0, f"Expected 0 prompt cache reuse, got {cache_n}"
                assert not truncated, "Context was unexpectedly truncated"
                
                # Compute RSS and power
                mem_samples = []
                if (run_dir / 'memory.jsonl').exists():
                    for line in (run_dir / 'memory.jsonl').read_text().splitlines():
                        if line.strip():
                            mem_samples.append(json.loads(line)['rss_kib'])
                peak_rss_mib = (max(mem_samples) / 1024.0) if mem_samples else None
                
                # Join macmon samples during request
                req_start_u = stream_res['request_start_unix']
                req_end_u = stream_res['request_end_unix']
                req_sensors = [s for s in sensor.samples if req_start_u - 1.0 <= s['logged_unix'] <= req_end_u + 1.0]
                cpu_temps = [s['temp']['cpu_temp_avg'] for s in req_sensors if s.get('temp', {}).get('cpu_temp_avg') is not None]
                
                est_joules = integrate_component_energy(sensor.samples, req_start_u, req_end_u)
                
                run_record = {
                    'schema_version': 1,
                    'run_id': cfg['run_id'],
                    'model_id': cfg['model_id'],
                    'checkpoint': model_info['checkpoint'],
                    'weight_quant': model_info['quant'],
                    'input_tokens': cfg['input_tokens'],
                    'output_tokens': cfg['output_tokens'],
                    'status': 'ok',
                    'startup_ready_seconds': startup_duration,
                    'ttft_seconds': stream_res['ttft_seconds'],
                    'itl_mean_seconds': stream_res['itl_mean_seconds'],
                    'prefill_tokens_per_s': timings['prompt_per_second'],
                    'decode_tokens_per_s': timings['predicted_per_second'],
                    'request_wall_seconds': stream_res['request_wall_seconds'],
                    'sampled_peak_rss_mib': peak_rss_mib,
                    'cpu_temp_min_c': min(cpu_temps) if cpu_temps else None,
                    'cpu_temp_max_c': max(cpu_temps) if cpu_temps else None,
                    'cpu_temp_mean_c': statistics.mean(cpu_temps) if cpu_temps else None,
                    'estimated_component_request_j': est_joules,
                    'stop_type': stop_type,
                    'prompt_cache_n': cache_n,
                    'truncated': truncated,
                    'cooldown_wait_seconds': cooldown_res['wait_seconds'],
                    'pre_run_cpu_temp_c': cooldown_res['final_cpu_temp_c']
                }
                
                with open(run_dir / 'result.json', 'w') as f:
                    json.dump(run_record, f, indent=2)
                results.append(run_record)
                log(f"Run {cfg['run_id']} passed validation! Peak RSS: {peak_rss_mib:.1f} MiB | Request Energy: {est_joules if est_joules else 0:.1f} J | Max Temp: {run_record['cpu_temp_max_c']:.1f}°C")
                
            finally:
                stop_server(proc)
                
        # Save summary
        with open(session_dir / 'summary.json', 'w') as f:
            json.dump({
                'session_id': session_id,
                'completed_at': utc(),
                'idle_baseline': baseline_record,
                'runs': results
            }, f, indent=2)
            
        log("\n================================================================")
        log(f"COOLED DEMONSTRATION SUITE COMPLETED SUCCESSFULLY: {len(results)}/4 VALIDATED")
        log(f"Summary written to {session_dir / 'summary.json'}")
        log("================================================================")
        
    finally:
        sensor.stop()

if __name__ == '__main__':
    main()
