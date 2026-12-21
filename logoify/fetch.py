import asyncio
import socket
import zlib
from dataclasses import dataclass
from datetime import timedelta
from ipaddress import ip_address
from typing import Protocol
from urllib.parse import urljoin

import httpx2

_MAX_BYTES = 4 * 1024 * 1024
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
        try:
            async with asyncio.timeout(self._timeout.total_seconds()):
                return await self._download(url)
        except httpx2.HTTPStatusError as exc:
            status = exc.response.status_code
            raise FetchError(f"HTTP {status} for {url}", status_code=status) from exc
        except httpx2.ReadTimeout as exc:
            raise FetchError(f"Read timed out for {url}", read_timeout=True) from exc
        except (OSError, ValueError, httpx2.HTTPError, httpx2.InvalidURL) as exc:
            raise FetchError(f"Cannot fetch {url}") from exc

    async def _download(self, url: str) -> Resource:
        limits = httpx2.Limits(max_keepalive_connections=0)
        read_timeout = self._timeout.total_seconds() / 2
        async with httpx2.AsyncClient(
            trust_env=False,
            limits=limits,
            transport=self._transport,
            timeout=httpx2.Timeout(5, read=read_timeout),
        ) as client:
            for _ in range(_MAX_REDIRECTS + 1):
                target = httpx2.URL(url)
                address = await _resolve(target)
                headers = {
                    "Host": target.netloc.decode("ascii"),
                    "Accept-Encoding": "gzip",
                    "User-Agent": "logoify/0.1 (+https://github.com/mathisarends/logoify)",
                }
                extensions = {"sni_hostname": target.raw_host.decode("ascii")}
                client.cookies.clear()
                async with client.stream(
                    "GET",
                    target.copy_with(host=address),
                    headers=headers,
                    extensions=extensions,
                ) as response:
                    if response.has_redirect_location:
                        url = urljoin(url, response.headers["location"])
                        continue
                    response.raise_for_status()
                    data = await _read(response)
                    return Resource(url, data)
        raise FetchError("Too many redirects")


async def _resolve(url: httpx2.URL) -> str:
    if url.scheme not in {"https", "http"} or not url.host or url.userinfo:
        raise FetchError("Expected a public HTTP(S) URL")
    if url.port is not None or "%" in url.host:
        raise FetchError("Nonstandard port or scoped address")
    loop = asyncio.get_running_loop()
    records = await loop.getaddrinfo(
        url.raw_host.decode("ascii"), None, type=socket.SOCK_STREAM
    )
    addresses = [ip_address(record[4][0]) for record in records]
    if not addresses or any(not ip.is_global or ip.is_multicast for ip in addresses):
        raise FetchError("Non-public address")
    return str(min(addresses, key=lambda ip: ip.version))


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
