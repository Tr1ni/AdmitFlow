from dataclasses import replace
from decimal import Decimal
from pathlib import Path

from domain.models import ApplicantData, ApplicationData
from parsers.itmo import ItmoParser
from ranking.itmo import ItmoRankingPolicy
from ranking.validation import format_ranking_validation, validate_source_ranking


FIXTURE = Path(__file__).parent / "fixtures" / "program_page_ranking.html"
URL = "https://abit.itmo.ru/rating/master/budget/2362"


def application(
    external_id: str,
    *,
    total: int,
    exam: int,
    individual: int = 0,
    exam_type: str = "ВЭ",
    gpa: float | None = None,
    rank: int | None = None,
) -> ApplicationData:
    return ApplicationData(
        applicant=ApplicantData(external_id),
        source_rank=rank,
        total_score=Decimal(str(total)),
        exam_score=Decimal(str(exam)),
        individual_score=Decimal(str(individual)),
        exam_type_raw=exam_type,
        diploma_gpa=Decimal(str(gpa)) if gpa is not None else None,
    )


def test_higher_total_score_ranks_above_lower_score():
    policy = ItmoRankingPolicy()
    lower = application("lower", total=80, exam=80, rank=1)
    higher = application("higher", total=95, exam=95, rank=2)

    assert policy.rank([lower, higher]) == [higher, lower]


def test_confirmed_total_then_exam_score_are_applied_in_order():
    policy = ItmoRankingPolicy()
    lower_exam = application("lower-exam", total=100, exam=90, rank=1)
    higher_exam = application(
        "higher-exam",
        total=100,
        exam=95,
        individual=5,
        rank=2,
    )

    assert policy.rank([lower_exam, higher_exam]) == [higher_exam, lower_exam]


def test_source_rank_is_fallback_for_unavailable_tie_breakers():
    policy = ItmoRankingPolicy()
    first = application(
        "first",
        total=90,
        exam=90,
        rank=1,
        exam_type="Портфолио",
        gpa=4.0,
    )
    second = replace(
        first,
        applicant=ApplicantData("second"),
        source_rank=2,
        exam_type_raw="Я-профессионал",
        diploma_gpa=Decimal("5.0"),
    )

    assert policy.rank([second, first]) == [first, second]


def test_policy_order_matches_consistent_source_fixture():
    program = ItmoParser().parse_html(FIXTURE.read_text(encoding="utf-8"), URL)

    report = validate_source_ranking(program.applications, ItmoRankingPolicy())

    assert report.compared == 4
    assert report.matches == 4
    assert report.mismatches == 0
    assert report.match_ratio == 1.0
    assert report.known_order_violations == 0
    assert report.incomplete_known_key_applications == 0
    assert report.total_applications == 4


def test_validation_separates_known_order_violation_from_exact_mismatch():
    applications = [
        application("lower", total=80, exam=80, rank=1),
        application("higher", total=90, exam=90, rank=2),
    ]

    report = validate_source_ranking(applications, ItmoRankingPolicy())

    assert report.matches == 0
    assert report.mismatches == 2
    assert report.known_order_violations == 1
    assert report.fallback_tie_groups == 0
    assert report.unique_total_scores == 2
    assert report.unique_known_keys == 2
    assert report.mismatch_details[0].source_predicted_position == 2


def test_validation_counts_fallback_tie_groups_without_calling_them_violations():
    applications = [
        application("A", total=90, exam=90, rank=1),
        application("B", total=90, exam=90, rank=2),
        application("C", total=80, exam=80, rank=3),
    ]

    report = validate_source_ranking(applications, ItmoRankingPolicy())

    assert report.matches == 3
    assert report.known_order_violations == 0
    assert report.fallback_tie_groups == 1
    assert report.fallback_applications == 2


def test_validation_report_formats_diagnostic_application_fields():
    applications = [
        application("lower", total=80, exam=80, rank=1, gpa=4.2),
        application("higher", total=90, exam=90, rank=2),
    ]

    report = validate_source_ranking(applications, ItmoRankingPolicy())
    formatted = format_ranking_validation(report, program_id="2445")

    assert "Программа: 2445" in formatted
    assert "Противоречий по known ranking key: 1" in formatted
    assert "applicant=lower" in formatted
    assert "diploma_gpa=4.2" in formatted


def test_validation_counts_incomplete_known_keys():
    missing = replace(
        application("missing", total=90, exam=90, rank=1),
        total_score=None,
        exam_score=None,
    )

    report = validate_source_ranking([missing], ItmoRankingPolicy())

    assert report.incomplete_known_key_applications == 1
