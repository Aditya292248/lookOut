"""Graceful shutdown on SIGINT, SIGTERM and (Windows) Ctrl+Break.

Both entry points set an `asyncio.Event` from these handlers and exit with status 0
once their loop has drained. `docker stop` sends SIGTERM.
"""

import asyncio
import signal
import sys
from types import FrameType


def shutdown_signals() -> list[signal.Signals]:
    signals = [signal.SIGINT, signal.SIGTERM]
    if sys.platform == "win32":
        signals.append(signal.SIGBREAK)
    return signals


def install_shutdown_handlers(stop: asyncio.Event) -> None:
    """Set `stop` when a shutdown signal arrives. Call from the running loop."""
    loop = asyncio.get_running_loop()

    def from_signal_handler(_signum: int, _frame: FrameType | None) -> None:
        loop.call_soon_threadsafe(stop.set)

    for sig in shutdown_signals():
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:  # the Windows event loops
            signal.signal(sig, from_signal_handler)
