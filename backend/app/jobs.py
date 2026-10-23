"""A single in-process worker for background work (images, embeddings, recommendations, UMAP).
Jobs are keyed by name: enqueueing a name that is already pending is a no-op, so every job is idempotent."""
import asyncio
import logging
import traceback
from collections.abc import Awaitable, Callable

log = logging.getLogger("reel.jobs")

_queue: asyncio.Queue[tuple[str, Callable[[], Awaitable[None]]]] | None = None
_pending: set[str] = set()
status: dict[str, dict] = {}  # name -> {state, done, total, error}


_tasks: set[asyncio.Task] = set()
_loop: asyncio.AbstractEventLoop


def enqueue(name: str, fn: Callable[[], Awaitable[None]], fast: bool = False) -> None:
    """`fast` jobs (small downloads an open page is waiting for) start at once, beside the worker, instead of
    waiting behind embeddings and UMAP."""
    if _queue is None or name in _pending:
        return
    _pending.add(name)
    status[name] = {"state": "queued", "done": 0, "total": 0, "error": None}
    if fast:
        _loop.call_soon_threadsafe(_spawn, name, fn)  # sync endpoints call this from a worker thread
        return
    _queue.put_nowait((name, fn))


def _spawn(name: str, fn: Callable[[], Awaitable[None]]) -> None:
    t = asyncio.create_task(_run(name, fn))
    _tasks.add(t)  # keep a reference so the task isn't garbage-collected mid-run
    t.add_done_callback(_tasks.discard)


def progress(name: str, done: int, total: int) -> None:
    if name in status:
        status[name].update(done=done, total=total)


async def _worker() -> None:
    assert _queue is not None
    while True:
        name, fn = await _queue.get()
        try:
            await _run(name, fn)
        finally:
            _queue.task_done()


async def _run(name: str, fn: Callable[[], Awaitable[None]]) -> None:
    _pending.discard(name)
    status[name]["state"] = "running"
    try:
        await fn()
        status[name]["state"] = "done"
    except Exception as e:  # a failed job must not kill the worker
        status[name].update(state="failed", error=str(e))
        log.error("job %s failed\n%s", name, traceback.format_exc())


def start() -> asyncio.Task:
    global _queue, _loop
    _queue = asyncio.Queue()
    _loop = asyncio.get_running_loop()
    _pending.clear()  # anything left from a previous loop died with it
    return asyncio.create_task(_worker())


def stop(worker: asyncio.Task) -> None:
    """Shutdown: the worker and every fast job go with the loop that runs them."""
    worker.cancel()
    for t in _tasks:
        t.cancel()
    _tasks.clear()


async def drain() -> None:
    """Wait until both lanes are empty (tests). A job in one lane can start one in the other, so loop until neither
    has work; only unfinished tasks are awaited (a finished one leaves `_tasks` in a callback that needs the loop)."""
    while True:
        if _queue is not None:
            await _queue.join()
        if not (busy := [t for t in _tasks if not t.done()]):
            return
        await asyncio.wait(busy)
