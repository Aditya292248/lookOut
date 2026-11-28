"""Run Lookout's console scripts as real subprocesses and stop them like an operator would."""

import asyncio
import os
import signal
import subprocess
import sys
from pathlib import Path


def console_script(name: str) -> str:
    path = Path(sys.executable).with_name(f"{name}.exe" if sys.platform == "win32" else name)
    if not path.exists():
        raise FileNotFoundError(f"{path} not found; run `uv sync` first")
    return str(path)


async def spawn(name: str, env: dict[str, str], *args: str) -> asyncio.subprocess.Process:
    # A new process group lets Ctrl+Break reach only this child on Windows.
    # (Inline sys.platform checks so pyright narrows them on every platform.)
    flags = subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0
    return await asyncio.create_subprocess_exec(
        console_script(name),
        *args,
        env={**os.environ, **env},
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        creationflags=flags,
    )


def request_shutdown(proc: asyncio.subprocess.Process) -> None:
    """SIGTERM on POSIX (what `docker stop` sends); Ctrl+Break on Windows."""
    if sys.platform == "win32":
        proc.send_signal(signal.CTRL_BREAK_EVENT)
    else:
        proc.send_signal(signal.SIGTERM)


async def read_until(proc: asyncio.subprocess.Process, needle: str, seconds: float) -> str:
    """Collect output until a line contains `needle`. Raises TimeoutError otherwise."""
    assert proc.stdout is not None
    seen: list[str] = []

    async def scan() -> None:
        assert proc.stdout is not None
        while line := await proc.stdout.readline():
            seen.append(line.decode(errors="replace"))
            if needle in seen[-1]:
                return
        raise AssertionError(f"process exited before {needle!r}:\n{''.join(seen)}")

    try:
        await asyncio.wait_for(scan(), seconds)
    except TimeoutError as exc:
        raise TimeoutError(f"no {needle!r} within {seconds}s:\n{''.join(seen)}") from exc
    return "".join(seen)


async def stop_and_wait(proc: asyncio.subprocess.Process, seconds: float = 15) -> tuple[int, str]:
    request_shutdown(proc)
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), seconds)
    except TimeoutError:
        proc.kill()
        await proc.wait()
        raise
    assert proc.returncode is not None
    return proc.returncode, out.decode(errors="replace")
