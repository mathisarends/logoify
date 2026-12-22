import asyncio
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr

from logoify.images import (
    Format,
    Upscaler,
    has_transparency,
    render,
    render_output,
)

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


Background = Literal["keep", "auto"]


@dataclass(frozen=True, slots=True)
class RenderedLogo:
    data: bytes = field(repr=False)
    has_transparency: bool
    background_decision: str

    @property
    def background_removed(self) -> bool:
        return self.background_decision == "removed"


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

    async def to_png(
        self,
        size: int = 512,
        *,
        background: Background = "keep",
        on_color: str | None = None,
    ) -> bytes:
        data, _ = await self._render(
            Format.PNG, size, background=background, on_color=on_color
        )
        return data

    async def to_svg(
        self,
        size: int = 512,
        *,
        require_vector: bool = False,
        background: Background = "keep",
        on_color: str | None = None,
    ) -> bytes:
        data, _ = await self._render(
            Format.SVG,
            size,
            background=background,
            on_color=on_color,
            require_vector=require_vector,
        )
        return data

    async def save(
        self,
        path: str | Path,
        *,
        size: int = 512,
        background: Background = "keep",
        on_color: str | None = None,
    ) -> Path:
        destination = Path(path)
        output = Format.SVG if destination.suffix.lower() == ".svg" else Format.PNG
        data, _ = await self._render(
            output, size, background=background, on_color=on_color
        )
        await asyncio.to_thread(destination.write_bytes, data)
        return destination

    async def render_for_report(
        self,
        *,
        size: int = 512,
        vector: bool = False,
        background: Background = "keep",
        on_color: str | None = None,
    ) -> RenderedLogo:
        output = Format.SVG if vector else Format.PNG
        data, decision = await self._render(
            output,
            size,
            background=background,
            on_color=on_color,
            require_vector=vector,
        )
        transparent = await asyncio.to_thread(has_transparency, data)
        return RenderedLogo(data, transparent, decision)

    async def _render(
        self,
        output: Format,
        size: int,
        *,
        background: Background,
        on_color: str | None,
        require_vector: bool = False,
    ) -> tuple[bytes, str]:
        return await asyncio.to_thread(
            render_output,
            self.data,
            self._upscaler,
            output=output,
            size=size,
            background=background,
            on_color=on_color,
            require_vector=require_vector,
        )
