from pathlib import Path
from urllib.parse import urlsplit

from logoify import FetchError, Resource
from tests.logos import FIXTURES


class Website:
    def __init__(self, *files: str):
        self.files = set(files)
        self.calls: list[str] = []

    async def __call__(self, url: str) -> Resource:
        self.calls.append(url)
        path = urlsplit(url)
        if path.hostname == "offline.test":
            raise FetchError("offline")
        if path.path == "/":
            return Resource(
                "https://cdn.test/company/", (FIXTURES / "index.html").read_bytes()
            )
        name = Path(path.path).name
        if name not in self.files:
            raise FetchError("missing")
        return Resource(url, (FIXTURES / name).read_bytes())
