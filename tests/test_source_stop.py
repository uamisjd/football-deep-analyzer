"""Un blocco FotMob non deve generare altre richieste nello stesso run."""

import pytest

from fda.http import HttpClient, SourceError
from fda.sources.fotmob import FotMobClient


@pytest.mark.parametrize("status", [401, 403, 429])
def test_stop_for_run_after_block_even_for_cached_endpoint(tmp_path, monkeypatch, status):
    client = HttpClient("fm", rate_limit_s=0, cache_dir=tmp_path,
                        stop_on_status=frozenset({401, 403, 429}))
    calls = []

    class Response:
        def __init__(self, code):
            self.status_code = code
            self.content = b"cached"

    def get(url, **kwargs):
        calls.append(url)
        return Response(200 if url.endswith("cached") else status)

    monkeypatch.setattr(client._session, "get", get)
    assert client.get_bytes("https://example.invalid/cached", ttl_h=1) == b"cached"
    with pytest.raises(SourceError, match=f"HTTP {status}"):
        client.get_bytes("https://example.invalid/blocked")
    with pytest.raises(SourceError, match="sospeso"):
        client.get_bytes("https://example.invalid/cached", ttl_h=1)
    with pytest.raises(SourceError, match="sospeso"):
        client.get_bytes("https://example.invalid/another")
    assert len(calls) == client.stats.requests == 2


def test_other_errors_do_not_silence_source(tmp_path, monkeypatch):
    client = HttpClient("fm", rate_limit_s=0, cache_dir=tmp_path,
                        stop_on_status=frozenset({401, 403, 429}))
    class Response:
        status_code = 404
    calls = []
    def get(*a, **kw):
        calls.append(1)
        return Response()
    monkeypatch.setattr(client._session, "get", get)
    for _ in range(2):
        with pytest.raises(SourceError, match="404"):
            client.get_bytes("https://example.invalid/missing")
    assert len(calls) == 2


def test_fotmob_client_enables_stop_policy(tmp_path):
    client = FotMobClient(raw_dir=tmp_path)
    assert client.http.stop_on_status == {401, 403, 429}
