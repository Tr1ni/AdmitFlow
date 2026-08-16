from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

from domain.models import ApplicationData

from .base import RankingPolicy


@dataclass(frozen=True, slots=True)
class RankingMismatch:
    """Две заявки, занимающие одну позицию в source и policy-порядке."""

    position: int
    source_application: ApplicationData
    source_predicted_position: int
    predicted_application: ApplicationData
    predicted_source_position: int


@dataclass(frozen=True, slots=True)
class RankingValidationReport:
    total_applications: int
    compared: int
    matches: int
    mismatches: int
    known_order_violations: int
    incomplete_known_key_applications: int
    fallback_tie_groups: int
    fallback_applications: int
    unique_total_scores: int
    unique_known_keys: int
    mismatch_details: tuple[RankingMismatch, ...]

    @property
    def match_ratio(self) -> float:
        return self.matches / self.compared if self.compared else 1.0

    @property
    def mismatched_external_ids(self) -> tuple[str, ...]:
        """Совместимый краткий список policy-кандидатов первых mismatch."""
        return tuple(
            mismatch.predicted_application.applicant.external_id
            for mismatch in self.mismatch_details
        )


def validate_source_ranking(
    applications: list[ApplicationData],
    policy: RankingPolicy,
    *,
    mismatch_limit: int = 20,
) -> RankingValidationReport:
    """Сравнить snapshot с policy и отделить known-order ошибки от tie fallback."""
    if mismatch_limit < 0:
        raise ValueError("mismatch_limit не может быть отрицательным")

    ranked_source = sorted(
        (
            application
            for application in applications
            if application.source_rank is not None
        ),
        key=lambda application: (
            application.source_rank,
            application.applicant.external_id,
        ),
    )
    ranked_by_policy = policy.rank(ranked_source)
    predicted_positions = {
        application.applicant.external_id: position
        for position, application in enumerate(ranked_by_policy, 1)
    }
    source_positions = {
        application.applicant.external_id: position
        for position, application in enumerate(ranked_source, 1)
    }

    mismatch_details: list[RankingMismatch] = []
    matches = 0
    for position, (source, predicted) in enumerate(
        zip(ranked_source, ranked_by_policy, strict=True), 1
    ):
        if source.applicant.external_id == predicted.applicant.external_id:
            matches += 1
        elif len(mismatch_details) < mismatch_limit:
            mismatch_details.append(
                RankingMismatch(
                    position=position,
                    source_application=source,
                    source_predicted_position=predicted_positions[
                        source.applicant.external_id
                    ],
                    predicted_application=predicted,
                    predicted_source_position=source_positions[
                        predicted.applicant.external_id
                    ],
                )
            )

    known_keys = [
        policy.known_ranking_key(application) for application in ranked_source
    ]
    known_order_violations = sum(
        previous > current
        for previous, current in zip(known_keys, known_keys[1:])
    )
    known_key_counts = Counter(known_keys)
    tied_group_sizes = [count for count in known_key_counts.values() if count > 1]
    compared = len(ranked_source)

    return RankingValidationReport(
        total_applications=len(applications),
        compared=compared,
        matches=matches,
        mismatches=compared - matches,
        known_order_violations=known_order_violations,
        incomplete_known_key_applications=sum(
            not policy.has_complete_known_ranking_key(application)
            for application in ranked_source
        ),
        fallback_tie_groups=len(tied_group_sizes),
        fallback_applications=sum(tied_group_sizes),
        unique_total_scores=len(
            {application.total_score for application in ranked_source}
        ),
        unique_known_keys=len(known_key_counts),
        mismatch_details=tuple(mismatch_details),
    )


def format_ranking_validation(
    report: RankingValidationReport, *, program_id: str | None = None
) -> str:
    """Сформировать пригодный для CLI или отдельной debug-команды отчёт."""
    lines = ["Ranking validation:"]
    if program_id is not None:
        lines.append(f"Программа: {program_id}")
    lines.extend(
        (
            f"Всего заявок: {report.total_applications}",
            "Совпало позиций: "
            f"{report.matches}/{report.compared} ({report.match_ratio:.2%})",
            f"Расхождений: {report.mismatches}",
            "Противоречий по known ranking key: "
            f"{report.known_order_violations}",
            "Заявок с неполным known ranking key: "
            f"{report.incomplete_known_key_applications}",
            "Tie-групп с fallback source_rank: "
            f"{report.fallback_tie_groups} "
            f"({report.fallback_applications} заявок)",
            f"Уникальных total_score: {report.unique_total_scores}",
            f"Уникальных known ranking key: {report.unique_known_keys}",
        )
    )
    if report.mismatch_details:
        lines.append(
            f"Первые расхождения (до {len(report.mismatch_details)}):"
        )
        for mismatch in report.mismatch_details:
            lines.append(_format_mismatch(mismatch))
    return "\n".join(lines)


def _format_mismatch(mismatch: RankingMismatch) -> str:
    source = mismatch.source_application
    predicted = mismatch.predicted_application
    return (
        f"position={mismatch.position} "
        f"source=[{_format_application(source)}, "
        f"predicted_rank={mismatch.source_predicted_position}] "
        f"policy=[{_format_application(predicted)}, "
        f"predicted_rank={mismatch.position}, "
        f"source_position={mismatch.predicted_source_position}]"
    )


def _format_application(application: ApplicationData) -> str:
    return (
        f"applicant={application.applicant.external_id}, "
        f"source_rank={application.source_rank}, "
        f"total_score={application.total_score}, "
        f"exam_score={application.exam_score}, "
        f"individual_score={application.individual_score}, "
        f"exam_type_raw={application.exam_type_raw!r}, "
        f"priority={application.priority}, "
        f"diploma_gpa={application.diploma_gpa}, "
        f"consent={application.consent}, "
        f"main_highest_priority={application.main_highest_priority}, "
        f"passing_highest_priority={application.passing_highest_priority}"
    )
