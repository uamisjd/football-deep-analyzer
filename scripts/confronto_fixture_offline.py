"""Prototipo offline: confronta osservazioni già mappate, non raccoglie dati.

Non decide quali date siano ufficiali e non verifica completezza o diritti. Non è
collegato alla raccolta o al sito. Gli ID squadra devono essere mappati e verificati
prima del confronto; confrontare solo una competizione/stagione alla volta.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime


@dataclass(frozen=True)
class Fixture:
    home_id: str
    away_id: str
    kickoff: datetime | None
    status: str


@dataclass(frozen=True)
class Difference:
    home_id: str
    away_id: str
    reason: str


def _index(fixtures: list[Fixture]) -> dict[tuple[str, str], Fixture]:
    indexed = {}
    for fixture in fixtures:
        if not isinstance(fixture, Fixture):
            raise TypeError("osservazione non valida")
        home, away = fixture.home_id, fixture.away_id
        if (not isinstance(home, str) or not isinstance(away, str)
                or not home.strip() or not away.strip() or home != home.strip()
                or away != away.strip() or home == away):
            raise ValueError("ID squadra mancanti, non normalizzati o identici")
        if fixture.kickoff is not None and (
            not isinstance(fixture.kickoff, datetime) or fixture.kickoff.utcoffset() is None
        ):
            raise ValueError("data priva di fuso orario")
        if not isinstance(fixture.status, str) or fixture.status not in {
            "scheduled", "postponed", "cancelled", "finished"
        }:
            raise ValueError("stato non riconosciuto")
        pair = (home, away)
        if pair in indexed:
            # An identical pairing may legitimately recur: never guess which one matches.
            raise ValueError("abbinamento duplicato o ambiguo")
        indexed[pair] = fixture
    return indexed


def confronta(primary: list[Fixture], reference: list[Fixture]) -> list[Difference]:
    """Restituisce differenze, incluse gare presenti solo in una delle due liste.

    Le finestre di raccolta devono includere possibili rinvii e non devono essere
    considerate esaustive per implicazione. Liste vuote non sono conferma di nulla.
    """
    first, second = _index(primary), _index(reference)
    if not first or not second:
        raise ValueError("lista vuota: confronto non utilizzabile")
    differences = []
    for home, away in sorted(first.keys() | second.keys()):
        pair = home, away
        if pair not in first:
            differences.append(Difference(home, away, "solo_riferimento"))
        elif pair not in second:
            differences.append(Difference(home, away, "solo_primaria"))
        else:
            a, b = first[pair], second[pair]
            if a.status != b.status:
                differences.append(Difference(home, away, "stato_diverso"))
            if a.kickoff is None or b.kickoff is None:
                differences.append(Difference(home, away, "orario_non_disponibile"))
            elif a.kickoff.astimezone(UTC) != b.kickoff.astimezone(UTC):
                differences.append(Difference(home, away, "data_ora_diversa"))
    return differences
