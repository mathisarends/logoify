import socket
from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image

from logoify import (
    FetchError,
    FileCache,
    Format,
    Logoify,
    LogoNotFound,
    Resource,
    SiteUnreachable,
    Source,
)
from logoify.images import render

FIXTURES = Path(__file__).parent / "fixtures"
HOME = "https://example.org/"
PROVIDER = "https://www.google.com/s2/favicons?domain=example.org&sz=128"


class Pages:
    def __init__(self, resources: dict[str, bytes]):
        self.resources = resources
        self.calls: list[str] = []

    async def __call__(self, url: str) -> Resource:
        self.calls.append(url)
        if url not in self.resources:
            raise FetchError("Forbidden", status_code=403)
        return Resource(url, self.resources[url])


async def test_wix_portal_links_keep_encoded_transform_and_choose_apple():
    root = "https://cdn.test/media/example%7Emv2.png/v1/fill/"
    apple = root + "w_180%2Ch_180/icon.png"
    pages = Pages(
        {
            HOME: (FIXTURES / "portal.html").read_bytes(),
            root + "w_32%2Ch_32/icon.png": (FIXTURES / "32.png").read_bytes(),
            root + "w_192%2Ch_192/icon.png": (FIXTURES / "128.png").read_bytes(),
            apple: (FIXTURES / "180.png").read_bytes(),
        }
    )
    logo = await Logoify(fetcher=pages).find("example.org")
    assert logo.url == apple
    assert logo.source == Source.APPLE
    assert logo.size == 180
    assert PROVIDER not in pages.calls


async def test_linked_vector_stops_before_other_downloads():
    pages = Pages(
        {
            HOME: (FIXTURES / "index.html").read_bytes(),
            HOME + "icon.svg": (FIXTURES / "icon.svg").read_bytes(),
        }
    )
    logo = await Logoify(fetcher=pages).find("example.org")
    assert logo.url == HOME + "icon.svg"
    assert pages.calls == [HOME, HOME + "icon.svg"]


async def test_apple_size_variant_supersedes_small_favicon():
    pages = Pages(
        {
            HOME: b"<html></html>",
            HOME + "favicon.ico": (FIXTURES / "depths.ico").read_bytes(),
            HOME + "apple-touch-icon-180x180.png": (FIXTURES / "180.png").read_bytes(),
        }
    )
    logo = await Logoify(fetcher=pages).find("example.org")
    assert logo.size == 180
    assert logo.source == Source.APPLE
    assert PROVIDER not in pages.calls


async def test_metadata_must_be_square():
    pages = Pages(
        {
            HOME: b'<meta itemprop="image" content="/photo.svg">',
            HOME
            + "photo.svg": b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 300 100"><rect width="300" height="100"/></svg>',
        }
    )
    with pytest.raises(LogoNotFound) as failure:
        await Logoify(fetcher=pages, allow_external=False).find("example.org")
    assert not failure.value.candidates


@pytest.mark.parametrize(
    ("markup", "source"),
    [
        ('<meta itemprop="image" content="/asset">', Source.METADATA),
        ('<meta name="msapplication-TileImage" content="/asset">', Source.TILE),
        ('<link rel="mask-icon" href="/asset">', Source.MASK),
    ],
)
async def test_secondary_sources(markup, source):
    pages = Pages(
        {HOME: markup.encode(), HOME + "asset": (FIXTURES / "128.png").read_bytes()}
    )
    logo = await Logoify(fetcher=pages).find("example.org")
    assert logo.source == source
    assert PROVIDER not in pages.calls


async def test_reuses_duplicate_links_and_does_not_disclose_a_local_reserve():
    pages = Pages(
        {
            HOME: b'<link rel="icon" href="/favicon.ico"><link rel="icon" href="/favicon.ico#foo">',
            HOME + "favicon.ico": (FIXTURES / "depths.ico").read_bytes(),
        }
    )
    client = Logoify(fetcher=pages)
    logo = await client.find("example.org")
    assert logo.size == 48
    assert pages.calls.count(HOME + "favicon.ico") == 1
    assert PROVIDER not in pages.calls
    with pytest.raises(LogoNotFound) as error:
        await client.find("example.org", min_size=64)
    assert [item.size for item in error.value.candidates] == [48]


async def test_forbidden_home_still_checks_origin_before_provider():
    pages = Pages({HOME + "favicon.ico": (FIXTURES / "favicon.ico").read_bytes()})
    logo = await Logoify(fetcher=pages).find("example.org")
    assert logo.source == Source.FAVICON
    assert PROVIDER not in pages.calls


async def test_external_cache_and_threshold_are_isolated(tmp_path):
    pages = Pages({PROVIDER: (FIXTURES / "depths.ico").read_bytes()})
    client = Logoify(fetcher=pages, cache=FileCache(tmp_path))
    logo = await client.find("example.org")
    assert logo.source == Source.GOOGLE
    assert logo.size == 48
    assert pages.calls[-1] == PROVIDER
    pages.calls.clear()
    cached = await client.find("example.org")
    assert cached.url == PROVIDER
    assert not pages.calls
    private = Logoify(fetcher=pages, cache=FileCache(tmp_path), allow_external=False)
    with pytest.raises(SiteUnreachable):
        await private.find("example.org")
    assert PROVIDER not in pages.calls


async def test_provider_cannot_override_explicit_size():
    pages = Pages({PROVIDER: (FIXTURES / "depths.ico").read_bytes()})
    client = Logoify(fetcher=pages)
    with pytest.raises(LogoNotFound) as failure:
        await client.find("example.org", min_size=64)
    assert [item.source for item in failure.value.candidates] == [Source.GOOGLE]


async def test_forbidden_host_with_small_provider_icon_checks_www_once():
    alternate = PROVIDER.replace("domain=example.org", "domain=www.example.org")
    pages = Pages(
        {
            PROVIDER: (FIXTURES / "32.png").read_bytes(),
            alternate: (FIXTURES / "128.png").read_bytes(),
        }
    )
    logo = await Logoify(fetcher=pages).find("example.org")
    assert logo.url == alternate
    assert pages.calls[-2:] == [PROVIDER, alternate]


async def test_rejected_network_target_stops_before_provider():
    calls = []

    async def blocked(url: str) -> Resource:
        calls.append(url)
        raise FetchError("Non-public address")

    with pytest.raises(SiteUnreachable):
        await Logoify(fetcher=blocked).find("example.org")
    assert calls == [HOME]


async def test_dns_failure_can_recover_through_www():
    async def fetch(url: str) -> Resource:
        if url == HOME:
            raise FetchError("No address") from socket.gaierror()
        if url == "https://www.example.org/":
            return Resource(url, b'<link rel="icon" href="/icon.svg">')
        assert url == "https://www.example.org/icon.svg"
        return Resource(url, (FIXTURES / "icon.svg").read_bytes())

    client = Logoify(fetcher=fetch, allow_external=False)
    logo = await client.find("example.org")
    assert logo.url == "https://www.example.org/icon.svg"


async def test_resolved_www_host_is_used_for_standard_icons_and_provider():
    async def fetch(url: str) -> Resource:
        if url == HOME:
            raise FetchError("No address") from socket.gaierror()
        if url.startswith("https://www.example.org/"):
            raise FetchError("Forbidden", status_code=403)
        assert url == PROVIDER.replace("domain=example.org", "domain=www.example.org")
        return Resource(url, (FIXTURES / "128.png").read_bytes())

    client = Logoify(fetcher=fetch)
    logo = await client.find("example.org")
    assert logo.source == Source.GOOGLE


async def test_read_timeout_can_use_the_last_resort():
    async def fetch(url: str) -> Resource:
        if url == HOME:
            raise FetchError("Slow site", read_timeout=True)
        assert url == PROVIDER
        return Resource(url, (FIXTURES / "128.png").read_bytes())

    client = Logoify(fetcher=fetch)
    logo = await client.find("example.org")
    assert logo.source == Source.GOOGLE
    with pytest.raises(SiteUnreachable):
        await Logoify(fetcher=fetch, allow_external=False).find("example.org")


async def test_shop_thumbnail_can_resolve_to_larger_original_with_version():
    original = HOME + "cdn/shop/files/example.png?v=123"
    small = original + "&width=32&crop=center&height=32"
    pages = Pages(
        {
            HOME: f'<link rel="icon" href="{small}">'.encode(),
            small: (FIXTURES / "32.png").read_bytes(),
            original: (FIXTURES / "128.png").read_bytes(),
        }
    )
    logo = await Logoify(fetcher=pages).find("example.org")
    assert pages.calls == [HOME, small, original]
    assert logo.size == 128


async def test_touch_png_is_preferred_over_mislabeled_jpeg():
    buffer = BytesIO()
    Image.new("RGB", (144, 144), "navy").save(buffer, format="JPEG")
    pages = Pages(
        {
            HOME: b'<link rel="apple-touch-icon" href="/large.png"><link rel="apple-touch-icon" href="/clean.png">',
            HOME + "large.png": buffer.getvalue(),
            HOME + "clean.png": (FIXTURES / "128.png").read_bytes(),
        }
    )
    logo = await Logoify(fetcher=pages).find("example.org")
    assert logo.url == HOME + "clean.png"


async def test_jpeg_icon_does_not_hide_a_larger_favicon():
    buffer = BytesIO()
    Image.new("RGB", (96, 96), "navy").save(buffer, format="JPEG")
    pages = Pages(
        {
            HOME: b'<link rel="icon" href="/asset.ico">',
            HOME + "asset.ico": buffer.getvalue(),
            HOME + "favicon.ico": (FIXTURES / "128.png").read_bytes(),
        }
    )
    logo = await Logoify(fetcher=pages).find("example.org")
    assert logo.source == Source.FAVICON
    assert logo.size == 128


async def test_signed_thumbnail_urls_are_never_rewritten():
    small = HOME + "cdn/shop/files/example.png?width=32&signature=abc"
    pages = Pages(
        {
            HOME: f'<link rel="icon" href="{small}">'.encode(),
            small: (FIXTURES / "32.png").read_bytes(),
        }
    )
    client = Logoify(fetcher=pages, allow_external=False)
    with pytest.raises(LogoNotFound):
        await client.find("example.org", min_size=64)
    assert HOME + "cdn/shop/files/example.png" not in pages.calls


async def test_guess_needs_a_matching_original():
    pages = Pages(
        {
            HOME: b'<link rel="icon" href="/small.png">',
            HOME + "small.png": (FIXTURES / "32.png").read_bytes(),
            "https://app.example.org/": b'<link rel="icon" href="/other.svg">',
            "https://app.example.org/other.svg": (FIXTURES / "icon.svg").read_bytes(),
        }
    )
    logo = await Logoify(fetcher=pages).find("example.org")
    assert logo.small
    assert pages.calls.index(PROVIDER) < pages.calls.index("https://app.example.org/")


async def test_matching_app_icon_recovers_small_favicon():
    buffer = BytesIO()
    with Image.open(FIXTURES / "32.png") as original:
        original.resize((128, 128)).save(buffer, format="PNG")
    pages = Pages(
        {
            HOME: b'<link rel="icon" href="/small.png">',
            HOME + "small.png": (FIXTURES / "32.png").read_bytes(),
            "https://app.example.org/": b'<link rel="icon" href="/large.png">',
            "https://app.example.org/large.png": buffer.getvalue(),
        }
    )
    logo = await Logoify(fetcher=pages).find("example.org")
    assert logo.source == Source.PORTAL
    assert logo.size == 128


async def test_linked_store_follows_only_the_public_root():
    pages = Pages(
        {
            HOME: b'<a href="https://store.example.org.unrelated.test/">bad</a><a href="https://store.example.org/items?ref=x">store</a>',
            "https://store.example.org/": b'<link rel="manifest" href="/web.json">',
            "https://store.example.org/web.json": b'{"icons":[{"src":"/large.png"}]}',
            "https://store.example.org/large.png": (FIXTURES / "180.png").read_bytes(),
        }
    )
    client = Logoify(fetcher=pages, allow_external=False)
    logo = await client.find("example.org")
    assert logo.source == Source.PORTAL
    assert logo.size == 180
    assert PROVIDER not in pages.calls
    assert "https://store.example.org.unrelated.test/" not in pages.calls


async def test_redirect_to_parent_brand_prefers_linked_product_portal():
    async def website(url: str) -> Resource:
        if url == HOME:
            return Resource(
                "https://parent.test/example",
                b'<link rel="icon" href="/parent.svg"><a href="https://admin.example.org/login">Login</a>',
            )
        if url == "https://admin.example.org/":
            return Resource(url, b'<link rel="apple-touch-icon" href="/apple.png">')
        assert url == "https://admin.example.org/apple.png"
        return Resource(url, (FIXTURES / "180.png").read_bytes())

    client = Logoify(fetcher=website)
    logo = await client.find("example.org")
    assert logo.source == Source.PORTAL


async def test_official_play_link_is_canonicalized_and_opt_out_blocks_it():
    store = "https://play.google.com/store/apps/details?id=com.example.app"
    cdn = "https://play-lh.googleusercontent.com/mark"
    pages = Pages(
        {
            HOME: f'<a href="{store}&track=ignored">App</a>'.encode(),
            store: f'<meta property="og:image" content="{cdn}">'.encode(),
            cdn: (FIXTURES / "512.png").read_bytes(),
        }
    )
    private = Logoify(fetcher=pages, allow_external=False)
    with pytest.raises(LogoNotFound):
        await private.find("example.org")
    assert store not in pages.calls
    logo = await Logoify(fetcher=pages).find("example.org")
    assert pages.calls.index(PROVIDER) < pages.calls.index(store)
    assert logo.source == Source.PLAY
    assert logo.size == 512


async def test_app_from_different_publisher_is_ignored():
    store = "https://play.google.com/store/apps/details?id=com.notexample.app"
    pages = Pages({HOME: f'<a href="{store}">App</a>'.encode()})
    with pytest.raises(LogoNotFound):
        await Logoify(fetcher=pages).find("example.org")
    assert store not in pages.calls


TINY_MARK = b"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 40 40">
<rect width="40" height="40" rx="8" fill="#e00"/>
<path d="M18 40V10h12v6h-6v24z" fill="#fff"/></svg>"""


def _shrunk(svg: bytes) -> bytes:
    with Image.open(BytesIO(render(svg, size=512, output=Format.PNG))) as image:
        buffer = BytesIO()
        image.resize((16, 16)).save(buffer, format="PNG")
    return buffer.getvalue()


def _styled_site(mark: bytes) -> Pages:
    return Pages(
        {
            HOME: b'<link rel="icon" href="/tiny.png">'
            b'<link rel="stylesheet" href="/css/site.css">',
            HOME + "tiny.png": _shrunk(TINY_MARK.replace(b"#e00", b"#f00")),
            HOME + "css/site.css": b".hero{background:url(hero.png)}"
            b".logo{background:url('../img/logo-xs.svg?v=1') no-repeat}",
            HOME + "img/logo-xs.svg?v=1": mark,
        }
    )


@pytest.mark.parametrize("min_size", [None, 64])
async def test_stylesheet_mark_replaces_matching_tiny_icon(min_size):
    pages = _styled_site(TINY_MARK)
    logo = await Logoify(fetcher=pages).find("example.org", min_size=min_size)
    assert logo.url == HOME + "img/logo-xs.svg?v=1"
    assert logo.source == Source.SYMBOL
    assert not logo.small
    assert HOME + "css/hero.png" not in pages.calls


@pytest.mark.parametrize(
    "mark",
    [
        (FIXTURES / "icon.svg").read_bytes(),
        TINY_MARK.replace(b"#e00", b"#00e"),
        b"not an image",
    ],
    ids=["other-shape", "other-color", "broken"],
)
async def test_unrelated_stylesheet_mark_keeps_tiny_icon(mark):
    pages = _styled_site(mark)
    logo = await Logoify(fetcher=pages).find("example.org")
    assert HOME + "img/logo-xs.svg?v=1" in pages.calls
    assert logo.url == HOME + "tiny.png"
    assert logo.small


async def test_square_site_mark_after_icon_sources_fail():
    pages = Pages(
        {
            HOME: b'<img class="sidebar-logo" alt="Logo" src="/square.png">',
            HOME + "square.png": (FIXTURES / "128.png").read_bytes(),
        }
    )
    client = Logoify(fetcher=pages)
    result = await client.find("example.org")
    assert result.source == Source.SYMBOL
    assert pages.calls.index(PROVIDER) < pages.calls.index(result.url)
