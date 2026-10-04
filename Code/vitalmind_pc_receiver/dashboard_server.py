"""VitalMind live acquisition dashboard. Demo mode uses only the standard library."""
import argparse
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
from pathlib import Path
import threading
import time


class LiveState:
    def __init__(self, demo=False):
        self.lock = threading.Lock()
        self.demo = demo
        self.session = None
        self.errors = []
        self.nodes = {name: {'packets': 0, 'gaps': 0, 'previous': None, 'last': None}
                      for name in ('audio', 'vitals')}
        self.traces = {name: deque(maxlen=1200) for name in ('left', 'right', 'red', 'ir', 'ecg')}
        self.temperatures = {}
        self.lead_off = None

    def _packet(self, node, number):
        state = self.nodes[node]
        previous = state['previous']
        if previous is not None and number > previous + 1:
            state['gaps'] += number - previous - 1
        state.update(previous=number, last=time.monotonic(), packets=state['packets'] + 1)

    def audio(self, number, first_us, rate, samples):
        with self.lock:
            self._packet('audio', number)
            # Visualization only: retain at most 32 preview samples per packet.
            step = max(1, math.ceil(len(samples) / 32))
            for i in range(0, len(samples), step):
                timestamp = (first_us + i * 1_000_000 / rate) / 1_000_000
                for channel, name in enumerate(('left', 'right')):
                    self.traces[name].append([timestamp, int(samples[i][channel])])

    def vitals(self, packet, ecg, ppg, temperature, valid, labels):
        with self.lock:
            self._packet('vitals', int(packet['packet_number']))
            self.lead_off = packet.get('lead_off')
            for samples, names, first, rate in (
                (ecg, ('ecg',), packet['first_sample_timestamp_us'], packet.get('ecg_sample_rate_hz', 500)),
                (ppg, ('red', 'ir'), packet.get('ppg_first_sample_timestamp_us'), packet.get('ppg_sample_rate_hz', 100)),
            ):
                if first is None or not len(samples):
                    continue
                for i, sample in enumerate(samples):
                    timestamp = (first + i * 1_000_000 / rate) / 1_000_000
                    for channel, name in enumerate(names):
                        value = sample if len(names) == 1 else sample[channel]
                        self.traces[name].append([timestamp, int(value)])
            if len(temperature):
                for i, label in enumerate(labels):
                    self.temperatures[label] = {
                        'value': int(temperature[0][i]) / 16 if valid[0][i] else None,
                        'timestamp': packet['ds18b20_sample_timestamp_us'] / 1_000_000,
                        'received': time.monotonic(),
                    }

    def snapshot(self):
        with self.lock:
            now = time.monotonic()
            return {
                'demo': self.demo, 'session': self.session, 'errors': list(self.errors),
                'nodes': {name: {'packets': v['packets'], 'gaps': v['gaps'],
                    'age_s': None if v['last'] is None else round(now - v['last'], 2)}
                    for name, v in self.nodes.items()},
                'traces': {name: list(values) for name, values in self.traces.items()},
                'temperatures': {name: {'value': v['value'], 'age_s': round(now - v['received'], 2)}
                                 for name, v in self.temperatures.items()},
                'lead_off': self.lead_off,
            }


def demo_worker(state, stop):
    number = 0
    while not stop.is_set():
        now = time.time()
        audio = [[int(50000 * math.sin((now + i / 1000) * 100)),
                  int(40000 * math.sin((now + i / 1000) * 130))] for i in range(100)]
        state.audio(number, int((now - .1) * 1e6), 1000, audio)
        ppg = [[int(100000 + 6000 * math.sin((now + i / 100) * 7)),
                int(120000 + 8000 * math.sin((now + i / 100) * 7))] for i in range(10)]
        packet = {'packet_number': number, 'first_sample_timestamp_us': int((now - .1) * 1e6),
                  'ppg_first_sample_timestamp_us': int((now - .1) * 1e6), 'ppg_sample_rate_hz': 100,
                  'ds18b20_sample_timestamp_us': int(now * 1e6), 'lead_off': None}
        state.vitals(packet, [], ppg, [[int(33.5 * 16), int(25 * 16)]], [[True, True]], ('skin', 'ambient'))
        number += 1
        stop.wait(.1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--demo', action='store_true')
    parser.add_argument('--audio-port')
    parser.add_argument('--vitals-port')
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=8000)
    parser.add_argument('--output', default='captures')
    args = parser.parse_args()
    if args.demo and (args.audio_port or args.vitals_port):
        parser.error('--demo cannot be combined with sensor ports')
    if not args.demo and not (args.audio_port or args.vitals_port):
        parser.error('select --demo or provide at least one sensor port')
    state, stop, threads = LiveState(args.demo), threading.Event(), []
    windows = None
    server = None
    if args.demo:
        threads.append(threading.Thread(target=demo_worker, args=(state, stop), daemon=True))
    else:
        import receive_vitalmind as receiver
        from datetime import datetime, timezone
        session = Path(args.output) / ('session_' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ'))
        (session / 'windows').mkdir(parents=True)
        state.session = str(session.resolve())
        windows = receiver.FiveSecondWindows(session, require_audio=bool(args.audio_port), require_vitals=bool(args.vitals_port))
        debug = receiver.TerminalDebug(False, 1)
        def run(name, worker, port):
            try:
                worker(port, session, windows, stop, debug, state)
            except Exception as error:
                with state.lock:
                    state.errors.append(f'{name}: {error}')
                stop.set()
        for name, worker, port in (('audio', receiver.audio_worker, args.audio_port),
                                    ('vitals', receiver.vitals_worker, args.vitals_port)):
            if port:
                threads.append(threading.Thread(target=run, args=(name, worker, port), daemon=True))

    page = Path(__file__).with_name('dashboard.html').read_bytes()
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == '/api/live':
                data, kind = json.dumps(state.snapshot(), allow_nan=False).encode(), 'application/json'
            elif self.path == '/':
                data, kind = page, 'text/html; charset=utf-8'
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header('Content-Type', kind)
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        def log_message(self, *args):
            pass
    try:
        server = ThreadingHTTPServer((args.host, args.port), Handler)
        for thread in threads:
            thread.start()
        print(f'VitalMind dashboard: http://{args.host}:{args.port} (demo={args.demo})', flush=True)
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        if server:
            server.server_close()
        for thread in threads:
            if thread.ident is not None:
                thread.join()
        if windows:
            windows.flush_all()


if __name__ == '__main__':
    main()
