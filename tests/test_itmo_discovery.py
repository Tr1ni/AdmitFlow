import json
from pathlib import Path

import pytest

from domain.models import ProgramRef
from parsers.itmo import ItmoParser, StructureChangedError


FIXTURES = Path(__file__).parent / "fixtures"
CATALOG_URL = "https://abit.itmo.ru/ratings/master"


class FakeResponse:
    status_code = 200
    content = b"json"
    text = "json"

    def __init__(self, document):
        self.document = document

    def json(self, **_kwargs):
        return self.document

    def raise_for_status(self):
        return None


class FakeSession:
    def __init__(self, document):
        self.document = document
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return FakeResponse(self.document)


def test_catalog_discovery_uses_api_deduplicates_and_sorts():
    document = json.loads(
        (FIXTURES / "catalog_master.json").read_text(encoding="utf-8")
    )
    session = FakeSession(document)
    parser = ItmoParser(session=session)

    references = parser.discover_programs(CATALOG_URL)

    assert [reference.external_id for reference in references] == ["2372", "2374"]
    assert references[0].url.endswith("/rating/master/budget/2372")
    assert references[1].budget_places == 0
    assert session.calls[0][1]["params"] == {"degree": "master"}


def test_zero_budget_reference_becomes_confirmed_no_list_program():
    parser = ItmoParser(session=FakeSession({}))

    program = parser.load_program_ref(
        ProgramRef(
            external_id="2374",
            name="Без бюджетных мест",
            url="https://abit.itmo.ru/rating/master/budget/2374",
            budget_places=0,
        )
    )

    assert program.budget_places == 0
    assert program.list_available is False
    assert program.applications_complete is True
    assert program.competitions == []
    assert parser.session.calls == []


def test_target_quota_and_general_competition_are_separate_pools():
    parser = ItmoParser()
    program = parser.parse_html(
        (FIXTURES / "target_quota_program.html").read_text(encoding="utf-8"),
        "https://abit.itmo.ru/rating/master/budget/2386",
    )

    assert [competition.external_key for competition in program.competitions] == [
        "by_target_quota",
        "general_competition",
    ]
    target, general = program.competitions
    assert target.places == 1
    assert general.places == 35
    assert target.entries[0].applicant.external_id == "A"
    assert general.entries[0].applicant.external_id == "A"
    assert target.entries[0].priority == 2
    assert general.entries[0].priority == 9
    assert target.entries[0].source_metadata["offer_number"] == "302551"


def test_missing_sspvo_id_uses_stable_application_route_id():
    program = ItmoParser().parse_html(
        (FIXTURES / "missing_id_variant.html").read_text(encoding="utf-8"),
        "https://abit.itmo.ru/rating/master/budget/2407",
    )

    entry = program.competitions[0].entries[0]
    assert entry.applicant.external_id == "application:92279"
    assert entry.source_metadata["source_application_id"] == "92279"


def test_truly_missing_stable_identifier_is_not_skipped(caplog):
    html = (FIXTURES / "missing_id_variant.html").read_text(encoding="utf-8")
    html = html.replace(
        '"link":"/window/0/application/92279/114101/179086/programs"',
        '"link":null',
    )

    with caplog.at_level("ERROR"), pytest.raises(
        StructureChangedError, match="стабильный идентификатор"
    ):
        ItmoParser().parse_html(
            html, "https://abit.itmo.ru/rating/master/budget/2407"
        )

    assert "program=2407" in caplog.text
    assert "competition=general_competition" in caplog.text
    assert "raw_keys=" in caplog.text
