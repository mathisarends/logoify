import asyncio
from contextlib import suppress
from datetime import timedelta
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import time
from typing import Protocol

from .models import Logo


class Cache(Protocol):
    """Store originals under stable lookup keys."""

    async def get(self, key: str) -> Logo | None:
        """Return a fresh original or None on a miss."""

    async def put(self, key: str, logo: Logo) -> None:
        """Store an original without rendering it."""


class MemoryCache:
    def __init__(self, *, max_entries: int = 256):
        if max_entries < 1:
            raise ValueError("max_entries must be positive")
        self._logos: dict[str, Logo] = {}
        self._max_entries = max_entries

    async def get(self, key: str) -> Logo | None:
        return self._logos.get(key)

    async def put(self, key: str, logo: Logo) -> None:
        self._logos[key] = logo
        if len(self._logos) > self._max_entries:
            oldest = next(iter(self._logos))
            del self._logos[oldest]


class FileCache:
    def __init__(
        self,
        directory: str | Path | None = None,
        *,
        ttl: timedelta = timedelta(days=90),
    ):
        self._directory = (
            Path.home() / ".cache" / "logoify" if directory is None else Path(directory)
        )
        self._ttl = ttl

    async def get(self, key: str) -> Logo | None:
        return await asyncio.to_thread(self._read, self._path(key))

    async def put(self, key: str, logo: Logo) -> None:
        with suppress(OSError):
            await asyncio.to_thread(self._write, self._path(key), logo)

    def _path(self, key: str) -> Path:
        digest = sha256(key.encode()).hexdigest()
        return self._directory / f"{digest}.json"

    def _read(self, path: Path) -> Logo | None:
        try:
            if time() - path.stat().st_mtime < self._ttl.total_seconds():
                return Logo.model_validate_json(path.read_bytes())
        except (OSError, ValueError):
            return None
        return None

    def _write(self, path: Path, logo: Logo) -> None:
        self._directory.mkdir(exist_ok=True, parents=True)
        with NamedTemporaryFile(dir=self._directory, delete=False) as handle:
            temp = Path(handle.name)
            try:
                handle.write(logo.model_dump_json().encode())
                handle.close()
                temp.replace(path)
            finally:
                temp.unlink(missing_ok=True)
