import asyncio
import json
from dataclasses import dataclass
from typing import NamedTuple
from urllib.parse import urljoin

from selectolax.lexbor import LexborHTMLParser

from logoify.errors import LogoNotFound, SiteUnreachable
from logoify.fetch import Fetcher, FetchError, Resource
from logoify.images import Format, inspect_image
from logoify.models import Logo, Source

_MAX_LINKS = 24
_PARALLEL_ICONS = 4


@dataclass(frozen=True)
class _Link:
    source: Source
    url: str


class _Rank(NamedTuple):
    priority: int
    negative_size: int


async def discover(domain: str, fetch: Fetcher, min_size: int) -> Logo:
    try:
        page = await fetch(f"https://{domain}/")
    except (FetchError, OSError) as exc:
        raise SiteUnreachable(domain) from exc
    links = await asyncio.to_thread(_links, page)
    assets = await _expand(links, fetch)
    candidates = await _collect(assets, fetch)
    valid = [
        icon
        for icon in candidates
        if icon.format == Format.SVG or icon.size >= min_size
    ]
    if valid:
        return min(valid, key=_rank)
    visited = {asset.url for asset in assets}
    for fallback in _fallbacks(page):
        if fallback.url in visited:
            continue
        icon = await _candidate(fallback, fetch)
        if icon is not None:
            if icon.size >= min_size or icon.format == Format.SVG:
                return icon
            candidates.append(icon)
    raise LogoNotFound(domain, tuple(candidates))


async def _collect(assets: list[_Link], fetch: Fetcher) -> list[Logo]:
    candidates: list[Logo] = []
    for offset in range(0, len(assets), _PARALLEL_ICONS):
        batch = assets[offset : offset + _PARALLEL_ICONS]
        requests = [_candidate(asset, fetch) for asset in batch]
        icons = await asyncio.gather(*requests)
        candidates.extend(icon for icon in icons if icon is not None)
    return candidates


def _fallbacks(page: Resource) -> list[_Link]:
    return [
        _Link(Source.APPLE, urljoin(page.url, "/apple-touch-icon.png")),
        _Link(Source.FAVICON, urljoin(page.url, "/favicon.ico")),
    ]


def _rank(icon: Logo) -> _Rank:
    if icon.source == Source.ICON and icon.format == Format.SVG:
        return _Rank(0, 0)
    priorities = {
        Source.MANIFEST: 1,
        Source.APPLE: 2,
        Source.ICON: 3,
        Source.MASKABLE: 4,
        Source.FAVICON: 5,
    }
    priority = priorities[icon.source]
    if icon.format == Format.ICO and icon.source == Source.ICON:
        priority = 5
    return _Rank(priority, -icon.size)


def _links(page: Resource) -> list[_Link]:
    tree = LexborHTMLParser(page.data)
    base = tree.css_first("base[href]")
    root = page.url if base is None else _join(page.url, base.attributes.get("href"))
    links = []
    for node in tree.css("link[rel][href]"):
        rel = node.attributes.get("rel")
        source = _source(rel) if rel else None
        url = _join(root, node.attributes.get("href"))
        if source and url:
            links.append(_Link(source, url))
        if len(links) == _MAX_LINKS:
            break
    return links


def _manifest(resource: Resource) -> list[_Link]:
    document = json.loads(resource.data)
    if not isinstance(document, dict) or not isinstance(document.get("icons"), list):
        return []
    links = []
    for entry in document["icons"][:_MAX_LINKS]:
        if not isinstance(entry, dict) or not isinstance(entry.get("src"), str):
            continue
        purposes = str(entry.get("purpose", "any")).lower().split()
        if "any" not in purposes and "maskable" not in purposes:
            continue
        source = Source.MANIFEST if "any" in purposes else Source.MASKABLE
        url = _join(resource.url, entry["src"])
        if url:
            links.append(_Link(source, url))
    return links


def _join(base: str, path: str | None) -> str:
    if not path or len(path) > 4096:
        return ""
    try:
        return urljoin(base, path.strip())
    except ValueError:
        return ""


def _source(rel: str) -> Source | None:
    tokens = set(rel.lower().split())
    if "manifest" in tokens:
        return Source.MANIFEST
    if "apple-touch-icon" in tokens or "apple-touch-icon-precomposed" in tokens:
        return Source.APPLE
    if "icon" in tokens:
        return Source.ICON
    return None


async def _expand(links: list[_Link], fetch: Fetcher) -> list[_Link]:
    assets = [link for link in links if link.source != Source.MANIFEST]
    manifest = next((link for link in links if link.source == Source.MANIFEST), None)
    if manifest:
        try:
            resource = await fetch(manifest.url)
            entries = await asyncio.to_thread(_manifest, resource)
            assets.extend(entries)
        except (FetchError, OSError, ValueError, RecursionError):
            pass
    return list(dict.fromkeys(assets))


async def _candidate(link: _Link, fetch: Fetcher) -> Logo | None:
    try:
        resource = await fetch(link.url)
        info = await asyncio.to_thread(inspect_image, resource.data)
    except (FetchError, OSError, ValueError, RuntimeError, OverflowError, SyntaxError):
        return None
    return Logo(
        data=resource.data,
        format=info.format,
        width=info.width,
        height=info.height,
        source=link.source,
        url=resource.url,
    )
