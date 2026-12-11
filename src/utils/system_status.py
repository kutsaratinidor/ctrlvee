"""Host machine numbers for /system status, from psutil."""
import shutil
import time

import psutil

GB = 1024 ** 3
CPU_SAMPLE_SECONDS = 0.5  # cpu_percent needs a span to measure over; the first instant reading is meaningless


def format_duration(seconds: float) -> str:
    """3d 4h, 5h 12m, or 7m."""
    minutes = int(seconds // 60)
    days, hours, mins = minutes // 1440, minutes // 60 % 24, minutes % 60
    if days:
        return f"{days}d {hours}h"
    return f"{hours}h {mins}m" if hours else f"{mins}m"


def host_lines(path: str = ".") -> list[str]:
    """CPU, load, memory, disk free where the bot keeps its files, host uptime and the
    bot's own memory. Blocks for CPU_SAMPLE_SECONDS, so run it off the event loop."""
    cpu = psutil.cpu_percent(interval=CPU_SAMPLE_SECONDS)
    lines = [f"CPU: {cpu:.0f}% ({psutil.cpu_count()} cores)"]
    one, five, fifteen = psutil.getloadavg()  # emulated on Windows, where it starts at 0
    lines.append(f"Load: {one:.2f} / {five:.2f} / {fifteen:.2f}")
    memory = psutil.virtual_memory()
    lines.append(f"Memory: {(memory.total - memory.available) / GB:.1f} of {memory.total / GB:.1f} GB used")
    disk = shutil.disk_usage(path)
    lines.append(f"Disk: {disk.free / GB:.0f} GB free of {disk.total / GB:.0f} GB")
    lines.append(f"Host up: {format_duration(time.time() - psutil.boot_time())}")
    lines.append(f"Bot memory: {psutil.Process().memory_info().rss / 1024 ** 2:.0f} MB")
    return lines
