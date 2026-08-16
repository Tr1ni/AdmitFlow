from __future__ import annotations

from collections.abc import Sequence

from .base import UniversityAdapter
from .itmo import ITMO_ADAPTER


class UnsupportedUniversityError(RuntimeError):
    """Для URL не зарегистрирован подходящий university adapter."""


ADAPTERS: tuple[UniversityAdapter, ...] = (ITMO_ADAPTER,)


def get_adapter(
    url: str,
    adapters: Sequence[UniversityAdapter] = ADAPTERS,
) -> UniversityAdapter:
    for adapter in adapters:
        if adapter.parser.supports_url(url):
            return adapter
    raise UnsupportedUniversityError(f"Unsupported university/source URL: {url}")
