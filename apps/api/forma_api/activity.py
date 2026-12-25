"""Private servers: the time somebody last used the product, so a rented server can switch itself off.

Only signed-in people and running jobs count. Visitors and robots do not keep the server on.
"""
import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
import time

from .config import settings

EVERY = 20
_last = 0.0


def seen():
    global _last
    if settings().executor != "local" or not settings().work_dir or time.monotonic() - _last < EVERY:
        return
    _last = time.monotonic()
    try:
        (Path(settings().work_dir) / "last-activity").touch()
    except OSError:
        pass  # it only decides when to switch off, so it must never stop a request


@asynccontextmanager
async def busy():
    """A job is running, perhaps for many minutes, while nobody touches the page."""
    async def beat():
        while True:
            seen()
            await asyncio.sleep(EVERY)
    task = asyncio.get_running_loop().create_task(beat())
    try:
        yield
    finally:
        task.cancel()
