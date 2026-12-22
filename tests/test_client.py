import socket
from datetime import timedelta
from hashlib import sha256
from pathlib import Path
from urllib.parse import urlsplit

import httpx2
import pytest

from logoify import (
    FetchError,
    FileCache,
    Format,
    HttpFetcher,
    Logoify,
    LogoNotFound,
    Resource,
    SiteUnreachable,
    Source,
)

FIXTURES = Path(__file__).parent / "fixtures"


class Website:
    def __init__(self, *files: str):
        self.files = set(files)
        self.calls: list[str] = []

    async def __call__(self, url: str) -> Resource:
        self.calls.append(url)
        path = urlsplit(url)
        if path.hostname == "offline.test":
            raise FetchError("offline")
        if path.path == "/":
            return Resource(
                "https://cdn.test/company/", (FIXTURES / "index.html").read_bytes()
            )
        name = Path(path.path).name
        if name not in self.files:
            raise FetchError("missing")
        return Resource(url, (FIXTURES / name).read_bytes())


@pytest.mark.parametrize(
    ("files", "source", "name"),
    [
        (["icon.svg", "site.webmanifest", "192.png"], Source.ICON, "icon.svg"),
        (
            ["site.webmanifest", "192.png", "512.png", "64.png", "180.png"],
            Source.MANIFEST,
            "192.png",
        ),
        (["site.webmanifest", "512.png", "180.png", "96.png"], Source.APPLE, "180.png"),
        (["32.png", "96.png", "favicon.ico"], Source.ICON, "96.png"),
        (["site.webmanifest", "512.png"], Source.MASKABLE, "512.png"),
        (["favicon.ico"], Source.FAVICON, "favicon.ico"),
    ],
)
async def test_real_dimensions_and_priority(files, source, name):
    client = Logoify(fetcher=Website(*files))
    logo = await client.find("example.org")
    assert logo.source == source
    assert logo.data == (FIXTURES / name).read_bytes()


async def test_manifest_paths_use_final_page_and_manifest_urls():
    client = Logoify(fetcher=Website("site.webmanifest", "192.png"))
    logo = await client.find("example.org")
    assert logo.url == "https://cdn.test/company/app/192.png"


async def test_too_small_keeps_candidates_and_does_not_reuse_permissive_cache(tmp_path):
    client = Logoify(cache=FileCache(tmp_path), fetcher=Website("32.png"))
    logo = await client.find("example.org")
    assert logo.size == 32
    assert logo.small
    with pytest.raises(LogoNotFound) as failure:
        await client.find("example.org", min_size=48)
    assert [item.size for item in failure.value.candidates] == [32]


async def test_failed_domain_does_not_stop_batch():
    async with Logoify(fetcher=Website("96.png")) as client:
        results = {
            r.domain: r
            async for r in client.find_many(
                ["offline.test", "bad/path", "example.org"], concurrency=2
            )
        }
    assert isinstance(results["offline.test"].error, SiteUnreachable)
    assert isinstance(results["bad/path"].error, ValueError)
    assert results["example.org"].logo is not None


async def test_disk_hit_uses_current_renderer(tmp_path):
    first = Logoify(cache=FileCache(tmp_path), fetcher=Website("96.png"))
    await first.find("Example.ORG.")
    offline = Website()
    custom = (FIXTURES / "64.png").read_bytes()

    def render(data: bytes, *, size: int, output: Format) -> bytes:
        assert (size, output) == (144, Format.PNG)
        return custom

    client = Logoify(cache=FileCache(tmp_path), fetcher=offline, upscaler=render)
    logo = await client.find("example.org")
    assert offline.calls == []
    assert (await logo.to_png(144)).data == custom


async def test_without_a_cache_each_lookup_is_fresh_and_nothing_is_written(
    tmp_path, monkeypatch
):
    for variable in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(variable, str(tmp_path))
    source = Website("96.png")
    client = Logoify(fetcher=source)
    await client.find("example.org")
    calls = len(source.calls)
    await client.find("example.org")
    assert len(source.calls) == 2 * calls
    assert not list(tmp_path.iterdir())


async def test_expired_cache_fetches_new_original(tmp_path):
    first = Logoify(cache=FileCache(tmp_path), fetcher=Website("96.png"))
    await first.find("example.org")
    second = Logoify(
        cache=FileCache(tmp_path, ttl=timedelta(0)), fetcher=Website("180.png")
    )
    logo = await second.find("example.org")
    assert logo.size == 180


async def test_verified_asset_is_cached_separately_and_pinned(tmp_path):
    source = Website("96.png")
    client = Logoify(cache=FileCache(tmp_path), fetcher=source)
    url = "https://cdn.test/96.png"
    pin = sha256((FIXTURES / "96.png").read_bytes()).hexdigest()
    icon = await client.verified_icon(url, expected_sha256=pin)
    second = await client.verified_icon(url, expected_sha256=pin)
    assert second.source == Source.VERIFIED
    assert second.data == icon.data
    assert source.calls == [url]
    with pytest.raises(ValueError, match="changed"):
        await client.verified_icon(url, expected_sha256="0" * 64)


async def test_disabled_provider_also_disables_reviewed_urls():
    source = Website("96.png")
    client = Logoify(fetcher=source, allow_external=False)
    with pytest.raises(ValueError, match="disabled"):
        await client.verified_icon("https://cdn.test/96.png", expected_sha256="0" * 64)
    assert not source.calls


@pytest.mark.parametrize(
    ("domain", "hosts"),
    [
        ("example.org", ["example.org", "www.example.org"]),
        ("shop.example.org", ["shop.example.org", "www.shop.example.org"]),
        ("printer.local", ["printer.local", "www.printer.local"]),
    ],
)
async def test_redirecting_homepage_is_downloaded_once(monkeypatch, domain, hosts):
    pages = []

    def resolve(host, *args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]

    def respond(request):
        host = request.headers["host"]
        if request.url.path == "/icon.svg":
            return httpx2.Response(200, content=(FIXTURES / "icon.svg").read_bytes())
        pages.append(host)
        if host == domain:
            return httpx2.Response(302, headers={"location": f"https://www.{domain}/"})
        return httpx2.Response(200, content=b'<link rel="icon" href="/icon.svg">')

    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    client = Logoify(fetcher=HttpFetcher(transport=httpx2.MockTransport(respond)))
    logo = await client.find(domain)
    assert logo.url == f"https://www.{domain}/icon.svg"
    assert sorted(pages) == hosts


async def test_only_public_two_label_domains_are_guessed(monkeypatch):
    lookups = []

    def resolve(host, *args, **kwargs):
        lookups.append(host)
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]

    def respond(request):
        return httpx2.Response(200, content=(FIXTURES / "icon.svg").read_bytes())

    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    client = Logoify(
        fetcher=HttpFetcher(transport=httpx2.MockTransport(respond)),
        allow_external=False,
    )
    await client.find("printer.local")
    await client.find("shop.example.org")
    assert set(lookups) == {"printer.local", "shop.example.org"}
