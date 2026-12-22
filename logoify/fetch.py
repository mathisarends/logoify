import asyncio
import socket
import ssl
import zlib
from collections.abc import AsyncGenerator, Mapping
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass
from datetime import timedelta
from functools import cache
from ipaddress import ip_address
from typing import Protocol
from urllib.parse import urljoin

import httpx2

_MAX_BYTES = 4 * 1024 * 1024
_MAX_DRAINED_BYTES = 64 * 1024
_MAX_REDIRECTS = 5
_DEFAULT_TIMEOUT = timedelta(seconds=10)


class FetchError(Exception):
    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        read_timeout: bool = False,
    ):
        self.status_code = status_code
        self.read_timeout = read_timeout
        super().__init__(message)


@dataclass(frozen=True, slots=True)
class Resource:
    url: str
    data: bytes


class Fetcher(Protocol):
    """Retrieve public resources, validating each redirect and bounding downloads."""

    async def __call__(self, url: str) -> Resource:
        """Return the final URL and bytes or raise FetchError."""


@dataclass(frozen=True, slots=True)
class _Host:
    address: str
    client: httpx2.AsyncClient


class HttpSession:
    def __init__(
        self,
        tls: ssl.SSLContext,
        *,
        transport: httpx2.AsyncBaseTransport | None,
        timeout: timedelta,
    ):
        self._tls = tls
        self._transport = transport
        self._timeout = timeout
        self._hosts: dict[str, _Host] = {}
        self._prefetched: dict[str, asyncio.Task[Resource]] = {}

    async def __call__(self, url: str) -> Resource:
        return await self._fetch(url, self._prefetched)

    def prefetch(self, url: str) -> None:
        if url not in self._prefetched:
            self._prefetched[url] = asyncio.create_task(self._fetch(url, {}))

    async def aclose(self) -> None:
        for task in self._prefetched.values():
            task.cancel()
        await asyncio.gather(*self._prefetched.values(), return_exceptions=True)
        closing = [host.client.aclose() for host in self._hosts.values()]
        await asyncio.gather(*closing, return_exceptions=True)

    async def _fetch(
        self, url: str, prefetched: Mapping[str, asyncio.Task[Resource]]
    ) -> Resource:
        try:
            async with asyncio.timeout(self._timeout.total_seconds()):
                return await self._download(url, prefetched)
        except httpx2.HTTPStatusError as exc:
            status = exc.response.status_code
            raise FetchError(f"HTTP {status} for {url}", status_code=status) from exc
        except httpx2.ReadTimeout as exc:
            raise FetchError(f"Read timed out for {url}", read_timeout=True) from exc
        except (OSError, ValueError, httpx2.HTTPError, httpx2.InvalidURL) as exc:
            raise FetchError(f"Cannot fetch {url}") from exc

    async def _download(
        self, url: str, prefetched: Mapping[str, asyncio.Task[Resource]]
    ) -> Resource:
        for _ in range(_MAX_REDIRECTS + 1):
            if url in prefetched:
                return await asyncio.shield(prefetched[url])
            target = httpx2.URL(url)
            host = await self._host(target)
            headers = {
                "Host": target.netloc.decode("ascii"),
                "Accept-Encoding": "gzip",
                "User-Agent": "logoify/0.1 (+https://github.com/mathisarends/logoify)",
            }
            extensions = {"sni_hostname": target.raw_host.decode("ascii")}
            host.client.cookies.clear()
            async with host.client.stream(
                "GET",
                target.copy_with(host=host.address),
                headers=headers,
                extensions=extensions,
            ) as response:
                if response.has_redirect_location:
                    url = urljoin(url, response.headers["location"])
                    await _drain(response)
                    continue
                if response.is_error:
                    await _drain(response)
                response.raise_for_status()
                data = await _read(response)
                return Resource(url, data)
        raise FetchError("Too many redirects")

    async def _host(self, url: httpx2.URL) -> _Host:
        if url.scheme not in {"https", "http"} or not url.host or url.userinfo:
            raise FetchError("Expected a public HTTP(S) URL")
        if url.port is not None or "%" in url.host:
            raise FetchError("Nonstandard port or scoped address")
        name = url.raw_host.decode("ascii")
        if name not in self._hosts:
            address = await _resolve(name)
            if name not in self._hosts:
                self._hosts[name] = _Host(address, self._client())
        return self._hosts[name]

    def _client(self) -> httpx2.AsyncClient:
        read_timeout = self._timeout.total_seconds() / 2
        return httpx2.AsyncClient(
            verify=self._tls,
            trust_env=False,
            transport=self._transport,
            timeout=httpx2.Timeout(5, read=read_timeout),
        )


class HttpFetcher:
    def __init__(
        self,
        *,
        transport: httpx2.AsyncBaseTransport | None = None,
        timeout: timedelta = _DEFAULT_TIMEOUT,
    ):
        if not timedelta(0) < timeout <= timedelta(minutes=1):
            raise ValueError("Timeout must be positive and at most one minute")
        self._transport = transport
        self._timeout = timeout

    async def __call__(self, url: str) -> Resource:
        async with self.session() as fetch:
            return await fetch(url)

    @asynccontextmanager
    async def session(self) -> AsyncGenerator[HttpSession, None]:
        tls = await asyncio.to_thread(_tls_context)
        session = HttpSession(tls, transport=self._transport, timeout=self._timeout)
        try:
            yield session
        finally:
            await session.aclose()


@cache
def _tls_context() -> ssl.SSLContext:
    return httpx2.create_ssl_context(trust_env=False)


async def _resolve(name: str) -> str:
    loop = asyncio.get_running_loop()
    records = await loop.getaddrinfo(name, None, type=socket.SOCK_STREAM)
    addresses = [ip_address(record[4][0]) for record in records]
    if not addresses or any(not ip.is_global or ip.is_multicast for ip in addresses):
        raise FetchError("Non-public address")
    return str(min(addresses, key=lambda ip: ip.version))


async def _drain(response: httpx2.Response) -> None:
    length = response.headers.get("content-length", "")
    if (
        response.is_stream_consumed
        or not length.isdecimal()
        or int(length) > _MAX_DRAINED_BYTES
    ):
        return
    with suppress(httpx2.TransportError):
        async for _ in response.aiter_raw():
            pass


async def _read(response: httpx2.Response) -> bytes:
    encoding = response.headers.get("content-encoding", "identity").lower()
    if encoding not in {"identity", "gzip"}:
        raise FetchError("Unexpected content encoding")
    data = bytearray()
    chunks = (
        response.aiter_bytes() if response.is_stream_consumed else response.aiter_raw()
    )
    async for chunk in chunks:
        if len(data) + len(chunk) > _MAX_BYTES:
            raise FetchError("Response too large")
        data.extend(chunk)
    if encoding == "gzip":
        return await asyncio.to_thread(_inflate, data)
    return bytes(data)


def _inflate(data: bytearray) -> bytes:
    decoder = zlib.decompressobj(wbits=31)
    try:
        body = decoder.decompress(data, _MAX_BYTES + 1)
    except zlib.error as exc:
        raise FetchError("Invalid gzip") from exc
    if len(body) > _MAX_BYTES or not decoder.eof or decoder.unused_data:
        raise FetchError("Invalid or oversized gzip")
    return body
