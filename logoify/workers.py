import asyncio
import os
import pickle
import signal
import subprocess
import sys
import threading
import weakref
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import suppress
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import IO

from .images import (
    Format,
    Rendering,
    Upscaler,
    VectorUnavailable,
    render,
    render_output,
)

_MAX_PROCESSES = 2
_READY = b"logoify"
_LOAD_RENDERING_ONLY = """
import sys
from importlib.util import find_spec, module_from_spec
sys.modules["logoify"] = module_from_spec(find_spec("logoify"))
from logoify.workers import serve
serve()
"""
_RENDER_ERRORS = (
    ArithmeticError,
    LookupError,
    OSError,
    RuntimeError,
    SyntaxError,
    TypeError,
    ValueError,
    VectorUnavailable,
)
_thread = threading.local()


@dataclass(frozen=True, slots=True)
class _Request:
    data: bytes
    size: int
    output: Format
    transparent_on: str | None

    def run(self, upscaler: Upscaler) -> Rendering:
        return render_output(
            self.data,
            upscaler,
            size=self.size,
            output=self.output,
            transparent_on=self.transparent_on,
        )


class _Process:
    def __init__(self, requests: IO[bytes], replies: IO[bytes]):
        self._requests = requests
        self._replies = replies

    def ready(self) -> bool:
        return self._replies.read(len(_READY)) == _READY

    def render(self, request: _Request) -> Rendering | Exception:
        pickle.dump(request, self._requests)
        self._requests.flush()
        outcome: Rendering | Exception = pickle.load(self._replies)
        return outcome


async def render_off_loop(
    data: bytes,
    upscaler: Upscaler,
    *,
    size: int,
    output: Format,
    transparent_on: str | None,
) -> Rendering:
    request = _Request(data, size, output, transparent_on)
    if upscaler is not render:
        return await asyncio.to_thread(request.run, upscaler)
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(_threads(os.getpid()), _render, request)


def prepare_renderer() -> None:
    _start_first_thread(os.getpid())


# smelt: ignore-next[complexity/unused-definition] -- _LOAD_RENDERING_ONLY calls it
def serve() -> None:
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    replies = os.fdopen(os.dup(1), "wb")
    os.dup2(os.open(os.devnull, os.O_WRONLY), 1)
    replies.write(_READY)
    replies.flush()
    with suppress(EOFError, OSError):
        while True:
            request: _Request = pickle.load(sys.stdin.buffer)
            pickle.dump(_outcome(request), replies)
            replies.flush()


def _render(request: _Request) -> Rendering:
    process: _Process | None = _thread.process
    if process is None:
        return request.run(render)
    try:
        outcome = process.render(request)
    except Exception as exc:
        _connect()
        raise RuntimeError("Render process stopped") from exc
    if isinstance(outcome, Exception):
        raise outcome
    return outcome


def _outcome(request: _Request) -> Rendering | Exception:
    try:
        return request.run(render)
    except _RENDER_ERRORS as exc:
        return exc


@cache
def _threads(pid: int) -> ThreadPoolExecutor:
    return ThreadPoolExecutor(
        min(_MAX_PROCESSES, os.cpu_count() or 1),
        thread_name_prefix=f"logoify-render-{pid}",
        initializer=_connect,
    )


@cache
def _start_first_thread(pid: int) -> Future[int]:
    return _threads(pid).submit(threading.get_ident)


def _connect() -> None:
    _thread.process = _launch()


def _launch() -> _Process | None:
    if getattr(sys, "frozen", False) or not sys.executable:
        return None
    paths = [path or str(Path.cwd()) for path in sys.path]
    try:
        child = subprocess.Popen(
            [sys.executable, "-P", "-c", _LOAD_RENDERING_ONLY],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            env=os.environ | {"PYTHONPATH": os.pathsep.join(paths)},
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except OSError:
        return None
    if child.stdin is None or child.stdout is None:
        return None
    process = _Process(child.stdin, child.stdout)
    weakref.finalize(process, _stop, child)
    return process if process.ready() else None


def _stop(child: subprocess.Popen[bytes]) -> None:
    child.kill()
    child.communicate()
