#!/usr/bin/env python3
"""Sample one owned Linux app's process CPU/RSS and latest logged audio source."""
import argparse
import json
import math
import os
from pathlib import Path
import signal
import time


def monitor(pid, root, interval):
    status_path = Path(f'/proc/{pid}/status')
    stat_path = Path(f'/proc/{pid}/stat')
    log_path = root / 'profile-final.log'
    output = root / 'process.jsonl'
    if output.exists():
        raise FileExistsError(output)
    if not status_path.exists():
        raise ProcessLookupError(pid)
    running = True

    def stop(*_):
        nonlocal running
        running = False

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)
    ticks_per_second = os.sysconf('SC_CLK_TCK')
    position = 0
    partial = ''
    audio = {}
    previous = None
    identity = None
    with output.open('x', buffering=1) as stream:
        print(f'Monitoring PID {pid} into {output}', flush=True)
        while running:
            try:
                status = status_path.read_text()
                stat = stat_path.read_text().rsplit(')', 1)[1].split()
            except FileNotFoundError:
                break
            # Refuse a recycled PID. stat[0] is field 3 (state).
            identity = identity or stat[19]
            if stat[19] != identity:
                raise RuntimeError('Monitored PID was recycled')
            now = time.monotonic()
            cpu = (int(stat[11]) + int(stat[12])) / ticks_per_second
            fields = {line.split(':', 1)[0]: line.split(':', 1)[1].strip()
                      for line in status.splitlines() if ':' in line}
            if 'VmRSS' not in fields:
                break
            if log_path.exists():
                with log_path.open() as log:
                    log.seek(position)
                    text = partial + log.read()
                    position = log.tell()
                *lines, partial = text.split('\n')
                for line in lines:
                    if 'WADE_AUDIO ' in line:
                        audio = json.loads(line.split('WADE_AUDIO ', 1)[1])
            row = {'pid': pid, 'monotonic_s': now,
                   'rss_kib': int(fields['VmRSS'].split()[0]),
                   'hwm_kib': int(fields['VmHWM'].split()[0]),
                   'threads': int(fields['Threads']),
                   'cpu_seconds': cpu,
                   'cpu_percent': None if previous is None else
                       100 * (cpu - previous[1]) / (now - previous[0]),
                   'source': audio.get('source'), 'frames': audio.get('frames'),
                   'epoch': audio.get('epoch'), 'report_micros': audio.get('micros')}
            stream.write(json.dumps(row) + '\n')
            previous = now, cpu
            time.sleep(interval)
    print('Process monitoring finished', flush=True)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('pid', type=int)
    p.add_argument('output', type=Path)
    p.add_argument('--interval', type=float, default=1)
    a = p.parse_args()
    if not math.isfinite(a.interval) or not .1 <= a.interval <= 10:
        p.error('interval must be 0.1–10 seconds')
    monitor(a.pid, a.output, a.interval)
