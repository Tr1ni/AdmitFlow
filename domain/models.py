from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal


@dataclass(frozen=True, slots=True)
class ProgramRef:
    """Ссылка на опубликованную конкурсную группу из каталога вуза."""

    external_id: str
    name: str | None
    url: str
    budget_places: int | None = None


@dataclass(frozen=True, slots=True)
class ApplicantData:
    """Абитуриент в пространстве идентификаторов одного университета."""

    external_id: str


@dataclass(frozen=True, slots=True)
class ApplicationData:
    """Одна опубликованная строка внутри конкретного конкурса."""

    applicant: ApplicantData
    source_rank: int | None = None
    exam_score: Decimal | None = None
    individual_score: Decimal | None = None
    total_score: Decimal | None = None
    exam_type_raw: str | None = None
    priority: int | None = None
    diploma_gpa: Decimal | None = None
    consent: bool | None = None
    main_highest_priority: bool | None = None
    passing_highest_priority: bool | None = None
    source_metadata: dict[str, object] = field(default_factory=dict)

    @property
    def rank(self) -> int | None:
        """Совместимый alias опубликованного source rank."""
        return self.source_rank


@dataclass(frozen=True, slots=True)
class CompetitionData:
    """Независимый конкурсный пул одной программы."""

    external_key: str
    type_raw: str
    entries: list[ApplicationData]
    places: int | None = None
    source_order: int | None = None
    source_metadata: dict[str, object] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ProgramData:
    """Снимок всех доступных конкурсных пулов программы."""

    university_code: str
    university_name: str
    external_id: str
    name: str
    url: str
    competitions: list[CompetitionData]
    budget_places: int | None = None
    source_updated_at: datetime | None = None
    list_available: bool = True
    applications_complete: bool = True

    @property
    def applications(self) -> list[ApplicationData]:
        """Плоское представление только для общих счётчиков и совместимости."""
        return [
            entry
            for competition in self.competitions
            for entry in competition.entries
        ]
