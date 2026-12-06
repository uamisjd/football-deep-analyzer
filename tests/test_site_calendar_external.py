"""La vista esterna non sostituisce o aggiorna il sito storico."""

import re

from fda.site.build import SiteBuilder
from fda.store import Store


def test_calendar_is_integrated_without_mutating_store(tmp_path):
    store = Store(tmp_path / "data")
    out = tmp_path / "site"
    builder = SiteBuilder(store, out)
    builder.build_experimental_calendar()
    html = (out / "calendario-sperimentale.html").read_text(encoding="utf-8")
    assert "CalcioMetro" in html and "Calendari da verificare" in html
    assert "non aggiorna le schede" in html
    assert 'data-calendar-mode="results"' in html
    assert "risultati possono essere mancanti o errati" in html
    assert 'href="https://sportscore.com/" rel="dofollow" title="Sports data by SportScore"' in html
    match = re.search(r'src="assets/(sportscore-calendar-[0-9a-f]{10}\.js)"', html)
    assert match
    module = (out / "assets" / match.group(1)).read_text(encoding="utf-8")
    helper = re.search(r"\./(sportscore-helpers-[0-9a-f]{10}\.js)", module)
    assert helper and (out / "assets" / helper.group(1)).exists()
    assert store.read("fixtures").empty
    builder._render("index.html", "risultati.html", title="Risultati", subtitle="", days=[],
                    view_kind="results", summary=None, filters=[])
    results = (out / "risultati.html").read_text(encoding="utf-8")
    assert 'href="calendario-sperimentale.html#risultati"' in results
    assert 'id="risultati"' in html
    store.close()


def test_original_home_links_to_separate_calendar(tmp_path):
    store = Store(tmp_path / "data")
    out = tmp_path / "site"
    SiteBuilder(store, out).build()
    html = (out / "index.html").read_text(encoding="utf-8")
    assert 'href="calendario-sperimentale.html"' in html
    assert "non aggiorna le schede o le previsioni sottostanti" in html
    assert (out / "calendario-sperimentale.html").is_file()
    store.close()
