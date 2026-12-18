"""JSON status page for a control-center dashboard, on STATUS_PORT, plus optional actions.

Uses aiohttp, which discord.py already depends on. GET /status needs
`Authorization: Bearer <STATUS_TOKEN>`. POST /actions/<name> exists only when a
CONTROL_TOKEN is set, and needs `Authorization: Bearer <CONTROL_TOKEN>` instead, so
the dashboard's read token can't run anything.
"""
import asyncio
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


def _authorized(request: web.Request, token: str) -> bool:
    return hmac.compare_digest(request.headers.get("Authorization", "").encode(), f"Bearer {token}".encode())


async def start(collect, port: int, token: str, host: str = "0.0.0.0",
                actions: dict | None = None, control_token: str = "") -> web.AppRunner:
    """Serve `await collect()` as JSON at GET /status. Returns the runner; `await runner.cleanup()` stops it.

    actions maps a name to an async function returning a JSON-able dict, served at
    POST /actions/<name> when control_token is set. One run of each action at a time:
    a second request while it runs gets 409.
    """
    async def status(request: web.Request) -> web.Response:
        if not _authorized(request, token):
            return web.json_response({"error": "unauthorized"}, status=401)
        try:
            return web.json_response(await collect())
        except Exception:
            logger.exception("Status page failed")
            return web.json_response({"error": "status unavailable"}, status=500)

    locks = {name: asyncio.Lock() for name in actions or {}}

    async def action(request: web.Request) -> web.Response:
        if not _authorized(request, control_token):
            return web.json_response({"error": "unauthorized"}, status=401)
        name = request.match_info["name"]
        if name not in locks:
            return web.json_response({"error": f"unknown action: {name}"}, status=404)
        if locks[name].locked():
            return web.json_response({"error": f"{name} is already running"}, status=409)
        async with locks[name]:
            logger.warning(f"Dashboard action '{name}' requested from {request.remote}")
            try:
                return web.json_response(await actions[name]())
            except Exception:
                logger.exception(f"Dashboard action '{name}' failed")
                return web.json_response({"error": f"{name} failed"}, status=500)

    app = web.Application()
    app.router.add_get("/status", status)
    if actions and control_token:
        app.router.add_post("/actions/{name}", action)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    await web.TCPSite(runner, host, port).start()
    return runner
