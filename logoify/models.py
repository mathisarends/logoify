import asyncio
from enum import StrEnum
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, computed_field

from logoify.images import (
    Format,
    Upscaler,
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


class RenderedLogo(BaseModel, frozen=True):
    data: bytes = Field(repr=False, exclude=True)
    format: Format
    width: int
    height: int
    source: Source
    url: str
    small: bool
    traced: bool
    has_transparency: bool
    background_decision: str

    @computed_field  # type: ignore[prop-decorator]  # mypy lacks support
    @property
    def size(self) -> int:
        return min(self.width, self.height)

    @computed_field  # type: ignore[prop-decorator]  # mypy lacks support
    @property
    def media_type(self) -> str:
        return "image/svg+xml" if self.format == Format.SVG else "image/png"

    @computed_field  # type: ignore[prop-decorator]  # mypy lacks support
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
        self, size: int = 512, *, transparent_on: str | None = None
    ) -> RenderedLogo:
        return await self._render(Format.PNG, size, transparent_on)

    async def to_svg(self, *, transparent_on: str | None = None) -> RenderedLogo:
        return await self._render(Format.SVG, 512, transparent_on)

    async def _render(
        self, output: Format, size: int, transparent_on: str | None
    ) -> RenderedLogo:
        result = await asyncio.to_thread(
            render_output,
            self.data,
            self._upscaler,
            output=output,
            size=size,
            transparent_on=transparent_on,
        )
        return RenderedLogo(
            data=result.data,
            format=output,
            width=result.width,
            height=result.height,
            source=self.source,
            url=self.url,
            small=self.small,
            traced=output == Format.SVG and self.format != Format.SVG,
            has_transparency=result.has_transparency,
            background_decision=result.background_decision,
        )
