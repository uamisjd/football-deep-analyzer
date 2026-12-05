"""La freschezza dell'alternativa va misurata, non dedotta dalla data del repository."""

import json
from datetime import date

import pandas as pd
import pytest

from scripts.audit_openfootball import FILES, main, summarize_archive, summarize_openfootball


def test_openfootball_counts_only_valid_finals_and_flags_anomalies():
    data = {"matches": [
        {"date": "2026-09-20", "score": {"ft": [2, 1]}},
        {"date": "2026-11-01", "score": {"ft": [0, 0]}},
        {"date": "2026-11-02", "score": {"ht": [1, 0]}},
        {"date": "2026-12-06", "score": {"ft": [2, 1]}},
        {"date": "non-data", "score": {"ft": [1, 1]}},
        {"date": "2026-12-01", "score": {"ft": [True, 0]}},
        {"date": "2026-12-01", "score": {"ft": [-1, 0]}},
        {"date": "2026-12-01"}, None,
    ]}
    assert summarize_openfootball(data, date(2026, 12, 5)) == {
        "matches": 9, "finals": 2, "latest_final": "2026-11-01", "invalid": 4,
        "unsupported_score": 0, "future_final": 1,
    }


def test_invalid_or_empty_payload_never_looks_fresh():
    for value in (None, {}, {"matches": {}}, {"matches": None}):
        with pytest.raises(TypeError):
            summarize_openfootball(value, date(2026, 12, 5))
    summary = summarize_openfootball({"matches": []}, date(2026, 12, 5))
    assert summary["latest_final"] is None and summary["finals"] == 0
    summary = summarize_openfootball({"matches": [{"date": "2026-12-01", "score": [0, 0]}]}, date(2026, 12, 5))
    assert summary["unsupported_score"] == 1 and summary["latest_final"] is None


def test_archive_finals_only_and_as_of_cutoff():
    frame = pd.DataFrame([
        {"league_id": 55, "status": "finished", "utc_kickoff": "2026-11-01T20:00:00Z"},
        {"league_id": 55, "status": "finished", "utc_kickoff": "2026-12-06T20:00:00Z"},
        {"league_id": 55, "status": "scheduled", "utc_kickoff": "2026-12-01T20:00:00Z"},
        {"league_id": 47, "status": "finished", "utc_kickoff": "2026-12-01T20:00:00Z"},
    ])
    assert summarize_archive(frame, 55, date(2026, 12, 5)) == {
        "finals": 1, "latest_final_utc": "2026-11-01",
    }
    with pytest.raises(ValueError):
        summarize_archive(pd.DataFrame(), 55, date(2026, 12, 5))


def test_cli_seven_leagues_and_no_writes(tmp_path, monkeypatch, capsys):
    for filename in FILES:
        (tmp_path / f"{filename}.json").write_text(json.dumps({"matches": []}))
    pd.DataFrame([{"league_id": 55, "status": "finished", "utc_kickoff": "2026-11-01T20:00:00Z"}]).to_parquet(tmp_path / "fixtures.parquet")
    before = (tmp_path / "fixtures.parquet").read_bytes()
    monkeypatch.setattr("sys.argv", ["audit", "--input-dir", str(tmp_path), "--data", str(tmp_path),
                                     "--as-of", "2026-12-05"])
    assert main() == 0
    report = json.loads(capsys.readouterr().out)
    assert set(report["leagues"]) == set(FILES.values())
    assert report["leagues"]["ITA1"]["archivio"]["finals"] == 1
    assert (tmp_path / "fixtures.parquet").read_bytes() == before


def test_cli_missing_file_fails_instead_of_reporting_zero(tmp_path, monkeypatch, capsys):
    pd.DataFrame([{"league_id": 55, "status": "finished", "utc_kickoff": "2026-11-01T20:00:00Z"}]).to_parquet(tmp_path / "fixtures.parquet")
    monkeypatch.setattr("sys.argv", ["audit", "--input-dir", str(tmp_path), "--data", str(tmp_path),
                                     "--as-of", "2026-12-05"])
    assert main() == 1
    assert "non completato" in capsys.readouterr().out
