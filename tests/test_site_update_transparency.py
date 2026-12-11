"""Le date della build non certificano aggiornamenti delle fonti o del modello."""

from datetime import timedelta

import pytest
from bs4 import BeautifulSoup

from fda.site.build import SiteBuilder
from fda.store import Store
from tests.test_site import _seed


def test_testi_pubblicati_distinguono_fotografia_e_aggiornamento(tmp_path):
    store = _seed(tmp_path)
    out = tmp_path / "site"
    SiteBuilder(store, out).build()
    home = BeautifulSoup((out / "index.html").read_text(encoding="utf-8"), "html.parser")
    info = BeautifulSoup((out / "info.html").read_text(encoding="utf-8"), "html.parser")
    stato = BeautifulSoup((out / "stato.html").read_text(encoding="utf-8"), "html.parser")
    assert "pagina generata" in home.select_one(".updated").get_text(" ", strip=True)
    for name in ("description", "og:description"):
        meta = home.find("meta", attrs={"name" if name == "description" else "property": name})
        assert "5 volte" not in meta["content"]
        assert "ultimo aggiornamento" in meta["content"]
    testo_info = info.get_text(" ", strip=True)
    assert "non garantisce l'avvio puntuale né il successo" in testo_info
    assert "non eventuali errori successivi" in testo_info
    assert "Stato live" not in testo_info
    assert "fotografia statica dell'ultima versione pubblicata" in stato.get_text(" ", strip=True)
    # La descrizione OG generica è usata anche da pagine senza page_description.
    assert "5 volte" not in info.find("meta", property="og:description")["content"]
    partita = BeautifulSoup((out / "partite/5749669.html").read_text(encoding="utf-8"), "html.parser")
    hero = partita.select_one(".hero-model").get_text(" ", strip=True)
    assert "Stima salvata il" in hero
    assert "Non è una previsione live" in hero
    store.close()


@pytest.mark.parametrize(("offset", "hidden"), [
    (None, False), (timedelta(seconds=-86401), False),
    (timedelta(seconds=-86400), True), (timedelta(0), True),
    (timedelta(seconds=1), False),
])
def test_avviso_calendario_senza_javascript(tmp_path, offset, hidden):
    store = Store(tmp_path / "data")
    builder = SiteBuilder(store, tmp_path / "site")
    builder.calendar_checked_at = None if offset is None else builder.now + offset
    builder._render("base.html", "test.html")
    html = BeautifulSoup((builder.out / "test.html").read_text(encoding="utf-8"), "html.parser")
    assert html.select_one("#calendarNotice").has_attr("hidden") is hidden
    store.close()
