import pytest
from decimal import Decimal
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from adapters.base import UniversityAdapter
from adapters.registry import UnsupportedUniversityError, get_adapter
from database.models import Applicant, Application, Program, University
from database.repository import DatabaseRepository
from domain.models import (
    ApplicantData,
    ApplicationData,
    CompetitionData,
    ProgramData,
)
from parsers.base import UniversityParser
from parsers.itmo import ItmoParser
from ranking.base import RankingKey, RankingPolicy
from ranking.itmo import ItmoRankingPolicy


class FakeUniversityParser(UniversityParser):
    def supports_url(self, url: str) -> bool:
        return url.startswith("https://admission.fake.example/")

    def load_program(self, url: str) -> ProgramData:
        return ProgramData(
            university_code="FAKE",
            university_name="Тестовый университет",
            external_id="2362",
            name="Универсальная тестовая программа",
            url=url,
            budget_places=10,
            competitions=[
                CompetitionData(
                    external_key="general",
                    type_raw="general",
                    entries=[
                        ApplicationData(
                            applicant=ApplicantData("2413861"),
                            source_rank=1,
                            exam_score=Decimal("69"),
                            individual_score=Decimal("4"),
                            total_score=Decimal("73"),
                            exam_type_raw="Источник без ИТМО-терминов",
                            diploma_gpa=Decimal("4.8"),
                        )
                    ],
                )
            ],
        )


class FakeRankingPolicy(RankingPolicy):
    def known_ranking_key(self, application: ApplicationData) -> RankingKey:
        score = application.total_score
        return score is None, -(score or 0), application.applicant.external_id


FAKE_ADAPTER = UniversityAdapter(
    code="FAKE",
    parser=FakeUniversityParser(),
    ranking_policy=FakeRankingPolicy(),
)


def test_itmo_url_selects_complete_itmo_adapter():
    adapter = get_adapter("https://abit.itmo.ru/rating/master/budget/2362")

    assert adapter.code == "ITMO"
    assert isinstance(adapter.parser, ItmoParser)
    assert isinstance(adapter.ranking_policy, ItmoRankingPolicy)


def test_itmo_master_catalog_selects_complete_itmo_adapter():
    adapter = get_adapter("https://abit.itmo.ru/ratings/master")

    assert adapter.code == "ITMO"
    assert adapter.parser.is_catalog_url("https://abit.itmo.ru/ratings/master")
    assert isinstance(adapter.ranking_policy, ItmoRankingPolicy)


def test_unknown_url_raises_clear_error():
    with pytest.raises(
        UnsupportedUniversityError, match="Unsupported university/source URL"
    ):
        get_adapter("https://example-university.ru/list/123")


def test_fake_adapter_parser_policy_and_repository_need_no_itmo_code(tmp_path):
    url = "https://admission.fake.example/program/2362"
    adapter = get_adapter(url, adapters=[FAKE_ADAPTER])
    program = adapter.parser.load_program(url)

    ranked = adapter.ranking_policy.rank(program.applications)
    repository = DatabaseRepository(tmp_path / "fake.db")
    stats = repository.sync_program(program)

    assert adapter.code == "FAKE"
    assert ranked[0].applicant.external_id == "2413861"
    assert stats.added == 1
    with Session(repository.engine) as session:
        university = session.scalar(
            select(University).where(University.code == "FAKE")
        )
        assert university is not None
        assert session.scalar(select(func.count()).select_from(Program)) == 1
        assert session.scalar(select(func.count()).select_from(Applicant)) == 1
        application = session.scalar(select(Application))
        assert application is not None
        assert application.exam_type_raw == "Источник без ИТМО-терминов"
        assert application.total_score == 73
