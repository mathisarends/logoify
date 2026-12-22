import gzip
import socket
from datetime import timedelta

import httpx2
import pytest

from logoify import FetchError, HttpFetcher


@pytest.mark.parametrize("seconds", [0, 61])
def test_archive_timeout_remains_bounded(seconds):
    with pytest.raises(ValueError, match="Timeout"):
        HttpFetcher(timeout=timedelta(seconds=seconds))


@pytest.fixture
def public_dns(monkeypatch):
    def resolve(host, *args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]

    monkeypatch.setattr(socket, "getaddrinfo", resolve)


async def test_connects_to_pinned_ip_and_preserves_tls_name(public_dns):
    def respond(request):
        assert request.url.host == "93.184.216.34"
        assert request.headers["host"] == "example.org"
        assert request.extensions["sni_hostname"] == "example.org"
        return httpx2.Response(200, content=b"ok")

    fetcher = HttpFetcher(transport=httpx2.MockTransport(respond))
    resource = await fetcher("https://example.org/")
    assert resource.data == b"ok"
    assert resource.url == "https://example.org/"


@pytest.mark.parametrize(
    "target", ["127.0.0.1", "::1", "10.0.0.1", "169.254.169.254", "224.0.0.1"]
)
async def test_rejects_private_dns_after_redirect(monkeypatch, target):
    def resolve(host, *args, **kwargs):
        address = "93.184.216.34" if host == "example.org" else target
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, 0))]

    def redirect(request):
        assert request.headers["host"] == "example.org"
        return httpx2.Response(302, headers={"location": "https://internal.example/"})

    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    fetcher = HttpFetcher(transport=httpx2.MockTransport(redirect))
    with pytest.raises(FetchError, match="Non-public"):
        await fetcher("https://example.org/")


async def test_limits_body_without_trusting_content_length(public_dns):
    def oversized(request):
        return httpx2.Response(200, content=b"x" * 4_194_305)

    fetcher = HttpFetcher(transport=httpx2.MockTransport(oversized))
    with pytest.raises(FetchError, match="too large"):
        await fetcher("https://example.org/")


async def test_accepts_compressed_manifest(public_dns):
    def manifest(request):
        body = httpx2.ByteStream(gzip.compress(b'{"icons":[]}'))
        return httpx2.Response(200, headers={"content-encoding": "gzip"}, stream=body)

    fetcher = HttpFetcher(transport=httpx2.MockTransport(manifest))
    result = await fetcher("https://example.org/site.webmanifest")
    assert result.data == b'{"icons":[]}'


async def test_limits_inflated_body(public_dns):
    def oversized(request):
        body = httpx2.ByteStream(gzip.compress(b"x" * 4_194_305))
        return httpx2.Response(200, headers={"content-encoding": "gzip"}, stream=body)

    fetcher = HttpFetcher(transport=httpx2.MockTransport(oversized))
    with pytest.raises(FetchError, match="oversized"):
        await fetcher("https://example.org/")


class Server:
    def __init__(
        self, redirects: dict[str, str], missing: frozenset[str] = frozenset()
    ):
        self.redirects = redirects
        self.missing = missing
        self.requests: list[str] = []

    def __call__(self, request):
        url = f"https://{request.headers['host']}{request.url.path}"
        self.requests.append(url)
        if url in self.redirects:
            return httpx2.Response(302, headers={"location": self.redirects[url]})
        if url in self.missing:
            return httpx2.Response(404)
        return httpx2.Response(200, content=url.encode())


async def test_session_resolves_each_host_once(monkeypatch):
    lookups = []

    def resolve(host, *args, **kwargs):
        lookups.append(host)
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]

    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    fetcher = HttpFetcher(transport=httpx2.MockTransport(Server({})))
    async with fetcher.session() as fetch:
        for name in ("a.png", "b.png"):
            await fetch(f"https://example.org/{name}")
        resource = await fetch("https://cdn.example.org/a.png")
    assert resource.data == b"https://cdn.example.org/a.png"
    assert lookups == ["example.org", "cdn.example.org"]


async def test_redirect_to_a_prefetched_page_reuses_its_response(public_dns):
    server = Server({"https://example.org/": "https://www.example.org/"})
    fetcher = HttpFetcher(transport=httpx2.MockTransport(server))
    async with fetcher.session() as fetch:
        fetch.prefetch("https://www.example.org/")
        page = await fetch("https://example.org/")
    assert page.url == "https://www.example.org/"
    assert sorted(server.requests) == [
        "https://example.org/",
        "https://www.example.org/",
    ]


async def test_unneeded_prefetch_does_not_change_the_result(public_dns):
    server = Server({}, missing=frozenset({"https://www.example.org/"}))
    fetcher = HttpFetcher(transport=httpx2.MockTransport(server))
    async with fetcher.session() as fetch:
        fetch.prefetch("https://www.example.org/")
        page = await fetch("https://example.org/")
    assert page.url == "https://example.org/"


async def test_failed_prefetch_reports_its_status_after_the_redirect(public_dns):
    server = Server(
        {"https://example.org/": "https://www.example.org/"},
        missing=frozenset({"https://www.example.org/"}),
    )
    fetcher = HttpFetcher(transport=httpx2.MockTransport(server))
    async with fetcher.session() as fetch:
        fetch.prefetch("https://www.example.org/")
        with pytest.raises(FetchError) as failure:
            await fetch("https://example.org/")
    assert failure.value.status_code == 404
