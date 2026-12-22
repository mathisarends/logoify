from pathlib import Path

from logoify import Format, Logo, Source
from logoify.images import inspect_image

FIXTURES = Path(__file__).parent / "fixtures"


def original(name: str) -> Logo:
    data = (FIXTURES / name).read_bytes()
    info = inspect_image(data)
    return Logo(
        data=data,
        format=info.format,
        width=info.width,
        height=info.height,
        source=Source.ICON,
        url="https://example.org/" + name,
    )


def vector_logo(extra: str = "") -> Logo:
    data = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 96 96">'
        '<rect width="100%" height="100%" fill="black"/>'
        '<circle cx="48" cy="48" r="36" fill="none" stroke="white" stroke-width="8"/>'
        f"{extra}</svg>"
    )
    return Logo(
        data=data.encode(),
        format=Format.SVG,
        width=96,
        height=96,
        source=Source.ICON,
        url="https://example.org/icon.svg",
    )
