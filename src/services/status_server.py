"""Read-only JSON status page for a control-center dashboard, on STATUS_PORT.

Uses aiohttp, which discord.py already depends on. Every request needs
`Authorization: Bearer <STATUS_TOKEN>`; there are no actions, only GET /status.
"""
import collections
import hmac
import logging
import re

from aiohttp import web

logger = logging.getLogger(__name__)

# Credentials that can end up in logged URLs or errors (tmdbsimple sends api_key in the query string)
_SECRET = re.compile(r"(?i)\b(api_?key|token|password|secret)=([^&\s'\"]+)")


class RecentErrors(logging.Handler):
    """Keeps the last `keep` warnings and errors in memory for the status page."""

    def __init__(self, keep: int = 20):
        super().__init__(logging.WARNING)
        self.records = collections.deque(maxlen=keep)

    def emit(self, record: logging.LogRecord) -> None:
        try:
            message = _SECRET.sub(r"\1=***", record.getMessage())[:500]
            self.records.append({
                "at": int(record.created), "level": record.levelname, "logger": record.name, "message": message,
            })
        except Exception:
            self.handleError(record)

    def latest(self) -> list:
        """Newest first."""
        return list(reversed(self.records))


async def start(collect, port: int, token: str, host: str = "0.0.0.0") -> web.AppRunner:
    """Serve `await collect()` as JSON at GET /status. Returns the runner; `await runner.cleanup()` stops it."""
    expected = f"Bearer {token}".encode()

    async def status(request: web.Request) -> web.Response:
        if not hmac.compare_digest(request.headers.get("Authorization", "").encode(), expected):
            return web.json_response({"error": "unauthorized"}, status=401)
        try:
            return web.json_response(await collect())
        except Exception:
            logger.exception("Status page failed")
            return web.json_response({"error": "status unavailable"}, status=500)

    app = web.Application()
    app.router.add_get("/status", status)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    await web.TCPSite(runner, host, port).start()
    return runner
