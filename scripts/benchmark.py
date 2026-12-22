import asyncio
import json
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from io import BytesIO
from itertools import chain
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from PIL import Image, ImageDraw

from logoify import (
    FetchError,
    Format,
    Logo,
    Logoify,
    LogoNotFound,
    Result,
    SiteUnreachable,
    Source,
    VectorUnavailable,
)
from scripts.supplements import Supplement, load_supplements

_REVIEW = {
    "fitogram.pro": "Casino branding on the current site",
    "cocuun.com": "Redirect to Mantau",
    "vereinify.com": "Redirect to the Kurabu product page",
    "tarent.de": "Redirect to Qvest",
    "codecentric.de": "Pixelated despite the large ICO frame",
    "miele.de": "Loss of wordmark detail in the trace",
    "schwalbe.com": "Very low contrast on light backgrounds",
    "mercadolibre.com.br": "Fine details blurred at presentation size",
}
_DOMAINS = [
    "viadee.de",
    "sap.com",
    "siemens.com",
    "bosch.com",
    "bmw.com",
    "mercedes-benz.com",
    "adidas.com",
    "volkswagen.de",
    "telekom.de",
    "allianz.com",
    "deutsche-bank.de",
    "dhl.com",
    "github.com",
    "gitlab.com",
    "microsoft.com",
    "apple.com",
    "google.com",
    "amazon.com",
    "cloudflare.com",
    "stripe.com",
    "shopify.com",
    "figma.com",
    "notion.so",
    "slack.com",
    "atlassian.com",
    "spotify.com",
    "netflix.com",
    "adobe.com",
    "ibm.com",
    "nvidia.com",
]


@dataclass(frozen=True, slots=True)
class _Asset:
    domain: str
    original: Logo
    output: bytes
    preview: bytes
    kind: str

    @property
    def filename(self) -> str:
        suffix = "png" if self.kind == "PNG" else "svg"
        return f"{self.domain}.{suffix}"


@dataclass(frozen=True, slots=True)
class _Check:
    domain: str
    status: str
    detail: str = ""
    asset: _Asset | None = None
    small: Logo | None = None
    automatic: str = ""
    reference: str = ""


def sample(*, wide: bool) -> dict[str, list[str]]:
    groups = {"Original 30": _DOMAINS}
    if wide:
        script = Path(__file__)
        path = script.with_name("domains.json")
        groups.update(json.loads(path.read_text(encoding="utf-8")))
    return groups


async def run_sample(
    client: Logoify,
    directory: Path,
    groups: dict[str, list[str]],
    *,
    supplements: Logoify | None = None,
) -> list[dict[str, str | int]]:
    domains = list(chain.from_iterable(groups.values()))
    if not domains or len(domains) != len(set(domains)):
        raise ValueError("Expected distinct domains")
    checks = {}
    catalog = (
        await asyncio.to_thread(load_supplements) if supplements is not None else {}
    )
    async for result in client.find_many(domains, concurrency=6):
        check = await _check(result)
        if supplements is not None and check.status in {
            "review",
            "small",
            "unreachable",
            "no icon",
        }:
            entry = catalog.get(result.domain)
            if entry is not None:
                check = await _supplement(supplements, check, entry)
        checks[result.domain] = check
        description = check.asset.kind if check.asset is not None else check.detail
        sys.stdout.write(f"{result.domain} {check.status} {description}\n")
    return await asyncio.to_thread(_write, directory, groups, checks)


def regressions(
    previous: Sequence[Mapping[str, str | int]],
    current: Sequence[Mapping[str, str | int]],
) -> list[str]:
    ranks = {"original SVG": 3, "traced SVG": 2, "PNG": 1}
    scores = {
        row["domain"]: ranks[str(row["output"])]
        for row in current
        if row["status"] == "ok"
    }
    return [
        str(row["domain"])
        for row in previous
        if row["status"] == "ok"
        and scores.get(row["domain"], 0) < ranks[str(row["output"])]
    ]


async def _check(result: Result) -> _Check:
    domain = result.domain
    if result.logo is None:
        return _failure(domain, result.error)
    try:
        asset = await _export(domain, result.logo)
    except (ValueError, OSError, RuntimeError) as exc:
        return _Check(domain, "render error", repr(exc))
    if domain in _REVIEW and result.logo.source != Source.PORTAL:
        return _Check(domain, "review", _REVIEW[domain], asset)
    if result.logo.small:
        return _Check(domain, "small", f"{result.logo.size} px", asset)
    return _Check(domain, "ok", asset=asset)


def _failure(domain: str, error: Exception | None) -> _Check:
    match error:
        case LogoNotFound() if error.candidates:
            best = max(error.candidates, key=lambda logo: logo.size)
            return _Check(domain, "too small", f"{best.size} px", small=best)
        case SiteUnreachable():
            return _Check(domain, "unreachable", str(error.__cause__))
        case LogoNotFound():
            return _Check(domain, "no icon", str(error))
        case _:
            return _Check(domain, "error", repr(error))


async def _supplement(client: Logoify, original: _Check, entry: Supplement) -> _Check:
    try:
        logo = await entry.load(client)
        if logo.small:
            return original
        asset = await _export(original.domain, logo)
    except (FetchError, ValueError, OSError, RuntimeError) as exc:
        sys.stderr.write(f"{original.domain} skipped supplement: {exc}\n")
        return original
    return _Check(
        original.domain,
        entry.category,
        entry.description,
        asset=asset,
        automatic=original.status,
        reference=entry.reference,
    )


async def _export(domain: str, logo: Logo) -> _Asset:
    try:
        svg = await logo.to_svg()
    except VectorUnavailable:
        png = await logo.to_png()
        return _Asset(domain, logo, png.data, png.data, "PNG")
    vector = logo.model_copy(update={"data": svg.data, "format": Format.SVG})
    preview = await vector.to_png()
    kind = "traced SVG" if svg.traced else "original SVG"
    return _Asset(domain, logo, svg.data, preview.data, kind)


def _write(
    directory: Path, groups: dict[str, list[str]], checks: dict[str, _Check]
) -> list[dict[str, str | int]]:
    directory.mkdir(parents=True, exist_ok=True)
    sheet = Image.new("RGB", (1440, ((len(checks) + 5) // 6) * 270), "#eff1f4")
    rows = []
    for group, domains in groups.items():
        for domain in domains:
            check = checks[domain]
            row = _describe(group, check)
            _draw(sheet, len(rows), check)
            rows.append(row)
    archives = {
        "ok": "report-icons.zip",
        "small": "small-icons.zip",
        "verified": "verified-icons.zip",
        "historical": "historical-icons.zip",
    }
    for status, filename in archives.items():
        packed = [row for row in rows if row["status"] == status]
        _archive(directory / filename, packed, checks, grouped=False)
    included = [row for row in rows if "file" in row]
    _archive(directory / "all-icons.zip", included, checks, grouped=True)
    sheet.save(directory / "contact.png")
    report = directory / "results.json"
    report.write_text(json.dumps(rows, indent=2) + "\n", encoding="utf-8")
    return rows


def _archive(
    path: Path,
    rows: list[dict[str, str | int]],
    checks: dict[str, _Check],
    *,
    grouped: bool,
) -> None:
    sources = []
    with ZipFile(path, "w", compression=ZIP_DEFLATED) as archive:
        for row in rows:
            asset = checks[str(row["domain"])].asset
            if asset is None:
                raise ValueError("Missing exported asset")
            filename = asset.filename
            if grouped:
                filename = f"{row['status']}/{filename}"
            archive.writestr(filename, asset.output)
            sources.append(dict(row, file=filename))
        archive.writestr("sources.json", json.dumps(sources, indent=2))


def _describe(group: str, check: _Check) -> dict[str, str | int]:
    row: dict[str, str | int] = {
        "group": group,
        "domain": check.domain,
        "status": check.status,
        "detail": check.detail,
    }
    asset = check.asset
    logo = asset.original if asset is not None else check.small
    if logo is not None:
        row.update(
            source=logo.source,
            url=logo.url,
            format=logo.format,
            width=logo.width,
            height=logo.height,
        )
    if check.automatic:
        row.update(automatic=check.automatic, reference=check.reference)
    if asset is not None:
        row["output"] = asset.kind
        if check.status in {"ok", "small", "verified", "historical"}:
            row["file"] = asset.filename
        if asset.kind == "PNG":
            with Image.open(BytesIO(asset.output)) as image:
                row["png_size"] = image.width
    return row


def _draw(sheet: Image.Image, index: int, check: _Check) -> None:
    x, y = index % 6 * 240, index // 6 * 270
    draw = ImageDraw.Draw(sheet)
    asset = check.asset
    if asset is not None:
        with Image.open(BytesIO(asset.preview)) as image:
            tile = image.convert("RGBA")
            tile.thumbnail((188, 188), Image.Resampling.LANCZOS)
            sheet.paste(
                tile, (x + 120 - tile.width // 2, y + 106 - tile.height // 2), tile
            )
        origin = asset.original.source if check.status == "ok" else check.status
        label = f"{asset.kind}  /  {origin}"
    else:
        draw.text(
            (x + 120, y + 106), check.status, fill="#932921", anchor="mm", font_size=20
        )
        label = check.detail if check.small is not None else check.status
    color = "#455770" if check.status == "ok" else "#932921"
    draw.text(
        (x + 120, y + 222), check.domain, fill="#0b182c", anchor="mm", font_size=17
    )
    draw.text((x + 120, y + 246), label, fill=color, anchor="mm", font_size=13)
