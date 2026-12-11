"""Runnable self-check for /system status host numbers.

Run from the repo root:  python tests/test_system_status.py
"""
import os
import sys
import time
import types
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.utils import system_status  # noqa: E402
from src.utils.system_status import format_duration, host_lines  # noqa: E402


def main():
    assert format_duration(30) == "0m" and format_duration(3720) == "1h 2m"
    assert format_duration(3 * 86400 + 4 * 3600) == "3d 4h"

    fake = types.SimpleNamespace(
        cpu_percent=mock.Mock(return_value=37.4),
        cpu_count=lambda: 8,
        getloadavg=lambda: (1.5, 1.25, 1.0),
        virtual_memory=lambda: types.SimpleNamespace(total=16 * 1024 ** 3, available=8 * 1024 ** 3),
        boot_time=lambda: time.time() - 93784,
        Process=lambda: types.SimpleNamespace(memory_info=lambda: types.SimpleNamespace(rss=150 * 1024 ** 2)),
    )
    with mock.patch.object(system_status, "psutil", fake):
        lines = host_lines()
    assert lines[:3] == ["CPU: 37% (8 cores)", "Load: 1.50 / 1.25 / 1.00", "Memory: 8.0 of 16.0 GB used"]
    assert lines[3].startswith("Disk: ") and lines[4:] == ["Host up: 1d 2h", "Bot memory: 150 MB"]
    # CPU is measured over a span, not the meaningless first instant reading
    assert fake.cpu_percent.call_args.kwargs["interval"] > 0

    print("ok", host_lines())  # real numbers on this machine


if __name__ == "__main__":
    main()
