from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from sqlalchemy.exc import SQLAlchemyError

from adapters.registry import UnsupportedUniversityError, get_adapter
from batch import competition_label, sync_catalog, validate_program_competitions
from database.repository import DatabaseRepository, RepositoryError
from parsers.base import ParserError


DEFAULT_DB_PATH = Path("data/admitflow.db")
LOGGER = logging.getLogger(__name__)


def build_argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Синхронизация одной программы или каталога программ вуза "
            "с локальной SQLite-БД."
        )
    )
    parser.add_argument("url", help="URL программы или каталога поддерживаемого вуза")
    parser.add_argument(
        "--db",
        type=Path,
        default=DEFAULT_DB_PATH,
        help=f"путь к SQLite-БД (по умолчанию: {DEFAULT_DB_PATH})",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_argument_parser().parse_args(argv)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    try:
        adapter = get_adapter(args.url)
        repository = DatabaseRepository(args.db)
        if adapter.parser.is_catalog_url(args.url):
            summary = sync_catalog(adapter, args.url, repository)
            print_batch_summary(summary)
            return 1 if summary.failed else 0

        program = adapter.parser.load_program(args.url)
        if program.university_code != adapter.code:
            raise ValueError(
                "adapter/parser university code mismatch: "
                f"{adapter.code} != {program.university_code}"
            )
        validate_program_competitions(program, adapter)
        stats = repository.sync_program(program)
    except (
        ParserError,
        UnsupportedUniversityError,
        RepositoryError,
        SQLAlchemyError,
        OSError,
        ValueError,
    ) as error:
        LOGGER.error("Синхронизация не выполнена: %s", error)
        print(f"Ошибка: {error}", file=sys.stderr)
        return 1

    print(f"Университет: {program.university_name} ({program.university_code})")
    print(f"Программа: {program.name}")
    print(f"Внешний ID: {program.external_id}")
    print(f"Бюджетных мест: {program.budget_places}")
    for competition in program.competitions:
        print(
            f"  {competition_label(competition)}: "
            f"мест={competition.places}, заявок={len(competition.entries)}"
        )
    print()
    _print_stats(stats)
    print("\nСинхронизация завершена.")
    return 0


def print_batch_summary(summary) -> None:
    print("Каталог: Магистратура ИТМО\n")
    print(f"Обнаружено программ: {summary.discovered}\n")
    print("Успешно:")
    print(f"  синхронизировано: {summary.synced}")
    print(f"  без бюджетных мест/списка: {summary.zero_budget_no_list}\n")
    print(f"Ошибок: {summary.failed}")
    if summary.failures:
        print()
        for failure in summary.failures:
            print(f"{failure.program.external_id}: {failure.error}")
    print("\nИтог по заявкам:")
    _print_stats(summary.stats)


def _print_stats(stats) -> None:
    print(f"Получено записей: {stats.received}")
    print(f"Добавлено: {stats.added}")
    print(f"Изменено: {stats.changed}")
    print(f"Без изменений: {stats.unchanged}")
    print(f"Деактивировано: {stats.deactivated}")


if __name__ == "__main__":
    raise SystemExit(main())
