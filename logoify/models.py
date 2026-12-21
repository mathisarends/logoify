import asyncio
from enum import StrEnum
from pathlib import Path
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr

from logoify.images import Format, Upscaler, render
from logoify.svg import inspect_svg

SMALL_LIMIT = 48


class Source(StrEnum):
    ICON = "icon"
    MANIFEST = "manifest"
    MASKABLE = "maskable"
    APPLE = "apple-touch-icon"
    FAVICON = "favicon"
    MASK = "mask-icon"
    TILE = "tile"
    METADATA = "metadata"
    GOOGLE = "google-s2"
    PORTAL = "portal"
    PLAY = "google-play"
    SYMBOL = "site-symbol"
    VERIFIED = "verified-url"


class Logo(BaseModel):
    model_config = ConfigDict(
        frozen=True, ser_json_bytes="base64", val_json_bytes="base64"
    )

    data: bytes = Field(repr=False)
    format: Format
    width: int
    height: int
    source: Source
    url: str
    _upscaler: Upscaler = PrivateAttr(default_factory=lambda: render)

    @property
    def size(self) -> int:
        return min(self.width, self.height)

    @property
    def small(self) -> bool:
        return self.format != Format.SVG and self.size < SMALL_LIMIT

    def with_upscaler(self, upscaler: Upscaler) -> Self:
        logo = self.model_copy()
        logo._upscaler = upscaler
        return logo

    async def to_png(self, size: int = 512) -> bytes:
        return await asyncio.to_thread(
            self._upscaler, self.data, size=size, output=Format.PNG
        )

    async def to_svg(self, size: int = 512, *, require_vector: bool = False) -> bytes:
        svg = await asyncio.to_thread(
            self._upscaler, self.data, size=size, output=Format.SVG
        )
        if require_vector:
            try:
                await asyncio.to_thread(inspect_svg, svg)
            except ValueError as exc:
                raise ValueError(
                    "No faithful vector available. Install logoify[vector] or use PNG."
                ) from exc
        return svg

    async def save(self, path: str | Path, *, size: int = 512) -> Path:
        destination = Path(path)
        if destination.suffix.lower() == ".svg":
            data = await self.to_svg(size)
        else:
            data = await self.to_png(size)
        await asyncio.to_thread(destination.write_bytes, data)
        return destination
