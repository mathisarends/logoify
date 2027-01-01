# Contributing

## Development

```bash
uv sync --locked --extra vector --extra mcp
uv run prek install
uv run prek run --all-files
uv run pytest
uv build
```

Logoify supports Python 3.12+. Use the pinned Python 3.13 for development.
The hooks run Ruff, mypy, ty, Pylint and Smelt, also in CI. For Ruff, formatting
and Smelt alone, run these checks. They change no files:

```bash
uv run smelt style sync --check --active
uv run ruff check --no-fix --no-fix-only
uv run ruff format --check
uv run smelt check
```

Apply Ruff's fixes with `uv run ruff check --fix` and `uv run ruff format`.

Smelt uses its [House Style](https://github.com/mathisarends/smelt/blob/v0.43.0/docs/policy.md)
from `.smelt/style.yml`. Never edit this copy. Put deviations in `smelt.yml`. Ruff's
shared settings in `.smelt/ruff.toml` belong to this project. To upgrade Smelt,
change the `smelt-cli` pin, then run `uv lock`, `uv sync --extra vector --extra mcp`,
`uv run smelt style sync` and the checks above.

## Releases

Before the first release, register a [pending PyPI publisher](https://pypi.org/manage/account/publishing/)
for project `logoify`, GitHub repository `mathisarends/logoify`, workflow
`release.yml` and environment `pypi`. Restrict that GitHub environment to
release tags.

Push a stable tag such as `v0.1.0` on the reviewed main commit. The workflow
checks the version against `pyproject.toml`, runs CI and uploads the tested
wheel and source archive to PyPI and then GitHub Releases.

## Live integration checks

The default test suite uses local fixtures and mock HTTP. Run the separate
live check with `uv run --extra vector -m scripts.live` for the original
30 companies. Add `--wide` to include 120 more domains from
[`scripts/domains.json`](scripts/domains.json), including `vivir.cloud`.
Both modes bypass cache hits. Add `--no-external` to disable Google S2.

```bash
uv run --extra vector -m scripts.live --wide
uv run --extra vector -m scripts.live --wide --baseline .live/wide/results.json
```

Inspect `contact.png`, `results.json`, `report-icons.zip` and `small-icons.zip`
under `.live/` or `.live/wide/`. Every domain has a row. The report archive
includes only rows marked `ok`. Small reserves have their own archive.
The review list in `scripts/benchmark.py` records
manual observations from this sample. Recheck it when sites change.
Logoify itself does not verify brand identity.

The comparison reads the previous report before overwriting it. It exits
with status 1 for any lost export or downgrade from original SVG to traced
SVG or PNG, or from traced SVG to PNG. New successes cannot offset losses.
Use `--require-all` to fail on any gap or pending review. Unexpected errors
and rendering failures fail the run in all modes.

### Supplemental sources

```bash
uv run --extra vector -m scripts.live --wide --timeout 45 --supplements --require-coverage
```

This opt-in check uses the same domains and tries the reviewed URLs in
[`scripts/supplements.json`](scripts/supplements.json) only for gaps, small
reserves and flagged results. The list includes official assets, app icons,
organization avatars, a regional favicon and historical icons. Some entries
isolate a symbol from the original artwork.

The catalog is specific to this sample and is never loaded by `Logoify.find`.
Normal site lookups are fresh. Reviewed files are cached separately and checked
against a SHA-256 digest on every use. The original outcome remains in the
`automatic` field.

Find the complete bundle in `.live/wide/supplemented/all-icons.zip`. It
separates regular results (`ok`), reviewed alternatives (`verified`), older
branding (`historical`) and small reserves (`small`). Check the status and
source in `sources.json` before using a mark.

`--require-coverage` fails when any domain has no file. `--require-all` still
demands regular results. The baseline comparison counts only regular results,
so a supplement cannot hide a regression. The catalog and `--no-external` are
mutually exclusive.

On 22 December 2026 the 150-domain sample yielded 133 regular files, 11
reviewed alternatives, three historical icons and three small reserves with
the command above. This measures coverage for a fixed set with manual
supplements. Site availability and branding can change.

### Offline slide audit

After a complete live check, keep its caches and `all-icons.zip` together.
Replay the same inputs with the original sampling options and
`--replay-backgrounds`. A missing original fails the run without going online.

```bash
uv run --extra vector -m scripts.live --wide --supplements --replay-backgrounds
```

This exports PNG and attempts vector-only SVG for every mark on light
(`#F2F2F2`) and dark (`#181A20`) slides. It checks that retained exports
match the default bytes, transparent marks retain alpha and PNG and SVG
decisions agree. It compares vector availability against the previous
archive and reports any changes to the default export.

Find `assets.zip` and `results.json` in the sample's `backgrounds/` directory.
The archive groups the files by slide and original source category.

The 150-domain replay on 22 December 2026 yielded 150 PNGs and 123 true SVGs
per slide. Each color gave these counts, for different sets of logos:

- 96 originals already contained transparency.
- Four passed the cutout checks.
- Three kept their backgrounds for contrast.
- 47 were left intact because removal was uncertain.

These checks cover export behavior. They cannot establish
brand identity or guarantee the visibility of an already transparent logo.
