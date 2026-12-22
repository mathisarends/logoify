import json
from zipfile import ZipFile

import pytest

from logoify import FetchError, FileCache, Logoify, Resource
from scripts.backgrounds import audit
from scripts.benchmark import run_sample
from tests.test_background import vector_logo


async def test_slide_exports_replay_originals_offline_and_preserve_sources(tmp_path):
    async def fetch(url: str) -> Resource:
        if url.endswith("/"):
            return Resource(url, b'<link rel="icon" href="/icon.svg">')
        if url.endswith("icon.svg"):
            return Resource(url, vector_logo().data)
        raise FetchError("Missing", status_code=404)

    sites = ["company.test"]
    client = Logoify(cache=FileCache(tmp_path / "cache"), fetcher=fetch)
    await run_sample(client, tmp_path, {"test": sites})
    await audit(tmp_path, sites)
    with ZipFile(tmp_path / "backgrounds" / "assets.zip") as archive:
        light, dark = json.loads(archive.read("sources.json"))
        assert light["background_decision"] == "insufficient_contrast"
        assert archive.read(light["file"]) == vector_logo().data
        assert dark["background_decision"] == "removed"
        assert b"<rect" not in archive.read(dark["file"])
        assert archive.read(dark["png"]).startswith(b"\x89PNG")
        assert dark["url"] == "https://company.test/icon.svg"
    with pytest.raises(ValueError, match="Incomplete"):
        await audit(tmp_path, [*sites, "missing.test"])
