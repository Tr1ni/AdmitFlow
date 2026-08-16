from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterable

from domain.models import ApplicationData


RankingKey = tuple[object, ...]


class RankingPolicy(ABC):
    """Университетские правила пересчёта конкурсного порядка."""

    @abstractmethod
    def known_ranking_key(self, application: ApplicationData) -> RankingKey:
        """Ключ только из подтверждённых конкурсных критериев."""

    def fallback_ranking_key(self, application: ApplicationData) -> RankingKey:
        """Технический ключ для неизвестных tie-breaker'ов snapshot."""
        rank_missing = application.source_rank is None
        source_rank = (
            application.source_rank if application.source_rank is not None else 0
        )
        return (
            rank_missing,
            source_rank,
            application.applicant.external_id,
        )

    def has_complete_known_ranking_key(self, application: ApplicationData) -> bool:
        """Все ли подтверждённые критерии доступны для этой заявки."""
        return True

    def ranking_key(self, application: ApplicationData) -> RankingKey:
        """Полный ключ: подтверждённая часть и детерминированный fallback."""
        return (
            *self.known_ranking_key(application),
            *self.fallback_ranking_key(application),
        )

    def rank(self, applications: Iterable[ApplicationData]) -> list[ApplicationData]:
        return sorted(applications, key=self.ranking_key)
