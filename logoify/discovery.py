import asyncio
import socket
from collections.abc import Iterable
from itertools import chain
from typing import NamedTuple
from urllib.parse import urljoin, urlsplit

from .errors import LogoNotFound, SiteUnreachable
from .fetch import Fetcher, FetchError, HttpSession, Resource
from .images import Format, inspect_image, matches_icon, matches_mark
from .markup import (
    Link,
    alternative_links,
    image_marks,
    manifest_links,
    original_links,
    page_links,
    play_icon,
    related_site,
    stylesheet_marks,
    stylesheet_urls,
)
from .models import SMALL_LIMIT, Logo, Source

_PARALLEL_ICONS = 4
_MAX_MARKS = 8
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
    minimum = SMALL_LIMIT if min_size is None else min_size
    if (
        isinstance(fetch, HttpSession)
        and domain.count(".") == 1
        and _public_domain(domain)
    ):
        fetch.prefetch(f"https://www.{domain}/")
    host, page = await _homepage(domain, fetch)
    best = await search.primary(host, page, min_size)
    if best is not None:
        return best
    if allow_external and _public_domain(host):
        external = await search.external(
            host, minimum, failed=isinstance(page, FetchError)
        )
        if external is not None:
            return external
    if isinstance(page, Resource):
        alternate = await search.alternatives(
            page, domain, minimum, allow_external=allow_external
        )
        if alternate is not None:
            return alternate
        mark = await search.matching_mark(page, minimum)
        if mark is not None:
            return mark
    small = search.best(_MINIMUM_SIZE) if min_size is None else None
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

    async def primary(
        self, host: str, page: Resource | FetchError, min_size: int | None
    ) -> Logo | None:
        preferred = _PREFERRED_SIZE if min_size is None else min_size
        minimum = SMALL_LIMIT if min_size is None else min_size
        if isinstance(page, Resource):
            product = await self.product(page, host, minimum)
            if product is not None:
                return product
            await self._website(page, preferred)
        elif page.status_code in {403, 404}:
            await self.collect(_standard(f"https://{host}/"))
        selected = self.best(preferred)
        return selected if selected is not None else self._largest(minimum)

    async def _website(self, page: Resource, preferred: int) -> None:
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

    async def product(self, page: Resource, domain: str, minimum: int) -> Logo | None:
        url = urlsplit(page.url)
        root = domain.removeprefix("www.")
        if (
            url.hostname in {root, f"www.{root}"}
            or url.path.strip("/") != root.split(".")[0]
        ):
            return None
        site = await asyncio.to_thread(related_site, page, domain)
        if site is None:
            return None
        return await self.portal(site, minimum)

    async def alternatives(
        self, page: Resource, domain: str, minimum: int, *, allow_external: bool
    ) -> Logo | None:
        site = await asyncio.to_thread(related_site, page, domain)
        if site is not None:
            portal = await self.portal(site, minimum)
            if portal is not None:
                return portal
        links = await asyncio.to_thread(alternative_links, page, domain)
        for link in links:
            if link.source == Source.PLAY and not allow_external:
                continue
            icon = await _candidate(link, self._fetch)
            if icon is not None and (icon.format == Format.SVG or icon.size >= minimum):
                return icon
        if site is not None or not allow_external:
            return None
        reference = self.best(_MINIMUM_SIZE)
        if reference is None or not reference.small:
            return None
        return await self._matching_app(domain, reference, minimum)

    async def _matching_app(
        self, domain: str, reference: Logo, minimum: int
    ) -> Logo | None:
        root = domain.removeprefix("www.")
        if (
            root.count(".") != 1
            or not _public_domain(root)
            or reference.source == Source.GOOGLE
        ):
            return None
        icon = await self.portal(f"https://app.{root}/", minimum)
        if icon is None:
            return None
        matches = await asyncio.to_thread(matches_icon, reference.data, icon.data)
        return icon if matches else None

    async def matching_mark(self, page: Resource, minimum: int) -> Logo | None:
        reference = self.best(_MINIMUM_SIZE)
        if reference is None or reference.source == Source.GOOGLE:
            return None
        styles = await asyncio.to_thread(stylesheet_urls, page)
        lookups = [self._stylesheet(url) for url in styles]
        sheets = await asyncio.gather(*lookups)
        images = await asyncio.to_thread(image_marks, page)
        links = list(dict.fromkeys(chain(*sheets, images)))[:_MAX_MARKS]
        for offset in range(0, len(links), _PARALLEL_ICONS):
            batch = links[offset : offset + _PARALLEL_ICONS]
            requests = [_candidate(link, self._fetch) for link in batch]
            for mark in await asyncio.gather(*requests):
                if mark is None or (mark.format != Format.SVG and mark.size < minimum):
                    continue
                if await asyncio.to_thread(matches_mark, reference.data, mark.data):
                    return mark
        return None

    async def _stylesheet(self, url: str) -> list[Link]:
        try:
            sheet = await self._fetch(url)
        except (FetchError, OSError):
            return []
        return await asyncio.to_thread(stylesheet_marks, sheet)

    async def portal(self, site: str, minimum: int) -> Logo | None:
        if site in self._visited:
            return None
        self._visited.add(site)
        try:
            page = await self._fetch(site)
        except (FetchError, OSError):
            return None
        if urlsplit(page.url).hostname != urlsplit(site).hostname:
            return None
        search = _Search(self._fetch)
        links = await asyncio.to_thread(page_links, page)
        icons = [link for link in links if link.source in {Source.APPLE, Source.ICON}]
        manifest = next(
            (link.url for link in links if link.source == Source.MANIFEST), None
        )
        if manifest:
            entries = await search._manifest(manifest)
            icons.extend(entries)
        await search.collect(icons[:6])
        best = search.best(minimum)
        return best.model_copy(update={"source": Source.PORTAL}) if best else None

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

    def _largest(self, minimum: int) -> Logo | None:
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
        if link.source == Source.PLAY:
            url = await asyncio.to_thread(play_icon, resource)
            if url is None:
                return None
            resource = await fetch(url)
        info = await asyncio.to_thread(inspect_image, resource.data)
    except (FetchError, OSError, ValueError, RuntimeError, OverflowError, SyntaxError):
        return None
    if (
        link.source in {Source.METADATA, Source.PLAY, Source.SYMBOL}
        and info.width != info.height
    ):
        return None
    return Logo(
        data=resource.data,
        format=info.format,
        width=info.width,
        height=info.height,
        source=link.source,
        url=resource.url,
    )
