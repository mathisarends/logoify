import asyncio
from collections.abc import Awaitable, Callable, Sequence
from typing import TypeVar

from logoify.errors import LogoNotFound, SiteUnreachable

from .reports import Failure

_Export = TypeVar("_Export")

_CONCURRENCY = 10


async def for_each(
    domains: Sequence[str], export: Callable[[str], Awaitable[_Export]]
) -> tuple[list[_Export], list[Failure]]:
    slots = asyncio.Semaphore(_CONCURRENCY)

    async def attempt(domain: str) -> _Export:
        async with slots:
            return await export(domain)

    unique = list(dict.fromkeys(domains))
    outcomes = await asyncio.gather(*map(attempt, unique), return_exceptions=True)
    exported: list[_Export] = []
    failed: list[Failure] = []
    for domain, outcome in zip(unique, outcomes, strict=True):
        if isinstance(outcome, BaseException):
            failed.append(_failure(domain, outcome))
        else:
            exported.append(outcome)
    return exported, failed


def _failure(domain: str, error: BaseException) -> Failure:
    match error:
        case SiteUnreachable():
            message = "Website unreachable. Check the spelling or try another domain."
        case LogoNotFound():
            message = "No usable icon on this website. Try another company domain."
        case UnicodeError():
            message = "Not a valid domain. Expected a bare domain such as spotify.com."
        case _:
            message = str(error)
    return Failure(domain=domain, error=type(error).__name__, message=message)
