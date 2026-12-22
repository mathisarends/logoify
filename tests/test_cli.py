import asyncio
import json

import pytest
from PIL import Image

from logoify import FileCache, Logoify
from logoify.cli import main
from tests.test_client import Website


@pytest.fixture
def cached(tmp_path, monkeypatch):
    for variable in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(variable, str(tmp_path / "home"))

    def seed(*files: str) -> None:
        client = Logoify(cache=FileCache(), fetcher=Website(*files))
        asyncio.run(client.find("example.org"))

    return seed


def test_command_writes_the_file_and_prints_its_metadata(tmp_path, cached, capsys):
    cached("96.png")
    path = tmp_path / "report" / "example.png"
    assert main(["example.org", str(path)]) == 0
    with Image.open(path) as image:
        assert image.size == (192, 192)
    saved = json.loads(capsys.readouterr().out)
    assert saved["path"] == str(path)
    assert saved["size"] == 192
    assert saved["media_type"] == "image/png"
    assert "data" not in saved


def test_missing_vector_does_not_replace_an_existing_file(tmp_path, cached, capsys):
    cached("16.png")
    path = tmp_path / "existing.svg"
    path.write_bytes(b"original")
    assert main(["example.org", str(path)]) == 1
    assert json.loads(capsys.readouterr().err)["error"] == "VectorUnavailable"
    assert path.read_bytes() == b"original"


def test_unknown_extension_is_rejected(tmp_path, capsys):
    path = tmp_path / "logo.jpg"
    assert main(["example.org", str(path)]) == 1
    assert json.loads(capsys.readouterr().err)["error"] == "ValueError"
    assert not path.exists()
