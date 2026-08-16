from __future__ import annotations

import logging
from dataclasses import dataclass

from adapters.base import UniversityAdapter
from database.repository import DatabaseRepository, SyncStats
from domain.models import CompetitionData, ProgramData, ProgramRef
from ranking.validation import format_ranking_validation, validate_source_ranking


LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class BatchFailure:
    program: ProgramRef
    error: str


@dataclass(frozen=True, slots=True)
class BatchSummary:
    discovered: int
    synced: int
    zero_budget_no_list: int
    failures: tuple[BatchFailure, ...]
    stats: SyncStats

    @property
    def failed(self) -> int:
        return len(self.failures)


def validate_program_competitions(
    program: ProgramData, adapter: UniversityAdapter
) -> None:
    for competition in program.competitions:
        if not competition.entries:
            LOGGER.info(
                "Ranking validation: program=%s competition=%s entries=0",
                program.external_id,
                competition.external_key,
            )
            continue
        report = validate_source_ranking(
            competition.entries, adapter.ranking_policy
        )
        if report.mismatches or report.known_order_violations:
            LOGGER.warning(
                "%s",
                format_ranking_validation(
                    report,
                    program_id=(
                        f"{program.external_id}/{competition.external_key}"
                    ),
                ),
            )
        else:
            LOGGER.info(
                "Ranking validation %s/%s: entries=%s, matches=%s, "
                "known-order violations=0",
                program.external_id,
                competition.external_key,
                report.total_applications,
                report.matches,
            )


def sync_catalog(
    adapter: UniversityAdapter,
    catalog_url: str,
    repository: DatabaseRepository,
) -> BatchSummary:
    references = adapter.parser.discover_programs(catalog_url)
    total_stats = SyncStats.empty()
    synced = 0
    zero_budget_no_list = 0
    failures: list[BatchFailure] = []

    for index, reference in enumerate(references, 1):
        LOGGER.info(
            "[%s/%s] Sync %s — %s",
            index,
            len(references),
            reference.external_id,
            reference.name or "без названия",
        )
        try:
            program = adapter.parser.load_program_ref(reference)
            _validate_adapter_program(adapter, program)
            validate_program_competitions(program, adapter)
            stats = repository.sync_program(program)
        except Exception as error:  # noqa: BLE001 - isolation is the batch contract
            LOGGER.exception("Ошибка программы %s", reference.external_id)
            failures.append(
                BatchFailure(
                    program=reference,
                    error=f"{type(error).__name__}: {error}",
                )
            )
            continue

        total_stats += stats
        if program.budget_places == 0 and not program.list_available:
            zero_budget_no_list += 1
        else:
            synced += 1

    return BatchSummary(
        discovered=len(references),
        synced=synced,
        zero_budget_no_list=zero_budget_no_list,
        failures=tuple(failures),
        stats=total_stats,
    )


def _validate_adapter_program(
    adapter: UniversityAdapter, program: ProgramData
) -> None:
    if program.university_code != adapter.code:
        raise ValueError(
            "adapter/parser university code mismatch: "
            f"{adapter.code} != {program.university_code}"
        )


def competition_label(competition: CompetitionData) -> str:
    return {
        "target_quota": "Целевая квота",
        "general_competition": "Общий конкурс",
    }.get(competition.type_raw, competition.type_raw)
