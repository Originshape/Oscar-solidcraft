"""Run blocking work (the sign-in code, HTTP) from asyncio on a daemon thread.

Not ``asyncio.to_thread``: the default executor's threads are joined at interpreter exit, so one HTTP request still
in flight would keep the process alive after SolidCraft closed stdin, and SolidCraft then SIGKILLs the whole
process group. A daemon thread per call dies with the process. Cancelling the awaiting task stops the wait at once;
the thread itself finishes (or times out) on its own.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable
from typing import Any, TypeVar

T = TypeVar("T")


async def in_thread(fn: Callable[..., T], *args: Any, **kwargs: Any) -> T:
    loop = asyncio.get_running_loop()
    future: asyncio.Future = loop.create_future()

    def settle(ok: bool, value: Any) -> None:
        if future.done():
            return
        if ok:
            future.set_result(value)
        else:
            future.set_exception(value)

    def work() -> None:
        try:
            result = fn(*args, **kwargs)
        except BaseException as e:  # noqa: BLE001 - handed to the awaiting task, which decides
            outcome = (False, e)
        else:
            outcome = (True, result)
        try:
            loop.call_soon_threadsafe(settle, *outcome)
        except RuntimeError:   # the loop is closed: nobody waits any more
            pass

    threading.Thread(target=work, name=f"oscar-{getattr(fn, '__name__', 'work')}", daemon=True).start()
    return await future
