#!/usr/bin/env python3
"""Stop only this test process group for 400 ms and verify input-clock recovery."""
import os
import signal
import subprocess
import time

process = subprocess.Popen(['dart', '--disable-dart-dev', '--packages=.dart_tool/package_config.json',
    'tools/audio_probe/check_worker.dart', '--forced-stall'],
    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True)
stalled = False
try:
    for line in process.stdout:
        print(line, end='', flush=True)
        if line.strip() == 'WADE_WORKER_STALL_READY':
            os.killpg(process.pid, signal.SIGSTOP)
            time.sleep(.4)
            os.killpg(process.pid, signal.SIGCONT)
            stalled = True
    code = process.wait()
    if code or not stalled:
        raise SystemExit(code or 'Test did not reach the controlled stall')
finally:
    if process.poll() is None:
        os.killpg(process.pid, signal.SIGCONT)
        os.killpg(process.pid, signal.SIGTERM)
        process.wait(timeout=10)
