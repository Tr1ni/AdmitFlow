from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import event, select
from sqlalchemy.engine import URL, create_engine
from sqlalchemy.orm import Session

from domain.models import ApplicantData, ApplicationData, CompetitionData, ProgramData

from .models import Applicant, Application, Base, Competition, Program, University


LOGGER = logging.getLogger(__name__)
APPLICATION_FIELDS = (
    "source_rank",
    "exam_score",
    "individual_score",
    "total_score",
    "exam_type_raw",
    "priority",
    "diploma_gpa",
    "consent",
    "main_highest_priority",
    "passing_highest_priority",
    "source_metadata",
)


class RepositoryError(RuntimeError):
    """Базовая ожидаемая ошибка синхронизации с локальной БД."""


class SuspiciousDatasetError(RepositoryError):
    """Новый dataset слишком мал и потенциально является результатом сбоя."""


@dataclass(frozen=True, slots=True)
class SyncStats:
    received: int
    added: int
    changed: int
    unchanged: int
    deactivated: int

    def __add__(self, other: "SyncStats") -> "SyncStats":
        return SyncStats(
            received=self.received + other.received,
            added=self.added + other.added,
            changed=self.changed + other.changed,
            unchanged=self.unchanged + other.unchanged,
            deactivated=self.deactivated + other.deactivated,
        )

    @classmethod
    def empty(cls) -> "SyncStats":
        return cls(0, 0, 0, 0, 0)


class DatabaseRepository:
    """Атомарная на уровне программы синхронизация снимков с SQLite."""

    def __init__(
        self,
        db_path: str | Path = "data/admitflow.db",
        *,
        sanity_check_minimum: int = 100,
        sanity_check_ratio: float = 0.5,
    ) -> None:
        if sanity_check_minimum < 1:
            raise ValueError("sanity_check_minimum должен быть положительным")
        if not 0 < sanity_check_ratio <= 1:
            raise ValueError("sanity_check_ratio должен находиться в интервале (0, 1]")

        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.sanity_check_minimum = sanity_check_minimum
        self.sanity_check_ratio = sanity_check_ratio
        url = URL.create("sqlite", database=str(self.db_path.resolve()))
        self.engine = create_engine(url)
        event.listen(self.engine, "connect", self._enable_foreign_keys)

    @staticmethod
    def _enable_foreign_keys(dbapi_connection: object, _: object) -> None:
        cursor = dbapi_connection.cursor()  # type: ignore[attr-defined]
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    def initialize(self) -> None:
        Base.metadata.create_all(self.engine)

    def sync_program(self, data: ProgramData) -> SyncStats:
        self._validate_program_data(data)
        self.initialize()
        synchronized_at = datetime.now(timezone.utc)
        incoming_competitions = {
            competition.external_key: competition
            for competition in data.competitions
        }
        incoming_entries = {
            (competition.external_key, entry.applicant.external_id): entry
            for competition in data.competitions
            for entry in competition.entries
        }

        with Session(self.engine) as session, session.begin():
            university = self._get_or_create_university(session, data)
            program = self._get_or_create_program(
                session, university, data, synchronized_at
            )
            existing_competitions = {
                competition.external_key: competition
                for competition in session.scalars(
                    select(Competition).where(Competition.program_id == program.id)
                )
            }
            existing_entries = {
                (competition_key, applicant_external_id): application
                for application, competition_key, applicant_external_id in session.execute(
                    select(
                        Application,
                        Competition.external_key,
                        Applicant.external_id,
                    )
                    .join(Competition, Application.competition_id == Competition.id)
                    .join(Applicant, Application.applicant_id == Applicant.id)
                    .where(Application.program_id == program.id)
                )
            }

            if data.list_available and data.applications_complete:
                self._validate_competition_sizes(
                    data,
                    existing_competitions,
                    existing_entries,
                    incoming_competitions,
                )

            self._update_program(program, data, synchronized_at)
            if not data.list_available:
                return SyncStats.empty()

            stored_competitions = self._upsert_competitions(
                session, program, existing_competitions, data.competitions
            )
            applicant_ids = {
                entry.applicant.external_id for entry in incoming_entries.values()
            }
            existing_applicants = (
                {
                    applicant.external_id: applicant
                    for applicant in session.scalars(
                        select(Applicant).where(
                            Applicant.university_id == university.id,
                            Applicant.external_id.in_(applicant_ids),
                        )
                    )
                }
                if applicant_ids
                else {}
            )

            added = 0
            changed = 0
            unchanged = 0
            for (competition_key, external_id), entry_data in incoming_entries.items():
                applicant = self._upsert_applicant(
                    session,
                    university,
                    existing_applicants,
                    entry_data.applicant,
                    synchronized_at,
                )
                competition = stored_competitions[competition_key]
                stored = existing_entries.get((competition_key, external_id))
                if stored is None:
                    session.add(
                        Application(
                            applicant=applicant,
                            program=program,
                            competition=competition,
                            is_active=True,
                            updated_at=synchronized_at,
                            **self._application_values(entry_data),
                        )
                    )
                    added += 1
                elif self._application_changed(stored, entry_data):
                    for field, value in self._application_values(entry_data).items():
                        setattr(stored, field, value)
                    stored.is_active = True
                    stored.updated_at = synchronized_at
                    changed += 1
                else:
                    unchanged += 1

            deactivated = 0
            if data.applications_complete:
                for key, stored in existing_entries.items():
                    if key not in incoming_entries and stored.is_active:
                        stored.is_active = False
                        stored.updated_at = synchronized_at
                        deactivated += 1

        LOGGER.info(
            "Sync stats: received=%s added=%s changed=%s unchanged=%s "
            "deactivated=%s",
            len(incoming_entries),
            added,
            changed,
            unchanged,
            deactivated,
        )
        return SyncStats(
            received=len(incoming_entries),
            added=added,
            changed=changed,
            unchanged=unchanged,
            deactivated=deactivated,
        )

    @staticmethod
    def _validate_program_data(data: ProgramData) -> None:
        if not data.university_code.strip():
            raise RepositoryError("university_code не должен быть пустым")
        if not data.external_id.strip():
            raise RepositoryError("external_id программы не должен быть пустым")
        if not data.list_available and data.competitions:
            raise RepositoryError("недоступный список не должен содержать competitions")
        if (
            data.list_available
            and data.applications_complete
            and data.budget_places != 0
            and not data.competitions
        ):
            raise SuspiciousDatasetError("доступный непустой список не содержит competitions")

        competition_keys = [item.external_key for item in data.competitions]
        if any(not key.strip() for key in competition_keys):
            raise RepositoryError("external_key конкурса не должен быть пустым")
        if len(set(competition_keys)) != len(competition_keys):
            raise RepositoryError("dataset содержит повторяющиеся competitions")
        for competition in data.competitions:
            external_ids = [entry.applicant.external_id for entry in competition.entries]
            if any(not external_id.strip() for external_id in external_ids):
                raise RepositoryError("external_id абитуриента не должен быть пустым")
            if len(set(external_ids)) != len(external_ids):
                raise RepositoryError(
                    "dataset содержит повтор applicant внутри competition "
                    f"{competition.external_key}"
                )

    def _validate_competition_sizes(
        self,
        data: ProgramData,
        existing_competitions: dict[str, Competition],
        existing_entries: dict[tuple[str, str], Application],
        incoming_competitions: dict[str, CompetitionData],
    ) -> None:
        all_keys = set(existing_competitions) | set(incoming_competitions)
        for competition_key in all_keys:
            previous_active = sum(
                stored.is_active
                for (stored_key, _), stored in existing_entries.items()
                if stored_key == competition_key
            )
            incoming = incoming_competitions.get(competition_key)
            new_count = len(incoming.entries) if incoming is not None else 0
            self._validate_dataset_size(
                previous_active,
                new_count,
                f"{data.university_code}:{data.external_id}:{competition_key}",
            )

    def _validate_dataset_size(
        self, previous_active_count: int, new_count: int, label: str
    ) -> None:
        empty_after_nonempty = previous_active_count > 0 and new_count == 0
        ratio_is_suspicious = (
            previous_active_count >= self.sanity_check_minimum
            and new_count < previous_active_count * self.sanity_check_ratio
        )
        if empty_after_nonempty or ratio_is_suspicious:
            message = (
                f"подозрительно неполный dataset {label}: "
                f"было активных заявок {previous_active_count}, получено {new_count}"
            )
            LOGGER.error(message)
            raise SuspiciousDatasetError(message)

    @staticmethod
    def _get_or_create_university(session: Session, data: ProgramData) -> University:
        university = session.scalar(
            select(University).where(University.code == data.university_code)
        )
        if university is None:
            university = University(code=data.university_code, name=data.university_name)
            session.add(university)
            session.flush()
        else:
            university.name = data.university_name
        return university

    @staticmethod
    def _get_or_create_program(
        session: Session,
        university: University,
        data: ProgramData,
        synchronized_at: datetime,
    ) -> Program:
        program = session.scalar(
            select(Program).where(
                Program.university_id == university.id,
                Program.external_id == data.external_id,
            )
        )
        if program is None:
            program = Program(
                university=university,
                external_id=data.external_id,
                name=data.name,
                url=data.url,
                budget_places=data.budget_places,
                list_available=data.list_available,
                applications_complete=data.applications_complete,
                synced_at=synchronized_at,
                source_updated_at=data.source_updated_at,
            )
            session.add(program)
            session.flush()
        return program

    @staticmethod
    def _update_program(
        program: Program, data: ProgramData, synchronized_at: datetime
    ) -> None:
        program.name = data.name
        program.url = data.url
        program.budget_places = data.budget_places
        program.list_available = data.list_available
        program.applications_complete = data.applications_complete
        program.synced_at = synchronized_at
        program.source_updated_at = data.source_updated_at

    @staticmethod
    def _upsert_competitions(
        session: Session,
        program: Program,
        existing: dict[str, Competition],
        incoming: list[CompetitionData],
    ) -> dict[str, Competition]:
        for data in incoming:
            competition = existing.get(data.external_key)
            if competition is None:
                competition = Competition(
                    program=program,
                    external_key=data.external_key,
                    type_raw=data.type_raw,
                    places=data.places,
                    source_order=data.source_order,
                    source_metadata=data.source_metadata,
                )
                session.add(competition)
                existing[data.external_key] = competition
            else:
                competition.type_raw = data.type_raw
                competition.places = data.places
                competition.source_order = data.source_order
                competition.source_metadata = data.source_metadata
        session.flush()
        return existing

    @staticmethod
    def _upsert_applicant(
        session: Session,
        university: University,
        existing: dict[str, Applicant],
        data: ApplicantData,
        synchronized_at: datetime,
    ) -> Applicant:
        applicant = existing.get(data.external_id)
        if applicant is None:
            applicant = Applicant(
                university=university,
                external_id=data.external_id,
                updated_at=synchronized_at,
            )
            session.add(applicant)
            existing[data.external_id] = applicant
        return applicant

    @staticmethod
    def _application_values(data: ApplicationData) -> dict[str, object]:
        return {field: getattr(data, field) for field in APPLICATION_FIELDS}

    @classmethod
    def _application_changed(
        cls, stored: Application, incoming: ApplicationData
    ) -> bool:
        return not stored.is_active or any(
            getattr(stored, field) != getattr(incoming, field)
            for field in APPLICATION_FIELDS
        )

    def dispose(self) -> None:
        self.engine.dispose()
