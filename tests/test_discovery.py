import socket
from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image

from logoify import FetchError, Logoify, LogoNotFound, Resource, SiteUnreachable, Source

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


async def test_wix_portal_links_keep_encoded_transform_and_choose_apple(tmp_path):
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
    logo = await Logoify(fetcher=pages, cache_dir=tmp_path).find("example.org")
    assert logo.url == apple
    assert logo.source == Source.APPLE
    assert logo.size == 180
    assert PROVIDER not in pages.calls


async def test_linked_vector_stops_before_other_downloads(tmp_path):
    pages = Pages(
        {
            HOME: (FIXTURES / "index.html").read_bytes(),
            HOME + "icon.svg": (FIXTURES / "icon.svg").read_bytes(),
        }
    )
    logo = await Logoify(fetcher=pages, cache_dir=tmp_path).find("example.org")
    assert logo.url == HOME + "icon.svg"
    assert pages.calls == [HOME, HOME + "icon.svg"]


async def test_apple_size_variant_supersedes_small_favicon(tmp_path):
    pages = Pages(
        {
            HOME: b"<html></html>",
            HOME + "favicon.ico": (FIXTURES / "depths.ico").read_bytes(),
            HOME + "apple-touch-icon-180x180.png": (FIXTURES / "180.png").read_bytes(),
        }
    )
    logo = await Logoify(fetcher=pages, cache_dir=tmp_path).find("example.org")
    assert logo.size == 180
    assert logo.source == Source.APPLE
    assert PROVIDER not in pages.calls


async def test_metadata_must_be_square(tmp_path):
    pages = Pages(
        {
            HOME: b'<meta itemprop="image" content="/photo.svg">',
            HOME
            + "photo.svg": b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 300 100"><rect width="300" height="100"/></svg>',
        }
    )
    with pytest.raises(LogoNotFound) as failure:
        await Logoify(fetcher=pages, cache_dir=tmp_path, allow_external=False).find(
            "example.org"
        )
    assert not failure.value.candidates


@pytest.mark.parametrize(
    ("markup", "source"),
    [
        ('<meta itemprop="image" content="/asset">', Source.METADATA),
        ('<meta name="msapplication-TileImage" content="/asset">', Source.TILE),
        ('<link rel="mask-icon" href="/asset">', Source.MASK),
    ],
)
async def test_secondary_sources(tmp_path, markup, source):
    pages = Pages(
        {HOME: markup.encode(), HOME + "asset": (FIXTURES / "128.png").read_bytes()}
    )
    logo = await Logoify(fetcher=pages, cache_dir=tmp_path).find("example.org")
    assert logo.source == source
    assert PROVIDER not in pages.calls


async def test_reuses_duplicate_links_and_does_not_disclose_a_local_reserve(tmp_path):
    pages = Pages(
        {
            HOME: b'<link rel="icon" href="/favicon.ico"><link rel="icon" href="/favicon.ico#foo">',
            HOME + "favicon.ico": (FIXTURES / "depths.ico").read_bytes(),
        }
    )
    client = Logoify(fetcher=pages, cache_dir=tmp_path)
    logo = await client.find("example.org")
    assert logo.size == 48
    assert pages.calls.count(HOME + "favicon.ico") == 1
    assert PROVIDER not in pages.calls
    with pytest.raises(LogoNotFound) as error:
        await client.find("example.org", min_size=64)
    assert [item.size for item in error.value.candidates] == [48]


async def test_forbidden_home_still_checks_origin_before_provider(tmp_path):
    pages = Pages({HOME + "favicon.ico": (FIXTURES / "favicon.ico").read_bytes()})
    logo = await Logoify(fetcher=pages, cache_dir=tmp_path).find("example.org")
    assert logo.source == Source.FAVICON
    assert PROVIDER not in pages.calls


async def test_external_cache_and_threshold_are_isolated(tmp_path):
    pages = Pages({PROVIDER: (FIXTURES / "depths.ico").read_bytes()})
    client = Logoify(fetcher=pages, cache_dir=tmp_path)
    logo = await client.find("example.org")
    assert logo.source == Source.GOOGLE
    assert logo.size == 48
    assert pages.calls[-1] == PROVIDER
    pages.calls.clear()
    cached = await client.find("example.org")
    assert cached.url == PROVIDER
    assert not pages.calls
    private = Logoify(fetcher=pages, cache_dir=tmp_path, allow_external=False)
    with pytest.raises(SiteUnreachable):
        await private.find("example.org")
    assert PROVIDER not in pages.calls


async def test_provider_cannot_override_explicit_size(tmp_path):
    pages = Pages({PROVIDER: (FIXTURES / "depths.ico").read_bytes()})
    client = Logoify(fetcher=pages, cache_dir=tmp_path)
    with pytest.raises(LogoNotFound) as failure:
        await client.find("example.org", min_size=64)
    assert [item.source for item in failure.value.candidates] == [Source.GOOGLE]


async def test_forbidden_host_with_small_provider_icon_checks_www_once(tmp_path):
    alternate = PROVIDER.replace("domain=example.org", "domain=www.example.org")
    pages = Pages(
        {
            PROVIDER: (FIXTURES / "32.png").read_bytes(),
            alternate: (FIXTURES / "128.png").read_bytes(),
        }
    )
    logo = await Logoify(fetcher=pages, cache_dir=tmp_path).find("example.org")
    assert logo.url == alternate
    assert pages.calls[-2:] == [PROVIDER, alternate]


async def test_rejected_network_target_stops_before_provider(tmp_path):
    calls = []

    async def blocked(url: str) -> Resource:
        calls.append(url)
        raise FetchError("Non-public address")

    with pytest.raises(SiteUnreachable):
        await Logoify(fetcher=blocked, cache_dir=tmp_path).find("example.org")
    assert calls == [HOME]


async def test_dns_failure_can_recover_through_www(tmp_path):
    async def fetch(url: str) -> Resource:
        if url == HOME:
            raise FetchError("No address") from socket.gaierror()
        if url == "https://www.example.org/":
            return Resource(url, b'<link rel="icon" href="/icon.svg">')
        assert url == "https://www.example.org/icon.svg"
        return Resource(url, (FIXTURES / "icon.svg").read_bytes())

    client = Logoify(fetcher=fetch, cache_dir=tmp_path, allow_external=False)
    logo = await client.find("example.org")
    assert logo.url == "https://www.example.org/icon.svg"


async def test_resolved_www_host_is_used_for_standard_icons_and_provider(tmp_path):
    async def fetch(url: str) -> Resource:
        if url == HOME:
            raise FetchError("No address") from socket.gaierror()
        if url.startswith("https://www.example.org/"):
            raise FetchError("Forbidden", status_code=403)
        assert url == PROVIDER.replace("domain=example.org", "domain=www.example.org")
        return Resource(url, (FIXTURES / "128.png").read_bytes())

    client = Logoify(fetcher=fetch, cache_dir=tmp_path)
    logo = await client.find("example.org")
    assert logo.source == Source.GOOGLE


async def test_read_timeout_can_use_the_last_resort(tmp_path):
    async def fetch(url: str) -> Resource:
        if url == HOME:
            raise FetchError("Slow site", read_timeout=True)
        assert url == PROVIDER
        return Resource(url, (FIXTURES / "128.png").read_bytes())

    client = Logoify(fetcher=fetch, cache_dir=tmp_path)
    logo = await client.find("example.org")
    assert logo.source == Source.GOOGLE
    with pytest.raises(SiteUnreachable):
        await Logoify(fetcher=fetch, cache_dir=tmp_path, allow_external=False).find(
            "example.org"
        )


async def test_shop_thumbnail_can_resolve_to_larger_original_with_version(tmp_path):
    original = HOME + "cdn/shop/files/example.png?v=123"
    small = original + "&width=32&crop=center&height=32"
    pages = Pages(
        {
            HOME: f'<link rel="icon" href="{small}">'.encode(),
            small: (FIXTURES / "32.png").read_bytes(),
            original: (FIXTURES / "128.png").read_bytes(),
        }
    )
    logo = await Logoify(fetcher=pages, cache_dir=tmp_path).find("example.org")
    assert pages.calls == [HOME, small, original]
    assert logo.size == 128


async def test_touch_png_is_preferred_over_mislabeled_jpeg(tmp_path):
    buffer = BytesIO()
    Image.new("RGB", (144, 144), "navy").save(buffer, format="JPEG")
    pages = Pages(
        {
            HOME: b'<link rel="apple-touch-icon" href="/large.png"><link rel="apple-touch-icon" href="/clean.png">',
            HOME + "large.png": buffer.getvalue(),
            HOME + "clean.png": (FIXTURES / "128.png").read_bytes(),
        }
    )
    logo = await Logoify(fetcher=pages, cache_dir=tmp_path).find("example.org")
    assert logo.url == HOME + "clean.png"


async def test_jpeg_icon_does_not_hide_a_larger_favicon(tmp_path):
    buffer = BytesIO()
    Image.new("RGB", (96, 96), "navy").save(buffer, format="JPEG")
    pages = Pages(
        {
            HOME: b'<link rel="icon" href="/asset.ico">',
            HOME + "asset.ico": buffer.getvalue(),
            HOME + "favicon.ico": (FIXTURES / "128.png").read_bytes(),
        }
    )
    logo = await Logoify(fetcher=pages, cache_dir=tmp_path).find("example.org")
    assert logo.source == Source.FAVICON
    assert logo.size == 128


async def test_signed_thumbnail_urls_are_never_rewritten(tmp_path):
    small = HOME + "cdn/shop/files/example.png?width=32&signature=abc"
    pages = Pages(
        {
            HOME: f'<link rel="icon" href="{small}">'.encode(),
            small: (FIXTURES / "32.png").read_bytes(),
        }
    )
    client = Logoify(fetcher=pages, cache_dir=tmp_path, allow_external=False)
    with pytest.raises(LogoNotFound):
        await client.find("example.org", min_size=64)
    assert HOME + "cdn/shop/files/example.png" not in pages.calls
