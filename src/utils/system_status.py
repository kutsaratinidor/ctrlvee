"""Host machine numbers for /system status, from psutil."""
import shutil
import time

import psutil

GB = 1024 ** 3
CPU_SAMPLE_SECONDS = 1.0  # cpu_percent needs a span to measure; under ~1s macOS sometimes reads 0


def format_duration(seconds: float) -> str:
    """3d 4h, 5h 12m, or 7m."""
    minutes = int(seconds // 60)
    days, hours, mins = minutes // 1440, minutes // 60 % 24, minutes % 60
    if days:
        return f"{days}d {hours}h"
    return f"{hours}h {mins}m" if hours else f"{mins}m"


def host_stats(path: str = ".") -> dict:
    """CPU, load, memory, disk free where the bot keeps its files, host uptime and the
    bot's own memory. Blocks for CPU_SAMPLE_SECONDS, so run it off the event loop."""
    memory = psutil.virtual_memory()
    disk = shutil.disk_usage(path)
    try:
        load = [round(x, 2) for x in psutil.getloadavg()]
    except (OSError, RuntimeError):
        # Windows has no load average; psutil estimates it from performance counters,
        # which can be disabled ("PdhAddEnglishCounterW failed"). Leave it out then.
        load = None
    return {
        "cpu_pct": round(psutil.cpu_percent(interval=CPU_SAMPLE_SECONDS)),
        "cores": psutil.cpu_count(),
        "load": load,  # estimated on Windows, where it starts at 0
        "mem_used_gb": round((memory.total - memory.available) / GB, 1),
        "mem_total_gb": round(memory.total / GB, 1),
        "disk_free_gb": round(disk.free / GB),
        "disk_total_gb": round(disk.total / GB),
        "host_uptime_s": int(time.time() - psutil.boot_time()),
        "bot_mem_mb": round(psutil.Process().memory_info().rss / 1024 ** 2),
    }


def host_lines(stats: dict) -> list[str]:
    """`host_stats()` as the lines of the /system status card."""
    lines = [f"CPU: {stats['cpu_pct']}% ({stats['cores']} cores)"]
    if stats["load"]:
        lines.append("Load: " + " / ".join(f"{x:.2f}" for x in stats["load"]))
    return lines + [
        f"Memory: {stats['mem_used_gb']:.1f} of {stats['mem_total_gb']:.1f} GB used",
        f"Disk: {stats['disk_free_gb']} GB free of {stats['disk_total_gb']} GB",
        f"Host up: {format_duration(stats['host_uptime_s'])}",
        f"Bot memory: {stats['bot_mem_mb']} MB",
    ]
