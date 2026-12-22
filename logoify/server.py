import argparse
import asyncio
from collections.abc import Awaitable, Callable, Sequence
from contextlib import suppress
from importlib.metadata import version
from pathlib import Path
from typing import Annotated, Literal, TypeVar

from pydantic import BaseModel, Field

from .cache import FileCache, MemoryCache
from .client import Logoify, normalize_domain
from .errors import LogoNotFound, SiteUnreachable
from .images import VectorUnavailable
from .models import Logo, RenderedLogo

try:
    from fastmcp import FastMCP
    from fastmcp.exceptions import ToolError
    from fastmcp.tools import ToolResult, tool
    from fastmcp.utilities.types import Image
except ImportError as exc:
    raise ImportError("The MCP server needs the extra logoify[mcp]") from exc

_Export = TypeVar("_Export")

_CONCURRENCY = 10
_INSTRUCTIONS = """\
Logoify finds company logos by website domain. Work out the domain of a company
yourself. Look at the images from find_logos before you use a logo, above all if
it is marked small. Call save_logos, if available, only when you need files."""
_Domains = Annotated[
    list[str],
    Field(
        min_length=1,
        max_length=25,
        description="Bare domains such as spotify.com, without scheme or path",
    ),
]
_SlideColor = Annotated[
    str | None,
    Field(
        pattern="^#[0-9A-Fa-f]{6}$",
        description="Color behind the logo as #RRGGBB. Removes a plain logo "
        "background if the mark stays readable on this color",
    ),
]


class FoundLogo(BaseModel, frozen=True):
    domain: str
    logo: RenderedLogo


class SavedLogo(FoundLogo, frozen=True):
    path: Path


class Failure(BaseModel, frozen=True):
    domain: str
    error: str
    message: str


class FindReport(BaseModel, frozen=True):
    found: list[FoundLogo]
    failed: list[Failure]


class SaveReport(BaseModel, frozen=True):
    saved: list[SavedLogo]
    failed: list[Failure]


class LogoTools:
    def __init__(self, client: Logoify):
        self._client = client

    @tool(
        annotations={"readOnlyHint": True, "openWorldHint": True},
        output_schema=FindReport.model_json_schema(mode="serialization"),
    )
    async def find_logos(
        self,
        domains: _Domains,
        *,
        size: Annotated[int, Field(ge=16, le=512, description="PNG side in px")] = 128,
        transparent_on: _SlideColor = None,
    ) -> ToolResult:
        """Find company logos and return them as PNG images. Writes no files."""

        async def find(domain: str) -> FoundLogo:
            logo = await self._client.find(domain)
            asset = await logo.to_png(size, transparent_on=transparent_on)
            return FoundLogo(domain=domain, logo=asset)

        found, failed = await _for_each(domains, find)
        content: list[str | Image] = []
        for item in found:
            image = Image(data=item.logo.data, format="png")
            content += [item.model_dump_json(), image]
        content += [failure.model_dump_json() for failure in failed]
        report = FindReport(found=found, failed=failed)
        return ToolResult(content=content, structured_content=report)

    @tool(
        annotations={
            "readOnlyHint": False,
            "destructiveHint": True,
            "idempotentHint": True,
            "openWorldHint": True,
        }
    )
    async def save_logos(
        self,
        domains: _Domains,
        directory: Annotated[
            Path, Field(description="Absolute path, created if missing")
        ],
        *,
        format: Annotated[
            Literal["png", "svg"],
            Field(description="svg falls back to png without a clean vector"),
        ] = "png",
        size: Annotated[int, Field(ge=16, le=4096, description="PNG side in px")] = 512,
        transparent_on: _SlideColor = None,
    ) -> SaveReport:
        """Save company logos as <domain>.png or <domain>.svg in a directory.

        Replaces existing files of the same name and returns the paths.
        """
        if not directory.is_absolute():
            raise ToolError("directory must be an absolute path")
        await asyncio.to_thread(directory.mkdir, parents=True, exist_ok=True)

        async def save(domain: str) -> SavedLogo:
            logo = await self._client.find(domain)
            if format == "svg":
                asset = await _vector_or_png(logo, size, transparent_on)
            else:
                asset = await logo.to_png(size, transparent_on=transparent_on)
            path = directory / f"{normalize_domain(domain)}.{asset.format}"
            await asyncio.to_thread(path.write_bytes, asset.data)
            return SavedLogo(domain=domain, logo=asset, path=path)

        saved, failed = await _for_each(domains, save)
        return SaveReport(saved=saved, failed=failed)


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Serve Logoify to agents over MCP.")
    parser.add_argument(
        "--read-only", action="store_true", help="Offer no tool that writes files"
    )
    parser.add_argument(
        "--cache-dir",
        type=Path,
        help="Keep originals in this directory instead of in memory",
    )
    parser.add_argument(
        "--no-external", action="store_true", help="Disable Google S2 favicon fallback"
    )
    args = parser.parse_args(argv)
    cache = MemoryCache() if args.cache_dir is None else FileCache(args.cache_dir)
    client = Logoify(cache=cache, allow_external=not args.no_external)
    create_server(client, read_only=args.read_only).run(show_banner=False)


# smelt: ignore-next[visibility/prefer-private-symbol] -- documented for custom clients
def create_server(client: Logoify, *, read_only: bool = False) -> FastMCP:
    tools = LogoTools(client)
    server = FastMCP("logoify", instructions=_INSTRUCTIONS, version=version("logoify"))
    server.add_tool(tools.find_logos)
    if not read_only:
        server.add_tool(tools.save_logos)
    return server


async def _for_each(
    domains: Sequence[str], export: Callable[[str], Awaitable[_Export]]
) -> tuple[list[_Export], list[Failure]]:
    slots = asyncio.Semaphore(_CONCURRENCY)

    async def attempt(domain: str) -> _Export:
        async with slots:
            return await export(domain)

    unique = list(dict.fromkeys(domains))
    outcomes = await asyncio.gather(*map(attempt, unique), return_exceptions=True)
    exported: list[_Export] = []
    failed: list[Failure] = []
    for domain, outcome in zip(unique, outcomes, strict=True):
        if isinstance(outcome, BaseException):
            failed.append(_failure(domain, outcome))
        else:
            exported.append(outcome)
    return exported, failed


async def _vector_or_png(
    logo: Logo, size: int, transparent_on: str | None
) -> RenderedLogo:
    with suppress(VectorUnavailable):
        return await logo.to_svg(transparent_on=transparent_on)
    return await logo.to_png(size, transparent_on=transparent_on)


def _failure(domain: str, error: BaseException) -> Failure:
    match error:
        case SiteUnreachable():
            message = "Website unreachable. Check the spelling or try another domain."
        case LogoNotFound():
            message = "No usable icon on this website. Try another company domain."
        case UnicodeError():
            message = "Not a valid domain. Expected a bare domain such as spotify.com."
        case _:
            message = str(error)
    return Failure(domain=domain, error=type(error).__name__, message=message)
