import json
from pathlib import Path
from zipfile import ZipFile

import pytest

from logoify import FetchError, Logoify, Resource
from scripts.benchmark import regressions, run_sample, sample

FIXTURES = Path(__file__).parent / "fixtures"


def test_wide_sample_keeps_the_original_domains_and_adds_vivir():
    groups = sample(wide=True)
    domains = [site for group in groups.values() for site in group]
    assert len(domains) == len(set(domains)) == 150
    assert domains[:30] == sample(wide=False)["Original 30"]
    assert "vivir.cloud" in domains[30:]


async def test_live_check_packaging_survives_site_failures_offline(tmp_path):
    async def fetch(url: str) -> Resource:
        if url == "https://broken.test/":
            raise FetchError("Timeout")
        if url == "https://small.test/favicon.ico":
            return Resource(url, (FIXTURES / "16.png").read_bytes())
        if url == "https://small.test/":
            return Resource(url, b"<html></html>")
        if url.endswith("/icon.svg"):
            return Resource(url, (FIXTURES / "icon.svg").read_bytes())
        if url in {"https://good.test/", "https://fitogram.pro/"}:
            return Resource(url, b'<link rel="icon" href="/icon.svg">')
        raise FetchError("Missing", status_code=404)

    sites = ["broken.test", "small.test", "fitogram.pro", "good.test"]
    client = Logoify(fetcher=fetch, cache_dir=tmp_path / "cache", allow_external=False)
    rows = await run_sample(client, tmp_path, {"test": sites})
    assert [row["domain"] for row in rows] == sites
    assert [row["status"] for row in rows] == [
        "unreachable",
        "small",
        "review",
        "ok",
    ]
    assert rows[1]["width"] == 16
    assert rows[1]["png_size"] == 32
    assert rows[3]["output"] == "original SVG"
    assert json.loads((tmp_path / "results.json").read_bytes()) == rows
    with ZipFile(tmp_path / "report-icons.zip") as archive:
        assert archive.namelist() == ["good.test.svg", "sources.json"]
        assert archive.read("good.test.svg") == (FIXTURES / "icon.svg").read_bytes()
        assert json.loads(archive.read("sources.json")) == [rows[3]]
    with ZipFile(tmp_path / "small-icons.zip") as archive:
        assert archive.namelist() == ["small.test.png", "sources.json"]
        assert json.loads(archive.read("sources.json")) == [rows[1]]
    with ZipFile(tmp_path / "all-icons.zip") as archive:
        assert archive.namelist() == [
            "small/small.test.png",
            "ok/good.test.svg",
            "sources.json",
        ]
        assert (
            json.loads(archive.read("sources.json"))[0]["file"]
            == "small/small.test.png"
        )


@pytest.mark.parametrize(
    ("status", "output"),
    [
        ("too small", ""),
        ("review", "original SVG"),
        ("ok", "traced SVG"),
        ("ok", "PNG"),
    ],
)
def test_integration_comparison_flags_lost_or_degraded_vectors(status, output):
    before = [{"domain": "a.test", "status": "ok", "output": "original SVG"}]
    after = [{"domain": "a.test", "status": status, "output": output}]
    assert regressions(before, after) == ["a.test"]


def test_new_hits_do_not_hide_lost_domains():
    before = [{"domain": "a.test", "status": "ok", "output": "PNG"}]
    after = [{"domain": "b.test", "status": "ok", "output": "PNG"}]
    assert regressions(before, after) == ["a.test"]


async def test_failed_supplement_never_approves_a_flagged_icon(tmp_path):
    async def website(url: str) -> Resource:
        if url == "https://fitogram.pro/":
            return Resource(url, b'<link rel="icon" href="/icon.svg">')
        return Resource(url, (FIXTURES / "icon.svg").read_bytes())

    client = Logoify(fetcher=website, cache_dir=tmp_path / "cache")
    rows = await run_sample(
        client, tmp_path, {"test": ["fitogram.pro"]}, supplements=client
    )
    assert rows[0]["status"] == "review"
    assert "file" not in rows[0]
    with ZipFile(tmp_path / "all-icons.zip") as archive:
        assert archive.namelist() == ["sources.json"]
