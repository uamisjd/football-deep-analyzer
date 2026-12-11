from copy import deepcopy
from datetime import UTC, datetime, timedelta

import pytest

from scripts.audit_sportscore_widget import ExpectedMatch, check_team_fixture, main

NOW = datetime(2026, 12, 5, 10, tzinfo=UTC)
EXPECT = ExpectedMatch("abc123", "italian-serie-a", "inter-milan", "torino", "2026-12-06T14:00:00Z")


def fixture():
    return {"sport": "football", "team": {"slug": "inter-milan", "logo": "discard"},
            "count": 1, "updated": "2026-12-05T09:00:00Z", "matches": [{
                "url": "/football/match/inter-milan-vs-torino/abc123/",
                "competition_slug": "italian-serie-a", "home_slug": "inter-milan", "away_slug": "torino",
                "time": "2026-12-06T15:00:00+01:00", "status": "upcoming", "status_text": "Not started",
                "odds": {"excluded": True},
            }]}


def check(p, expected=EXPECT, now=NOW, team="inter-milan"):
    return check_team_fixture(p, team, expected, now)


def test_match_is_only_same_source_candidate_and_payload_is_not_mutated():
    p = fixture()
    before = deepcopy(p)
    assert check(p) == "coincidente_stessa_fonte"
    assert p == before


def test_the_name_inter_can_resolve_to_a_different_club():
    p = fixture()
    p["team"]["slug"] = "inter-04"
    with pytest.raises(ValueError, match="squadra_diversa"):
        check(p)


@pytest.mark.parametrize("field,value", [
    ("competition_slug", "other"), ("home_slug", "torino"),
    ("away_slug", "other"), ("time", "2026-12-06T15:00:00Z"),
])
def test_refuses_ambiguity_and_changed_kickoff(field, value):
    p = fixture()
    p["matches"][0][field] = value
    with pytest.raises(ValueError, match="identita_o_orario_diverso"):
        check(p)


@pytest.mark.parametrize("status,detail", [
    ("upcoming", "Postponed"), ("upcoming", "Delayed"), ("upcoming", "TBD"),
    ("upcoming", None), ("finished", "Finished"), ("live", "1st half"),
])
def test_refuses_uncertain_or_non_future_status(status, detail):
    p = fixture()
    p["matches"][0].update(status=status, status_text=detail)
    with pytest.raises(ValueError, match="stato_non_verificabile"):
        check(p)


def test_missing_is_not_proof_of_absence_or_coverage():
    p = fixture()
    p["matches"] = []
    p["count"] = 0
    assert check(p) == "non_trovata"


def test_rejects_duplicate_or_truncated_list():
    p = fixture()
    p["matches"].append(deepcopy(p["matches"][0]))
    p["count"] = 2
    with pytest.raises(ValueError, match="gara_duplicata"):
        check(p)
    p["count"] = 1
    with pytest.raises(ValueError, match="lista_non_verificabile"):
        check(p)


def test_future_source_update_and_naive_or_past_times_are_rejected():
    p = fixture()
    p["updated"] = "2026-12-09T19:00:00Z"
    with pytest.raises(ValueError, match="successivo"):
        check(p)
    p["updated"] = "2026-12-05T09:00:00"
    with pytest.raises(ValueError, match="data_non_valida"):
        check(p)
    p["updated"] = None
    with pytest.raises(ValueError, match="gara_non_futura"):
        check(p, now=NOW + timedelta(days=2))
    with pytest.raises(ValueError, match="osservazione_non_valida"):
        check(p, now=NOW.replace(tzinfo=None))


def test_cli_does_not_publish_or_write(tmp_path, capsys, monkeypatch):
    import json
    import sys

    path = tmp_path / "input.json"
    path.write_text(json.dumps(fixture()))
    before = path.read_bytes()
    monkeypatch.setattr(sys, "argv", ["audit", str(path), "--squadra", "inter-milan", "--id", "abc123",
                                    "--lega", "italian-serie-a", "--casa", "inter-milan", "--ospite", "torino",
                                    "--inizio", EXPECT.kickoff, "--osservato", "2026-12-05T10:00:00Z"])
    assert main() == 0
    out = capsys.readouterr().out
    assert "coincidente_stessa_fonte" in out and "odds" not in out
    assert path.read_bytes() == before and list(tmp_path.iterdir()) == [path]
