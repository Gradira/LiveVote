"""
Live load monitor for the streaming machine (e.g. during `livevote-admin stress on`). Stdlib only.

    .venv/bin/python monitor.py      one line every 10 s, Ctrl+C to stop
    .venv/bin/python monitor.py 5    every 5 s

Columns: time, stress stage (from the page override), CPU of the whole machine (100% = all cores), of Chromium
(page rendering) and of ffmpeg (video encoding, in % of one core), encoder fps and speed during the last interval
(speed must stay ~1.00x for a clean stream), SoC temperature, memory in use, and the Pi's throttling flags
(vcgencmd; "ok" = never throttled).
"""
import os
import subprocess
import sys
import time
from pathlib import Path

import config

PROGRESS = Path('/dev/shm/livevote-ffmpeg-progress')
TICK = os.sysconf('SC_CLK_TCK')


def cpu_total():
    fields = [int(x) for x in Path('/proc/stat').read_text().split('\n', 1)[0].split()[1:]]
    idle = fields[3] + fields[4]
    return sum(fields), idle


def process_times():
    """{pid: (program, ticks)} for Chromium and ffmpeg processes."""
    out = {}
    for pid in os.listdir('/proc'):
        if not pid.isdigit():
            continue
        try:
            stat = Path(f'/proc/{pid}/stat').read_text()
        except OSError:
            continue
        name = stat[stat.index('(') + 1:stat.rindex(')')].lower()
        rest = stat[stat.rindex(')') + 2:].split()
        ticks = int(rest[11]) + int(rest[12])  # utime + stime
        if 'chrom' in name:
            out[pid] = ('chromium', ticks)
        elif name == 'ffmpeg':
            out[pid] = ('ffmpeg', ticks)
    return out


def cpu_per_program(before: dict, after: dict, seconds: float) -> dict:
    """% of one core per program, counting only processes alive in both samples (a restart can't go negative)."""
    used = {'chromium': 0, 'ffmpeg': 0}
    for pid, (program, ticks) in after.items():
        if pid in before:
            used[program] += ticks - before[pid][1]
    return {k: 100 * v / TICK / seconds for k, v in used.items()}


def temperature():
    try:
        return int(Path('/sys/class/thermal/thermal_zone0/temp').read_text()) / 1000
    except (OSError, ValueError):
        return None


def throttled():
    try:
        value = subprocess.run(['vcgencmd', 'get_throttled'], capture_output=True, text=True, timeout=2).stdout
        bits = int(value.strip().split('=')[1], 16)
    except Exception:
        return '-'
    if bits == 0:
        return 'ok'
    names = {0: 'UNDERVOLT', 1: 'FREQ-CAP', 2: 'THROTTLED', 3: 'TEMP-LIMIT',
             16: 'undervolt-before', 17: 'cap-before', 18: 'throttled-before', 19: 'temp-before'}
    return ','.join(n for b, n in names.items() if bits & (1 << b))


def memory_used_mb():
    info = {}
    for line in Path('/proc/meminfo').read_text().splitlines():
        key, value = line.split(':', 1)
        info[key] = int(value.split()[0])
    return (info['MemTotal'] - info['MemAvailable']) // 1024


def encoder_sample():
    """(frames, stream seconds, wall seconds) from stream.sh's progress file, or None."""
    try:
        v = dict(item.split('=', 1) for item in PROGRESS.read_text().split())
        return int(v['frame']), int(v['out_us']) / 1e6, int(v['at_ms']) / 1000
    except (OSError, ValueError, KeyError):
        return None


def encoder(before, after):
    """fps and speed between two samples: what the encoder managed during the interval, not since its start."""
    if not before or not after or time.time() - after[2] > 5:
        return '-', 'stale' if after else '-'
    wall = after[2] - before[2]
    if wall <= 0 or after[0] < before[0]:  # restarted meanwhile
        return '-', '-'
    return f'{(after[0] - before[0]) / wall:.1f}', f'{(after[1] - before[1]) / wall:.2f}x'


def stage():
    path = Path(config.PAGE_OVERRIDE_FILE)
    path = path if path.is_absolute() else config.BASE_DIR / path
    try:
        url = path.read_text().strip()
        mtime = path.stat().st_mtime
    except OSError:
        return 'normal page'
    if 'simulate=' not in url:
        return 'override'
    params = dict(p.split('=', 1) for p in url.split('?', 1)[1].split('&') if '=' in p)
    rates = params.get('simulate', '').split(',')
    step = int(params.get('step', 180))
    index = min(int((time.time() - mtime) // step), len(rates) - 1)  # approximate: counted from the file's change
    return f'stress {rates[index]}/s ({index + 1}/{len(rates)})'


def main():
    interval = float(sys.argv[1]) if len(sys.argv) > 1 else 10
    print(f'{"time":8}  {"stage":22} {"CPU":>5} {"chrome":>7} {"ffmpeg":>7} {"fps":>5} {"speed":>7} '
          f'{"temp":>6} {"mem":>7}  throttling')
    last_total, last_idle = cpu_total()
    last_proc = process_times()
    last_enc = encoder_sample()
    while True:
        time.sleep(interval)
        total, idle = cpu_total()
        proc = process_times()
        enc = encoder_sample()
        busy = 100 * (1 - (idle - last_idle) / max(1, total - last_total))
        per = cpu_per_program(last_proc, proc, interval)  # % of one core, like `top`
        fps, speed = encoder(last_enc, enc)
        temp = temperature()
        print(f'{time.strftime("%H:%M:%S")}  {stage():22} {busy:4.0f}% {per["chromium"]:6.0f}% '
              f'{per["ffmpeg"]:6.0f}% {fps:>5} {speed:>7} {f"{temp:.0f}°C" if temp else "-":>6} '
              f'{memory_used_mb():5} MB  {throttled()}', flush=True)
        last_total, last_idle, last_proc, last_enc = total, idle, proc, enc


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        pass
