"""CPU-heavy work (HTML parsing, cleaning, rules) in worker processes.

The crawler is asynchronous: one Python process waits on many network connections at once. HTML parsing done in that
process holds up all of them (Python runs one thread at a time), so with many sites at once connections time out and
only one CPU core is used. run_cpu() sends such work to a pool of worker processes instead.

fetch.cpu_workers in config/config.yaml (or MRIS_CPU_WORKERS): number of worker processes; -1 = CPU cores - 1 (at most
8); 0 = no pool, run in a thread of this process (the old behaviour, used by the tests).
Scripts that use the pipeline need an `if __name__ == "__main__":` guard: on Windows each worker process imports the
script that started it.
"""
import asyncio
import atexit
import os
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool

from .config import get_config

_pool: ProcessPoolExecutor | None = None


def cpu_workers() -> int:
    value = os.getenv("MRIS_CPU_WORKERS", "")
    n = int(value) if value.strip() else int(get_config()["fetch"].get("cpu_workers", -1))
    if n < 0:
        n = max(1, min(8, (os.cpu_count() or 2) - 1))
    return n


def _get_pool(workers: int) -> ProcessPoolExecutor:
    global _pool
    if _pool is None:
        _pool = ProcessPoolExecutor(max_workers=workers)
        atexit.register(shutdown)
    return _pool


def shutdown() -> None:
    global _pool
    if _pool is not None:
        _pool.shutdown(wait=False, cancel_futures=True)
        _pool = None


async def run_cpu(fn, *args):
    """fn(*args) in a worker process (fn and args must be picklable: module-level functions, plain data)."""
    workers = cpu_workers()
    if workers == 0:
        return await asyncio.to_thread(fn, *args)
    try:
        return await asyncio.get_running_loop().run_in_executor(_get_pool(workers), fn, *args)
    except BrokenProcessPool:            # a worker died (for example out of memory): start a new pool next time
        shutdown()
        return await asyncio.to_thread(fn, *args)
