import pytest

from logoify import MemoryCache
from tests.test_images import original


async def test_memory_cache_drops_the_oldest_original_when_full() -> None:
    cache = MemoryCache(max_entries=2)
    logo = original("96.png")
    for key in ("first", "second", "third"):
        await cache.put(key, logo)
    assert await cache.get("first") is None
    assert await cache.get("second") is logo
    assert await cache.get("third") is logo


def test_memory_cache_needs_room_for_an_entry() -> None:
    with pytest.raises(ValueError, match="positive"):
        MemoryCache(max_entries=0)
