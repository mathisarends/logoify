import sys
from importlib import import_module

import pytest
from fastmcp import Client, FastMCP

from logoify.mcp import main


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
    for module in ("logoify.mcp", "logoify.mcp.server"):
        monkeypatch.delitem(sys.modules, module)
    with pytest.raises(ImportError, match=r"logoify\[mcp\]"):
        import_module("logoify.mcp")
