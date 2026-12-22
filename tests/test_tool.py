import json
from importlib.util import find_spec

import pytest
from PIL import Image

from logoify import FetchError, Logoify, Resource, SavedVector, save_logo
from tests.test_background import vector_logo
from tests.test_client import Website


async def test_report_tool_reports_actual_capped_size_and_source(tmp_path):
    client = Logoify(cache_dir=tmp_path, fetcher=Website("96.png"))
    path = tmp_path / "report" / "example.png"
    saved = await save_logo("example.org", path, size=512, client=client)
    with Image.open(path) as image:
        assert image.size == (192, 192)
    assert json.loads(saved.model_dump_json()) == {
        "path": str(path),
        "size": 192,
        "source": "icon",
        "url": "https://cdn.test/96.png",
        "small": False,
        "has_transparency": False,
        "background_removed": False,
        "background_decision": "kept",
    }


async def test_report_svg_preserves_original_paths(tmp_path):
    client = Logoify(cache_dir=tmp_path, fetcher=Website("icon.svg"))
    path = tmp_path / "report" / "example.svg"
    saved = await save_logo("example.org", path, client=client)
    assert isinstance(saved, SavedVector)
    assert not saved.traced
    assert saved.size == 16
    assert b"<circle" in path.read_bytes()


async def test_report_metadata_describes_each_saved_asset_without_changing_cache(
    tmp_path,
):
    async def fetch(url: str) -> Resource:
        if url.endswith("/"):
            return Resource(url, b'<link rel="icon" href="/icon.svg">')
        if url.endswith("/icon.svg"):
            return Resource(url, vector_logo().data)
        raise FetchError("Missing", status_code=404)

    client = Logoify(cache_dir=tmp_path, fetcher=fetch)
    dark = await save_logo(
        "example.org",
        tmp_path / "dark.svg",
        client=client,
        background="auto",
        on_color="#181A20",
    )
    assert isinstance(dark, SavedVector)
    assert not dark.traced
    assert dark.has_transparency and dark.background_removed
    assert dark.background_decision == "removed"
    assert b"<rect" not in dark.path.read_bytes()

    light = await save_logo(
        "example.org",
        tmp_path / "light.png",
        client=client,
        background="auto",
        on_color="#F2F2F2",
    )
    assert not light.has_transparency and not light.background_removed
    assert light.background_decision == "insufficient_contrast"
    assert light.path.read_bytes() == await vector_logo().to_png()
    assert (await client.find("example.org")).data == vector_logo().data


@pytest.mark.skipif(find_spec("vtracer") is None, reason="requires vector extra")
async def test_report_svg_has_paths_and_reports_tracing(tmp_path):
    client = Logoify(cache_dir=tmp_path, fetcher=Website("96.png"))
    path = tmp_path / "report" / "example.svg"
    saved = await save_logo("example.org", path, client=client)
    assert isinstance(saved, SavedVector)
    assert saved.traced
    assert saved.size == 96
    assert b"<path" in path.read_bytes()
    assert b"<image" not in path.read_bytes()


async def test_small_png_reports_its_limit_in_the_agent_response(tmp_path):
    client = Logoify(cache_dir=tmp_path, fetcher=Website("32.png"))
    saved = await save_logo("example.org", tmp_path / "small.png", client=client)
    assert saved.small
    assert saved.size == 64


async def test_missing_vector_does_not_replace_an_existing_slide_asset(tmp_path):
    client = Logoify(cache_dir=tmp_path, fetcher=Website("16.png"))
    path = tmp_path / "existing.svg"
    path.write_bytes(b"original")
    with pytest.raises(ValueError, match="vector"):
        await save_logo("example.org", path, client=client)
    assert path.read_bytes() == b"original"
