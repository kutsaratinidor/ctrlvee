"""Host machine numbers for /system status, from the standard library and Linux's /proc.

Anything a platform doesn't offer (load on Windows, memory off Linux) is left out.
"""
import os
import shutil

GB = 1024 ** 3


def _read(path: str) -> str | None:
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return None


def _kib(text: str | None, field: str) -> int | None:
    """A "Field:   1234 kB" value from /proc/meminfo or /proc/self/status, in bytes."""
    for line in (text or "").splitlines():
        name, _, rest = line.partition(":")
        if name == field and rest.split():
            return int(rest.split()[0]) * 1024
    return None


def format_duration(seconds: float) -> str:
    """3d 4h, 5h 12m, or 7m."""
    minutes = int(seconds // 60)
    days, hours, mins = minutes // 1440, minutes // 60 % 24, minutes % 60
    if days:
        return f"{days}d {hours}h"
    return f"{hours}h {mins}m" if hours else f"{mins}m"


def host_lines(path: str = ".", proc: str = "/proc") -> list[str]:
    """Load, memory, disk free where the bot keeps its files, uptime and the bot's own memory."""
    lines = []
    try:
        one, five, fifteen = os.getloadavg()
        lines.append(f"Load: {one:.2f} / {five:.2f} / {fifteen:.2f} ({os.cpu_count()} cores)")
    except (AttributeError, OSError):
        pass  # Windows has no load average
    meminfo = _read(f"{proc}/meminfo")
    total, available = _kib(meminfo, "MemTotal"), _kib(meminfo, "MemAvailable")
    if total and available is not None:
        lines.append(f"Memory: {(total - available) / GB:.1f} of {total / GB:.1f} GB used")
    disk = shutil.disk_usage(path)
    lines.append(f"Disk: {disk.free / GB:.0f} GB free of {disk.total / GB:.0f} GB")
    uptime = _read(f"{proc}/uptime")
    if uptime:
        lines.append(f"Host up: {format_duration(float(uptime.split()[0]))}")
    rss = _kib(_read(f"{proc}/self/status"), "VmRSS")
    if rss:
        lines.append(f"Bot memory: {rss / 1024 ** 2:.0f} MB")
    return lines

