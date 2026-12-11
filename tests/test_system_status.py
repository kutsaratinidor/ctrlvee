"""Runnable self-check for /system status host numbers and the dashboard status page.

Run from the repo root:  python tests/test_system_status.py
"""
import asyncio
import logging
import os
import sys
import time
import types
from unittest import mock

import aiohttp

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.services import status_server  # noqa: E402
from src.utils import system_status  # noqa: E402
from src.utils.system_status import format_duration, host_lines, host_stats  # noqa: E402


def check_host():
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
        stats = host_stats()
    assert stats["cpu_pct"] == 37 and stats["load"] == [1.5, 1.25, 1.0] and stats["bot_mem_mb"] == 150
    lines = host_lines(stats)
    assert lines[:3] == ["CPU: 37% (8 cores)", "Load: 1.50 / 1.25 / 1.00", "Memory: 8.0 of 16.0 GB used"]
    assert lines[3].startswith("Disk: ") and lines[4:] == ["Host up: 1d 2h", "Bot memory: 150 MB"]
    # CPU is measured over a span, not the meaningless first instant reading
    assert fake.cpu_percent.call_args.kwargs["interval"] > 0


def check_recent_errors():
    handler = status_server.RecentErrors(keep=2)
    log = logging.getLogger("test.status")
    log.addHandler(handler)
    log.info("not kept")
    log.warning("first")
    log.error("GET https://api.themoviedb.org/3/movie?api_key=abc123&query=heat failed, token=xyz")
    log.error("third")
    latest = handler.latest()
    assert [r["message"] for r in latest] == [
        "third", "GET https://api.themoviedb.org/3/movie?api_key=***&query=heat failed, token=***"]
    assert latest[0]["level"] == "ERROR" and latest[0]["logger"] == "test.status"
    log.removeHandler(handler)


async def check_server():
    calls = []

    async def collect():
        calls.append(1)
        return {"bot": {"version": "x"}}

    runner = await status_server.start(collect, 0, "s3cret", host="127.0.0.1")
    port = runner.addresses[0][1]
    url = f"http://127.0.0.1:{port}/status"
    try:
        async with aiohttp.ClientSession() as http:
            for headers in ({}, {"Authorization": "Bearer wrong"}, {"Authorization": "s3cret"}):
                async with http.get(url, headers=headers) as r:
                    assert r.status == 401, headers
            assert calls == []  # nothing is collected for a refused request
            async with http.get(url, headers={"Authorization": "Bearer s3cret"}) as r:
                assert r.status == 200 and await r.json() == {"bot": {"version": "x"}}
            async with http.post(url, headers={"Authorization": "Bearer s3cret"}) as r:
                assert r.status == 405  # read-only
    finally:
        await runner.cleanup()


def main():
    check_host()
    check_recent_errors()
    asyncio.run(check_server())
    print("ok", host_lines(host_stats()))  # real numbers on this machine


if __name__ == "__main__":
    main()
