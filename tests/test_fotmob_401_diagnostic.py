"""Diagnostica circoscritta: nessuna richiesta reale e nessun dato riservato nei log."""

import pytest
from requests.structures import CaseInsensitiveDict

from fda.http import HttpClient, SourceError


@pytest.mark.parametrize(
    ("name", "status", "header", "expected"),
    [
        ("fotmob", 401, "missing", True),
        ("fotmob", 401, None, False),
        ("fotmob", 401, "secret-value", False),
        ("fotmob", 403, "missing", False),
        ("other", 401, "missing", False),
    ],
)
def test_fotmob_block_reports_only_known_missing_marker(tmp_path, monkeypatch, name, status, header, expected):
    client = HttpClient(name, rate_limit_s=0, cache_dir=tmp_path,
                        stop_on_status=frozenset({401, 403, 429}))
    calls = []

    class Response:
        status_code = status
        headers = CaseInsensitiveDict({"X-Mas-Rejected": header, "Authorization": "secret-token"})

    def get(*args, **kwargs):
        calls.append(True)
        return Response()

    monkeypatch.setattr(client._session, "get", get)
    with pytest.raises(SourceError) as error:
        client.get_bytes("https://example.invalid/fixture")
    message = str(error.value)
    assert ("x-mas-rejected: missing" in message) is expected
    assert "secret-token" not in message and "secret-value" not in message
    assert client.stats.last_error == message
    with pytest.raises(SourceError, match="sospeso"):
        client.get_bytes("https://example.invalid/other")
    assert len(calls) == 1
