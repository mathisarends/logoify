import asyncio
import json
import sys
from collections import Counter
from datetime import timedelta
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from logoify import Logo, Logoify, RenderedLogo, Resource
from scripts.supplements import load_supplements

_SLIDES = {"light": "#F2F2F2", "dark": "#181A20"}


async def audit(
    directory: Path, domains: list[str], *, allow_external: bool = True
) -> None:
    output = directory / "backgrounds"
    output.mkdir(exist_ok=True)
    client = Logoify(
        cache_dir=directory / "cache",
        allow_external=allow_external,
        cache_ttl=timedelta.max,
        fetcher=_offline,
    )
    reviewed = Logoify(
        cache_dir=directory / "verified-cache",
        cache_ttl=timedelta.max,
        fetcher=_offline,
    )
    catalog = load_supplements()
    records = []
    with ZipFile(directory / "all-icons.zip") as original:
        rows = json.loads(original.read("sources.json"))
        if [row["domain"] for row in rows] != domains:
            raise ValueError("Incomplete or unexpected sample")
        for row in rows:
            domain = row["domain"]
            if row["status"] not in {"ok", "verified", "historical", "small"}:
                raise ValueError(f"{domain}: unexpected source category")
            if row["status"] in {"verified", "historical"}:
                logo = await catalog[domain].load(reviewed)
            else:
                logo = await client.find(domain)
            if logo.url != row["url"]:
                raise ValueError(f"{domain}: original source changed")
            baseline = original.read(row["file"])
            slides = await _check(logo, row, baseline, output=output)
            records.extend(slides)
    await asyncio.to_thread(_pack, output, records)
    for slide, color in _SLIDES.items():
        counts = Counter(
            record["background_decision"]
            for record in records
            if record["slide"] == slide
        )
        sys.stdout.write(f"{color} {dict(counts)}\n")


async def _check(
    logo: Logo, row: dict[str, str], baseline: bytes, *, output: Path
) -> list[dict[str, str | bool]]:
    domain = row["domain"]
    records = []
    png = await logo.to_png()
    expected = (
        await logo.to_svg(require_vector=True) if row["file"].endswith(".svg") else png
    )
    if baseline != expected:
        sys.stdout.write(f"{domain} default export differs from archive\n")
    for slide, color in _SLIDES.items():
        raster = await logo.render_for_report(background="auto", on_color=color)
        vector = await _vector(logo, color)
        if (vector is not None) != row["file"].endswith(".svg"):
            raise ValueError(f"{domain}: changed vector availability")
        if not raster.background_removed and raster.data != png:
            raise ValueError(f"{domain}: unexpected PNG change")
        selected = vector or raster
        if not selected.background_removed and selected.data != expected:
            raise ValueError(f"{domain}: changed retained asset")
        records.append(_record(row, slide, raster=raster, vector=vector))
        await asyncio.to_thread(
            _write, output, records[-1], raster=raster, vector=vector
        )
    return records


async def _offline(url: str) -> Resource:
    raise RuntimeError(f"Missing cached original for {url}")


async def _vector(logo: Logo, color: str) -> RenderedLogo | None:
    try:
        return await logo.render_for_report(
            background="auto", on_color=color, vector=True
        )
    except ValueError as exc:
        if "No faithful vector" not in str(exc):
            raise
        return None


def _record(
    row: dict[str, str],
    slide: str,
    *,
    raster: RenderedLogo,
    vector: RenderedLogo | None,
) -> dict[str, str | bool]:
    domain = row["domain"]
    if vector is not None and raster.background_decision != vector.background_decision:
        raise ValueError(f"{domain}: PNG and SVG decisions differ")
    for result in (raster, vector):
        if (
            result is not None
            and result.background_decision in {"already_transparent", "removed"}
            and not result.has_transparency
        ):
            raise ValueError(f"{domain}: missing transparency")
    prefix = f"{slide}/{row['status']}/{domain}"
    return {
        **row,
        "slide": slide,
        "on_color": _SLIDES[slide],
        "png": prefix + ".png",
        "file": prefix + (".svg" if vector else ".png"),
        "background_decision": raster.background_decision,
        "background_removed": raster.background_removed,
        "has_transparency": (vector or raster).has_transparency,
    }


def _write(
    output: Path,
    record: dict[str, str | bool],
    *,
    raster: RenderedLogo,
    vector: RenderedLogo | None,
) -> None:
    path = output / str(record["png"])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raster.data)
    if vector is not None:
        path.with_suffix(".svg").write_bytes(vector.data)


def _pack(output: Path, records: list[dict[str, str | bool]]) -> None:
    report = json.dumps(records, indent=2) + "\n"
    (output / "results.json").write_text(report, encoding="utf-8")
    with ZipFile(output / "assets.zip", "w", compression=ZIP_DEFLATED) as archive:
        for record in records:
            for name in dict.fromkeys((str(record["file"]), str(record["png"]))):
                archive.write(output / name, name)
        archive.writestr("sources.json", report)
