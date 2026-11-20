"""Opt-in bounded bridge from finalized dashboard windows to the deployed runner.

Default is adapter-only. --infer explicitly enables local model calls. Run with
the project virtual environment and --project-root /mnt/ssd/vitalmind on Jetson.
"""
import argparse
import fcntl
import ipaddress
import json
import math
from pathlib import Path
import signal
import subprocess
import sys
import threading
import time
from urllib.request import ProxyHandler, build_opener

from review_scheduler import ReviewScheduler


def choose_window(data, now_us, max_age_s, allow_incomplete=False):
    """Incomplete refers to missing modalities, never an unfinished interval."""
    if data.get('demo') or data.get('errors'):
        return None
    candidates = []
    for window in data.get('review_windows', []):
        end = window.get('window_end_unix_us')
        if (window.get('complete') is not True or not window.get('session_id')
                or not window.get('window_id') or isinstance(end, bool)
                or not isinstance(end, int)):
            continue
        age = (now_us - end) / 1e6
        if not 0 <= age < max_age_s:
            continue
        if not allow_incomplete and window.get('model_review_eligible') is not True:
            continue
        candidates.append(window)
    return max(candidates, key=lambda w: w['window_end_unix_us'], default=None)


def write_atomic(path, value):
    temp = path.with_suffix(path.suffix + '.tmp')
    temp.write_text(json.dumps(value, indent=2, allow_nan=False) + '\n')
    temp.replace(path)


class Runner:
    def __init__(self, root, stop, infer=False, allow_incomplete=False):
        self.root, self.stop = root, stop
        self.infer, self.allow_incomplete = infer, allow_incomplete

    def __call__(self, window):
        # Only one callback writes these bounded scratch files. The deployed
        # one-window runner makes unique evidence/provenance directories itself.
        snapshot = self.root / 'runtime/scheduled_window.json'
        write_atomic(snapshot, dict(demo=False, errors=[], review_windows=[window]))
        command = [sys.executable, '-B', str(self.root / 'review_live_window.py'),
                   '--snapshot', str(snapshot)]
        if self.infer:
            command.append('--infer')
        if self.allow_incomplete:
            command.append('--allow-incomplete')
        with (self.root / 'runtime/scheduled_runner.log').open('w') as log:
            process = subprocess.Popen(command, cwd=self.root, stdout=log,
                                       stderr=subprocess.STDOUT, start_new_session=True)
            deadline = time.monotonic() + 210
            while process.poll() is None:
                if self.stop.wait(.2) or time.monotonic() >= deadline:
                    # Kill the process group, including any model-runner child.
                    import os
                    os.killpg(process.pid, signal.SIGTERM)
                    try:
                        process.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        os.killpg(process.pid, signal.SIGKILL)
                        process.wait()
                    raise RuntimeError('Review cancelled or timed out; inspect runner log')
        if process.returncode:
            raise RuntimeError('Review held/failed, exit ' + str(process.returncode))
        return dict(window_id=window['window_id'], infer_requested=self.infer,
                    result_path=str(self.root / 'evidence/latest_review.json'))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project-root', required=True, type=Path)
    parser.add_argument('--infer', action='store_true')
    parser.add_argument('--allow-incomplete', action='store_true')
    parser.add_argument('--max-age-s', type=float, default=15)
    parser.add_argument('--duration-s', type=float, default=60)
    parser.add_argument('--max-jobs', type=int, default=0,
                        help='Stop after this many submitted jobs; 0 uses duration only')
    args = parser.parse_args()
    if any(not math.isfinite(v) or v <= 0 for v in (args.max_age_s, args.duration_s)):
        parser.error('Age and duration must be finite and positive')
    if args.max_jobs < 0:
        parser.error('max-jobs must be nonnegative')
    root = args.project_root.resolve()
    if not (root / 'review_live_window.py').is_file():
        parser.error('Expected recovered review_live_window.py in project root')
    (root / 'runtime').mkdir(exist_ok=True)
    lock = (root / 'runtime/continuous_review.lock').open('w')
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        parser.error('Another continuous review bridge is running')
    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    worker = ReviewScheduler(Runner(root, stop, args.infer, args.allow_incomplete),
                             max_age_s=args.max_age_s)
    opener = build_opener(ProxyHandler({}))
    deadline, previous, error = time.monotonic() + args.duration_s, None, None
    status_path = root / 'runtime/continuous_review_status.json'
    try:
        while not stop.is_set() and time.monotonic() < deadline:
            metrics = worker.snapshot()
            if args.max_jobs and sum(metrics[k] for k in ('completed', 'failed', 'expired')) >= args.max_jobs:
                break
            try:
                host = ipaddress.IPv4Address((root / 'runtime/dashboard_host.txt').read_text().strip())
                if host.is_unspecified or not (host.is_private or host.is_loopback):
                    raise ValueError('Dashboard address must be local')
                with opener.open('http://' + str(host) + ':8000/api/live', timeout=5) as response:
                    payload = response.read(1024 * 1024 + 1)
                if len(payload) > 1024 * 1024:
                    raise ValueError('Dashboard response exceeded 1 MiB')
                data = json.loads(payload)
                if data.get('errors'):
                    raise ValueError('Acquisition faults: ' + str(data['errors']))
                now_us = time.time_ns() // 1000
                window = choose_window(data, now_us, args.max_age_s, args.allow_incomplete)
                if window:
                    identity = (window['session_id'], window['window_id'])
                    if identity != previous and (not args.max_jobs or metrics['submitted'] < args.max_jobs):
                        worker.submit(window, (now_us - window['window_end_unix_us']) / 1e6)
                        previous = identity
                error = None
            except (OSError, ValueError, KeyError, TypeError) as caught:
                error = str(caught)
            write_atomic(status_path, dict(state='running', inference_enabled=args.infer,
                         updated_unix_s=time.time(), poll_error=error, **worker.snapshot()))
            stop.wait(.5)
    finally:
        stop.set()
        stopped = worker.close(timeout=5)
        write_atomic(status_path, dict(state='stopped' if stopped else 'stopping',
                     inference_enabled=args.infer, updated_unix_s=time.time(),
                     poll_error=error, **worker.snapshot()))


if __name__ == '__main__':
    main()
