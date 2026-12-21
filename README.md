# logoify

Find the best website icon for a domain and save it for a report.
Logoify uses async HTTP and local image processing on Python 3.11+.
It needs no API key. Put the company name next to the icon in your report.

```bash
uv add /path/to/logoify
```

In an async function, use the short form for a single site.

```python
from logoify import find_logo

logo = await find_logo("viadee.de")
await logo.save("viadee.png", size=512)
```

## Report tool

Use the async function directly in an agent or invoke the equivalent command.
Both create missing parent directories and overwrite the supplied PNG path.
Choose the destination in the report workspace.

```python
from logoify import save_logo

saved = await save_logo("viadee.de", "report/viadee.png", size=512)
metadata = saved.model_dump(mode="json")
```

```bash
uv run logoify viadee.de report/viadee.png --size 512 --min-size 64
```

The CLI writes one JSON object with the absolute `path`, actual pixel `size`,
`source` and final asset `url`. Lookup failures produce JSON on stderr and exit 1.
A 96 px original yields a 192 px PNG even when the requested size is 512.

## Batches and storage

```python
from datetime import timedelta
from logoify import Logoify

domains = ["viadee.de", "github.com", "example.org"]
async with Logoify(cache_dir=".logos", cache_ttl=timedelta(days=90)) as client:
    async for result in client.find_many(domains, concurrency=10):
        if result.logo is None:
            print(result.domain, result.error)
            continue
        print(result.domain, result.logo.source, result.logo.url)
```

`find_many` streams results as they finish and limits the number of active
domains. `await client.find(domain, min_size=64)` raises `SiteUnreachable` on
homepage fetch failure or `LogoNotFound` if no eligible asset remains.
`LogoNotFound.candidates` holds decoded originals that missed the size threshold.
Supply bare domains. Name resolution from company names, browser rendering,
header logos and image search are outside the scope of this library.

Successful lookups cache the original bytes and metadata for 90 days under
`~/.cache/logoify`, keyed by normalized domain and minimum size. Set
`cache_ttl=timedelta(0)` to force a fresh lookup. The constructor also accepts
custom `fetcher`, `cache` and `upscaler` implementations. The callable fetcher
owns URL validation and download limits. The callable upscaler runs in a worker
thread. A cache implements async `get` and `put`.

## Selection and output

Logoify prefers a linked SVG, then a manifest icon, an Apple touch icon
and a linked raster icon. Maskable-only entries are reserves. If no linked
icon qualifies, it checks `/apple-touch-icon.png` and `/favicon.ico`.
The shortest decoded side determines raster eligibility. SVGs scale freely.
The frozen Pydantic `Logo` contains `data`, `format`, `width`, `height`,
`source` and `url`. Its `size` property is the shorter side.

- `await logo.to_png(size=512)` returns PNG bytes. Output is square, up to 4096 px.
  Raster originals below 128 px enlarge at most 2×.
- Install the `vector` extra for optional tracing. On enlargement, flat artwork
  from 128 through 1024 px is traced and rendered back for comparison.
  Gradients and traces with excessive pixel error use Lanczos. Without the
  extra all raster resizing uses Lanczos.
- `await logo.to_svg()` returns the original SVG or a verified trace. When
  neither is available, the SVG embeds a PNG. `save` selects SVG only for
  a `.svg` extension. Treat external SVG as untrusted and use PNG for reports.

The built-in fetcher checks public addresses at every redirect, pins the
connection to a verified IP and preserves the TLS server name. It limits each
download to 10 seconds, five redirects and 4 MiB including after decompression.
Each page and its manifest contribute up to 24 links each. Invalid assets
are skipped. Network and image limits can cause a lookup to miss an icon.

## Development

```bash
uv sync --locked --extra vector
uv run prek install
uv run prek run --all-files
uv run pytest
uv build
```

Use the pinned Python 3.13 for development. Smelt requires Python 3.12+.
The hooks run Ruff, mypy, ty, Pylint and Smelt. Run
`uv run smelt context logoify/client.py` before editing a module.

The tests use local fixtures and mock HTTP. Run `uv run -m scripts.live`
separately for a fresh 30-company check. Inspect `.live/contact.png` to
confirm that the rendered images are recognizable.

On 2026-12-21, 24 of 30 sites produced recognizable icons with the default
64 px minimum. The homepages for sap.com and adidas.com failed to load.
Google, Amazon, NVIDIA and DHL had no qualifying icon in that run.
