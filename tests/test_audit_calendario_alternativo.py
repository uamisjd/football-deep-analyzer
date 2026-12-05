"""Il confronto è offline e non autorizza il riuso o l'aggiornamento dei dati."""

from datetime import UTC, datetime

import pandas as pd
import pytest

from scripts.audit_calendario_alternativo import COMPETITIONS, compare, main, parse_matches


def match(**changes):
    value = {
        "id": 101, "competition": {"code": "SA"}, "utcDate": "2026-12-05T18:00:00Z",
        "homeTeam": {"name": "Inter"}, "awayTeam": {"name": "Napoli"},
        "status": "FINISHED", "score": {"fullTime": {"home": 2, "away": 1}},
    }
    value.update(changes)
    return value


def archive(*rows):
    default = {"match_id": 500, "league_id": 55, "utc_kickoff": datetime(2026, 12, 5, 18, tzinfo=UTC),
               "home_name": "Inter", "away_name": "Napoli"}
    return pd.DataFrame([{**default, **row} for row in (rows or ({},))])


def test_parse_all_seven_competitions_and_final_score():
    rows = [match(id=i + 1, competition={"code": code}) for i, code in enumerate(COMPETITIONS)]
    parsed, rejected = parse_matches({"matches": rows})
    assert not rejected
    assert {m.league for m in parsed} == {"ITA1", "ENG1", "ESP1", "GER1", "FRA1", "NED1", "POR1"}
    assert all((m.home_goals, m.away_goals) == (2, 1) for m in parsed)


@pytest.mark.parametrize("status,score", [
    ("SCHEDULED", {"fullTime": {"home": 0, "away": 0}}),
    ("IN_PLAY", {"fullTime": {"home": 1, "away": 0}}),
    ("FINISHED", {"fullTime": {"home": 1, "away": None}}),
    ("FINISHED", {"fullTime": {"home": True, "away": 0}}),
    ("FINISHED", {"fullTime": {"home": -1, "away": 0}}),
    ("NUOVO_STATO", {"fullTime": {"home": 2, "away": 1}}),
])
def test_no_invented_or_partial_scores(status, score):
    parsed, _ = parse_matches({"matches": [match(status=status, score=score)]})
    assert (parsed[0].home_goals, parsed[0].away_goals) == (None, None)
    if status == "NUOVO_STATO":
        assert parsed[0].status == "unknown"


def test_rejects_wrong_shapes_and_timezone_free_dates():
    with pytest.raises(TypeError):
        parse_matches({"matches": None})
    parsed, rejected = parse_matches({"matches": [
        None, match(competition={"code": "OTHER"}), match(utcDate="2026-12-05T18:00:00"),
        match(homeTeam={"name": ""}), match(id=True), match(id=0),
    ]})
    assert not parsed
    assert rejected == {"riga_non_valida": 1, "competizione_non_supportata": 1,
                        "campi_non_validi": 4}


def test_candidate_preserves_distinct_ids_without_mutating_archive():
    parsed, _ = parse_matches({"matches": [match(homeTeam={"name": "Internazionale"})]})
    original = archive()
    snapshot = original.copy(deep=True)
    result = compare(parsed, original)
    assert (result[0].provider_id, result[0].archive_id, result[0].result) == (101, 500, "candidate")
    pd.testing.assert_frame_equal(original, snapshot)


def test_requires_same_league_kickoff_and_home_away_order():
    data = [match(competition={"code": "PL"}), match(id=102, utcDate="2026-12-05T19:00:00Z"),
            match(id=103, homeTeam={"name": "Napoli"}, awayTeam={"name": "Inter"})]
    parsed, _ = parse_matches({"matches": data})
    assert [c.result for c in compare(parsed, archive())] == ["no_match"] * 3


def test_ambiguous_archive_or_source_never_accepted():
    parsed, _ = parse_matches({"matches": [match()]})
    assert compare(parsed, archive({}, {"match_id": 501}))[0].result == "ambiguous"
    assert compare(parsed, archive({}, {"utc_kickoff": datetime(2026, 12, 6, 18, tzinfo=UTC)}))[0].result == "ambiguous"
    parsed, _ = parse_matches({"matches": [match(), match(id=102)]})
    assert all(c.result == "ambiguous" and c.archive_id is None for c in compare(parsed, archive()))
    parsed, _ = parse_matches({"matches": [match(), match(utcDate="2026-12-06T18:00:00Z")]})
    assert all(c.result == "duplicate_provider_id" for c in compare(parsed, archive()))


def test_missing_or_naive_archive_data_is_not_matched():
    parsed, _ = parse_matches({"matches": [match()]})
    with pytest.raises(ValueError):
        compare(parsed, pd.DataFrame())
    frame = archive({"utc_kickoff": datetime(2026, 12, 5, 18)})
    assert compare(parsed, frame)[0].result == "no_match"


def test_cli_does_not_write_input_or_archive(tmp_path, monkeypatch, capsys):
    import json
    raw = tmp_path / "source.json"
    raw.write_text(json.dumps({"matches": [match()]}), encoding="utf-8")
    frame = archive()
    frame.to_parquet(tmp_path / "fixtures.parquet")
    before = (tmp_path / "fixtures.parquet").read_bytes()
    monkeypatch.setattr("sys.argv", ["audit", "--input", str(raw), "--data", str(tmp_path)])
    assert main() == 0
    assert "candidate: 1" in capsys.readouterr().out
    assert (tmp_path / "fixtures.parquet").read_bytes() == before
    assert sorted(p.name for p in tmp_path.iterdir()) == ["fixtures.parquet", "source.json"]
