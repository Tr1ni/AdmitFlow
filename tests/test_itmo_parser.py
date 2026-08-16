from datetime import datetime
from decimal import Decimal
from pathlib import Path

import pytest

from parsers.itmo import (
    InvalidProgramUrlError,
    ItmoParser,
    extract_program_id,
    parse_application,
)


FIXTURES = Path(__file__).parent / "fixtures"
URL = "https://abit.itmo.ru/rating/master/budget/2362"


@pytest.fixture
def program():
    return ItmoParser().parse_html(
        (FIXTURES / "program_page.html").read_text(encoding="utf-8"), URL
    )


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        (URL, "2362"),
        ("https://abit.itmo.ru/ranking/master/budget/2363/", "2363"),
        ("https://abit.itmo.ru/rating/bachelor/contract/2200?from=test", "2200"),
    ],
)
def test_extract_program_id(url, expected):
    assert extract_program_id(url) == expected


def test_extract_program_id_rejects_unrelated_url():
    with pytest.raises(InvalidProgramUrlError):
        extract_program_id("https://example.com/rating/master/budget/2362")


def test_parse_program_metadata(program):
    assert program.university_code == "ITMO"
    assert program.university_name == "Университет ИТМО"
    assert program.external_id == "2362"
    assert program.name == "Программное обеспечение высоконагруженных систем"
    assert program.budget_places == 35
    assert program.source_updated_at == datetime.fromisoformat(
        "2026-08-15T12:00:00+03:00"
    )


def test_parse_one_application_without_interpreting_exam_type(program):
    application = program.applications[0]

    assert application.applicant.external_id == "2413861"
    assert application.rank == 48
    assert application.exam_type_raw == "ВЭ"
    assert application.priority == 5
    assert application.diploma_gpa == Decimal("4.72")
    assert application.consent is False
    assert application.main_highest_priority is False
    assert application.passing_highest_priority is False


def test_exam_score_zero_is_not_converted_to_none(program):
    application = program.applications[0]

    assert application.exam_score == 0
    assert application.individual_score == 0
    assert application.total_score == 0


def test_fractional_scores_are_preserved():
    application = parse_application(
        {
            "sspvo_id": "A",
            "position": 1,
            "exam_scores": 92.5,
            "ia_scores": 0,
            "total_scores": "92,5",
        }
    )

    assert application.exam_score == Decimal("92.5")
    assert application.individual_score == Decimal("0")
    assert application.total_score == Decimal("92.5")


def test_exam_individual_and_total_scores_are_strictly_separated(program):
    application = next(
        item
        for item in program.applications
        if item.applicant.external_id == "2413864"
    )

    assert application.exam_score == 69
    assert application.individual_score == 4
    assert application.total_score == 73
    assert application.exam_type_raw == "Я-профессионал"


def test_null_boolean_is_preserved(program):
    application = next(
        item
        for item in program.applications
        if item.applicant.external_id == "2413862"
    )

    assert application.consent is None
