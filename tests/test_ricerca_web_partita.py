"""Ricerche manuali: nessun aggiornamento implicito né input nella query fuori controllo."""

from urllib.parse import parse_qs, urlsplit

from bs4 import BeautifulSoup

from fda.site.build import SiteBuilder
from tests.test_site import _seed


def test_ricerche_scheda_e_non_sullo_storico(tmp_path):
    store = _seed(tmp_path)
    out = tmp_path / "site"
    SiteBuilder(store, out).build_match_pages({5749669, 5749645})
    future = BeautifulSoup((out / "partite/5749669.html").read_text(), "html.parser")
    finished = BeautifulSoup((out / "partite/5749645.html").read_text(), "html.parser")
    section = future.select_one("#ricerca-web")
    assert section and not finished.select_one("#ricerca-web")
    assert "non aggiornano automaticamente dati o previsioni" in section.get_text(" ")
    assert "risultati non sono verificati" in section.get_text(" ")
    links = section.select("a")
    assert len(links) == 3
    for i, link in enumerate(links):
        url = urlsplit(link["href"])
        query = parse_qs(url.query)
        assert url.scheme == "https" and url.netloc == "www.google.com" and url.path == "/search"
        assert "Udinese" in query["q"][0] and "Lazio" in query["q"][0] and "Serie A" in query["q"][0]
        if i < 2:
            assert query["tbs"] == ["qdr:w"]
            assert set(query) == {"q", "tbs"}
        else:
            assert set(query) == {"q"}
    assert not section.select("script, iframe, img")
    store.close()


def test_parametri_speciali_non_aggiungono_parametri_o_markup(tmp_path):
    store = _seed(tmp_path)
    builder = SiteBuilder(store, tmp_path / "site")
    macro = builder.env.get_template("_ricerca_web.html").module.ricerca_web
    html = BeautifulSoup(str(macro('A & B "<script>', "C#D", "Serie A")), "html.parser")
    assert not html.select("script")
    for link in html.select("a"):
        query = parse_qs(urlsplit(link["href"]).query)
        assert set(query) in ({"q"}, {"q", "tbs"})
        assert 'A & B "<script> C#D Serie A' in query["q"][0]
    store.close()
