import json

from PIL import Image

from logoify import Logoify, save_logo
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
    }
