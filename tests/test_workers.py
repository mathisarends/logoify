import asyncio
import pickle
import sys
from importlib import import_module
from io import BytesIO
from pathlib import Path
from threading import get_ident

import pytest
from PIL import Image

from logoify import Format, VectorUnavailable
from logoify.images import render
from tests.test_images import original

FIXTURES = Path(__file__).parent / "fixtures"


async def test_concurrent_exports_match_rendering_in_this_process():
    names = ["icon.svg", "128.png", "180.png", "favicon.ico", "64.png", "512.png"]
    assets = await asyncio.gather(*(original(name).to_png(256) for name in names))
    assert [asset.data for asset in assets] == [
        render((FIXTURES / name).read_bytes(), size=256, output=Format.PNG)
        for name in names
    ]


async def test_native_renderers_never_run_in_this_process(monkeypatch):
    logo = original("icon.svg")

    def blocks_the_event_loop(**options):
        raise AssertionError("rendered in the calling process")

    monkeypatch.setattr(
        import_module("resvg_py"), "svg_to_bytes", blocks_the_event_loop
    )
    assert (await logo.to_png(64)).size == 64
    assert (await logo.to_svg()).size == 16


async def test_render_errors_keep_their_type_and_the_next_export_works():
    logo = original("16.png")
    with pytest.raises(VectorUnavailable, match="use PNG"):
        await logo.to_svg()
    with pytest.raises(ValueError, match="between 1 and 4096"):
        await logo.to_png(5000)
    assert (await logo.to_png(16)).size == 16


async def test_custom_upscaler_stays_in_this_process():
    threads = []

    def upscale(data: bytes, *, size: int, output: Format) -> bytes:
        threads.append(get_ident())
        buffer = BytesIO()
        Image.new("RGBA", (size, size), "navy").save(buffer, format="PNG")
        return buffer.getvalue()

    asset = await original("96.png").with_upscaler(upscale).to_png(32)
    assert asset.size == 32
    assert threads and get_ident() not in threads


def test_unavailable_vector_survives_the_process_boundary():
    error = pickle.loads(pickle.dumps(VectorUnavailable()))
    assert isinstance(error, VectorUnavailable)
    assert str(error) == str(VectorUnavailable())


async def test_script_without_a_main_guard_can_export(tmp_path):
    script = tmp_path / "export.py"
    script.write_text(
        "import asyncio, sys\n"
        "from pathlib import Path\n"
        "from logoify import Format, Logo, Source\n"
        "data = Path(sys.argv[1]).read_bytes()\n"
        "logo = Logo(data=data, format=Format.PNG, width=96, height=96,\n"
        "            source=Source.ICON, url='https://example.org/')\n"
        "print(asyncio.run(logo.to_png(64)).size)\n"
        "print(asyncio.run(logo.to_png(32)).size)\n",
        encoding="utf-8",
    )
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        str(script),
        str(FIXTURES / "96.png"),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    async with asyncio.timeout(60):
        output, errors = await process.communicate()
    assert (output.split(), errors, process.returncode) == ([b"64", b"32"], b"", 0)
