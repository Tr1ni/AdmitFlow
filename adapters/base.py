from __future__ import annotations

from dataclasses import dataclass

from parsers.base import UniversityParser
from ranking.base import RankingPolicy


@dataclass(frozen=True, slots=True)
class UniversityAdapter:
    """Парсер и ranking policy одного университета."""

    code: str
    parser: UniversityParser
    ranking_policy: RankingPolicy

    def __post_init__(self) -> None:
        if not self.code.strip():
            raise ValueError("UniversityAdapter.code не должен быть пустым")
