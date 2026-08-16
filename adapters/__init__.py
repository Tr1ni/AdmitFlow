"""Композиция parser и ranking policy для каждого университета."""

from .base import UniversityAdapter
from .registry import UnsupportedUniversityError, get_adapter

__all__ = ["UniversityAdapter", "UnsupportedUniversityError", "get_adapter"]
