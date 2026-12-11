"""Runnable self-check for /system status host numbers.

Run from the repo root:  python tests/test_system_status.py
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.utils.system_status import format_duration, host_lines  # noqa: E402


def main():
    assert format_duration(30) == "0m" and format_duration(3720) == "1h 2m"
    assert format_duration(3 * 86400 + 4 * 3600) == "3d 4h"

    with tempfile.TemporaryDirectory() as fake:
        os.makedirs(f"{fake}/self")
        with open(f"{fake}/meminfo", "w") as f:
            f.write("MemTotal:       16777216 kB\nMemFree:  1 kB\nMemAvailable:    8388608 kB\n")
        with open(f"{fake}/uptime", "w") as f:
            f.write("93784.12 1000.0\n")
        with open(f"{fake}/self/status", "w") as f:
            f.write("Name:\tpython\nVmRSS:\t  153600 kB\n")
        lines = host_lines(fake, proc=fake)
        assert "Memory: 8.0 of 16.0 GB used" in lines and "Host up: 1d 2h" in lines and "Bot memory: 150 MB" in lines
        assert any(line.startswith("Disk: ") for line in lines)
        # No /proc (macOS, Windows): those lines are left out
        bare = host_lines(fake, proc=f"{fake}/none")
        assert not any(line.startswith(("Memory", "Host up", "Bot memory")) for line in bare)
    print("ok", host_lines())


if __name__ == "__main__":
    main()
