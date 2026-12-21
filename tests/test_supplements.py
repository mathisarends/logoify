from hashlib import sha256
from pathlib import Path

from logoify import Logoify, Resource
from scripts.supplements import Supplement, load_supplements
from tests.test_client import Website

FIXTURES = Path(__file__).parent / "fixtures"


def test_historical_icons_are_labeled_separately():
    entries = load_supplements()
    assert {d for d, e in entries.items() if e.category == "historical"} == {
        "cocuun.com",
        "fitogram.pro",
        "tarent.de",
    }


async def test_reviewed_raster_region_drops_wordmark(tmp_path):
    data = (FIXTURES / "96.png").read_bytes()
    client = Logoify(cache_dir=tmp_path, fetcher=Website("96.png"))
    entry = Supplement(
        url="https://cdn.test/96.png",
        sha256=sha256(data).hexdigest(),
        reference="https://example.test/",
        description="Square mark",
        category="verified",
        outline=(0, 0, 63, 0, 63, 63, 0, 63),
    )
    logo = await entry.load(client)
    assert logo.width == 64
    assert logo.height == 64


async def test_reviewed_svg_uses_only_selected_paths(tmp_path):
    data = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 90 40"><path d="M0 0H44V36H0ZM50 0H90V40H50Z"/></svg>'

    async def fetch(url: str) -> Resource:
        return Resource(url, data)

    client = Logoify(fetcher=fetch, cache_dir=tmp_path)
    entry = Supplement(
        url="https://cdn.test/brand.svg",
        sha256=sha256(data).hexdigest(),
        reference="https://example.test/",
        description="SVG symbol",
        category="verified",
        path_tail=1,
        view_box="50 0 40 40",
    )
    logo = await entry.load(client)
    svg = await logo.to_svg(require_vector=True)
    assert b"M50 0H90" in svg
    assert b"M0 0H44" not in svg
