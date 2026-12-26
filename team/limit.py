"""Cross-process inference budget. Kernel releases a slot on worker exit."""

import asyncio, fcntl, os
from contextlib import asynccontextmanager
from pathlib import Path


@asynccontextmanager
async def slot():
    root = os.environ.get("TEAM_SLOTS")
    if not root:
        yield
        return
    while True:
        for idx in range(max(1, int(os.getenv("MODEL_PARALLEL", "1")))):
            with (Path(root) / str(idx)).open("a") as f:
                try:
                    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    continue
                yield
                return
        await asyncio.sleep(0.1)
