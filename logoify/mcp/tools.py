import asyncio
from contextlib import suppress
from pathlib import Path
from typing import Annotated, Literal

from fastmcp.exceptions import ToolError
from fastmcp.tools import ToolResult, tool
from fastmcp.utilities.types import Image
from mcp.types import ToolAnnotations
from pydantic import Field

from logoify.client import Logoify, normalize_domain
from logoify.files import write_atomic
from logoify.images import VectorUnavailable
from logoify.models import Logo, RenderedLogo

from .batch import for_each
from .reports import FindReport, FoundLogo, SavedLogo, SaveReport

type _Domains = Annotated[
    list[str],
    Field(
        min_length=1,
        max_length=25,
        description="Bare domains such as spotify.com, without scheme or path",
    ),
]
type _SlideColor = Annotated[
    str | None,
    Field(
        pattern="^#[0-9A-Fa-f]{6}$",
        description="Color behind the logo as #RRGGBB. Removes a plain logo "
        "background if the mark stays readable on this color",
    ),
]


class LogoTools:
    def __init__(self, client: Logoify):
        self._client = client

    @tool(
        annotations=ToolAnnotations(read_only_hint=True, open_world_hint=True),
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

        found, failed = await for_each(domains, find)
        content: list[str | Image] = []
        for item in found:
            image = Image(data=item.logo.data, format="png")
            content += [item.model_dump_json(), image]
        content += [failure.model_dump_json() for failure in failed]
        report = FindReport(found=found, failed=failed)
        return ToolResult(content=content, structured_content=report)

    @tool(
        annotations=ToolAnnotations(
            read_only_hint=False,
            destructive_hint=True,
            idempotent_hint=True,
            open_world_hint=True,
        )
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
            await asyncio.to_thread(write_atomic, path, asset.data)
            return SavedLogo(domain=domain, logo=asset, path=path)

        saved, failed = await for_each(domains, save)
        return SaveReport(saved=saved, failed=failed)


async def _vector_or_png(
    logo: Logo, size: int, transparent_on: str | None
) -> RenderedLogo:
    with suppress(VectorUnavailable):
        return await logo.to_svg(transparent_on=transparent_on)
    return await logo.to_png(size, transparent_on=transparent_on)
