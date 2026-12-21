import asyncio
import socket
from collections.abc import Iterable
from typing import NamedTuple
from urllib.parse import urljoin

from logoify.errors import LogoNotFound, SiteUnreachable
from logoify.fetch import Fetcher, FetchError, Resource
from logoify.images import Format, inspect_image
from logoify.markup import Link, manifest_links, original_links, page_links
from logoify.models import SMALL_LIMIT, Logo, Source

_PARALLEL_ICONS = 4
_PREFERRED_SIZE = 64
_MINIMUM_SIZE = 16
_PRIORITY = {
    Source.MANIFEST: 1,
    Source.APPLE: 2,
    Source.ICON: 3,
    Source.TILE: 4,
    Source.MASK: 5,
    Source.MASKABLE: 6,
    Source.FAVICON: 7,
    Source.METADATA: 8,
    Source.GOOGLE: 9,
}


class _Rank(NamedTuple):
    priority: int
    jpeg_touch_icon: bool
    negative_size: int


async def discover(
    domain: str, fetch: Fetcher, min_size: int | None, *, allow_external: bool
) -> Logo:
    search = _Search(fetch)
    preferred = _PREFERRED_SIZE if min_size is None else min_size
    minimum = SMALL_LIMIT if min_size is None else min_size
    host, page = await _homepage(domain, fetch)
    if isinstance(page, FetchError):
        if page.status_code in {403, 404}:
            await search.collect(_standard(f"https://{host}/"))
    else:
        await search.website(page, preferred)
    best = search.best(preferred)
    if best is not None:
        return best
    reserve = search.largest(minimum)
    if reserve is not None:
        return reserve
    if allow_external and _public_domain(host):
        external = await search.external(
            host, minimum, failed=isinstance(page, FetchError)
        )
        if external is not None:
            return external
    if min_size is None:
        small = search.best(_MINIMUM_SIZE)
        if small is not None:
            return small
    if isinstance(page, FetchError) and not search.candidates:
        raise SiteUnreachable(domain) from page
    raise LogoNotFound(domain, tuple(search.candidates))


async def _homepage(domain: str, fetch: Fetcher) -> tuple[str, Resource | FetchError]:
    host = domain
    while True:
        try:
            return host, await fetch(f"https://{host}/")
        except FetchError as exc:
            if exc.status_code is not None or exc.read_timeout:
                return host, exc
            if (
                isinstance(exc.__cause__, socket.gaierror)
                and not host.startswith("www.")
                and _public_domain(host)
            ):
                host = f"www.{domain}"
                continue
            raise SiteUnreachable(domain) from exc
        except OSError as exc:
            raise SiteUnreachable(domain) from exc


class _Search:
    def __init__(self, fetch: Fetcher):
        self._fetch = fetch
        self._visited: set[str] = set()
        self.candidates: list[Logo] = []

    async def website(self, page: Resource, preferred: int) -> None:
        links = await asyncio.to_thread(page_links, page)
        await self.collect(
            link for link in links if link.source == Source.ICON and link.svg_hint
        )
        if any(icon.format == Format.SVG for icon in self.candidates):
            return
        assets = [
            link
            for link in links
            if link.source not in {Source.MANIFEST, Source.METADATA}
        ]
        manifests = [link.url for link in links if link.source == Source.MANIFEST]
        if manifests:
            entries = await self._manifest(manifests[0])
            assets.extend(entries)
        await self.collect(assets)
        selected = self.best(preferred)
        if selected is not None:
            if selected.format == Format.JPEG and selected.source == Source.ICON:
                await self.collect(
                    [Link(Source.FAVICON, urljoin(page.url, "/favicon.ico"))]
                )
            return
        originals = original_links(assets)
        if originals:
            await self.collect(originals)
            if self.best(preferred) is not None:
                return
        metadata = [link for link in links if link.source == Source.METADATA]
        await self.collect([*_standard(page.url), *metadata[:2]])
        if self.best(preferred) is not None:
            return
        extra = [
            Link(Source.ICON, urljoin(page.url, "/favicon.svg")),
            Link(Source.APPLE, urljoin(page.url, "/apple-touch-icon-180x180.png")),
        ]
        if not manifests:
            entries = await self._manifest(urljoin(page.url, "/site.webmanifest"))
            extra.extend(entries)
        await self.collect(extra)

    async def external(self, host: str, minimum: int, *, failed: bool) -> Logo | None:
        names = [host]
        if failed and host.count(".") == 1 and not host.startswith("www."):
            names.append(f"www.{host}")
        for name in names:
            url = f"https://www.google.com/s2/favicons?domain={name}&sz=128"
            await self.collect([Link(Source.GOOGLE, url)])
            candidate = self.best(minimum)
            if candidate is not None:
                return candidate
        return None

    async def collect(self, links: Iterable[Link]) -> None:
        assets = []
        for link in sorted(links, key=lambda item: _PRIORITY[item.source]):
            if link.url not in self._visited:
                self._visited.add(link.url)
                assets.append(link)
        for offset in range(0, len(assets), _PARALLEL_ICONS):
            batch = assets[offset : offset + _PARALLEL_ICONS]
            requests = [_candidate(asset, self._fetch) for asset in batch]
            icons = await asyncio.gather(*requests)
            self.candidates.extend(icon for icon in icons if icon is not None)

    def best(self, minimum: int) -> Logo | None:
        valid = (
            icon
            for icon in self.candidates
            if icon.format == Format.SVG or icon.size >= minimum
        )
        return min(valid, key=_rank, default=None)

    def largest(self, minimum: int) -> Logo | None:
        valid = (icon for icon in self.candidates if icon.size >= minimum)
        return max(valid, key=lambda icon: icon.size, default=None)

    async def _manifest(self, url: str) -> list[Link]:
        self._visited.add(url)
        try:
            resource = await self._fetch(url)
            return await asyncio.to_thread(manifest_links, resource)
        except (FetchError, OSError, ValueError, RecursionError):
            return []


def _standard(home: str) -> list[Link]:
    return [
        Link(Source.APPLE, urljoin(home, "/apple-touch-icon.png")),
        Link(Source.FAVICON, urljoin(home, "/favicon.ico")),
    ]


def _public_domain(domain: str) -> bool:
    _, separator, suffix = domain.rpartition(".")
    return (
        bool(separator)
        and suffix.isalpha()
        and suffix
        not in {
            "internal",
            "intranet",
            "local",
            "localhost",
            "localdomain",
            "invalid",
            "onion",
            "lan",
            "test",
            "example",
            "arpa",
        }
    )


def _rank(icon: Logo) -> _Rank:
    if icon.source == Source.ICON and icon.format == Format.SVG:
        return _Rank(0, jpeg_touch_icon=False, negative_size=0)
    priority = _PRIORITY[icon.source]
    if icon.format in {Format.ICO, Format.JPEG} and icon.source == Source.ICON:
        priority = _PRIORITY[Source.FAVICON]
    jpeg_touch_icon = icon.source == Source.APPLE and icon.format == Format.JPEG
    return _Rank(priority, jpeg_touch_icon, -icon.size)


async def _candidate(link: Link, fetch: Fetcher) -> Logo | None:
    try:
        resource = await fetch(link.url)
        info = await asyncio.to_thread(inspect_image, resource.data)
    except (FetchError, OSError, ValueError, RuntimeError, OverflowError, SyntaxError):
        return None
    if link.source == Source.METADATA and info.width != info.height:
        return None
    return Logo(
        data=resource.data,
        format=info.format,
        width=info.width,
        height=info.height,
        source=link.source,
        url=resource.url,
    )
