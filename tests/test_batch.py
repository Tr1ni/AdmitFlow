from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from adapters.base import UniversityAdapter
from batch import sync_catalog
from database.models import Application, Program
from database.repository import DatabaseRepository
from domain.models import (
    ApplicantData,
    ApplicationData,
    CompetitionData,
    ProgramData,
    ProgramRef,
)
from parsers.base import ParserError, UniversityParser
from ranking.base import RankingKey, RankingPolicy


class BatchParser(UniversityParser):
    def supports_url(self, _url):
        return True

    def is_catalog_url(self, _url):
        return True

    def discover_programs(self, _url):
        return [
            ProgramRef(value, value, f"https://fake/{value}", 1)
            for value in ("A", "B", "C")
        ]

    def load_program(self, url):
        return self.load_program_ref(ProgramRef(url[-1], url[-1], url, 1))

    def load_program_ref(self, reference):
        if reference.external_id == "B":
            raise ParserError("broken program")
        entry = ApplicationData(
            applicant=ApplicantData(reference.external_id),
            source_rank=1,
            exam_score=Decimal("87.5"),
            total_score=Decimal("87.5"),
        )
        return ProgramData(
            university_code="FAKE",
            university_name="Fake",
            external_id=reference.external_id,
            name=reference.name or reference.external_id,
            url=reference.url,
            budget_places=1,
            competitions=[
                CompetitionData("general", "general", [entry], places=1)
            ],
        )


class ScorePolicy(RankingPolicy):
    def known_ranking_key(self, application) -> RankingKey:
        return (-application.total_score,)


def test_batch_failure_does_not_prevent_next_program_sync(tmp_path):
    adapter = UniversityAdapter("FAKE", BatchParser(), ScorePolicy())
    repository = DatabaseRepository(tmp_path / "batch.db")

    summary = sync_catalog(adapter, "https://fake/catalog", repository)

    assert summary.discovered == 3
    assert summary.synced == 2
    assert summary.failed == 1
    assert summary.failures[0].program.external_id == "B"
    assert summary.stats.added == 2
    with Session(repository.engine) as session:
        assert session.scalar(select(func.count()).select_from(Program)) == 2
        assert session.scalar(select(func.count()).select_from(Application)) == 2
