"""L'audit riguarda candidati, non prova correttezza o autorizzazione al riuso."""

from datetime import UTC, date, datetime

import pandas as pd
import pytest

from scripts.audit_prossime_openfootball import main, summarize

START = date(2026, 12, 6)


def source(**kwargs):
    return {"date": "2026-12-06", "team1": "Inter", "team2": "Napoli", **kwargs}


def fixtures(*rows):
    base = {"league_id": 55, "utc_kickoff": "2026-12-06T18:00:00Z",
            "home_name": "Inter", "away_name": "Napoli"}
    return pd.DataFrame([{**base, **row} for row in (rows or ({},))])


def test_candidate_is_not_verification_and_counts_missing_times():
    result = summarize({"matches": [source()]}, fixtures(), 55, START, 7)
    assert result["unique_date_team_candidates"] == 1
    assert result["source_missing_or_invalid_time"] == 1
    assert result["archive_rows_in_window"] == 1


def test_inclusive_start_exclusive_end_and_score_field():
    payload = {"matches": [source(date="2026-12-05"), source(time="15:00", score={}),
                           source(date="2026-12-12", time="bogus"), source(date="2026-12-13")]}
    result = summarize(payload, fixtures(), 55, START, 7)
    assert result["source_rows_in_window"] == 2
    assert result["source_missing_or_invalid_time"] == 1
    assert result["source_with_score_field"] == 1
    assert result["source_without_candidate"] == 1


def test_ambiguous_rows_in_both_directions():
    payload = {"matches": [source(), source()]}
    assert summarize(payload, fixtures(), 55, START, 7)["ambiguous_source_rows"] == 2
    result = summarize({"matches": [source()]}, fixtures({}, {}), 55, START, 7)
    assert result["ambiguous_source_rows"] == 1
    assert result["unique_date_team_candidates"] == 0


def test_bad_shapes_names_times_and_league():
    payload = {"matches": [None, source(date="oops"), source(team1=""),
                           source(team1="Napoli"), source(time="15:00Z")]}
    result = summarize(payload, fixtures({"league_id": 42}), 55, START, 7)
    assert result["invalid_rows"] == result["invalid_dates"] == 1
    assert result["source_invalid_teams"] == 2
    assert result["source_missing_or_invalid_time"] == 3
    assert result["source_without_candidate"] == 1
    with pytest.raises(TypeError):
        summarize({}, fixtures(), 55, START, 7)
    with pytest.raises(ValueError):
        summarize({"matches": []}, pd.DataFrame(), 55, START, 7)
    with pytest.raises(ValueError):
        summarize({"matches": []}, fixtures(), 55, START, 0)


def test_archive_timezone_converted_but_naive_excluded():
    frame = fixtures({"utc_kickoff": datetime(2026, 12, 6, 1, tzinfo=UTC)},
                     {"utc_kickoff": datetime(2026, 12, 6, 1)})
    result = summarize({"matches": [source()]}, frame, 55, START, 7)
    assert result["archive_invalid_or_naive_time"] == 1
    assert result["unique_date_team_candidates"] == 1


def test_cli_missing_inputs_is_failure(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr("sys.argv", ["audit", "--input-dir", str(tmp_path), "--data", str(tmp_path),
                                     "--start", "2026-12-06"])
    assert main() == 1
    assert "Audit non completato" in capsys.readouterr().out
    assert not list(tmp_path.iterdir())
