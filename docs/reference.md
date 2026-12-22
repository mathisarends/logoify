# Reference

The details behind the [README](../README.md).

## Assets in memory

`to_png` and `to_svg` return a frozen `RenderedLogo`. It holds the bytes and
everything known about them. The library never picks a destination, so pass
`asset.data` to a file, an object store, a database or an HTTP response.

```python
from logoify import Logoify, VectorUnavailable

logo = await Logoify().find("adidas.com")
try:
    asset = await logo.to_svg()
except VectorUnavailable:
    asset = await logo.to_png(size=512)

await workspace.write_bytes(path, asset.data)
return asset.model_dump(mode="json")
```

| Field | Meaning |
| --- | --- |
| `data` | PNG or SVG bytes. Left out of `model_dump` and `repr`. |
| `format`, `media_type` | `png` with `image/png` or `svg` with `image/svg+xml`. |
| `width`, `height`, `size` | Actual dimensions. `size` is the shorter side. |
| `source`, `url` | Where the original was found. |
| `small` | The original is a low-resolution reserve below 48 px. |
| `traced` | The SVG is a reconstruction of a raster original. |
| `has_transparency` | The export has transparent pixels, using a 128 px render for SVG. |
| `background_decision`, `background_removed` | Result of `transparent_on`, see below. |

The dump is safe to return from an agent tool because it never carries the
bytes. Treat `small: true` as a low-resolution reserve even when the source
can be traced. It needs a visual check before publication. A 96 px original
yields a 192 px PNG even when the requested size is 512.

SVG output always has real vector content. `to_svg` raises `VectorUnavailable`
if the vector extra is missing or tracing loses too much detail. Use PNG as
a fallback. Resize the artwork in the slide editor. Check traced contours
and colors before publishing a large mark.

## Rendering without blocking

`to_png` and `to_svg` render in a separate process. The native renderers hold
the interpreter lock, so a thread would freeze the event loop for the whole
render. The first lookup starts one process in the background, so it is usually
ready when the logo arrives. A second one starts only for exports that
overlap. Each takes about 30 MB and stays idle until the program exits.
Scripts need no `if __name__ == "__main__"` guard.

Where no process can start, as in a frozen application, rendering falls back
to a thread. A custom `upscaler` always runs in a thread. If a render process
dies, the export raises `RuntimeError` and the next one gets a new process.

## Command line

```bash
uv run logoify viadee.de report/viadee.png --size 512 --min-size 64
uv run --extra vector logoify adidas.com report/adidas.svg
```

The command creates missing parent directories and overwrites the PNG or SVG
path after rendering succeeds. It writes one JSON object with the absolute
`path` and the fields above. Failures produce JSON on stderr, exit 1 and leave
an existing file untouched. `--size` controls PNG resolution only. Originals
are cached under `~/.cache/logoify`.

## MCP server

`logoify-mcp` speaks MCP over stdio and needs the `mcp` extra. Both tools take
1 to 25 bare domains and the optional slide color `transparent_on`.

| Tool | Result |
| --- | --- |
| `find_logos` | PNG images in the response, 128 px by default and up to 512 px. Writes no files. |
| `save_logos` | `<domain>.png` or `<domain>.svg` in an absolute `directory`, with the paths. |

`save_logos` creates a missing directory and replaces files of the same name.
With `format="svg"` it saves a PNG where no clean vector exists. Check
`logo.format` or the path. A failed domain never stops the others. It appears
under `failed` with a reason. SVG content never enters the response, because
it comes from external sites.

| Option | Effect |
| --- | --- |
| `--read-only` | Offers only `find_logos`. |
| `--cache-dir PATH` | Keeps originals on disk. By default they stay in memory until the server stops. |
| `--no-external` | Disables the external fallback described below. |

To use a custom cache or fetcher, or to mount the tools in your own FastMCP
server, build the server in code:

```python
from logoify import Logoify, MemoryCache
from logoify.server import create_server

server = create_server(Logoify(cache=MemoryCache()), read_only=True)
```

## Slide backgrounds

By default the artwork stays as it is. Pass the actual slide color in `#RRGGBB`
format as `transparent_on` to request a transparent mark. The color is used
for testing only. It never becomes part of the output.

```python
logo = await find_logo("mercedes-benz.com")
light = await logo.to_svg(transparent_on="#F2F2F2")
dark = await logo.to_png(transparent_on="#181A20")
```

```bash
uv run --extra vector logoify mercedes-benz.com dark.svg --transparent-on "#181A20"
```

The automatic path looks for a uniform black or white border and a single
flat foreground. It recovers opacity at antialiased edges and clears matching
enclosed areas too. For a simple SVG it removes a separate backing element
only if the remaining shapes reproduce the expected mask. It checks the
foreground against the slide at a minimum contrast ratio of 3:1 and compares
the rendered contours and colors. Complex artwork stays intact. A white ring
on black keeps its background on a light slide and can lose it on a dark one.

`background_removed` reports a successful cutout. `background_decision` gives
the reason for each result.

| Decision | Meaning |
| --- | --- |
| `kept` | No slide color was supplied. |
| `already_transparent` | The original contains alpha. No cutout was attempted. |
| `ambiguous_background` | The background, contour or export could not be verified. |
| `insufficient_contrast` | The foreground would blend into the slide. |
| `removed` | The transparent export passed the checks. |

Review existing transparent logos against your slide as well. A black mark
can be hard to see on a dark slide. Logoify leaves its colors unchanged.
A `Logo` always holds the original, so a second export can use another
slide color.

## External fallback and privacy

If the domain fails DNS resolution, Logoify also tries the `www.` host once.
For a two-label domain the built-in fetcher requests that host right away,
alongside the bare domain, and uses the response only if the lookup leads there.
When the site cannot provide a usable icon, Logoify may send the resolved
hostname to Google's public S2 favicon service. This includes HTTP errors
and read timeouts. For a failed two-label host such as `example.org` with
no suitable S2 result, it tries S2 for `www.example.org` once. The service
can change or have stale icons. A hit is labeled `google-s2`.
Logoify skips this step on unresolved names, blocked
addresses and connection errors. It never uses a browser.

Use `Logoify(allow_external=False)`, `find_logo(domain, allow_external=False)`
or CLI `--no-external` to disable S2, Play Store and unlinked app probes.
The site may still reference its own CDN or redirect to another host.

## Batches and caching

```python
from datetime import timedelta
from logoify import FileCache, Logoify

domains = ["viadee.de", "github.com", "example.org"]
cache = FileCache(".logos", ttl=timedelta(days=30))
async with Logoify(cache=cache) as client:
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

Without a `cache` every lookup goes to the network and nothing touches the
disk. `FileCache` stores the original bytes and metadata of successful lookups
under `~/.cache/logoify` or the given directory for 90 days or the given `ttl`.
Entries are keyed by normalized domain, minimum size and external fallback
setting. Use `ttl=timedelta(0)` to refresh every entry.

`MemoryCache` keeps the latest 256 originals, or `max_entries`, until the
program ends.

To keep originals elsewhere, implement async `get` and `put` from the `Cache`
protocol. A `Logo` survives a round trip through `model_dump_json` and
`Logo.model_validate_json`, so a text column is enough. The constructor also
accepts custom `fetcher` and `upscaler` implementations. The callable fetcher
owns URL validation and download limits. The callable upscaler runs in a worker
thread and raises `VectorUnavailable` if it cannot produce an SVG.

## Selection and output

Logoify checks likely SVG links first and skips further downloads on a
confirmed SVG. It then prefers a manifest icon, an Apple touch icon and a
linked raster icon. Tile, mask and maskable-only entries are reserves.
For undersized Shopify thumbnails it tries up to two original files with
the version preserved. It also checks standard icon paths, square image
metadata, a size-specific Apple touch icon, `/favicon.svg` and an unlinked
`/site.webmanifest`. JPEG touch icons rank behind other eligible touch
icons to avoid compression artifacts. A linked JPEG icon competes with
the standard favicon on decoded size.
Among equal-size ICO frames the highest color depth wins.

On a redirect to a product page named after the requested domain, a linked
portal on that original domain takes priority over the parent company's icon.
For remaining gaps after favicon lookup, Logoify tries one linked portal or
store on the requested domain, a square site mark and a linked Google Play
listing whose package contains the brand. Only the package ID is forwarded.
If there is no linked portal, a small website icon can also be compared with
the icon at `app.<domain>`. This last guess requires a close visual match.
Portal discovery is limited to one level.

Supported raster formats are PNG, ICO, WebP, JPEG, GIF and AVIF.
The shorter decoded side determines raster eligibility. By default the target
is 64 px. If no such icon is available, a 48–63 px original can fill the gap
before contacting the external service. If better sources fail, a 16–47 px
original is returned with `logo.small` set to true. Use `min_size=48` to
exclude these reserves or `min_size=64` for a higher floor.
Any explicit minimum applies to all raster sources. SVGs scale freely.
The frozen Pydantic `Logo` contains `data`, `format`, `width`, `height`,
`source` and `url`. Its `size` property is the shorter side.

- `await logo.to_png(size=512)` renders a square PNG, up to 4096 px.
  Raster originals below 128 px enlarge at most 2×.
- Install the `vector` extra for tracing. PNG enlargement attempts tracing
  for flat originals from 128 through 1024 px. Smaller images always keep
  the 2× limit for PNG. Lanczos handles unsupported images and failed traces.
- SVG export can trace originals from 32 through 1024 px. Logoify estimates
  the palette, smooths edges at a higher working resolution and renders the
  paths back for a pixel comparison including alpha. A simple vertical
  gradient on a solid background can be reconstructed for SVG output.
- `await logo.to_svg()` returns the original SVG or a verified trace. When
  neither is available, it raises `VectorUnavailable`.
  Treat external SVG as untrusted. Prefer PNG when embedding untrusted content.

The built-in fetcher checks public addresses at every redirect, pins the
connection to a verified IP and preserves the TLS server name. Connections are
reused per host name within one lookup and closed at its end. It limits each
download to 10 seconds by default, five redirects and 4 MiB including after
decompression. For slow DNS and redirects use
`Logoify(fetcher=HttpFetcher(timeout=timedelta(seconds=45)))`. The hard
upper limit is one minute per resource.
Each page and its manifest contribute up to 24 links each. Invalid assets
are skipped. Network and image limits can cause a lookup to miss an icon.
