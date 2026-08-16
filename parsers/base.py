from __future__ import annotations

from abc import ABC, abstractmethod

from domain.models import ProgramData, ProgramRef


class ParserError(RuntimeError):
    """Базовая ожидаемая ошибка parser adapter."""


class UniversityParser(ABC):
    """Контракт адаптера одного университетского источника."""

    @abstractmethod
    def supports_url(self, url: str) -> bool:
        """Вернуть True, если адаптер умеет загрузить этот URL."""

    @abstractmethod
    def load_program(self, url: str) -> ProgramData:
        """Загрузить один полный конкурсный список в доменную модель."""

    def is_catalog_url(self, url: str) -> bool:
        return False

    def discover_programs(self, url: str) -> list[ProgramRef]:
        raise ParserError(f"discovery не поддерживается для URL: {url}")

    def load_program_ref(self, reference: ProgramRef) -> ProgramData:
        return self.load_program(reference.url)
