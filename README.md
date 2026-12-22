# logoify

**Domain in, logo out.** Logoify finds a company's icon on its website and
gives you a clean PNG or SVG for reports, slides and dashboards. No API key,
no browser.

![60 logos found by Logoify, each labeled with the domain it came from](https://raw.githubusercontent.com/mathisarends/logoify/main/docs/logo-wall.png)

Every logo above was found from nothing but the domain below it.

## Install

```bash
uv add "logoify[vector]"
```

Requires Python 3.12 or newer. With pip, run `python -m pip install "logoify[vector]"`.
The `vector` extra turns pixel icons into SVGs. Leave it out if PNG is enough.

## Usage

```python
from logoify import find_logo

logo = await find_logo("github.com")

png = await logo.to_png(size=512)
svg = await logo.to_svg()

png.data  # bytes, ready for a file, a bucket or an HTTP response
png.media_type  # "image/png"
```

**Many domains at once.** Results arrive as soon as they are ready.

```python
from logoify import Logoify

async for result in Logoify().find_many(["spotify.com", "sap.com", "go.dev"]):
    if result.logo:
        asset = await result.logo.to_png()
    else:
        print(result.domain, result.error)
```

**Made for slides.** Pass the slide color and Logoify removes a plain
background when the logo stays readable without it.

```python
asset = await logo.to_png(transparent_on="#181A20")
```

**From the terminal.**

```bash
uv run logoify stripe.com stripe.svg
```

**For agents.** The `mcp` extra adds an [MCP](https://modelcontextprotocol.io)
server. Agents get the logos as images and save files only when they need them.

```json
{
  "mcpServers": {
    "logoify": {
      "command": "uvx",
      "args": [
        "--from",
        "logoify[mcp,vector]",
        "logoify-mcp"
      ]
    }
  }
}
```

## Good to know

- `to_svg` raises `VectorUnavailable` when a clean SVG is not possible.
  Fall back to `to_png` in that case.
- If a site has no usable icon, Logoify may ask Google's public favicon
  service. Turn that off with `allow_external=False`.
- Logos remain the property of their owners. Check their brand guidelines
  before publishing.

Caching, output fields, MCP tools and selection rules are in the
[reference](https://github.com/mathisarends/logoify/blob/main/docs/reference.md).
To work on Logoify itself, see
[contributing](https://github.com/mathisarends/logoify/blob/main/CONTRIBUTING.md).

Logoify is distributed under the [MIT License](https://github.com/mathisarends/logoify/blob/main/LICENSE).
