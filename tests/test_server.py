import base64
import sys
from importlib import import_module
from io import BytesIO
from pathlib import Path

import pytest
from fastmcp import Client, FastMCP
from fastmcp.client.transports import FastMCPTransport
from fastmcp.exceptions import ToolError
from mcp.types import ImageContent, TextContent
from PIL import Image

from logoify import Logoify, MemoryCache
from logoify.server import create_server, main
from tests.test_client import Website


def names(directory: Path) -> list[str]:
    return sorted(path.name for path in directory.iterdir())


def serve(*files: str) -> Client[FastMCPTransport]:
    client = Logoify(cache=MemoryCache(), fetcher=Website(*files))
    return Client(create_server(client))


async def test_found_logos_arrive_as_images_and_leave_no_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for variable in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(variable, str(tmp_path))
    async with serve("96.png") as agent:
        result = await agent.call_tool("find_logos", {"domains": ["example.org"]})
    caption, image = result.content
    assert isinstance(caption, TextContent)
    assert isinstance(image, ImageContent)
    assert image.mime_type == "image/png"
    with Image.open(BytesIO(base64.b64decode(image.data))) as picture:
        assert picture.size == (128, 128)
    assert names(tmp_path) == []


async def test_metadata_never_carries_the_image_bytes() -> None:
    async with serve("96.png") as agent:
        result = await agent.call_tool("find_logos", {"domains": ["example.org"]})
    assert result.structured_content is not None
    [found] = result.structured_content["found"]
    assert found["domain"] == "example.org"
    assert found["logo"]["size"] == 128
    assert found["logo"]["source"] == "icon"
    assert "data" not in found["logo"]
    assert '"data"' not in result.content[0].text


async def test_failed_domains_explain_themselves_and_keep_the_others() -> None:
    domains = ["offline.test", "example.org", "https://example.org", "example.org"]
    async with serve("96.png") as agent:
        result = await agent.call_tool("find_logos", {"domains": domains})
    report = result.structured_content
    assert report is not None
    assert [item["domain"] for item in report["found"]] == ["example.org"]
    assert [(item["domain"], item["error"]) for item in report["failed"]] == [
        ("offline.test", "SiteUnreachable"),
        ("https://example.org", "ValueError"),
    ]
    assert "try another domain" in report["failed"][0]["message"]
    assert "without scheme" in report["failed"][1]["message"]


async def test_saving_after_finding_reuses_the_original(tmp_path: Path) -> None:
    website = Website("96.png")
    server = create_server(Logoify(cache=MemoryCache(), fetcher=website))
    async with Client(server) as agent:
        await agent.call_tool("find_logos", {"domains": ["example.org"]})
        calls = len(website.calls)
        directory = tmp_path / "report" / "logos"
        result = await agent.call_tool(
            "save_logos", {"domains": ["Example.org"], "directory": str(directory)}
        )
    assert len(website.calls) == calls
    assert result.structured_content is not None
    [saved] = result.structured_content["saved"]
    assert saved["path"] == str(directory / "example.org.png")
    with Image.open(directory / "example.org.png") as picture:
        assert picture.size == (192, 192)


@pytest.mark.parametrize(
    ("original", "name"),
    [
        pytest.param("icon.svg", "example.org.svg", id="vector"),
        pytest.param("16.png", "example.org.png", id="too-small-to-trace"),
    ],
)
async def test_svg_is_saved_as_png_without_a_clean_vector(
    tmp_path: Path, original: str, name: str
) -> None:
    async with serve(original) as agent:
        result = await agent.call_tool(
            "save_logos",
            {"domains": ["example.org"], "directory": str(tmp_path), "format": "svg"},
        )
    assert result.structured_content is not None
    [saved] = result.structured_content["saved"]
    assert Path(saved["path"]).name == name
    assert names(tmp_path) == [name]


async def test_domains_cannot_escape_the_directory(tmp_path: Path) -> None:
    directory = tmp_path / "logos"
    async with serve("96.png") as agent:
        result = await agent.call_tool(
            "save_logos", {"domains": ["../example.org"], "directory": str(directory)}
        )
    assert result.structured_content is not None
    assert "bare domain" in result.structured_content["failed"][0]["message"]
    assert names(tmp_path) == ["logos"]
    assert names(directory) == []


async def test_relative_directory_is_rejected() -> None:
    async with serve("96.png") as agent:
        with pytest.raises(ToolError, match="absolute path"):
            await agent.call_tool(
                "save_logos", {"domains": ["example.org"], "directory": "logos"}
            )


@pytest.mark.parametrize(
    ("arguments", "offered"),
    [
        pytest.param([], ["find_logos", "save_logos"], id="default"),
        pytest.param(["--read-only"], ["find_logos"], id="read-only"),
    ],
)
async def test_command_offers_writing_only_when_allowed(
    monkeypatch: pytest.MonkeyPatch, arguments: list[str], offered: list[str]
) -> None:
    started: list[FastMCP] = []
    monkeypatch.setattr(FastMCP, "run", lambda server, **_: started.append(server))
    main(arguments)
    async with Client(started[0]) as agent:
        tools = await agent.list_tools()
    assert [tool.name for tool in tools] == offered


def test_missing_extra_names_the_package_to_install(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(sys.modules, "fastmcp", None)
    monkeypatch.delitem(sys.modules, "logoify.server")
    with pytest.raises(ImportError, match=r"logoify\[mcp\]"):
        import_module("logoify.server")
