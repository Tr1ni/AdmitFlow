from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import event, func, inspect, select
from sqlalchemy.orm import Session

from database.models import Applicant, Application, Competition, Program, University
from database.repository import DatabaseRepository, SuspiciousDatasetError
from domain.models import ApplicantData, ApplicationData, CompetitionData, ProgramData
from parsers.itmo import ItmoParser


FIXTURES = Path(__file__).parent / "fixtures"
ITMO_URL = "https://abit.itmo.ru/rating/master/budget/2362"


def make_application(
    external_id: str,
    *,
    diploma_gpa: float | None = None,
    **fields,
) -> ApplicationData:
    if "rank" in fields:
        fields["source_rank"] = fields.pop("rank")
    for field in ("exam_score", "individual_score", "total_score"):
        if fields.get(field) is not None:
            fields[field] = Decimal(str(fields[field]))
    return ApplicationData(
        applicant=ApplicantData(external_id),
        diploma_gpa=(
            Decimal(str(diploma_gpa)) if diploma_gpa is not None else None
        ),
        **fields,
    )


def make_program(
    applications: ApplicationData | list[ApplicationData],
    *,
    program_external_id: str = "2362",
    name: str = "Тестовая программа",
    university_code: str = "ITMO",
    university_name: str = "Университет ИТМО",
) -> ProgramData:
    if isinstance(applications, ApplicationData):
        applications = [applications]
    return ProgramData(
        university_code=university_code,
        university_name=university_name,
        external_id=program_external_id,
        name=name,
        url=f"https://source.example/{university_code}/{program_external_id}",
        competitions=[
            CompetitionData(
                external_key="general_competition",
                type_raw="general_competition",
                entries=applications,
                places=35,
                source_order=0,
            )
        ],
        budget_places=35,
    )


def load_fixture(name: str) -> ProgramData:
    return ItmoParser().parse_html(
        (FIXTURES / name).read_text(encoding="utf-8"), ITMO_URL
    )


def get_program(session: Session, university_code: str, external_id: str) -> Program:
    program = session.scalar(
        select(Program)
        .join(University)
        .where(
            University.code == university_code,
            Program.external_id == external_id,
        )
    )
    assert program is not None
    return program


def get_applicant(
    session: Session, university_code: str, external_id: str
) -> Applicant:
    applicant = session.scalar(
        select(Applicant)
        .join(University)
        .where(
            University.code == university_code,
            Applicant.external_id == external_id,
        )
    )
    assert applicant is not None
    return applicant


def get_applications(
    session: Session, university_code: str, program_external_id: str
) -> dict[str, Application]:
    program = get_program(session, university_code, program_external_id)
    return {
        external_id: application
        for application, external_id in session.execute(
            select(Application, Applicant.external_id)
            .join(Applicant)
            .where(Application.program_id == program.id)
        )
    }


def test_insert_new_application_and_keep_zero(tmp_path):
    repository = DatabaseRepository(tmp_path / "admitflow.db")
    application = make_application(
        "2413861",
        diploma_gpa=4.72,
        rank=48,
        exam_score=0,
        individual_score=0,
        total_score=0,
    )

    stats = repository.sync_program(make_program(application))

    assert stats.received == 1
    assert stats.added == 1
    assert stats.changed == 0
    assert stats.unchanged == 0
    assert stats.deactivated == 0
    with Session(repository.engine) as session:
        stored = get_applications(session, "ITMO", "2362")["2413861"]
        program = get_program(session, "ITMO", "2362")
        assert stored.exam_score == 0 and stored.is_active
        assert stored.diploma_gpa == Decimal("4.72000000000000")
        assert program.budget_places == 35


def test_fractional_scores_are_persisted_without_loss(tmp_path):
    repository = DatabaseRepository(tmp_path / "admitflow.db")
    application = make_application(
        "A", exam_score=92.5, individual_score=0, total_score=92.5
    )

    repository.sync_program(make_program(application))

    with Session(repository.engine) as session:
        stored = get_applications(session, "ITMO", "2362")["A"]
        assert stored.exam_score == 92.5
        assert stored.individual_score == 0
        assert stored.total_score == 92.5


def test_decimal_scale_does_not_create_false_diff(tmp_path):
    repository = DatabaseRepository(tmp_path / "admitflow.db")
    original = make_application("A", exam_score=87.5, total_score=87.5)
    repository.sync_program(make_program(original))

    equivalent = replace(
        original,
        exam_score=Decimal("87.50"),
        total_score=Decimal("87.50"),
    )
    stats = repository.sync_program(make_program(equivalent))

    assert stats.changed == 0
    assert stats.unchanged == 1


def test_same_applicant_is_stored_in_two_competitions(tmp_path):
    repository = DatabaseRepository(tmp_path / "admitflow.db")
    target_entry = make_application("A", rank=1, priority=2)
    general_entry = make_application("A", rank=2, priority=9)
    program = ProgramData(
        university_code="ITMO",
        university_name="Университет ИТМО",
        external_id="2386",
        name="Квоты",
        url="https://source.example/2386",
        budget_places=36,
        competitions=[
            CompetitionData("by_target_quota", "target_quota", [target_entry], 1),
            CompetitionData("general_competition", "general_competition", [general_entry], 35),
        ],
    )

    stats = repository.sync_program(program)

    assert stats.added == 2
    with Session(repository.engine) as session:
        assert session.scalar(select(func.count()).select_from(Applicant)) == 1
        stored = session.execute(
            select(Competition.external_key, Application.priority)
            .join(Application, Application.competition_id == Competition.id)
            .order_by(Competition.external_key)
        ).all()
        assert stored == [("by_target_quota", 2), ("general_competition", 9)]


def test_confirmed_no_list_does_not_deactivate_existing_entries(tmp_path):
    repository = DatabaseRepository(tmp_path / "admitflow.db")
    repository.sync_program(make_program(make_application("A")))
    no_list = ProgramData(
        university_code="ITMO",
        university_name="Университет ИТМО",
        external_id="2362",
        name="Теперь без бюджетных мест",
        url="https://source.example/ITMO/2362",
        competitions=[],
        budget_places=0,
        list_available=False,
        applications_complete=True,
    )

    stats = repository.sync_program(no_list)

    assert stats.received == 0
    assert stats.deactivated == 0
    with Session(repository.engine) as session:
        assert get_applications(session, "ITMO", "2362")["A"].is_active is True
        program = get_program(session, "ITMO", "2362")
        assert program.budget_places == 0
        assert program.list_available is False


def test_identical_sync_is_unchanged_and_preserves_updated_at(tmp_path):
    repository = DatabaseRepository(tmp_path / "admitflow.db")
    application = make_application("A", rank=1, exam_score=70)
    program_data = make_program(application)
    repository.sync_program(program_data)
    with Session(repository.engine) as session:
        original_updated_at = get_applications(session, "ITMO", "2362")[
            "A"
        ].updated_at

    stats = repository.sync_program(program_data)

    assert stats.added == 0
    assert stats.changed == 0
    assert stats.unchanged == 1
    assert stats.deactivated == 0
    with Session(repository.engine) as session:
        assert (
            get_applications(session, "ITMO", "2362")["A"].updated_at
            == original_updated_at
        )


def test_update_only_really_changed_application_without_duplicate(tmp_path):
    repository = DatabaseRepository(tmp_path / "admitflow.db")
    original = make_application(
        "2413861", rank=48, exam_score=0, total_score=0, consent=False
    )
    repository.sync_program(make_program(original))

    changed = replace(
        original,
        source_rank=39,
        exam_score=Decimal("72"),
        total_score=Decimal("72"),
        consent=True,
    )
    stats = repository.sync_program(make_program(changed))

    assert stats.added == 0
    assert stats.changed == 1
    assert stats.unchanged == 0
    with Session(repository.engine) as session:
        assert session.scalar(select(func.count()).select_from(Application)) == 1
        stored = get_applications(session, "ITMO", "2362")["2413861"]
        assert stored.source_rank == 39
        assert stored.exam_score == 72
        assert stored.total_score == 72
        assert stored.consent is True


def test_missing_application_is_marked_inactive_and_can_reactivate(tmp_path):
    repository = DatabaseRepository(tmp_path / "admitflow.db")
    first = [
        make_application(value, rank=index)
        for index, value in enumerate("ABC", 1)
    ]
    second = [first[0], first[2]]
    repository.sync_program(make_program(first))

    stats = repository.sync_program(make_program(second))

    assert stats.unchanged == 2
    assert stats.deactivated == 1
    with Session(repository.engine) as session:
        applications = get_applications(session, "ITMO", "2362")
        assert applications["A"].is_active is True
        assert applications["B"].is_active is False
        assert applications["C"].is_active is True

    reactivation_stats = repository.sync_program(make_program(first))
    assert reactivation_stats.added == 0
    assert reactivation_stats.changed == 1
    assert reactivation_stats.unchanged == 2
    with Session(repository.engine) as session:
        assert get_applications(session, "ITMO", "2362")["B"].is_active is True


def test_changed_itmo_fixture_detects_all_diff_categories(tmp_path):
    repository = DatabaseRepository(tmp_path / "admitflow.db")
    repository.sync_program(load_fixture("program_page.html"))

    stats = repository.sync_program(load_fixture("program_page_changed.html"))

    assert stats.received == 5
    assert stats.added == 1
    assert stats.changed == 3
    assert stats.unchanged == 1
    assert stats.deactivated == 1
    with Session(repository.engine) as session:
        applications = get_applications(session, "ITMO", "2362")
        assert applications["2413861"].exam_score == 72
        assert applications["2413862"].source_rank == 40
        assert applications["2413863"].passing_highest_priority is True
        assert applications["2413864"].is_active is False
        assert applications["2413865"].is_active is True
        assert applications["2413866"].is_active is True


def test_applicant_is_shared_inside_one_university(tmp_path):
    repository = DatabaseRepository(tmp_path / "admitflow.db")
    first = make_application("A", diploma_gpa=4.7)
    without_gpa = make_application("A", diploma_gpa=None)
    repository.sync_program(make_program(first, program_external_id="2362"))
    repository.sync_program(make_program(without_gpa, program_external_id="2363"))

    with Session(repository.engine) as session:
        assert session.scalar(select(func.count()).select_from(Applicant)) == 1
        assert session.scalar(select(func.count()).select_from(Application)) == 2
        assert get_applications(session, "ITMO", "2362")["A"].diploma_gpa == Decimal("4.70000000000000")
        assert get_applications(session, "ITMO", "2363")["A"].diploma_gpa is None


def test_same_external_ids_in_different_universities_do_not_collide(tmp_path):
    repository = DatabaseRepository(tmp_path / "admitflow.db")
    repository.sync_program(
        make_program(
            make_application("2413861"),
            university_code="ITMO",
            university_name="Университет ИТМО",
            program_external_id="2362",
        )
    )
    repository.sync_program(
        make_program(
            make_application("2413861"),
            university_code="FAKE",
            university_name="Другой университет",
            program_external_id="2362",
        )
    )

    with Session(repository.engine) as session:
        assert session.scalar(select(func.count()).select_from(University)) == 2
        assert session.scalar(select(func.count()).select_from(Program)) == 2
        assert session.scalar(select(func.count()).select_from(Applicant)) == 2
        assert session.scalar(select(func.count()).select_from(Application)) == 2
        itmo_applicant = get_applicant(session, "ITMO", "2413861")
        fake_applicant = get_applicant(session, "FAKE", "2413861")
        assert itmo_applicant.id != fake_applicant.id
        assert get_program(session, "ITMO", "2362").id != get_program(
            session, "FAKE", "2362"
        ).id


def test_gpa_is_application_specific_and_sync_order_is_deterministic(tmp_path):
    program_1 = make_program(
        make_application("A", diploma_gpa=3.0), program_external_id="2362"
    )
    program_2 = make_program(
        make_application("A", diploma_gpa=4.5), program_external_id="2363"
    )

    first_repository = DatabaseRepository(tmp_path / "first.db")
    first_repository.sync_program(program_1)
    first_repository.sync_program(program_2)
    second_repository = DatabaseRepository(tmp_path / "second.db")
    second_repository.sync_program(program_2)
    second_repository.sync_program(program_1)

    def snapshot(repository):
        with Session(repository.engine) as session:
            return session.execute(
                select(
                    Program.external_id,
                    Applicant.external_id,
                    Application.diploma_gpa,
                )
                .join(Program, Application.program_id == Program.id)
                .join(Applicant, Application.applicant_id == Applicant.id)
                .order_by(Program.external_id, Applicant.external_id)
            ).all()

    assert snapshot(first_repository) == snapshot(second_repository) == [
        ("2362", "A", 3.0),
        ("2363", "A", 4.5),
    ]


def test_changed_application_gpa_is_a_regular_diff(tmp_path):
    repository = DatabaseRepository(tmp_path / "admitflow.db")
    original = make_application("A", diploma_gpa=3.0)
    repository.sync_program(make_program(original))

    stats = repository.sync_program(
        make_program(replace(original, diploma_gpa=4.5))
    )

    assert stats.changed == 1
    assert stats.unchanged == 0
    with Session(repository.engine) as session:
        assert get_applications(session, "ITMO", "2362")["A"].diploma_gpa == 4.5


def test_application_query_indexes_are_created_from_metadata(tmp_path):
    repository = DatabaseRepository(tmp_path / "admitflow.db")
    repository.initialize()

    index_names = {
        index["name"] for index in inspect(repository.engine).get_indexes("applications")
    }

    assert "ix_applications_program_id" in index_names
    assert "ix_applications_applicant_id" in index_names
    assert "ix_applications_competition_id" in index_names
    assert "ix_applications_competition_active" in index_names


def test_suspiciously_small_dataset_rolls_back_without_deactivation(tmp_path):
    repository = DatabaseRepository(tmp_path / "admitflow.db")
    original = [
        make_application(f"A{index:03}", rank=index) for index in range(100)
    ]
    repository.sync_program(make_program(original, name="Original"))

    with pytest.raises(SuspiciousDatasetError):
        repository.sync_program(make_program(original[:49], name="Should rollback"))

    with Session(repository.engine) as session:
        assert get_program(session, "ITMO", "2362").name == "Original"
        assert (
            session.scalar(
                select(func.count())
                .select_from(Application)
                .where(Application.is_active.is_(True))
            )
            == 100
        )


def test_database_error_rolls_back_entire_program_sync(tmp_path):
    repository = DatabaseRepository(tmp_path / "admitflow.db")
    original = make_application("A", rank=1, exam_score=70)
    repository.sync_program(make_program(original, name="Original"))

    def fail_application_update(
        _connection, _cursor, statement, _parameters, _context, _executemany
    ):
        if statement.lstrip().upper().startswith("UPDATE APPLICATIONS"):
            raise RuntimeError("forced database failure")

    event.listen(repository.engine, "before_cursor_execute", fail_application_update)
    try:
        with pytest.raises(RuntimeError, match="forced database failure"):
            repository.sync_program(
                make_program(
                    replace(original, source_rank=2), name="Should rollback"
                )
            )
    finally:
        event.remove(
            repository.engine, "before_cursor_execute", fail_application_update
        )

    with Session(repository.engine) as session:
        assert get_program(session, "ITMO", "2362").name == "Original"
        stored = get_applications(session, "ITMO", "2362")["A"]
        assert stored.source_rank == 1
        assert stored.exam_score == 70
