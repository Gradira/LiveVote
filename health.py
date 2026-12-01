"""
Health of the streaming machine, checked once a minute by the backend and written to the log:

    every 15 minutes   one "health" line: encoder fps and speed, temperature, load, memory, disk, viewers
    at once            a warning when the encoder falls behind (speed < 0.97x), stops or recovers, the SoC gets hot,
                       the Pi throttles (undervoltage, temperature) or the disk runs full

The latest values are also shown on the admin panel's Stream card. Reads stream.sh's progress file and /proc only
(no extra processes except `vcgencmd` once a minute), so it costs nothing measurable.
"""
import os
import shutil
import subprocess
import time

import config
import eventlog
from monitor import encoder_sample, memory_used_mb, temperature

SUMMARY_EVERY_S = 15 * 60
SLOW_SPEED = 0.97          # below this the stream buffers for viewers
HOT_C = 80                 # the Pi 5 starts throttling at 85 °C
LOW_DISK_GB = 1
STALE_S = 10               # no ffmpeg progress for this long = encoder not running
THROTTLE_NOW = {0: 'undervoltage', 1: 'frequency capped', 2: 'throttled', 3: 'temperature limit'}


def throttle_flags() -> list[str] | None:
    """The Pi's current throttling reasons (empty = fine), None where vcgencmd doesn't exist."""
    try:
        out = subprocess.run(['vcgencmd', 'get_throttled'], capture_output=True, text=True, timeout=2).stdout
        bits = int(out.strip().split('=')[1], 16)
    except Exception:
        return None
    return [name for bit, name in THROTTLE_NOW.items() if bits & (1 << bit)]


class Health:
    def __init__(self, viewers=lambda: None):
        self.viewers = viewers   # () -> number of public website viewers
        self.latest: dict = {}   # shown on the admin panel
        self._sample = None
        self._encoder_state = None  # 'running' | 'stopped'
        self._slow = False
        self._hot = False
        self._throttle: list[str] = []
        self._low_disk = False
        self._last_summary = 0.0

    def check(self) -> dict:
        now = time.time()
        sample = encoder_sample()
        running = sample is not None and now - sample[2] < STALE_S
        fps = speed = None
        if running and self._sample and sample[0] >= self._sample[0] and sample[2] > self._sample[2]:
            wall = sample[2] - self._sample[2]
            fps = round((sample[0] - self._sample[0]) / wall, 1)
            speed = round((sample[1] - self._sample[1]) / wall, 2)
        self._sample = sample if running else None

        temp = temperature()
        flags = throttle_flags()
        disk_gb = round(shutil.disk_usage(config.BASE_DIR).free / 1e9, 1)
        load = round(os.getloadavg()[0], 2)
        try:
            memory = memory_used_mb()
        except (OSError, KeyError, ValueError):
            memory = None
        self.latest = {'time': eventlog._now(), 'encoder': 'running' if running else 'stopped', 'fps': fps,
                       'speed': speed, 'temp_c': temp, 'throttled': flags, 'load': load, 'memory_mb': memory,
                       'disk_free_gb': disk_gb, 'viewers': self.viewers()}
        self._warnings(running, speed, temp, flags, disk_gb)
        if now - self._last_summary >= SUMMARY_EVERY_S:
            self._last_summary = now
            eventlog.info('health', self.describe(), **self.latest)
        return self.latest

    def describe(self) -> str:
        h = self.latest
        parts = [f'encoder {h["fps"]} fps at {h["speed"]:.2f}x' if h['speed'] is not None
                 else f'encoder {h["encoder"]}']
        if h['temp_c'] is not None:
            parts.append(f'{h["temp_c"]:.0f} °C')
        parts.append(f'load {h["load"]}')
        if h['memory_mb'] is not None:
            parts.append(f'{h["memory_mb"]} MB memory used')
        parts.append(f'{h["disk_free_gb"]} GB disk free')
        if h['viewers'] is not None:
            parts.append(f'{h["viewers"]} website viewers')
        return 'Health: ' + ', '.join(parts)

    def _warnings(self, running, speed, temp, flags, disk_gb) -> None:
        state = 'running' if running else 'stopped'
        if state != self._encoder_state:
            if self._encoder_state is None:
                eventlog.info('health', f'Stream encoder is {state}')
            elif running:
                eventlog.info('health', 'Stream encoder is running again')
            else:
                eventlog.warn('health', 'Stream encoder stopped (no progress from ffmpeg): the stream is down or '
                                        'restarting')
            self._encoder_state = state

        slow = speed is not None and speed < SLOW_SPEED
        if slow:  # every minute while it lasts: how long and how bad is visible in the log
            eventlog.warn('health', f'Stream encoder too slow: {speed:.2f}x real time (frames are dropped, viewers '
                                    f'may buffer)', speed=speed, fps=self.latest['fps'], load=self.latest['load'],
                          temp_c=temp)
        elif self._slow and speed is not None:
            eventlog.info('health', f'Stream encoder keeps up again ({speed:.2f}x)')
        self._slow = slow if speed is not None else self._slow

        hot = temp is not None and temp >= HOT_C
        if hot and not self._hot:
            eventlog.warn('health', f'Raspberry Pi is hot: {temp:.0f} °C (throttles at 85 °C)', temp_c=temp)
        elif self._hot and not hot and temp is not None:
            eventlog.info('health', f'Temperature back to {temp:.0f} °C')
        self._hot = hot

        if flags is not None and flags != self._throttle:
            if flags:
                eventlog.warn('health', 'Raspberry Pi is throttling: ' + ', '.join(flags))
            else:
                eventlog.info('health', 'Raspberry Pi no longer throttles')
            self._throttle = flags

        low = disk_gb < LOW_DISK_GB
        if low and not self._low_disk:
            eventlog.warn('health', f'Disk almost full: {disk_gb} GB free')
        self._low_disk = low
