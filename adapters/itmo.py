from parsers.itmo import ItmoParser
from ranking.itmo import ItmoRankingPolicy

from .base import UniversityAdapter


ITMO_ADAPTER = UniversityAdapter(
    code="ITMO",
    parser=ItmoParser(),
    ranking_policy=ItmoRankingPolicy(),
)
