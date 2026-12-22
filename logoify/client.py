import asyncio
from collections.abc import AsyncIterator, Iterable
from contextlib import AbstractAsyncContextManager, nullcontext
from dataclasses import dataclass
from hashlib import sha256
from types import TracebackType
from typing import Self

from .cache import Cache
from .discovery import discover
from .fetch import Fetcher, HttpFetcher
from .images import Upscaler, inspect_image, render
from .models import Logo, Source
from .workers import prepare_renderer


@dataclass(frozen=True, slots=True)
class Result:
    domain: str
    logo: Logo | None = None
    error: Exception | None = None


async def find_logo(
    domain: str, *, min_size: int | None = None, allow_external: bool = True
) -> Logo:
    async with Logoify(allow_external=allow_external) as client:
        return await client.find(domain, min_size=min_size)


class Logoify:
    def __init__(
        self,
        *,
        fetcher: Fetcher | None = None,
        cache: Cache | None = None,
        upscaler: Upscaler = render,
        allow_external: bool = True,
    ):
        self._cache = cache
        self._fetch = HttpFetcher() if fetcher is None else fetcher
        self._upscaler = upscaler
        self._allow_external = allow_external

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        pass

    async def find_many(
        self,
        domains: Iterable[str],
        *,
        concurrency: int = 10,
        min_size: int | None = None,
    ) -> AsyncIterator[Result]:
        if concurrency < 1:
            raise ValueError("concurrency must be positive")
        source = iter(domains)
        pending: dict[asyncio.Task[Logo], str] = {}
        try:
            while True:
                while len(pending) < concurrency:
                    domain = next(source, None)
                    if domain is None:
                        break
                    task = asyncio.create_task(self.find(domain, min_size=min_size))
                    pending[task] = domain
                if not pending:
                    return
                done, _ = await asyncio.wait(
                    pending, return_when=asyncio.FIRST_COMPLETED
                )
                for task in done:
                    domain = pending.pop(task)
                    error = task.exception()
                    if error is not None and not isinstance(error, Exception):
                        raise error
                    yield Result(
                        domain,
                        logo=task.result() if error is None else None,
                        error=error,
                    )
        finally:
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)

    async def find(self, domain: str, *, min_size: int | None = None) -> Logo:
        domain = normalize_domain(domain)
        if min_size is not None and min_size < 1:
            raise ValueError("min_size must be positive")
        key = f"v3:{domain}:{min_size}:{self._allow_external}"
        logo = await self._cached(key)
        if logo is None:
            if self._upscaler is render:
                prepare_renderer()
            async with self._session() as fetch:
                logo = await discover(
                    domain, fetch, min_size, allow_external=self._allow_external
                )
            await self._remember(key, logo)
        return logo.with_upscaler(self._upscaler)

    async def verified_icon(self, url: str, *, expected_sha256: str) -> Logo:
        if not self._allow_external:
            raise ValueError("External supplements are disabled")
        key = f"verified:{expected_sha256}:{url}"
        cached = await self._cached(key)
        if cached is not None:
            checksum = await asyncio.to_thread(sha256, cached.data)
            if checksum.hexdigest() == expected_sha256:
                return cached.with_upscaler(self._upscaler)
        resource = await self._fetch(url)
        digest = await asyncio.to_thread(sha256, resource.data)
        if digest.hexdigest() != expected_sha256:
            raise ValueError("Reviewed image changed")
        info = await asyncio.to_thread(inspect_image, resource.data)
        logo = Logo(
            data=resource.data,
            format=info.format,
            width=info.width,
            height=info.height,
            source=Source.VERIFIED,
            url=resource.url,
        )
        await self._remember(key, logo)
        return logo.with_upscaler(self._upscaler)

    def _session(self) -> AbstractAsyncContextManager[Fetcher]:
        if type(self._fetch) is HttpFetcher:
            return self._fetch.session()
        return nullcontext(self._fetch)

    async def _cached(self, key: str) -> Logo | None:
        return None if self._cache is None else await self._cache.get(key)

    async def _remember(self, key: str, logo: Logo) -> None:
        if self._cache is not None:
            await self._cache.put(key, logo)


def normalize_domain(domain: str) -> str:
    name = domain.strip().rstrip(".").encode("idna").decode("ascii").lower()
    if (
        not name
        or len(name) > 253
        or any(c not in "abcdefghijklmnopqrstuvwxyz0123456789-." for c in name)
    ):
        raise ValueError("Expected a domain without scheme, credentials, port or path")
    return name
