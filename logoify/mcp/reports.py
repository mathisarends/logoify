from pathlib import Path

from pydantic import BaseModel

from logoify.models import RenderedLogo


class FoundLogo(BaseModel, frozen=True):
    domain: str
    logo: RenderedLogo


class SavedLogo(FoundLogo, frozen=True):
    path: Path


class Failure(BaseModel, frozen=True):
    domain: str
    error: str
    message: str


class FindReport(BaseModel, frozen=True):
    found: list[FoundLogo]
    failed: list[Failure]


class SaveReport(BaseModel, frozen=True):
    saved: list[SavedLogo]
    failed: list[Failure]
