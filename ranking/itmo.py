from __future__ import annotations

from decimal import Decimal

from domain.models import ApplicationData

from .base import RankingKey, RankingPolicy


class ItmoRankingPolicy(RankingPolicy):
    """Минимальная проверяемая часть ранжирования магистратуры ИТМО.

    Официальные правила после суммы конкурсных и экзаменационных баллов также
    используют статус мероприятия и индивидуальные достижения. Публичный
    payload не раскрывает эти данные полностью, поэтому моделировать их было бы
    недостоверно. Для такого хвоста сохраняется порядок source rank.
    """

    def known_ranking_key(self, application: ApplicationData) -> RankingKey:
        total_missing, total = _descending(application.total_score)
        exam_missing, exam = _descending(application.exam_score)

        return (
            total_missing,
            total,
            exam_missing,
            exam,
        )

    def has_complete_known_ranking_key(self, application: ApplicationData) -> bool:
        return application.total_score is not None and application.exam_score is not None


def _descending(value: Decimal | None) -> tuple[bool, Decimal | int]:
    return value is None, -value if value is not None else 0
