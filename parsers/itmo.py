from __future__ import annotations

import json
import logging
import re
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Mapping
from urllib.parse import urlsplit, urlunsplit

import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from domain.models import (
    ApplicantData,
    ApplicationData,
    CompetitionData,
    ProgramData,
    ProgramRef,
)

from .base import ParserError, UniversityParser


LOGGER = logging.getLogger(__name__)
DEFAULT_TIMEOUT = 15.0
UNIVERSITY_CODE = "ITMO"
UNIVERSITY_NAME = "Университет ИТМО"
CATALOG_API_URL = "https://abitlk.itmo.ru/api/v1/rating/directions"
_ALLOWED_HOSTS = {"abit.itmo.ru", "www.abit.itmo.ru"}
_CATALOG_PATH = re.compile(r"^/ratings/master/?$", re.IGNORECASE)
_PROGRAM_PATH = re.compile(
    r"^/(?:rating|ranking)/(?:bachelor|master|phd|postgraduate)/[^/]+/(\d+)/?$",
    re.IGNORECASE,
)
_DIRECTION_CODE = re.compile(r"^\s*\d{2}\.\d{2}\.\d{2}\s+")
_APPLICATION_LINK = re.compile(
    r"^/window/\d+/application/(?P<application_id>\d+)/\d+/\d+/programs/?$"
)
_COMPETITION_TYPES = {
    "by_target_quota": "target_quota",
    "general_competition": "general_competition",
}
_SOURCE_METADATA_FIELDS = (
    "status",
    "contest",
    "link",
    "is_detailed_target_quota",
    "is_published_in_work_in_russia",
    "offer_number",
    "target_organization_number",
    "target_achievements",
    "is_special_b_category",
    "has_approved_contract",
    "has_paid_contract",
)


class ItmoParserError(ParserError):
    """Базовая ожидаемая ошибка получения данных ИТМО."""


class InvalidProgramUrlError(ItmoParserError):
    """URL не указывает на поддерживаемый источник ИТМО."""


class DownloadError(ItmoParserError):
    """Источник не был получен по сети."""


class StructureChangedError(ItmoParserError):
    """В ответе нет ожидаемого структурированного набора данных."""


class ItmoParser(UniversityParser):
    """Адаптер каталога и конкурсных списков сайта abit.itmo.ru."""

    def __init__(
        self,
        *,
        timeout: float = DEFAULT_TIMEOUT,
        session: requests.Session | None = None,
    ) -> None:
        self.timeout = timeout
        self.session = session or _build_session()

    def supports_url(self, url: str) -> bool:
        return self.is_catalog_url(url) or _is_program_url(url)

    def is_catalog_url(self, url: str) -> bool:
        try:
            parsed = urlsplit(url)
        except ValueError:
            return False
        return (
            parsed.scheme in {"http", "https"}
            and parsed.hostname in _ALLOWED_HOSTS
            and _CATALOG_PATH.fullmatch(parsed.path) is not None
        )

    def discover_programs(self, url: str) -> list[ProgramRef]:
        if not self.is_catalog_url(url):
            raise InvalidProgramUrlError("ожидался каталог магистратуры ИТМО")
        LOGGER.info("Начало discovery программ: %s", url)
        response = self._get(CATALOG_API_URL, params={"degree": "master"})
        try:
            document = response.json(parse_float=Decimal)
            items = document["result"]["items"]
        except (ValueError, KeyError, TypeError) as error:
            raise StructureChangedError(
                "структура API каталога ИТМО изменилась"
            ) from error
        if not isinstance(items, list):
            raise StructureChangedError("API каталога не вернул список программ")

        references: dict[str, ProgramRef] = {}
        for item in items:
            if not isinstance(item, Mapping):
                raise StructureChangedError("каталог содержит невалидную программу")
            external_id = _first_int(item, "competitive_group_id")
            if external_id is None:
                raise StructureChangedError("в каталоге отсутствует ID программы")
            external_id_text = str(external_id)
            raw_name = _first_text(item, "direction_title")
            reference = ProgramRef(
                external_id=external_id_text,
                name=_normalize_program_name(raw_name) if raw_name else None,
                url=(
                    "https://abit.itmo.ru/rating/master/budget/"
                    f"{external_id_text}"
                ),
                budget_places=_first_int(item, "budget_min"),
            )
            previous = references.get(external_id_text)
            if previous is not None and previous != reference:
                raise StructureChangedError(
                    f"конфликтующие записи каталога для {external_id_text}"
                )
            references[external_id_text] = reference

        result = sorted(references.values(), key=lambda item: int(item.external_id))
        LOGGER.info("Обнаружено программ: %s", len(result))
        return result

    def load_program_ref(self, reference: ProgramRef) -> ProgramData:
        if reference.budget_places == 0:
            return ProgramData(
                university_code=UNIVERSITY_CODE,
                university_name=UNIVERSITY_NAME,
                external_id=reference.external_id,
                name=reference.name or f"Программа {reference.external_id}",
                url=canonicalize_url(reference.url),
                competitions=[],
                budget_places=0,
                list_available=False,
                applications_complete=True,
            )
        return self.load_program(reference.url)

    def load_program(self, url: str) -> ProgramData:
        external_id = extract_program_id(url)
        LOGGER.info("Начало загрузки конкурсного списка")
        LOGGER.info("URL: %s", url)
        LOGGER.info("university=%s, external_program_id=%s", UNIVERSITY_CODE, external_id)
        response = self._get(url)
        if not response.content or not response.text.strip():
            raise DownloadError("сайт ИТМО вернул пустой ответ")

        program = self.parse_html(response.text, url)
        if program.external_id != external_id:
            raise StructureChangedError(
                "ID программы в ответе "
                f"({program.external_id}) не совпадает с URL ({external_id})"
            )
        LOGGER.info(
            "Найдено конкурсов: %s, заявок: %s",
            len(program.competitions),
            len(program.applications),
        )
        return program

    def _get(self, url: str, **kwargs: object) -> requests.Response:
        client: requests.Session | Any = self.session
        try:
            response = client.get(
                url,
                timeout=self.timeout,
                headers={"User-Agent": "AdmitFlow/0.3 (+educational project)"},
                **kwargs,
            )
            LOGGER.info("HTTP %s: %s", response.status_code, url)
            response.raise_for_status()
            return response
        except requests.Timeout as error:
            raise DownloadError(
                f"тайм-аут загрузки {url} после {self.timeout:g} с"
            ) from error
        except requests.RequestException as error:
            raise DownloadError(f"не удалось скачать {url}: {error}") from error

    def parse_html(self, html: str, url: str) -> ProgramData:
        """Разобрать JSON из ``script#__NEXT_DATA__`` сохранённой страницы."""
        external_id = extract_program_id(url)
        if not html.strip():
            raise StructureChangedError("получен пустой HTML")

        soup = BeautifulSoup(html, "html.parser")
        next_data = soup.find("script", id="__NEXT_DATA__")
        if next_data is None or not next_data.string:
            raise StructureChangedError("на странице отсутствует JSON __NEXT_DATA__")

        try:
            document = json.loads(next_data.string, parse_float=Decimal)
            program_list = document["props"]["pageProps"]["programList"]
            direction = program_list["direction"]
        except (json.JSONDecodeError, KeyError, TypeError) as error:
            raise StructureChangedError(
                "структура данных страницы ИТМО изменилась"
            ) from error

        response_id = _first_int(direction, "competitive_group_id", "id", "program_id")
        if response_id is not None:
            external_id = str(response_id)
        raw_name = _first_text(
            direction, "program_title", "direction_title", "title", "name"
        )
        if raw_name is None:
            raise StructureChangedError("не удалось определить название программы")

        budget_places = _first_int(direction, "budget_min", "budget_places")
        competition_lists = _find_competition_lists(program_list, direction)
        if not competition_lists:
            if budget_places == 0:
                return ProgramData(
                    university_code=UNIVERSITY_CODE,
                    university_name=UNIVERSITY_NAME,
                    external_id=external_id,
                    name=_normalize_program_name(raw_name),
                    url=canonicalize_url(url),
                    competitions=[],
                    budget_places=0,
                    source_updated_at=_first_datetime(program_list, "update_time"),
                    list_available=False,
                    applications_complete=True,
                )
            raise StructureChangedError("не удалось найти конкурсные пулы")

        competitions: list[CompetitionData] = []
        for source_order, (external_key, candidates) in enumerate(competition_lists):
            entries: list[ApplicationData] = []
            seen_applicants: set[str] = set()
            for entry_index, raw_candidate in enumerate(candidates):
                application = parse_application(
                    raw_candidate,
                    program_external_id=external_id,
                    competition_external_key=external_key,
                    entry_index=entry_index,
                )
                applicant_id = application.applicant.external_id
                if applicant_id in seen_applicants:
                    raise StructureChangedError(
                        "повтор applicant внутри конкурса: "
                        f"program={external_id}, competition={external_key}, "
                        f"applicant={applicant_id}"
                    )
                seen_applicants.add(applicant_id)
                entries.append(application)
            competitions.append(
                CompetitionData(
                    external_key=external_key,
                    type_raw=_COMPETITION_TYPES.get(external_key, external_key),
                    places=_competition_places(external_key, direction),
                    source_order=source_order,
                    entries=entries,
                    source_metadata={"source_list_key": external_key},
                )
            )

        return ProgramData(
            university_code=UNIVERSITY_CODE,
            university_name=UNIVERSITY_NAME,
            external_id=external_id,
            name=_normalize_program_name(raw_name),
            url=canonicalize_url(url),
            competitions=competitions,
            budget_places=budget_places,
            source_updated_at=_first_datetime(program_list, "update_time"),
            list_available=True,
            applications_complete=True,
        )


def extract_program_id(url: str) -> str:
    try:
        parsed = urlsplit(url)
    except ValueError as error:
        raise InvalidProgramUrlError("невалидный URL") from error
    if parsed.scheme not in {"http", "https"} or parsed.hostname not in _ALLOWED_HOSTS:
        raise InvalidProgramUrlError("ожидался HTTP(S) URL на домене abit.itmo.ru")
    match = _PROGRAM_PATH.fullmatch(parsed.path)
    if not match:
        raise InvalidProgramUrlError(
            "не удалось определить ID программы из пути конкурсного списка"
        )
    return match.group(1)


def _is_program_url(url: str) -> bool:
    try:
        extract_program_id(url)
    except InvalidProgramUrlError:
        return False
    return True


def canonicalize_url(url: str) -> str:
    parsed = urlsplit(url)
    path = parsed.path.rstrip("/")
    return urlunsplit((parsed.scheme.lower(), parsed.netloc.lower(), path, "", ""))


def parse_application(
    raw: Mapping[str, Any],
    *,
    program_external_id: str | None = None,
    competition_external_key: str | None = None,
    entry_index: int | None = None,
) -> ApplicationData:
    applicant_id, source_application_id = _extract_applicant_external_id(
        raw,
        program_external_id=program_external_id,
        competition_external_key=competition_external_key,
        entry_index=entry_index,
    )
    metadata = {
        key: _json_safe(raw[key])
        for key in _SOURCE_METADATA_FIELDS
        if key in raw and raw[key] is not None
    }
    if source_application_id is not None:
        metadata["source_application_id"] = source_application_id

    return ApplicationData(
        applicant=ApplicantData(external_id=applicant_id),
        source_rank=_first_int(raw, "position", "rank"),
        exam_score=_first_decimal(raw, "exam_scores", "exam_score"),
        individual_score=_first_decimal(raw, "ia_scores", "individual_score"),
        total_score=_first_decimal(raw, "total_scores", "total_score"),
        exam_type_raw=_first_text(raw, "exam_type", "contest"),
        priority=_first_int(raw, "priority"),
        diploma_gpa=_first_decimal(raw, "diploma_average", "diploma_gpa"),
        consent=_first_bool(raw, "is_send_agreement", "consent"),
        main_highest_priority=_first_bool(
            raw, "main_top_priority", "main_highest_priority"
        ),
        passing_highest_priority=_first_bool(
            raw, "highest_passageway_priority", "passing_highest_priority"
        ),
        source_metadata=metadata,
    )


def _extract_applicant_external_id(
    raw: Mapping[str, Any],
    *,
    program_external_id: str | None,
    competition_external_key: str | None,
    entry_index: int | None,
) -> tuple[str, str | None]:
    applicant_id = _first_text(raw, "sspvo_id", "applicant_id", "snils")
    if applicant_id is not None:
        return applicant_id.lstrip("№").strip(), None

    source_link = _first_text(raw, "link")
    link_match = _APPLICATION_LINK.fullmatch(source_link or "")
    if link_match is not None:
        source_application_id = link_match.group("application_id")
        fallback_id = f"application:{source_application_id}"
        LOGGER.warning(
            "sspvo_id отсутствует; использован стабильный source application ID: "
            "program=%s competition=%s entry_index=%s source_rank=%s applicant=%s",
            program_external_id,
            competition_external_key,
            entry_index,
            _first_int(raw, "position", "rank"),
            fallback_id,
        )
        return fallback_id, source_application_id

    identifier_fields = {
        key: raw.get(key) for key in ("sspvo_id", "applicant_id", "snils", "link")
    }
    fragment = {
        key: _json_safe(raw.get(key))
        for key in (
            "position",
            "priority",
            "exam_scores",
            "ia_scores",
            "total_scores",
            "exam_type",
            "status",
        )
        if key in raw
    }
    LOGGER.error(
        "Unable to extract applicant ID: program=%s competition=%s "
        "entry_index=%s rank=%s raw_keys=%s candidate_fields=%s fragment=%s",
        program_external_id,
        competition_external_key,
        entry_index,
        _first_int(raw, "position", "rank"),
        sorted(raw),
        identifier_fields,
        fragment,
    )
    raise StructureChangedError(
        "у заявки отсутствует стабильный идентификатор поступающего: "
        f"program={program_external_id}, competition={competition_external_key}, "
        f"entry_index={entry_index}"
    )


def _find_competition_lists(
    program_list: Mapping[str, Any], direction: Mapping[str, Any]
) -> list[tuple[str, list[Mapping[str, Any]]]]:
    result: list[tuple[str, list[Mapping[str, Any]]]] = []
    target_places = _first_int(direction, "target_reception") or 0
    budget_places = _first_int(direction, "budget_min", "budget_places")
    for key, value in program_list.items():
        if not isinstance(value, list):
            continue
        if value and not all(isinstance(item, Mapping) for item in value):
            continue
        entry_like = bool(value) and all(
            "position" in item and (
                "priority" in item or "exam_scores" in item or "total_scores" in item
            )
            for item in value
        )
        known_expected_empty = (
            key == "by_target_quota" and target_places > 0
        ) or (
            key == "general_competition"
            and budget_places is not None
            and budget_places > 0
        )
        if entry_like or known_expected_empty:
            result.append((key, list(value)))
    return result


def _competition_places(key: str, direction: Mapping[str, Any]) -> int | None:
    budget_places = _first_int(direction, "budget_min", "budget_places")
    target_places = _first_int(direction, "target_reception") or 0
    if key == "by_target_quota":
        return target_places
    if key == "general_competition" and budget_places is not None:
        return max(budget_places - target_places, 0)
    return None


def _normalize_program_name(value: str) -> str:
    value = _DIRECTION_CODE.sub("", value).strip()
    if len(value) >= 2 and (value[0], value[-1]) in {("«", "»"), ('"', '"')}:
        value = value[1:-1].strip()
    return value


def _first_value(raw: Mapping[str, Any], *keys: str) -> Any:
    for key in keys:
        if key in raw and raw[key] is not None:
            return raw[key]
    return None


def _first_text(raw: Mapping[str, Any], *keys: str) -> str | None:
    value = _first_value(raw, *keys)
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _first_int(raw: Mapping[str, Any], *keys: str) -> int | None:
    value = _first_value(raw, *keys)
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, (float, Decimal)) and value == int(value):
        return int(value)
    text = str(value).strip().replace(" ", "")
    if not text or text in {"-", "—", "*"}:
        return None
    try:
        return int(text)
    except ValueError:
        return None


def _first_decimal(raw: Mapping[str, Any], *keys: str) -> Decimal | None:
    value = _first_value(raw, *keys)
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, Decimal):
        return value
    text = str(value).strip().lstrip("*").replace(" ", "").replace(",", ".")
    if not text or text in {"-", "—"}:
        return None
    try:
        return Decimal(text)
    except InvalidOperation:
        return None


def _first_bool(raw: Mapping[str, Any], *keys: str) -> bool | None:
    value = _first_value(raw, *keys)
    if isinstance(value, bool):
        return value
    if value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        normalized = value.strip().casefold()
        if normalized in {"да", "true", "yes"}:
            return True
        if normalized in {"нет", "false", "no"}:
            return False
    return None


def _first_datetime(raw: Mapping[str, Any], *keys: str) -> datetime | None:
    value = _first_value(raw, *keys)
    if isinstance(value, datetime):
        return value
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        pass
    for date_format in ("%d.%m.%Y, %H:%M", "%d.%m.%Y %H:%M"):
        try:
            return datetime.strptime(text, date_format)
        except ValueError:
            continue
    LOGGER.warning("Не удалось разобрать время обновления источника: %r", value)
    return None


def _json_safe(value: object) -> object:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, Mapping):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_json_safe(item) for item in value]
    return value


def _build_session() -> requests.Session:
    session = requests.Session()
    retry = Retry(
        total=2,
        backoff_factor=0.4,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=("GET",),
    )
    session.mount("https://", HTTPAdapter(max_retries=retry))
    return session
