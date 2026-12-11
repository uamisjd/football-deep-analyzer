from copy import deepcopy
from datetime import UTC, datetime

import pytest

from scripts.audit_openligadb_offline import inspect, main

NOW = datetime(2026, 12, 5, 20, tzinfo=UTC)


def match():
    return {"matchID": 123, "leagueShortcut": "bl1", "leagueSeason": 2026,
            "matchDateTimeUTC": "2026-12-05T14:30:00Z", "matchIsFinished": True,
            "team1": {"teamId": 1, "teamName": "Squadra A", "teamIconUrl": "ignore"},
            "team2": {"teamId": 2, "teamName": "Squadra B"},
            "matchResults": [
                {"resultTypeID": 1, "resultTypeKind": "HalfTime", "pointsTeam1": 3, "pointsTeam2": 0},
                {"resultTypeID": 2, "resultTypeKind": "After90Minutes", "pointsTeam1": 3, "pointsTeam2": 2},
            ]}


def test_final_uses_90_minute_score_not_first_result_or_icons():
    [result] = inspect([match()], "BL1", 2026, NOW)
    assert result.score == (3, 2)
    assert result.state == "finale_candidato"
    assert result.kickoff == datetime(2026, 12, 5, 14, 30, tzinfo=UTC)
    assert not hasattr(result, "teamIconUrl")


def test_not_finished_never_means_upcoming_even_with_future_time_and_partial_result():
    row = match()
    row.update(matchIsFinished=False, matchDateTimeUTC="2026-12-07T12:00:00Z")
    [result] = inspect([row], "bl1", 2026, NOW)
    assert result.state == "non_conclusa_non_verificata"
    assert result.score is None


@pytest.mark.parametrize("change", [
    lambda r: r.update(leagueShortcut="pl"),
    lambda r: r.update(leagueShortcut=None),
    lambda r: r.update(leagueSeason=2025),
    lambda r: r.update(leagueSeason=True),
    lambda r: r.update(matchID=True),
    lambda r: r.update(matchDateTimeUTC="2026-12-05T14:30:00"),
    lambda r: r.update(matchDateTimeUTC="non una data"),
    lambda r: r.update(matchIsFinished=1),
    lambda r: r.update(matchDateTimeUTC="2026-12-05T19:00:00Z"),
    lambda r: r.update(team2={"teamId": 1, "teamName": "B"}),
    lambda r: r.update(team2={"teamId": 2, "teamName": "Squadra A"}),
    lambda r: r.update(matchResults=[]),
    lambda r: r.update(matchResults=[r["matchResults"][0]]),
    lambda r: r.update(matchResults=[r["matchResults"][1], r["matchResults"][1]]),
    lambda r: r["matchResults"][1].update(resultTypeKind="HalfTime"),
    lambda r: r["matchResults"][1].update(pointsTeam1=True),
    lambda r: r["matchResults"][1].update(pointsTeam2=100),
])
def test_bad_inputs_rejected(change):
    row = match()
    change(row)
    with pytest.raises((ValueError, TypeError)):
        inspect([row], "bl1", 2026, NOW)


def test_empty_duplicates_and_ambiguous_names_fail_closed():
    with pytest.raises(ValueError):
        inspect([], "bl1", 2026, NOW)
    first = match()
    second = deepcopy(first)
    with pytest.raises(ValueError, match="duplicata"):
        inspect([first, second], "bl1", 2026, NOW)
    second["matchID"] = 124
    second["team2"]["teamId"] = 3
    with pytest.raises(ValueError, match="id_squadra_incoerente"):
        inspect([first, second], "bl1", 2026, NOW)
    second["team2"] = {"teamId": 3, "teamName": "Squadra C"}
    second["team1"]["teamName"] = "Squadra D"
    with pytest.raises(ValueError, match="nome_squadra_incoerente"):
        inspect([first, second], "bl1", 2026, NOW)


def test_timezone_is_required_for_observation():
    with pytest.raises(ValueError):
        inspect([match()], "bl1", 2026, datetime(2026, 12, 5, 20))


def test_cli_reports_counts_without_names_or_scores(tmp_path, capsys, monkeypatch):
    path = tmp_path / "input.json"
    import json
    import sys
    path.write_text(json.dumps([match()]))
    monkeypatch.setattr(sys, "argv", ["audit", str(path), "--lega", "bl1", "--stagione", "2026",
                                    "--al", "2026-12-05T20:00:00Z"])
    assert main() == 0
    output = capsys.readouterr().out
    assert '"finale_candidato": 1' in output
    assert "Squadra" not in output and "3, 2" not in output


def test_compare_requires_explicit_mapping_and_reports_results_separately():
    from scripts.audit_openligadb_offline import Reference, compare

    rows = inspect([match()], "bl1", 2026, NOW)
    refs = [Reference("A", "B", datetime(2026, 12, 5, 14, 30, tzinfo=UTC), (3, 2))]
    assert compare(rows, refs, {1: "A", 2: "B"}) == {
        "coppie_candidate": 1, "orario_concordante": 1,
        "risultato_concordante": 1, "solo_riferimento": 0}
    assert compare(rows, refs, {1: "A"}) == {"mappatura_mancante": 1, "solo_riferimento": 1}
    refs = [Reference("A", "B", None, (1, 0))]
    assert compare(rows, refs, {1: "A", 2: "B"})["risultato_diverso"] == 1
    assert compare(rows, refs, {1: "A", 2: "B"})["orario_non_confrontato"] == 1


def test_compare_rejects_ambiguous_or_unusable_mapping_and_reference():
    from scripts.audit_openligadb_offline import Reference, compare

    rows = inspect([match()], "bl1", 2026, NOW)
    ref = Reference("A", "B", None, (3, 2))
    with pytest.raises(ValueError, match="mappatura"):
        compare(rows, [ref], {1: "A", 2: "A"})
    with pytest.raises(ValueError, match="ambiguo"):
        compare(rows, [ref, ref], {1: "A", 2: "B"})
    with pytest.raises(ValueError, match="riferimento_non_valido"):
        compare(rows, [Reference("A", "B", datetime(2026, 12, 5), (3, 2))], {1: "A", 2: "B"})
    with pytest.raises(ValueError, match="riferimento_non_valido"):
        compare(rows, [Reference("A", "B", None, (True, 2))], {1: "A", 2: "B"})
    with pytest.raises(ValueError, match="osservazione_non_valida"):
        compare(rows + rows, [ref], {1: "A", 2: "B"})
