import asyncio
from pathlib import Path
from struct import unpack_from

from pydantic import BaseModel

from logoify.client import Logoify
from logoify.models import Background, Source


class SavedLogo(BaseModel, frozen=True):
    path: Path
    size: int
    source: Source
    url: str
    small: bool = False
    has_transparency: bool = False
    background_removed: bool = False
    background_decision: str = "kept"


class SavedVector(SavedLogo):
    traced: bool


async def save_logo(
    domain: str,
    path: str | Path,
    *,
    size: int = 512,
    min_size: int | None = None,
    client: Logoify | None = None,
    background: Background = "keep",
    on_color: str | None = None,
) -> SavedLogo:
    destination = Path(path)
    suffix = destination.suffix.lower()
    if suffix not in {".png", ".svg"}:
        raise ValueError("The report tool expects a .png or .svg destination")
    finder = Logoify() if client is None else client
    logo = await finder.find(domain, min_size=min_size)
    vector = suffix == ".svg"
    result = await logo.render_for_report(
        size=size, vector=vector, background=background, on_color=on_color
    )
    actual_size = logo.size if vector else unpack_from(">I", result.data, 16)[0]
    saved = await asyncio.to_thread(_write, destination, result.data)
    metadata = SavedLogo(
        path=saved,
        size=actual_size,
        source=logo.source,
        url=logo.url,
        small=logo.small,
        has_transparency=result.has_transparency,
        background_removed=result.background_removed,
        background_decision=result.background_decision,
    )
    if vector:
        return SavedVector.model_validate(
            metadata.model_dump() | {"traced": logo.format != "svg"}
        )
    return metadata


def _write(path: Path, data: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path.absolute()
