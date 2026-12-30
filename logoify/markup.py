import json
import re
from collections.abc import Iterable
from dataclasses import dataclass
from urllib.parse import parse_qsl, urldefrag, urlencode, urljoin, urlsplit

from selectolax.lexbor import LexborHTMLParser

from .fetch import Resource
from .models import Source

_MAX_LINKS = 24
_MAX_STYLESHEETS = 4
_CSS_URL = re.compile(r"""url\(\s*['"]?([^'")\s]+)""", re.IGNORECASE)
_MARK_FILE = re.compile(
    r"[^/]*(?:logo|signet|brand|favicon)[^/]*\.(?:svg|png|webp)", re.IGNORECASE
)


@dataclass(frozen=True, slots=True)
class Link:
    source: Source
    url: str
    svg_hint: bool = False


def page_links(page: Resource) -> list[Link]:
    tree = LexborHTMLParser(page.data)
    root = _base(tree, page)
    links: list[Link] = []
    for node in tree.css("link[href],meta[content]"):
        attrs = node.attributes
        source = _source(attrs.get("rel"), attrs.get("name"), attrs.get("itemprop"))
        if source is None:
            continue
        path = attrs.get("href") if node.tag == "link" else attrs.get("content")
        url = _join(root, path)
        if url:
            svg = attrs.get("type") == "image/svg+xml" or urlsplit(
                url
            ).path.lower().endswith(".svg")
            links.append(Link(source, url, svg_hint=svg))
        if len(links) == _MAX_LINKS:
            break
    return links


def manifest_links(resource: Resource) -> list[Link]:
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
            links.append(Link(source, url))
    return links


def original_links(assets: list[Link]) -> list[Link]:
    originals = []
    for link in assets:
        url = urlsplit(link.url)
        if not url.path.startswith("/cdn/shop/files/"):
            continue
        params = dict(parse_qsl(url.query, keep_blank_values=True))
        if params.keys() - {"crop", "width", "height", "v"}:
            continue
        if not {"width", "height"}.intersection(params):
            continue
        version = urlencode({"v": params["v"]}) if "v" in params else ""
        original = url._replace(query=version).geturl()
        originals.append(Link(link.source, original))
    return originals[:2]


def related_site(page: Resource, domain: str) -> str | None:
    root = domain.removeprefix("www.")
    matches = {
        f"{prefix}.{root}"
        for prefix in ("app", "admin", "controlcenter", "store", "portal")
    }
    tree = LexborHTMLParser(page.data)
    for node in tree.css("a[href]")[:500]:
        url = _join(page.url, node.attributes.get("href"))
        parsed = urlsplit(url)
        if parsed.scheme == "https" and parsed.netloc in matches:
            return f"https://{parsed.netloc}/"
    return None


def alternative_links(page: Resource, domain: str) -> list[Link]:
    tree = LexborHTMLParser(page.data)
    links: list[Link] = []
    for node in tree.css("img[src]")[:150]:
        attrs = node.attributes
        classes = (attrs.get("class") or "").lower().split()
        if "sidebar-logo" not in classes and "site-logo" not in classes:
            continue
        url = _join(page.url, attrs.get("src"))
        if url:
            links.append(Link(Source.SYMBOL, url))
            break
    brand = domain.removeprefix("www.").split(".")[0]
    for node in tree.css("a[href]")[:500]:
        url = _join(page.url, node.attributes.get("href"))
        app = _play_store(url, brand)
        if app:
            links.append(Link(Source.PLAY, app))
            break
    return links


def stylesheet_urls(page: Resource) -> list[str]:
    tree = LexborHTMLParser(page.data)
    root = _base(tree, page)
    urls = [
        _join(root, node.attributes.get("href"))
        for node in tree.css("link[href]")
        if "stylesheet" in (node.attributes.get("rel") or "").lower().split()
    ]
    return list(dict.fromkeys(filter(None, urls)))[:_MAX_STYLESHEETS]


def image_marks(page: Resource) -> list[Link]:
    tree = LexborHTMLParser(page.data)
    root = _base(tree, page)
    sources = [node.attributes.get("src") for node in tree.css("img[src]")[:150]]
    return _marks(root, sources)


def stylesheet_marks(sheet: Resource) -> list[Link]:
    return _marks(sheet.url, _CSS_URL.findall(sheet.data.decode(errors="ignore")))


def play_icon(page: Resource) -> str | None:
    if urlsplit(page.url).netloc != "play.google.com":
        return None
    tree = LexborHTMLParser(page.data)
    node = tree.css_first('meta[property="og:image"]')
    if node is None:
        return None
    url = _join(page.url, node.attributes.get("content"))
    if url.startswith("https://play-lh.googleusercontent.com/"):
        return url
    return None


def _play_store(url: str, brand: str) -> str | None:
    if not url.startswith("https://play.google.com/store/apps/details?"):
        return None
    package = dict(parse_qsl(urlsplit(url).query)).get("id", "")
    if not re.fullmatch(r"[a-zA-Z0-9_]+(?:\.[a-zA-Z0-9_]+)+", package):
        return None
    if len(brand) < 3 or brand not in package.lower().split("."):
        return None
    return f"https://play.google.com/store/apps/details?id={package}"


def _marks(base: str, paths: Iterable[str | None]) -> list[Link]:
    urls = dict.fromkeys(_join(base, path) for path in paths)
    return [
        Link(Source.SYMBOL, url)
        for url in urls
        if _MARK_FILE.fullmatch(urlsplit(url).path.rpartition("/")[2])
    ]


def _base(tree: LexborHTMLParser, page: Resource) -> str:
    node = tree.css_first("base[href]")
    root = _join(page.url, node.attributes.get("href")) if node else ""
    return root or page.url


def _join(base: str, path: str | None) -> str:
    if not path or len(path) > 4096 or not path.strip():
        return ""
    try:
        url = urldefrag(urljoin(base, path.strip())).url
        return url if urlsplit(url).scheme in {"https", "http"} else ""
    except ValueError:
        return ""


def _source(rel: str | None, name: str | None, itemprop: str | None) -> Source | None:
    tokens = set(rel.lower().split()) if rel else set()
    if "manifest" in tokens:
        return Source.MANIFEST
    if "apple-touch-icon" in tokens or "apple-touch-icon-precomposed" in tokens:
        return Source.APPLE
    if "icon" in tokens:
        return Source.ICON
    if "mask-icon" in tokens:
        return Source.MASK
    return _metadata(name, itemprop)


def _metadata(name: str | None, itemprop: str | None) -> Source | None:
    if name and name.lower() == "msapplication-tileimage":
        return Source.TILE
    if itemprop and itemprop.lower() in {"image", "logo"}:
        return Source.METADATA
    return None
