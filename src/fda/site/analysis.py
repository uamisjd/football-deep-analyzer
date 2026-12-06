"""Costruzione del contenuto analitico di una partita (in italiano) a partire dallo store.

Nessuna generazione "creativa": ogni frase deriva da un numero presente nel database, con
regole esplicite (soglie documentate nel codice). Il risultato è un dizionario che i template
Jinja2 rendono in HTML.
"""

from __future__ import annotations

import ast
import itertools
import math
import re
from bisect import bisect_left
from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime
from itertools import pairwise
from typing import Any, ClassVar
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import penaltyblog as pb
from scipy.stats import poisson

from ..config import leagues, load_leagues_config
from ..models.predict import EloModel, wilson_interval
from ..models.season_sim import mc_percent_str
from ..sources.news import (
    TOPIC_LABELS,
    TOPIC_WEIGHTS,
    classify_news,
    club_nel_titolo,
    fatto_grave,
    is_italian_news,
    is_low_reputation,
    news_value,
    soggetto_tokens,
)
from ..store import Store
from ..teams import canonical, soft_key
from .advanced import (
    goals_view,
    probability_steps,
    probability_summary,
    score_matrix,
    shot_quality,
    style_rows,
    wp_path,
    xg_race,
)
from .club_news import title_exclusion, whole_phrase
from .club_signals import club_signal
from .estero import TEMI as TEMI_ESTERO
from .estero import sintesi_estera
from .fmt import (
    dec,
    displayed,
    displayed_sum,
    it_day_time,
    it_plural,
    pct_int,
    pct_triple,
    ucl_label,
)
from .laboratorio import laboratorio as whatif_laboratorio
from .rates import (
    MIN_DEN_FOR_RATE,
    Pool,
    group_label,
    player_pools,
)
from .rates import (
    lookup as pool_lookup,
)

# Ruolo di FotMob ``usualPosition``: la codifica parte da **0**, non da 1. Verificato su
# 616 formazioni: il valore 0 compare 632 volte (1,03 a formazione) ed è il portiere in
# 600 formazioni su 600 che lo contengono — es. Lazio 12/09, Mandas (n. 35) = 0, Doekhi e
# Provstgaard = 1, Frattesi = 2, Zaccagni = 3. Con la vecchia mappa 1→portiere ogni riga
# della distinta era spostata di un ruolo e il portiere restava senza etichetta.
# ``goal_description`` di FotMob → italiano. Tenuti solo i valori presenti nei dati
# (166/753 gol): per gli altri non si inventa nulla, la riga resta senza specifica.
GOAL_KIND_IT = {"Header": "di testa", "Penalty": "rigore", "Own goal": "autogol",
                "Direct freekick": "punizione diretta", "Overhead kick": "rovesciata",
                "Tap-in": "sotto misura", "Deflected": "deviato"}

POSITION_NAMES = {0: "portiere", 1: "difensore", 2: "centrocampista", 3: "attaccante"}

# Le medie dei pari per stabilizzare le rate su campioni piccoli non sono costanti qui:
# si misurano dal run in ``fda.site.rates`` (docs/19 §1.10), perché una costante scritta a
# mano non conosce né la stagione né la statistica a cui viene applicata.
# ``positionId`` tattico di FotMob (11, 34, 64, 115…) → ruolo. Tenuti solo gli id che su
# almeno 20 titolari concordano col ruolo nel 90% dei casi (misurato sull'archivio):
# 11 portiere (632/632), 33-38 difensori, 64-77 centrocampisti, 105/106/115 attaccanti.
POSITION_ID_ROLE = {11: 0, 33: 1, 34: 1, 35: 1, 36: 1, 37: 1, 38: 1, 64: 2, 66: 2, 73: 2,
                    74: 2, 75: 2, 76: 2, 77: 2, 105: 3, 106: 3, 115: 3}

# Competizioni FotMob nei precedenti (h2h) → italiano. I nomi propri restano tali (LaLiga,
# Bundesliga, KNVB Cup, DFB Pokal, Community Shield…): la stampa italiana li usa così.
# Si traducono le diciture inglesi e i suffissi ricorrenti.
_COMPETITION_IT = {
    "Club Friendlies": "Amichevoli per club",
    "League Cup": "Coppa di Lega",
    "EFL Cup": "Coppa di Lega (EFL)",
    "Super Cup": "Supercoppa",
    "Supercup": "Supercoppa",
    "German Super Cup": "Supercoppa di Germania",
    "UEFA Super Cup": "Supercoppa UEFA",
    "Ligue 1 Qualification": "spareggio Ligue 1",
    "Champions Cup": "Coppa dei Campioni",
    "Cup": "Coppa",
}
# le frasi prima delle parole singole: "Serie B Promotion Playoff" → "Serie B playoff promozione"
_COMPETITION_SUFFIX_IT = (("Promotion Playoff", "playoff promozione"), ("2nd stage", "seconda fase"),
                          ("Grp.", "girone"), ("Playoff", "playoff"))


def _competition_it(name: Any) -> str:
    """Nome della competizione in italiano; ciò che non è traducibile resta com'è."""
    if not isinstance(name, str) or not name.strip():
        return ""
    s = name.strip().replace("\xa0", " ")
    for en in sorted(_COMPETITION_IT, key=len, reverse=True):
        if s == en:
            return _COMPETITION_IT[en]
        if s.startswith(en + " "):
            s = _COMPETITION_IT[en] + s[len(en):]
            break
    for en, it in _COMPETITION_SUFFIX_IT:
        s = re.sub(rf"\b{re.escape(en)}", it, s)   # solo bordo iniziale: "Grp." finisce con un punto
    return s
XI_SIZE = 11   # giocatori in campo per squadra: oltre questa soglia il dato è ambiguo


def _pct(p: float | None) -> str:
    return "—" if p is None or pd.isna(p) else f"{p * 100:.0f}%"


def _f(x: Any, nd: int = 2) -> str:
    """Numero per il testo narrativo: virgola decimale italiana ('3,12'; '—' se manca)."""
    return "—" if x is None or pd.isna(x) else f"{float(x):.{nd}f}".replace(".", ",")


def _sgn(x: Any, nd: int = 2) -> str:
    """Numero **col segno**, virgola italiana: «+0,60», «−1,40» (per i Δ dei fattori).

    Il meno è quello tipografico (U+2212), come nel resto del sito: il trattino dell'ASCII
    accanto a un numero in colonna si legge come un separatore.
    """
    return "—" if x is None or pd.isna(x) else (f"{float(x):+.{nd}f}".replace(".", ",")
                                                 .replace("-", "\u2212"))


def _elenco_it(items: list[str], max_items: int = 4) -> str:
    """Elenco in italiano corrente: «A», «A e B», «A, B e C» (P2.4, `docs/19` §2.8).

    La congiunzione prima dell'ultimo nome è ciò che distingue una frase da un elenco di
    dati separati da virgole. Se i nomi mostrati sono già stati troncati a ``max_items``
    il chiamante aggiunge «…»: qui non si inventa nulla sul resto.
    """
    nomi = [str(x) for x in items if str(x).strip()]
    if not nomi:
        return ""
    if len(nomi) == 1:
        return nomi[0]
    return f"{', '.join(nomi[:-1])} e {nomi[-1]}"


_DECIMAL_TEXT = re.compile(r"^\d+\.\d+$")


def _stat_text_it(text: Any) -> str:
    """Testo di una statistica FotMob → italiano (virgola decimale).

    FotMob pubblica gli xG come ``"1.69"``: il sito è in italiano, quindi i valori
    decimali puri diventano ``"1,69"``. Le stringhe composite (``"330 (83%)"``) e gli
    interi restano invariati.
    """
    if not isinstance(text, str):
        return "" if text is None or pd.isna(text) else str(text)
    t = text.strip()
    return t.replace(".", ",") if _DECIMAL_TEXT.match(t) else t


def _first(df: pd.DataFrame) -> dict[str, Any]:
    return {} if df.empty else df.iloc[0].to_dict()


def _ggmm_cella(ts: Any) -> str:
    """Data breve (gg/mm) nel fuso di visualizzazione del sito (Europe/Rome da config)."""
    tz = ZoneInfo(load_leagues_config().get("timezone_display", "Europe/Rome"))
    t = pd.Timestamp(ts)
    if t.tzinfo is None:
        t = t.tz_localize("UTC")
    t = t.tz_convert(tz)
    return f"{t.day:02d}/{t.month:02d}"


def _dec1(v: float) -> str:
    """Un decimale con la virgola, come il filtro ``dec(1)`` dei template."""
    return f"{float(v):.1f}".replace(".", ",")


def _goals(info: dict, key: str, fixture: dict) -> int | None:
    v = _val(info, key)
    if v is None:
        v = _val(fixture, key)
    return None if v is None else int(v)


def is_finished_status(status: Any) -> bool:
    """Riconosce gli alias di stato finale usati dai provider."""
    try:
        if status is None or pd.isna(status):
            return False
    except (TypeError, ValueError):
        if status is None:
            return False
    return str(status).strip().lower() in {"finished", "full_time", "ft"}


def effective_match_state(
    fixture: dict[str, Any],
    info: dict[str, Any] | None = None,
    now: Any | None = None,
) -> dict[str, Any]:
    """Unifica stato e gol delle due fotografie senza far regredire un risultato finale.

    Se una delle due fonti dichiara la partita conclusa, lo stato è finale. Per il punteggio
    prevale la fonte che dichiara il finale; negli altri casi prevalgono i dettagli, con i
    valori fixture come fallback. In questo modo le liste e la scheda applicano la stessa
    regola anche quando le tabelle non sono state aggiornate nello stesso momento.
    """
    info = info or {}
    fixture_status = _val(fixture, "status")
    info_status = _val(info, "status")
    fixture_finished = is_finished_status(fixture_status)
    info_finished = is_finished_status(info_status)
    status = "finished" if fixture_finished or info_finished else info_status or fixture_status
    score_info = info if info_finished or not fixture_finished else {}
    home_goals = _goals(score_info, "home_goals", fixture)
    away_goals = _goals(score_info, "away_goals", fixture)

    # Il builder produce pagine statiche; l'ora di generazione non certifica l'ora di fetch
    # del payload. Se il calcio d'inizio è passato da un po' ma nessuna fotografia dichiara
    # il finale, non pubblicare «in programma/in corso» né un parziale come se fosse attuale.
    if not fixture_finished and not info_finished:
        kickoff = pd.to_datetime(_val(fixture, "utc_kickoff"), utc=True, errors="coerce")
        clock = pd.to_datetime(now if now is not None else datetime.now(UTC), utc=True, errors="coerce")
        if pd.notna(kickoff) and pd.notna(clock):
            elapsed = clock - kickoff
            status_key = str(status or "").strip().lower()
            stale_scheduled = status_key in {"scheduled", "not_started"} and elapsed > pd.Timedelta(minutes=30)
            stale_live = status_key in {
                "live", "in_progress", "started", "started_live", "halftime", "half_time", "paused", "break",
            } and elapsed > pd.Timedelta(minutes=105)
            if stale_scheduled or stale_live:
                status = "unverified"
                home_goals = away_goals = None

    return {"status": status, "home_goals": home_goals, "away_goals": away_goals}


def _on_target(s: pd.DataFrame) -> pd.Series:
    """Maschera «tiro in porta» a partire dalla lista tiri FotMob.

    Due correzioni rispetto al campo grezzo ``isOnTarget``, misurate su 478
    squadre-partita contro la statistica ufficiale ``ShotsOnTarget``:
    - FotMob mette ``isOnTarget=True`` anche sui tiri **bloccati** (1688 delle 1858 righe
      con ``isOnTarget`` lo sono): un tiro è in porta se l'esito è gol o parata **e** non
      è bloccato (Angers–Rennes 11/09: 15 «in porta» grezzi contro i 3 ufficiali);
    - gli **autogol** non contano come tiro in porta della squadra del giocatore.
    Con entrambe le regole: 476/478 (99,6%) di concordanza, contro 453/478 (94,8%) della
    sola prima regola.
    """
    return (s.event_type.isin(["Goal", "AttemptSaved"])
            & ~s.is_blocked.fillna(False) & ~s.is_own_goal.fillna(False))


def _val(d: dict, key: str, default=None):
    v = d.get(key, default)
    return default if v is None or (isinstance(v, float) and pd.isna(v)) else v


# FotMob fornisce le condizioni meteo in inglese: mappa minima per il sito in italiano
_WEATHER_IT = {
    "sunny": "soleggiato", "clear": "sereno", "clear sky": "cielo sereno",
    "mostly clear": "per lo più sereno", "mainly clear": "per lo più sereno", "fair": "bel tempo",
    "mostly sunny": "per lo più soleggiato",
    "partly cloudy": "parzialmente nuvoloso", "mostly cloudy": "per lo più nuvoloso",
    "few clouds": "poche nuvole", "scattered clouds": "nuvole sparse", "broken clouds": "nuvolosità variabile",
    "cloudy": "nuvoloso", "overcast": "coperto", "rain": "pioggia", "light rain": "pioggia debole",
    "moderate rain": "pioggia moderata", "heavy rain": "pioggia intensa",
    "drizzle": "pioggia leggera", "light drizzle": "pioggia leggera",
    "showers": "rovesci", "few showers": "qualche rovescio", "scattered showers": "rovesci sparsi",
    "rain shower": "rovescio di pioggia", "rain showers": "rovesci di pioggia",
    "light rain shower": "rovescio debole", "heavy rain shower": "rovescio intenso",
    "showers in the vicinity": "rovesci nelle vicinanze",
    "patchy rain nearby": "pioggia a tratti nelle vicinanze",
    "thunderstorm": "temporale", "thunderstorms": "temporali",
    "scattered thunderstorms": "temporali sparsi", "isolated thunderstorms": "temporali isolati",
    "thunder in the vicinity": "temporali nelle vicinanze",
    "light rain with thunder": "pioggia debole con temporali",
    "rain with thunder": "pioggia con temporali", "thunder with rain": "temporali con pioggia",
    "snow": "neve", "light snow": "neve debole", "heavy snow": "neve abbondante", "sleet": "nevischio",
    "fog": "nebbia", "foggy": "nebbioso", "mist": "foschia", "haze": "foschia",
    "windy": "ventoso", "wind": "ventoso",
}


def _weather_it(desc: str | None) -> str | None:
    """Descrizione meteo FotMob/Open-Meteo → italiano.

    Oltre alla mappa: varianti combinate con «/» o «with» (tradotte pezzo per pezzo) e
    singolare/plurale («Rain Shower»/«Rain Showers»). Se un testo resta sconosciuto viene
    mostrato com'è, mai tradotto a metà o inventato.
    """
    if not isinstance(desc, str) or not desc.strip():
        return desc
    t = desc.strip()
    low = t.lower()
    if low in _WEATHER_IT:
        return _WEATHER_IT[low]
    for sep, joiner in (("/", " e "), (" with ", " con ")):
        if sep in low:
            parts = [p.strip() for p in low.split(sep) if p.strip()]
            tr = [_weather_it(p) for p in parts]
            if len(parts) > 1 and all(x != p for x, p in zip(tr, parts, strict=True)):
                return joiner.join(tr)
    if low.endswith("s") and low[:-1] in _WEATHER_IT:   # plurale → singolare già in mappa
        return _WEATHER_IT[low[:-1]]
    return t


# ---- soglie meteo della scheda -----------------------------------------------------------------
# Difetto misurato il 2026-10-07 (docs/55 §4.3, docs/56 §3): il testo della card dichiarava
# «nella norma (precip <30%, 10-28 °C, vento <15 km/h)» mentre il codice segnalava ≥30%,
# ≥30 °C o ≤5 °C, ≥15 km/h, e chiamava «estremo — può spostare ritmi» una probabilità di
# pioggia del 31% (14 schede su 66). Qui le soglie sono **una sola cosa**: le legge il codice,
# le stampa la pagina (testo di norma e messaggi) e le verifica ``scripts/verify_site.py``.
#: probabilità di pioggia da cui la scheda segnala il dato (%)
WEATHER_PRECIP_SEGNALA = 30
#: temperatura da cui la scheda segnala il dato (°C, alta e bassa)
WEATHER_TEMP_ALTA = 30
WEATHER_TEMP_BASSA = 5
#: vento da cui la scheda segnala il dato (km/h)
WEATHER_VENTO_SEGNALA = 15
#: soglie di **impatto** indicate dalla letteratura citata nell'audit del 2026-09-20 (checklist
#: BettorBoss: «weather impact significativo solo con pioggia >50% o temp >30 °C o vento >20
#: km/h»). Solo oltre queste la scheda dice che il meteo può pesare; l'effetto del freddo non
#: è dichiarato da quella fonte e quindi non viene affermato.
WEATHER_PRECIP_IMPATTO = 50
WEATHER_VENTO_IMPATTO = 20

#: Testo delle soglie, scritto **una volta** e stampato in pagina: prima era scritto a mano
#: nel template e non corrispondeva al codice.
WEATHER_SOGLIE_TESTO = (
    f"soglie di segnalazione della scheda: pioggia ≥{WEATHER_PRECIP_SEGNALA}%, "
    f"temperatura ≥{WEATHER_TEMP_ALTA} °C o ≤{WEATHER_TEMP_BASSA} °C, "
    f"vento ≥{WEATHER_VENTO_SEGNALA} km/h"
)
#: Testo delle soglie di impatto (citazione della fonte, dichiarata in pagina)
WEATHER_IMPATTO_TESTO = (
    f"pioggia >{WEATHER_PRECIP_IMPATTO}%, temperatura >{WEATHER_TEMP_ALTA} °C, "
    f"vento >{WEATHER_VENTO_IMPATTO} km/h"
)


def weather_flags(weather: dict[str, Any]) -> dict[str, Any]:
    """Livello del meteo e motivi, solo con i numeri: nessun aggettivo non misurato.

    Ritorna ``livello`` (``None``, ``"attenzione"`` o ``"impatto"``), ``segnalazioni`` (i soli
    valori oltre soglia, es. «pioggia 68%»), ``mancanti`` (i valori che la fonte non pubblica
    per questa gara: la scheda lo dice invece di dare per buono un «nella norma») e i testi
    delle soglie. La temperatura è pubblicata per tutte le gare, la probabilità di pioggia
    solo per le future (misurato: 67 righe su 442 in ``match_info.parquet``), il vento per
    tutte ma in 442 gare non ha mai superato 12 km/h — quindi la sua soglia non è mai scattata.

    **La soglia si dice una volta sola** (fix del 2026-10-07, `docs/57` §1). Prima ogni
    segnalazione portava la sua parentesi («pioggia 68% (oltre la soglia di impatto 50%)») e
    il consumatore aggiungeva il livello («… oltre la soglia di impatto: …»), il testo delle
    soglie («… (pioggia >50%, …)») e a volte una terza copia: sulla stessa riga si leggeva
    «oltre la soglia di impatto» due volte e il numero 50% due volte — su 5 schede su 66.
    Ora ``segnalazioni`` sono valori puri e chi scrive la frase mette il livello e le soglie
    una volta (`livello_testo`: «oltre la soglia di impatto» / «sopra la soglia di segnalazione»).
    """
    precip, temp, wind = weather.get("precip"), weather.get("temp"), weather.get("wind")
    segnalazioni: list[str] = []
    mancanti: list[str] = []
    impatto = False
    if precip is None:
        mancanti.append("probabilità di pioggia")
    elif float(precip) > WEATHER_PRECIP_IMPATTO:
        impatto = True
        segnalazioni.append(f"pioggia {float(precip):.0f}%")
    elif float(precip) >= WEATHER_PRECIP_SEGNALA:
        segnalazioni.append(f"pioggia {float(precip):.0f}%")
    if temp is None:
        mancanti.append("temperatura")
    elif float(temp) > WEATHER_TEMP_ALTA:
        impatto = True
        segnalazioni.append(f"temperatura {float(temp):.0f} °C")
    elif float(temp) >= WEATHER_TEMP_ALTA or float(temp) <= WEATHER_TEMP_BASSA:
        segnalazioni.append(f"temperatura {float(temp):.0f} °C")
    if wind is None:
        mancanti.append("vento")
    elif float(wind) > WEATHER_VENTO_IMPATTO:
        impatto = True
        segnalazioni.append(f"vento {float(wind):.0f} km/h")
    elif float(wind) >= WEATHER_VENTO_SEGNALA:
        segnalazioni.append(f"vento {float(wind):.0f} km/h")
    livello = "impatto" if impatto else ("attenzione" if segnalazioni else None)
    return {"livello": livello,
            "segnalazioni": segnalazioni,
            "mancanti": mancanti,
            "soglie_testo": WEATHER_SOGLIE_TESTO,
            "impatto_testo": WEATHER_IMPATTO_TESTO,
            "livello_testo": ("oltre la soglia di impatto" if impatto
                              else "sopra la soglia di segnalazione" if segnalazioni else "")}


# Rientri previsti degli indisponibili (campo expectedReturn di FotMob, in inglese)
_MONTHS_IT = {"january": "gennaio", "february": "febbraio", "march": "marzo", "april": "aprile",
              "may": "maggio", "june": "giugno", "july": "luglio", "august": "agosto",
              "september": "settembre", "october": "ottobre", "november": "novembre", "december": "dicembre"}
_RETURN_IT = {
    "day to day": "giorno per giorno", "doubtful": "in dubbio", "unknown": "non nota",
    "about 1-2 weeks": "circa 1-2 settimane", "about 2-4 weeks": "circa 2-4 settimane",
    "about a week": "circa una settimana", "a few days": "pochi giorni", "a few weeks": "poche settimane",
    "back in training": "rientrato agli allenamenti", "out for season": "fuori per tutta la stagione",
    "out for tournament": "fuori per tutto il torneo", "suspended": "squalificato",
}
_RETURN_PART_IT = {"early": "inizio", "mid": "metà", "late": "fine"}

# Tipi di indisponibilità FotMob → italiano (valori reali visti nei dati:
# 'injury' 897 righe, 'suspension' 39 — verificato 2026-09-09).
_UNAVAIL_IT = {"injury": "infortunio", "suspension": "squalifica", "suspended": "squalificato",
               "doubtful": "dubbio", "illness": "malattia", "national duty": "in nazionale",
               "not in squad": "fuori rosa", "rest": "riposo"}


def news_title_key(title: str) -> str:
    """Chiave di confronto di un titolo: minuscole, solo lettere e cifre (docs/24 §3).

    È **la stessa** usata da ``team_news`` per il dedup e da «Clima del club» per contare le
    voci una volta sola: dall'11/10/2026 la card clima pubblica anche l'elenco delle voci
    contate, quindi il numero e l'elenco devono nascere dalla stessa definizione di «voce».
    """
    return re.sub(r"[^a-z0-9]+", " ", (title or "").lower()).strip()


def _no_news() -> dict[str, Any]:
    """Bollettino vuoto per le partite finite (la card non si stampa, il contesto resta tipato)."""
    return {"notizie": [], "riserva": [], "esaminate": 0, "pubblicate": 0, "scartate": 0,
            "oltre": 0, "annunci": 0, "piatti": 0, "altre": 0, "doppioni": 0,
            "vecchie": 0, "pertinenti": 0, "lingua": 0,
            "finestra": 0, "limite": 0, "categoria_limite": 0, "riserva_limite": 0, "bassa_reputazione": 0,
            "fuori_ambito": 0, "oltre_categoria": 0, "oltre_capienza": 0,
            "senza_segnale": 0, "correlate": 0}


def _no_estera() -> dict[str, Any]:
    """Blocco «stampa in lingua originale» vuoto (partite finite: la card non si stampa)."""
    return {"attiva": False, "lingua": "", "label": "", "voci": [], "esaminate": 0,
            "classificate": 0, "non_classificate": 0, "fuori_ambito": 0, "doppioni": 0,
            "senza_titolo": 0, "vecchie": 0, "oltre_capienza": 0, "oltre_tema": 0,
            "pubblicate": 0, "limite": 0, "tema_limite": 0, "finestra": 0}


#: Voci dell'imbuto della card «Vita del club» che entrano nella riga unica quando non c'è
#: niente da pubblicare (`docs/28` §2 P1.1). L'ordine mette per primo il cesto generico —
#: «servizio o cronaca», cioè quello che non è notizia — e poi i motivi specifici, nello
#: stesso ordine in cui la riga dell'imbuto li legge per esteso. Un motivo a zero non si
#: stampa: la riga non deve suggerire scarti che non ci sono stati.
NEWS_FUNNEL_ORDER: tuple[tuple[str, str], ...] = (
    ("scartate", "servizio o cronaca"),
    ("lingua", "in un'altra lingua"),
    ("bassa_reputazione", "fonte a bassa reputazione"),
    ("annunci", "annunci o logistica"),
    ("piatti", "senza un fatto specifico nel titolo"),
    ("fuori_ambito", "fuori ambito prima squadra"),
    ("senza_segnale", "senza evento o analisi espliciti"),
    ("altre", "su un'altra squadra"),
    ("doppioni", "già raccontati da un'altra voce"),
    ("oltre", "oltre i limiti di esposizione"),
)


def news_quiet_line(home: dict[str, Any], away: dict[str, Any], home_name: str,
                    away_name: str, estera: int = 0) -> dict[str, Any] | None:
    """Una riga sola quando **nessuna** delle due squadre ha un titolo pubblicabile.

    Perché esiste (misurato il 2026-09-18, `docs/28` §2 P1.1): su **42 schede su 66** la card
    «Vita del club» non aveva nulla da pubblicare e restava comunque il blocco più pesante
    della pagina — 3.054 caratteri mediani, di cui il **99%** prosa metodologica — mentre
    tutta l'analisi numerica stava in un decimo del testo. Qui si costruisce il fatto in una
    riga («nessun titolo pubblicabile: N esaminati e scartati, con i motivi») e i conteggi
    restano tutti: il template li mostra in una tendina, insieme ai criteri. Nessun numero
    viene tolto dalla pagina, cambia solo *dove* sta: nel primo schermo il risultato, sotto
    il lavoro fatto per arrivarci.

    Ritorna ``None`` quando una delle due squadre ha qualcosa da pubblicare (o in riserva):
    in quel caso la card resta quella completa, colonna per colonna.

    I conteggi sono gli stessi che il verificatore ricalcola con :meth:`MatchAnalysis.team_news`
    (``scripts/verify_site.py [20]``): la riga non introduce numeri nuovi, somma quelli
    dell'imbuto già pubblicato per squadra.
    """
    def _vuoto(nw: dict[str, Any]) -> bool:
        return not nw.get("notizie") and not nw.get("riserva")

    if not (_vuoto(home) and _vuoto(away)):
        return None

    def _somma(chiave: str) -> int:
        return int(home.get(chiave) or 0) + int(away.get(chiave) or 0)

    esaminate = _somma("esaminate")
    vecchie = _somma("vecchie")
    finestra = int(home.get("finestra") or away.get("finestra") or 0)
    giorni = it_plural(finestra, "giorno")
    squadre = f"{home_name} e {away_name}"
    if not esaminate:
        riga = f"Nessuna voce raccolta su {squadre} nella finestra pre-partita di {giorni}"
        if vecchie:
            riga += (f" ({it_plural(vecchie, 'titolo più vecchio', 'titoli più vecchi')} oltre la "
                     "finestra: guardati e lasciati fuori)")
        riga += "."
    else:
        motivi = [f"{_somma(chiave)} {etichetta}" for chiave, etichetta in NEWS_FUNNEL_ORDER
                  if _somma(chiave)]
        esam = it_plural(esaminate, "voce esaminata", "voci esaminate")
        scartati = "esclusa" if esaminate == 1 else "escluse"
        riga = (f"Nessun titolo selezionato su {squadre} nella finestra pre-partita di {giorni}: {esam}, "
                f"{scartati} dai filtri — {' · '.join(motivi)}")
        if vecchie:
            riga += f" · {it_plural(vecchie, 'troppo vecchio', 'troppo vecchi')}"
        riga += "."
    if estera:
        # Con le edizioni locali attive (docs/106) «nessun titolo» riguarda la stampa
        # italiana: dirlo senza la seconda metà della frase sarebbe falso.
        riga += (f" Nella stampa in lingua originale ci sono {it_plural(estera, 'voce', 'voci')} "
                 "per questa partita: sono qui sotto, con fonte e lingua dichiarate.")
    return {"riga": riga, "esaminate": esaminate, "vecchie": vecchie, "finestra": finestra,
            "estera": estera,
            "motivi": [{"chiave": chiave, "etichetta": etichetta, "n": _somma(chiave)}
                       for chiave, etichetta in NEWS_FUNNEL_ORDER if _somma(chiave)]}


def news_freshness(hours: float) -> float:
    """Punteggio di freschezza di una notizia (docs/24 §3.5).

    Non basta «dentro la settimana»: dentro la settimana conta **quanto** è vicina al
    calcio d'inizio. Una voce di ieri sera pesa più di una di lunedì, e una di tre giorni
    fa più di una di sei. Le soglie sono le stesse misurate sul prototipo approvato.
    """
    if hours <= 12:
        return 6.0
    if hours <= 24:
        return 5.0
    if hours <= 36:
        return 4.0
    if hours <= 48:
        return 3.0
    if hours <= 72:
        return 1.5
    return 0.0


def news_substance(text: str) -> float:
    """Fatti sopra dichiarazioni: +2 con un numero o una decisione, −2 con una frase.

    Serve all'ordinamento della card (docs/24 §3.5): a parità di freschezza e rilevanza,
    «il tetto di spesa è 142,8 M€» viene prima di «il tecnico ha parlato della rosa».
    """
    p = 0.0
    if re.search(r"\d", text or "") or re.search(
            r"ricorso|respinge|respinto|limita|rinnovo|firmato|cantiere|lavori|sanzione|"
            r"indagine|esclusi|tetto|limite|divario|priorit[aà]|"
            r"rechaza|rechaz|aprueba|desestima|denuncia|multa|deuda|l[ií]mite|"
            r"protesta|amenaza|insulto|comunicado|renueva|acuerdo|recurso|sentencia|"
            r"reject|sanction|fine|debt|cap|protest|abuse|threat|"
            r"ablehnt|kritik|streik|rejette|afwijst|rejeita", text or "", re.IGNORECASE):
        p += 2
    if re.search(r"dichiarazion|conferenza stampa|intervista|ha detto|le parole di|"
                 r"declaracion|dijo|asegur|se[ñn]al[oó]|explic[oó]|palabras|"
                 r"quotes|said|says|erkl[aä]rt|d[eé]clar|zegt|disse", text or "", re.IGNORECASE):
        p -= 2
    return p


def unavailability_it(value: Any) -> str:
    """'injury' → 'infortunio'; valori sconosciuti restituiti come sono (mai inventati)."""
    if not isinstance(value, str) or not value.strip():
        return "indisponibile"
    return _UNAVAIL_IT.get(value.strip().lower(), value.strip())


def _return_it(s: str | None) -> str | None:
    """'Mid October 2026' → 'metà ottobre 2026'; forme note tradotte, il resto invariato."""
    if not isinstance(s, str) or not s.strip():
        return s
    t = s.strip()
    if t.lower() in _RETURN_IT:
        return _RETURN_IT[t.lower()]
    m = re.match(r"^(Early|Mid|Late)\s+([A-Za-z]+)\s+(\d{4})$", t)
    if m and m.group(2).lower() in _MONTHS_IT:
        return f"{_RETURN_PART_IT[m.group(1).lower()]} {_MONTHS_IT[m.group(2).lower()]} {m.group(3)}"
    m = re.match(r"^([A-Za-z]+)\s+(\d{4})$", t)
    if m and m.group(1).lower() in _MONTHS_IT:
        return f"{_MONTHS_IT[m.group(1).lower()]} {m.group(2)}"
    return t


def _it2(v: float) -> str:
    """3.5 → '3,50' (virgola decimale italiana). Alias di :func:`fda.site.fmt.dec`."""
    return dec(v, 2)


# Fatti FotMob (`insights`): testi inglesi a template. Si traducono SOLO i pattern
# oggettivi (streak, gol recenti, testa-a-testa, capocannoniere). Qualsiasi altra
# frase — hype («most shots on target»), marketing, o forma sconosciuta — viene
# scartata: sul sito non compare mai un testo non tradotto.
_INSIGHT_EN_LEAK = re.compile(
    r"\b(haven't|have scored|have (won|lost|kept|been|conceded)|clean sheet|"
    r"their last|matches|meetings|attempts|competition|ranked|average)\b",
    re.IGNORECASE,
)

# Sotto questa soglia la media gialli/partita di un arbitro ha un errore standard grande
# (su 6 partite ~0,6): si pubblicano i numeri, mai l'aggettivo (P1.2, docs/19 §2.6).
MIN_REFEREE_MATCHES = 15

# Famiglia «forma recente» dei fatti FotMob: sono **gli stessi template che il sito sa
# ricalcolare** dai propri risultati di campionato (:func:`form_facts`). Restano tradotti
# (``translate_insight``), ma ``match_insights`` non li pubblica più da FotMob: quella è una
# fotografia scattata quando la gara è stata raccolta, e invecchia. Misurato il 2026-10-07 su
# ``insights.parquet``: dei 176 fatti verificabili coi nostri risultati, 79 non tornavano —
# es. «Atalanta ha segnato 4 gol nelle ultime 5» mentre i suoi ultimi 5 risultati ne sommano 3
# (docs/57 §9). Al posto loro si pubblica il numero ricalcolato a ogni build.
_INSIGHT_FORM_RE = re.compile(
    r"have scored \d+ goals in their last \d+ matches"
    r"|haven't scored in their last \d+ matches"
    r"|haven't lost in \d+ matches"
    r"|haven't won a match in \d+ attempts"
    r"|have lost their last \d+ matches"
    r"|have won their last \d+ matches"
    r"|haven't kept a clean sheet in \d+ matches", re.IGNORECASE)

#: Record di stagione che il sito sa **verificare** sui propri risultati (porta inviolata):
#: pubblicato solo se il numero regge al ricalcolo, così una fotografia vecchia non resta
#: in pagina. Gli altri record (rigori, capocannoniere) restano FotMob e la card lo dichiara.
_INSIGHT_RECORD_CS_RE = re.compile(
    r"have kept the most clean sheets in the competition \((\d+)\)", re.IGNORECASE)

#: Finestra dei fatti di forma ricalcolati: «ultime N partite» = al più 5, e sotto 3 gare
#: giocate non si pubblica niente (una «striscia» di due partite è rumore, non forma).
FORM_FACTS_N = 5
FORM_FACTS_MIN = 3


def form_facts(giocate: list[tuple[int, int]]) -> list[dict[str, Any]]:
    """Fatti di forma recente dai **nostri** risultati di campionato, in italiano.

    ``giocate`` = ``[(gol fatti, gol subiti), ...]`` in ordine cronologico, al più
    :data:`FORM_FACTS_N` partite; sotto :data:`FORM_FACTS_MIN` gare non si pubblica nulla.
    Le chiavi sono quelle di :func:`translate_insight` (``text``/``kind``/``priority``),
    così selezione e ordinamento della card non cambiano; le priorità sono le stesse dei
    template FotMob della famiglia, per non spostare il mix dei «Fatti rilevanti».
    """
    gare = [(int(gf), int(ga)) for gf, ga in giocate]
    if len(gare) < FORM_FACTS_MIN:
        return []
    k = len(gare)
    out: list[dict[str, Any]] = [
        {"text": f"ha segnato {sum(gf for gf, _ in gare)} gol nelle ultime {k} partite",
         "kind": "goals", "priority": 80}]
    # «non tiene la porta inviolata da K» = le ultime K gare con almeno un gol subito: è la
    # striscia dei gol SUBITI, non quella delle porte inviolate (rovesciata nella prima stesura).
    senza_inviolata = _striscia(gare, lambda gf, ga: ga > 0)
    if senza_inviolata >= 2:
        out.append({"text": f"non tiene la porta inviolata da {_n_partite(senza_inviolata)}",
                    "kind": "clean_sheet", "priority": 70})
    senza_gol = _striscia(gare, lambda gf, ga: gf == 0)
    if senza_gol >= 2:
        out.append({"text": f"non segna da {_n_partite(senza_gol)}", "kind": "goals", "priority": 82})
    imbattuta = _striscia(gare, lambda gf, ga: gf >= ga)
    if imbattuta >= 2:
        out.append({"text": f"imbattuta da {_n_partite(imbattuta)}", "kind": "streak", "priority": 90})
    senza_vittorie = _striscia(gare, lambda gf, ga: gf <= ga)
    if senza_vittorie >= 2:
        out.append({"text": f"non vince da {_n_partite(senza_vittorie)}", "kind": "streak", "priority": 88})
    vinte = _striscia(gare, lambda gf, ga: gf > ga)
    if vinte >= 2:
        out.append({"text": f"ha vinto le ultime {_n_partite(vinte)}", "kind": "streak", "priority": 91})
    perse = _striscia(gare, lambda gf, ga: gf < ga)
    if perse >= 2:
        out.append({"text": f"ha perso le ultime {_n_partite(perse)}", "kind": "streak", "priority": 89})
    return out


def _striscia(gare: list[tuple[int, int]], ok: Callable[[int, int], bool]) -> int:
    """Lunghezza della striscia finale in cui ``ok(gf, ga)`` è vera (0 se l'ultima gara non lo è)."""
    n = 0
    for gf, ga in reversed(gare):
        if not ok(gf, ga):
            break
        n += 1
    return n


def _n_partite(n: int) -> str:
    return "1 partita" if n == 1 else f"{n} partite"


def _n_incontri(n: int) -> str:
    return "1 incontro" if n == 1 else f"{n} incontri"


def _n_confronti(n: int) -> str:
    return "1 confronto" if n == 1 else f"{n} confronti"


def translate_insight(text: str) -> dict[str, Any] | None:
    """Traduce un fatto FotMob. ``None`` = non mostrare (niente inglese a schermo).

    Il testo restituito è il predicato (minuscolo): il template antepone la squadra.
    """
    if not isinstance(text, str):
        return None
    t = text.strip()
    if not t:
        return None

    m = re.fullmatch(r"Have scored (\d+) goals in their last (\d+) matches", t)
    if m:
        n, k = int(m.group(1)), int(m.group(2))
        if k == 1:
            body = f"ha segnato {n} gol nell'ultima partita"
        else:
            body = f"ha segnato {n} gol nelle ultime {k} partite"
        return {"text": body, "kind": "goals", "priority": 80}

    m = re.fullmatch(r"Haven't scored in their last (\d+) matches", t)
    if m:
        n = int(m.group(1))
        return {"text": f"non segna da {_n_partite(n)}", "kind": "goals", "priority": 82}

    m = re.fullmatch(r"Haven't lost in (\d+) matches", t)
    if m:
        n = int(m.group(1))
        return {"text": f"imbattuta da {_n_partite(n)}", "kind": "streak", "priority": 90}

    m = re.fullmatch(r"Haven't won a match in (\d+) attempts", t)
    if m:
        n = int(m.group(1))
        return {"text": f"non vince da {_n_partite(n)}", "kind": "streak", "priority": 88}

    m = re.fullmatch(r"Have lost their last (\d+) matches", t)
    if m:
        n = int(m.group(1))
        if n == 1:
            body = "ha perso l'ultima partita"
        else:
            body = f"ha perso le ultime {n} partite"
        return {"text": body, "kind": "streak", "priority": 89}

    m = re.fullmatch(r"Have won their last (\d+) matches", t)
    if m:
        n = int(m.group(1))
        if n == 1:
            body = "ha vinto l'ultima partita"
        else:
            body = f"ha vinto le ultime {n} partite"
        return {"text": body, "kind": "streak", "priority": 91}

    m = re.fullmatch(r"Haven't kept a clean sheet in (\d+) matches", t)
    if m:
        n = int(m.group(1))
        return {"text": f"non tiene la porta inviolata da {_n_partite(n)}",
                "kind": "clean_sheet", "priority": 70}

    m = re.fullmatch(
        r"(.+) haven't lost to (.+) in their last (\d+) meetings \((\d+)W, (\d+)D\)\.", t)
    if m:
        opp, n, w, d = m.group(2), int(m.group(3)), int(m.group(4)), int(m.group(5))
        return {"text": f"non perde contro {opp} da {_n_incontri(n)} ({w}V, {d}N)",
                "kind": "h2h", "priority": 100}

    m = re.fullmatch(r"(.+) have won the previous (\d+) matches against (.+)\.", t)
    if m:
        n, opp = int(m.group(2)), m.group(3)
        if n == 1:
            body = f"ha vinto la precedente partita contro {opp}"
        else:
            body = f"ha vinto le precedenti {n} partite contro {opp}"
        return {"text": body, "kind": "h2h", "priority": 98}

    m = re.fullmatch(
        r"(.+) and (.+) have not drawn any of their last (\d+) matches against each other\.", t)
    if m:
        n = int(m.group(3))
        return {"text": f"nessun pareggio negli ultimi {_n_confronti(n)} diretti",
                "kind": "h2h", "priority": 92}

    m = re.fullmatch(
        r"(.+) and (.+) have drawn their last (\d+) matches against each other\.", t)
    if m:
        n = int(m.group(3))
        if n == 1:
            body = "ha pareggiato l'ultimo confronto diretto"
        else:
            body = f"ha pareggiato gli ultimi {n} confronti diretti"
        return {"text": body, "kind": "h2h", "priority": 93}

    m = re.fullmatch(r"(.+) is the competition's top scorer \((\d+)\)", t)
    if m:
        name, n = m.group(1).strip(), int(m.group(2))
        if not name:
            return None
        return {"text": f"{name} è il capocannoniere del campionato ({n} gol)",
                "kind": "scorer", "priority": 55}

    # Template oggettivi recuperati (P1.4, docs/19 §2.5): i 5 più frequenti fra gli scarti
    # (685 fatti scartati su 2.014, 34%) — tutti dati, nessun giudizio/hype.
    m = re.fullmatch(r"Have kept the most clean sheets in the competition \((\d+)\)", t)
    if m:
        n = int(m.group(1))
        return {"text": f"ha il maggior numero di porte inviolate del campionato ({n})",
                "kind": "clean_sheet", "priority": 74}

    m = re.fullmatch(r"Have conceded the most penalties this season \((\d+)\)", t)
    if m:
        n = int(m.group(1))
        return {"text": f"ha concesso più rigori in questa stagione ({n})",
                "kind": "penalty", "priority": 72}

    m = re.fullmatch(r"Have been awarded the most penalties this season \((\d+)\)", t)
    if m:
        n = int(m.group(1))
        return {"text": f"ha ottenuto più rigori in questa stagione ({n})",
                "kind": "penalty", "priority": 72}

    m = re.fullmatch(r"Average (\d+(?:\.\d+)?) goals per match", t)
    if m:
        v = f"{float(m.group(1)):.1f}".replace(".", ",")   # FotMob pubblica 1 decimale
        return {"text": f"media {v} gol a partita", "kind": "goals", "priority": 50}

    m = re.fullmatch(r"Ranked (\d+) at home this season", t)
    if m:
        n = int(m.group(1))
        return {"text": f"{n}° in classifica nelle gare interne", "kind": "rank", "priority": 48}

    m = re.fullmatch(r"Ranked (\d+) away from home this season", t)
    if m:
        n = int(m.group(1))
        return {"text": f"{n}° in classifica nelle gare in trasferta", "kind": "rank", "priority": 48}

    insight_dropped(t)
    return None


# Osservabilità degli scarti (P1.4, docs/19 §2.5): il 34% dei fatti FotMob veniva scartato
# in silenzio. Il conteggio per forma canonica (numeri → «N») distingue un template nuovo
# (centinaia di occorrenze identiche) dal caso singolo; il build lo pubblica in stato.html.
INSIGHT_DROP_LOG: dict[str, int] = {}
#: Contatori del build. ``forma_ricalcolata`` e ``record_rifiutati`` dicono quanti fatti FotMob
#: NON sono stati pubblicati perché li ricalcoliamo noi (``_INSIGHT_FORM_RE``) o perché non
#: reggevano al ricalcolo (docs/57 §9): sono l'osservabilità della scelta, non scarti.
INSIGHT_SEEN: dict[str, int] = {"tradotti": 0, "scartati": 0,
                                "forma_ricalcolata": 0, "record_rifiutati": 0}


def insight_dropped(text: str) -> None:
    """Registra un fatto non tradotto, per forma canonica. Mai in pagina come testo inglese."""
    key = re.sub(r"\d+", "N", str(text))[:80]
    INSIGHT_DROP_LOG[key] = INSIGHT_DROP_LOG.get(key, 0) + 1


def insight_drop_stats() -> dict[str, Any] | None:
    """Riepilogo per stato.html: fatti visti dal build, tradotti, scartati, forma top.

    Senza scarti ``top_shape`` è ``\"\"`` (mai ``None``): il template lo stampa verbatim e
    un ``None`` arriverebbe a schermo come residuo — il gate di verify_site lo segnala
    (run daily 2026-09-20: ``stato.html: residuo 'None'`` con zero scarti nel build).
    """
    tot_seen = INSIGHT_SEEN["tradotti"] + INSIGHT_SEEN["scartati"]
    if not tot_seen and not INSIGHT_DROP_LOG:
        return None
    top_key, top_n = (max(INSIGHT_DROP_LOG.items(), key=lambda kv: kv[1])
                      if INSIGHT_DROP_LOG else ("", 0))
    # elenco completo delle forme non tradotte (le più frequenti): è il report da cui si
    # decide quali traduzioni aggiungere, non solo la forma in cima
    top_shapes = [{"shape": k, "n": n} for k, n in
                  sorted(INSIGHT_DROP_LOG.items(), key=lambda kv: (-kv[1], kv[0]))[:15]]
    return {"tradotti": INSIGHT_SEEN["tradotti"], "scartati": INSIGHT_SEEN["scartati"],
            "forma_ricalcolata": INSIGHT_SEEN["forma_ricalcolata"],
            "record_rifiutati": INSIGHT_SEEN["record_rifiutati"],
            "n_shapes": len(INSIGHT_DROP_LOG), "top_shape": top_key, "top_n": top_n,
            "top_shapes": top_shapes}


def allineamento_fonti(store: Any) -> dict[str, int]:
    """Quanto concordano calendario e dettaglio gare su «gara giocata, con xG» (issue #99).

    Il campione pubblicato dalla card «Le due squadre» è l'**intersezione** fra le due
    fonti: gare finite nel calendario (``fixtures``) con xG completo di entrambe in
    ``match_info`` (invariante [44], ``docs/64`` §7). Questa funzione misura le due
    code, cioè quello che resta fuori e il motivo:

    * ``info_avanti`` — ``match_info`` ha la gara finita con xG completo, il calendario
      non la dà ancora finita. È il caso reale del daily ``38005701599`` (issue #99:
      cache HTTP incoerente fra le fasi del collect). Prima del fix gonfiava il
      campione — 8 gare pubblicate contro 7 verificabili — e fermava il gate; dopo il
      fix la gara resta fuori, quindi per un run il campione è **corto** di una gara.
    * ``senza_xg`` — il calendario dice «finita» ma l'xG non c'è: la gara è giocata e
      non entra comunque nel campione.

    I conti finiscono su ``stato.html`` perché dopo il fix nessuno di questi casi
    ferma più il daily: senza misura, uno scostamento che nessuno vede non è un dato,
    è un'ipotesi.
    """
    vuoto = {"finite_cal": 0, "in_campione": 0, "senza_xg": 0, "info_avanti": 0}
    try:
        fx = store.read("fixtures")
        mi = store.read("match_info")
    except Exception:                                    # store assente o non leggibile
        return vuoto
    if fx is None or mi is None or fx.empty or mi.empty:
        return vuoto
    if "match_id" not in fx.columns or "match_id" not in mi.columns:
        return vuoto
    fx = fx.dropna(subset=["match_id"]).drop_duplicates("match_id")
    mi = mi.dropna(subset=["match_id"]).drop_duplicates("match_id")

    def _ids(df: Any, mask: Any) -> set[int]:
        try:
            return set(df.loc[mask, "match_id"].astype(int))
        except Exception:
            return set()

    cal = _ids(fx, fx.status == "finished") if "status" in fx.columns else set()
    if {"home_xg", "away_xg"} <= set(mi.columns):
        xg = _ids(mi, mi.home_xg.notna() & mi.away_xg.notna())
    else:
        xg = set()
    return {"finite_cal": len(cal), "in_campione": len(cal & xg),
            "senza_xg": len(cal - xg), "info_avanti": len(xg - cal)}


def reset_insight_stats() -> None:
    """Azzera i contatori (per i test e per build multipli nello stesso processo)."""
    INSIGHT_DROP_LOG.clear()
    for chiave in INSIGHT_SEEN:
        INSIGHT_SEEN[chiave] = 0


def select_insights(rows: list[dict[str, Any]], n: int = 3) -> list[dict[str, Any]]:
    """Sceglie al più ``n`` fatti: priorità alta, al più uno per (kind, squadra)."""
    ranked = sorted(rows, key=lambda r: (-int(r["priority"]), r["team"], r["text"]))
    picked: list[dict[str, Any]] = []
    seen: set[tuple[str, int]] = set()
    for r in ranked:
        key = (str(r["kind"]), int(r["team_id"]))
        if key in seen:
            continue
        seen.add(key)
        picked.append(r)
        if len(picked) >= n:
            break
    return picked


def _signed_int(v: Any) -> str:
    """+6 / -3 / 0 (differenza reti con segno)."""
    try:
        d = int(v)
    except (TypeError, ValueError):
        return "—"
    return f"+{d}" if d > 0 else str(d)


def prediction_meta(pred: dict[str, Any] | None, home_name: str | None = None,
                    away_name: str | None = None) -> dict[str, Any] | None:
    """Riassunto leggibile della previsione, senza trasformare una probabilità in un pronostico.

    La scheda pubblica tre cose verificabili: esito più probabile, margine sul secondo esito
    e concordanza (o divergenza) fra Dixon-Coles ed Elo. Il margine non viene chiamato
    «confidenza»: una probabilità del 57% resta un evento incerto. ``None`` viene restituito
    se il vettore 1X2 non è completo, così il template non stampa valori inventati.
    """
    if not pred:
        return None

    def _prob(key: str) -> float | None:
        try:
            value = float(pred.get(key))
        except (TypeError, ValueError):
            return None
        return None if pd.isna(value) else value

    names = {"1": home_name or "Casa", "X": "Pareggio", "2": away_name or "Trasferta"}
    values = {key: _prob(f"p_{suffix}") for key, suffix in (("1", "home"), ("X", "draw"), ("2", "away"))}
    if any(v is None for v in values.values()):
        return None
    ordered = sorted(values.items(), key=lambda item: (-float(item[1]), ("1", "X", "2").index(item[0])))
    top_key, top_probability = ordered[0]
    second_probability = float(ordered[1][1])

    elo_keys = (("1", "elo_p_home"), ("X", "elo_p_draw"), ("2", "elo_p_away"))
    elo_values = {key: _prob(field) for key, field in elo_keys}
    has_elo = all(v is not None for v in elo_values.values())
    elo_top = None
    elo_gap_pp = None
    if has_elo:
        elo_ordered = sorted(elo_values.items(), key=lambda item: (-float(item[1]), ("1", "X", "2").index(item[0])))
        elo_top = elo_ordered[0][0]
        elo_gap_pp = round(max(abs(float(values[k]) - float(elo_values[k])) for k in values) * 100, 1)

    second_key, _second_prob = ordered[1]
    # probabilità DC ed Elo per tooltip dettagliato
    dc_keys = (("1", "dc_p_home"), ("X", "dc_p_draw"), ("2", "dc_p_away"))
    dc_values = {k: _prob(f) for k, f in dc_keys}
    has_dc = all(v is not None for v in dc_values.values())
    dc_top = None
    dc_top_prob = None
    if has_dc:
        dc_ordered = sorted(dc_values.items(), key=lambda item: (-float(item[1]), ("1", "X", "2").index(item[0])))
        dc_top, dc_top_prob = dc_ordered[0][0], float(dc_ordered[0][1])
    elo_top_prob = None
    if has_elo and elo_top:
        elo_top_prob = float(elo_values[elo_top])
    # distanza DC–Elo **sul preferito pubblicato**, fra i due modelli (non fra blend ed Elo):
    # è il numero che rende leggibile «quanto sono d'accordo i due motori» (docs/20 §7)
    elo_gap_top_pp = None
    if has_dc and has_elo:
        elo_gap_top_pp = round(abs(float(dc_values[top_key]) - float(elo_values[top_key])) * 100, 1)

    def _comma(x: float | None, nd: int = 1) -> str:
        return "" if x is None else f"{float(x):.{nd}f}".replace(".", ",")

    # Segnale di (dis)accordo con i due soggetti espliciti e le percentuali ricalcolabili
    # dai vettori salvati: mai uno «scarto» senza dire fra chi (docs/20 §7)
    if has_dc and has_elo and dc_top is not None and elo_top is not None:
        if dc_top == elo_top:
            signal_label = (f"DC ed Elo sullo stesso preferito ({names[dc_top]}): "
                            f"DC {_comma(float(dc_values[dc_top]) * 100)}% · "
                            f"Elo {_comma(float(elo_values[elo_top]) * 100)}% · "
                            f"distanza {_comma(elo_gap_top_pp)} punti percentuali")
            signal_tone = "agree"
        else:
            signal_label = (f"Preferiti diversi: DC {names[dc_top]} "
                            f"{_comma(float(dc_values[dc_top]) * 100)}% · "
                            f"Elo {names[elo_top]} {_comma(float(elo_values[elo_top]) * 100)}%")
            signal_tone = "split"
    elif has_elo and top_key != elo_top:
        signal_label = "DC ed Elo divergono"
        signal_tone = "split"
    elif has_elo:
        signal_label = "Stesso preferito per DC ed Elo"
        signal_tone = "agree"
    elif has_dc:
        signal_label = "Solo modello sui gol"
        signal_tone = "single"
    else:
        signal_label = "Segnale unico"
        signal_tone = "single"

    # percentuali intere coerenti (resto massimo, somma 100): il margine pubblicato è la
    # differenza fra le percentuali STAMPATE, così il lettore può rifare il conto (docs/20 §5)
    pct = pct_triple((float(values["1"]), float(values["X"]), float(values["2"])))
    idx = {"1": 0, "X": 1, "2": 2}

    return {
        "top_key": top_key,
        "top_name": names[top_key],
        "top_probability": float(top_probability),
        "pct": pct,
        "top_pct": pct[idx[top_key]],
        "second_key": second_key,
        "second_name": names[second_key],
        "second_probability": float(second_probability),
        "second_pct": pct[idx[second_key]],
        "margin_pp": pct[idx[top_key]] - pct[idx[second_key]],
        "signal_label": signal_label,
        "signal_tone": signal_tone,
        "elo_top": elo_top,
        "elo_top_name": names[elo_top] if elo_top else None,
        "elo_top_prob": elo_top_prob,
        "dc_top": dc_top,
        "dc_top_name": names[dc_top] if dc_top else None,
        "dc_top_prob": dc_top_prob,
        "elo_gap_pp": elo_gap_pp,
        "elo_gap_top_pp": elo_gap_top_pp,
        "has_dc": has_dc,
        "has_elo": has_elo,
    }


#: Parole tutte maiuscole che non sono nomi propri. I titoli di agenzia («UFFICIALE –
#: BOLOGNA, ESONERATO TEDESCO…») sono scritti in maiuscolo e senza questa lista i soggetti
#: diventavano «esonerato» o «allenatore», quindi il dedup non riconosceva lo stesso fatto
#: raccontato due volte (misurato il 2026-09-17 sulla colonna del Bologna: due titoli
#: sull'esonero di Tedesco pubblicati insieme).
_MAIUSCOLE_NON_NOMI = frozenset({
    "ufficiale", "ufficialmente", "ufficializzata", "esonero", "esonerato", "esonerati",
    "allenatore", "panchina", "calcio", "calciomercato", "mercato", "nuovo", "nuova",
    "scelto", "ultimora", "ultime", "live", "video", "foto", "pagelle", "probabili",
    "formazioni", "convocati", "infortunio", "squalifica", "rifiuta", "accordo",
    "contratto", "presidente", "società", "squadra", "partita", "gara", "campionato",
})


def news_subjects(title: str, club_tokens: set[str] | None = None) -> set[str]:
    """Nomi propri di un titolo (persone, città, enti) esclusi i nomi dei club.

    Serve al bollettino stampa per non pubblicare due volte la stessa notizia: due titoli
    della stessa categoria che citano lo stesso nome proprio (Calhanoglu, Idzes, Tedesco)
    raccontano lo stesso fatto. Il nome del club non conta — compare in qualunque titolo.
    Un titolo scritto **tutto in maiuscolo** (agenzie, siti locali) non ha iniziali
    minuscole: lì i nomi si prendono dalle parole maiuscole, tolte quelle di servizio
    (``_MAIUSCOLE_NON_NOMI``).
    """
    drop = club_tokens or set()
    testo = title or ""
    nomi = re.findall(r"\b[A-ZÀ-Ý][a-zà-ÿ']{3,}\b", testo)
    if len(re.findall(r"[a-zà-ÿ]", testo)) < 4:
        nomi += [w for w in re.findall(r"\b[A-ZÀ-Ý][A-ZÀ-Ý']{3,}\b", testo)
                 if soft_key(w) not in _MAIUSCOLE_NON_NOMI]
    out: set[str] = set()
    for w in nomi:
        k = soft_key(w)
        if len(k) >= 4 and k not in drop:
            out.add(k)
    return out


# Mappa storicamente verificata dei club allenati in precedenza dai tecnici attivi nelle 7 leghe:
# serve a rilevare gli «Ex di turno», un fatto di contorno cruciale nella vita del club.
COACH_FORMER_CLUBS: dict[str, set[str]] = {
    "Gian Piero Gasperini": {"inter", "genoa", "palermo", "crotone"},
    "Massimiliano Allegri": {"milan", "juventus", "cagliari", "sassuolo"},
    "Antonio Conte": {"juventus", "inter", "chelsea", "tottenham", "atalanta", "bari", "siena"},
    "Luciano Spalletti": {"roma", "inter", "napoli", "udinese", "empoli", "sampdoria"},
    "Maurizio Sarri": {"napoli", "juventus", "chelsea", "lazio", "empoli"},
    "Daniele De Rossi": {"roma", "spal"},
    "Raffaele Palladino": {"monza"},
    "Stefano Pioli": {"milan", "fiorentina", "inter", "lazio", "bologna", "chievo", "parma"},
    "Paulo Fonseca": {"roma", "milan", "lille", "porto", "braga"},
    "José Mourinho": {"inter", "roma", "real madrid", "chelsea", "tottenham", "manchester united", "porto"},
    "Manuel Pellegrini": {"real madrid", "villarreal", "malaga", "manchester city", "west ham"},
    "José Bordalás": {"valencia", "alaves", "elche"},
    "Marcelino": {"villarreal", "valencia", "athletic club", "sevilla", "marseille"},
    "Pep Guardiola": {"barcelona", "bayern munchen"},
    "Luis Enrique": {"roma", "barcelona", "celta vigo"},
    "Carlo Ancelotti": {"milan", "real madrid", "chelsea", "paris saint germain", "bayern munchen", "juventus", "napoli", "everton", "parma"},
    "Marco Rose": {"borussia dortmund", "borussia monchengladbach", "rb leipzig"},
    "Niko Kovac": {"eintracht frankfurt", "bayern munchen", "monaco", "vfl wolfsburg"},
    "Graham Potter": {"brighton and hove albion", "chelsea"},
    "Enzo Maresca": {"leicester city", "parma"},
    "Michael Carrick": {"manchester united"},
    "Thomas Frank": {"brentford"},
    "Ruben Amorim": {"sporting cp", "braga", "casa pia"},
    "Sérgio Conceição": {"porto", "nantes", "braga", "vitoria sc"},
    "Roger Schmidt": {"benfica", "bayer leverkusen", "psv eindhoven"},
    "Peter Bosz": {"ajax", "borussia dortmund", "bayer leverkusen", "lyon", "psv eindhoven"},
    "Francesco Farioli": {"nice", "ajax"},
    "Roberto De Zerbi": {"brighton and hove albion", "sassuolo"},
    "Igor Tudor": {"lazio", "marseille", "hellas verona", "udinese"},
    "Alberto Gilardino": {"genoa"},
    "Claudio Ranieri": {"roma", "cagliari", "juventus", "inter", "leicester city", "chelsea", "monaco", "valencia", "atletico madrid", "fiorentina", "napoli", "sampdoria"},
    "Ivan Juric": {"torino", "hellas verona", "genoa", "crotone"},
    "Thiago Motta": {"bologna", "spezia", "genoa"},
    "Vincenzo Italiano": {"fiorentina", "spezia", "trapani"},
    "Paolo Vanoli": {"torino", "venezia"},
    "Marco Baroni": {"lazio", "hellas verona", "lecce", "frosinone"},
    "Davide Nicola": {"cagliari", "empoli", "salernitana", "torino", "genoa", "udinese", "crotone"},
    "Roberto D'Aversa": {"empoli", "lecce", "sampdoria", "parma"},
    "Fabio Pecchia": {"parma", "cremonese", "hellas verona"},
    "Patrick Vieira": {"genoa", "crystal palace", "nice", "strasbourg"},
}


#: Entro quante ore due righe con la stessa chiave (squadra, direzione, giocatore,
#: controparte) sono lo **stesso** movimento. Misurato il 2026-10-07 su
#: ``transfers.parquet`` (11.624 righe, ``scripts/audit_mercato.py``): fra due righe della
#: stessa chiave la distanza è ≤3 ore (2.781 coppie sotto l'ora e 4.322 fra 1 e 3 ore — la
#: fonte ripubblica lo stesso fatto con l'ora locale al posto dell'UTC) oppure ≥2 giorni
#: (una ri-pubblicazione vera), e **nessuna coppia** cade fra 3 ore e 2 giorni. La soglia
#: sta nel vuoto misurato fra i due gruppi, non è una scelta di comodo.
TRANSFER_DEDUP_HOURS = 3


def parse_moments(values: Any) -> pd.Series:
    """Timestamp UTC da una colonna di date della fonte, con i due formati che convivono.

    Misurato il 2026-10-07 su ``transfers.parquet``: **4.252 righe su 11.624 (36,6%)** hanno
    la data senza il suffisso ``Z`` (l'ora locale della fonte) e ``pd.to_datetime(...,
    utc=True)`` le azzera in silenzio quando nella stessa colonna convivono i due formati
    (con pandas ≥3 serve ``format="mixed"``). L'effetto sulla card era doppio: **134
    movimenti** non comparivano affatto in pagina, e le righe leggibili erano la sola metà
    «con la Z», che è la ragione per cui gli stessi movimenti risultavano pubblicati più
    volte con orari diversi.
    """
    if values is None:
        return pd.Series(dtype="datetime64[ns, UTC]")
    s = values if isinstance(values, pd.Series) else pd.Series(values)
    return pd.to_datetime(s, utc=True, errors="coerce", format="mixed")


def dedup_transfers(df: pd.DataFrame, hours: int = TRANSFER_DEDUP_HOURS) -> pd.DataFrame:
    """Una riga per movimento: la stessa mossa ripubblicata dalla fonte vale una volta sola.

    La chiave è ``(team_id, direction, soft_key(player_name), soft_key(counterpart))`` — nome
    e controparte senza accenti né punteggiatura — e due righe della stessa chiave a meno di
    :data:`TRANSFER_DEDUP_HOURS` ore sono lo stesso annuncio: si tiene quella con l'importo
    pubblicato (a parità, la più recente), perché è la riga più informativa. Righe a più di
    ``hours`` ore di distanza restano movimenti distinti: sono le ri-pubblicazioni vere.

    Perché non basta la chiave dell'upsert (``store.TABLE_KEYS``): la fonte ripubblica lo
    stesso movimento con l'ora **locale** invece che UTC (1-2 ore di scarto) e con i
    diacritici del nome diversi (``Aleksić``/``Aleksic``), quindi le due righe non collidono
    mai. Misurato il 2026-10-07 sulle 66 schede in finestra: il totale pubblicato era
    gonfiato di circa il doppio e 128 sotto-card su 132 mostravano una riga ripetuta.
    """
    if df.empty:
        return df
    d = df.copy()
    d["_dt"] = parse_moments(d.get("date"))
    d = d[d._dt.notna()]
    if d.empty:
        return d
    for colonna in ("player_name", "counterpart"):
        d[f"_k_{colonna}"] = d[colonna].map(lambda v: soft_key(str(v or "")))
    chiave = ["team_id", "direction", "_k_player_name", "_k_counterpart"]
    tenute: list[pd.DataFrame] = []
    for _, gruppo in d.groupby(chiave, dropna=False, sort=False):
        resto = gruppo.sort_values("_dt")
        while not resto.empty:
            primo = resto._dt.iloc[0]
            vicino = resto[(resto._dt - primo) <= pd.Timedelta(hours=hours)]
            resto = resto[(resto._dt - primo) > pd.Timedelta(hours=hours)]
            if "fee_text" in vicino.columns:
                con_importo = vicino[vicino.fee_text.notna()]
                if not con_importo.empty:
                    vicino = con_importo
            scelta = vicino
            tenute.append(scelta.sort_values("_dt").tail(1))
    return pd.concat(tenute).sort_values("_dt") if tenute else d.iloc[0:0]


def fattori_soglie_testo() -> str:
    """Le soglie dei «Fattori che spostano la partita» in una frase, dalle costanti ``FACTOR_*``.

    Scritta una volta sola, stampata in pagina (riga introduttiva della card) e confrontata con
    la pagina dall'invariante [41] di ``scripts/verify_site.py``: così il testo della scheda non
    può raccontare soglie diverse da quelle che accendono le righe — lo stesso errore che aveva
    prodotto la card meteo (`docs/55` §4.3, `docs/57` §1-2).
    """
    m = MatchAnalysis
    return (f"valore dei titolari ≥{_f(m.FACTOR_MARKET_RATIO, 2).rstrip('0').rstrip(',')}×"
            f" (o ≤{_f(1 / m.FACTOR_MARKET_RATIO, 2)}×), "
            f"indisponibili ≥{m.FACTOR_ABSENCE_MIN} assenti o 1 titolare abituale o "
            f"{_f(m.FACTOR_ABSENCE_LOST).rstrip('0').rstrip(',')} xG+xA/90 persi, "
            f"riposo ≤{m.FACTOR_REST_SHORT} giorni, pressing (PPDA) ≤"
            f"{_f(m.FACTOR_PRESS_RATIO, 2)}× (o ≥{_f(1 / m.FACTOR_PRESS_RATIO, 2)}×), "
            f"rendimento per sede ≥{_f(m.FACTOR_VENUE_DELTA)} pt/gara su ≥{m.FACTOR_VENUE_MIN} gare "
            f"per sede, disciplina Δ ≥{_f(m.FACTOR_CARDS_DELTA, 1)} gialli/gara su "
            f"≥{m.FACTOR_CARDS_MIN} gare o arbitro oltre ±{m.FACTOR_REF_DEV * 100:.0f}% dalla media "
            f"di lega su ≥{m.FACTOR_REF_MIN} gare")


def _wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """Intervallo di Wilson al 95% per una proporzione ``k/n`` (affidabile anche con n piccolo)."""
    if n <= 0:
        return (0.0, 0.0)
    p = k / n
    den = 1 + z * z / n
    centro = (p + z * z / (2 * n)) / den
    semi = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return (max(0.0, centro - semi), min(1.0, centro + semi))


class MatchAnalysis:
    def __init__(self, store: Store) -> None:
        self.store = store
        # token dei nomi di club, calcolati una volta sola (servono al bollettino per non
        # scambiare il nome di una squadra per il soggetto di una notizia)
        self._club_tokens: set[str] | None = None
        self.fixtures = store.read("fixtures")
        self.info = store.read("match_info")
        self.lineup = store.read("lineup")
        self.team_stats = store.read("team_stats")
        self.player_stats = store.read("player_stats")
        self.shots = store.read("shots")
        self.events = store.read("events")
        self.preds = store.read("predictions")
        self.us_team = store.read("understat_team_matches")
        self.fm_standings = store.read("fotmob_standings")
        self.standings = store.read("espn_standings")
        self.momentum_df = store.read("momentum")
        self.h2h_df = store.read("h2h")
        self.insights_df = store.read("insights")
        self.weather_forecast = store.read("weather_forecast")
        self.backtest = store.read("backtest")
        self.season_sim = store.read("season_sim")
        self.season_sim_cond = store.read("season_sim_cond")  # probabilità condizionate per gara (punto 9)
        self.cup_fixtures = store.read("cup_fixtures")
        self.news_df = store.read("news")
        # Edizioni locali dichiarate per lega (`config/leagues.yaml`, docs/106): la card
        # «stampa in lingua originale» esiste solo dove la lega le dichiara.
        self.news_edizioni = {int(lg.fotmob_id): dict(lg.news or {}) for lg in leagues()}
        self.transfers = store.read("transfers")
        # specchio dei risultati (3 stagioni, 7 leghe): serve allo split di sede della card
        # «Fattori» (`venue_form`), che sulla sola stagione in corso avrebbe 2-3 gare per sede
        self.history = store.read("history")
        # storico delle distinte (`scripts/backfill_fotmob.py`, `docs/80`): tabella assente =
        # comportamento identico a prima. Serve **solo** agli incroci in panchina, che senza le
        # stagioni precedenti non hanno nulla da dire (`audit_panchina`: 164 assenti su 164).
        self.storico = store.read("match_storico")
        # indici unificati stagione + storico, calcolati una volta: match_id → data d'inizio e
        # gare finite con squadre e gol. Le altre card continuano a leggere `self.fixtures`.
        self.ko_unito = self._indice_ko_unito()
        self.risultati_uniti = self._risultati_uniti()
        self._pools_cache: dict[tuple[int | None, int | None], dict[str, Pool]] | None = None
        self._hist_venue_df: pd.DataFrame | None = None

    def effective_fixtures(self, fixtures: pd.DataFrame, now: Any | None = None) -> pd.DataFrame:
        """Vista delle fixture con stato e punteggio riconciliati a ``match_info``.

        Le righe originali nello store restano intatte. La stessa funzione di riconciliazione
        viene usata da ``build()`` per le schede: una lista non deve pubblicare una fotografia
        diversa dalla pagina partita collegata.
        """
        out = fixtures.copy()
        required = {"match_id", "status", "home_goals", "away_goals"}
        if out.empty or not required.issubset(out.columns):
            return out
        out["status"] = out["status"].astype(object)
        info_by_id: dict[int, dict[str, Any]] = {}
        if not self.info.empty and "match_id" in self.info.columns:
            for row in self.info.itertuples(index=False):
                match_id = getattr(row, "match_id", None)
                try:
                    if match_id is not None and not pd.isna(match_id):
                        info_by_id.setdefault(int(match_id), row._asdict())
                except (TypeError, ValueError):
                    continue
        for index, row in out.iterrows():
            state = effective_match_state(
                row.to_dict(), info_by_id.get(int(row["match_id"])), now=now
            )
            out.at[index, "status"] = state["status"]
            out.at[index, "home_goals"] = state["home_goals"]
            out.at[index, "away_goals"] = state["away_goals"]
        return out

    # ---- quando arriva il primo gol (ritmo a due tempi calibrato sullo storico) -------------
    def first_goal_clock(self, prediction: dict[str, Any] | None) -> dict[str, Any] | None:
        """Minuti attesi del primo gol, da un ritmo a due tempi MISURATO, non da Poisson puro.

        Il Poisson a tasso costante sbaglia sistematicamente: i gol osservati arrivano più
        tardi (sullo storico di stagione solo il 42,8% cade nel 1° tempo). Qui il tasso è
        r1 = s·λ/45 nel 1° tempo e r2 = (1-s)·λ/45 nel 2°, con s = quota dei gol di 1°
        tempo misurata su events.parquet a ogni build (regola: minuto ≤ 45 vale 1° tempo,
        i 45+x' recupero del 1°). I quartili arrivano in forma chiusa da
        S(t) = e^{-r1 t} (t≤45) e S(t) = e^{-r1·45}e^{-r2 (t-45)} dopo; il verificatore
        ricalcola numeri pubblici dalla stessa formula e dagli stessi eventi, e la card
        dichiara i conteggi (gol, partite) con cui s è stata misurata. Minuti oltre il 90°
        non esistono: un quartile oltre il fischio finale diventa «dopo il 90'», mai un
        numero inventato.
        """
        lam = self._lambdas(prediction)
        if lam is None or self.events.empty or "type" not in self.events.columns:
            return None
        g = self.events[self.events.type == "Goal"]
        if len(g) < 60 or not g.minute.notna().all():
            return None
        s = float((g.minute <= 45).mean())                    # misura, non ipotesi
        lam_tot = float(lam[0] + lam[1])
        r1, r2 = s * lam_tot / 45.0, (1.0 - s) * lam_tot / 45.0
        if r1 <= 0 or r2 <= 0:
            return None
        s_ht = float(np.exp(-r1 * 45.0))                      # P(0-0 all'intervallo)

        def _q(p: float) -> float | None:
            tail = 1.0 - p
            if tail >= s_ht:                                  # il quartile cade nel 1° tempo
                t = -np.log(tail) / r1
            else:
                t = 45.0 + (-np.log(tail) - r1 * 45.0) / r2
            return None if t > 90.0 else float(t)

        # P2.3 (`docs/28` §3): la card era di solo testo. Il micro-visivo è una distribuzione
        # **osservata** (quando è arrivato il primo gol nella stagione, in quarti d'ora) più la
        # banda del modello per QUESTA partita: due cose diverse, etichettate come tali. I
        # conteggi vengono dagli stessi eventi di `s`, quindi il lettore può rifarli.
        first = g.dropna(subset=["minute"]).groupby("match_id").minute.min().clip(lower=1)
        n_first = len(first)
        confini = (0, 15, 30, 45, 60, 75, 10_000)
        etichette = ("1–15'", "16–30'", "31–45'", "46–60'", "61–75'", "76–90'")
        conteggi = [int(((first > lo) & (first <= hi)).sum())
                    for lo, hi in itertools.pairwise(confini)]
        massimo = max(conteggi) or 1
        bins = [{"label": lab, "n": c,
                 "per100": round(100.0 * c / n_first) if n_first else 0,
                 "h": round(100.0 * c / massimo)}
                for lab, c in zip(etichette, conteggi)]
        # quante partite degli stessi eventi sono finite 0-0 (osservato, non modello)
        n_partite_eventi = int(self.events.match_id.nunique())
        senza_gol = (1.0 - n_first / n_partite_eventi) if n_partite_eventi else None
        q = [(p, _q(p)) for p in (0.25, 0.50, 0.75)]

        def _pct(t: float | None) -> float:
            """Posizione sulla scala 0–90 dell'asse del grafico (oltre il 90' = fondo scala)."""
            return 100.0 if t is None else round(min(100.0, 100.0 * t / 90.0), 2)

        # chi segna prima (P2): dalla λ, P(home first) = λ_h/(λ_h+λ_a) * (1-P(0-0))
        lh, la = float(lam[0]), float(lam[1])
        p_no = float(np.exp(-lam_tot))
        p_any = 1.0 - p_no
        if lam_tot>0:
            p_h_first = lh/lam_tot * p_any
            p_a_first = la/lam_tot * p_any
        else:
            p_h_first = p_a_first = 0.0
        return {"q": q,
                "s_half": s, "s_ht": s_ht, "lam": lam_tot,
                "n_goals": len(g), "n_matches": int(g.match_id.nunique()),
                "zero": p_no,
                "bins": bins, "n_first": n_first,
                "senza_gol_oss": senza_gol,
                "band": {"from": _pct(q[0][1]), "to": _pct(q[2][1]), "med": _pct(q[1][1]),
                         "q1_oltre": q[0][1] is None, "q3_oltre": q[2][1] is None,
                         "med_oltre": q[1][1] is None},
                "fmt": {0.25: "25°", 0.50: "50°", 0.75: "75°"},
                "first_scorer": {"home": p_h_first, "away": p_a_first, "none": p_no,
                                 "home_pct": pct_int(p_h_first), "away_pct": pct_int(p_a_first), "none_pct": pct_int(p_no)}}

    # ---- quanto valgono i gol attesi nel suo campionato -------------------------------------
    def league_goals_percentile(self, prediction: dict[str, Any] | None) -> dict[str, Any] | None:
        """Su che scala leggere i gol attesi totali della scheda: il percentile di lega.

        Un λ totale di 3,0 non significa lo stesso ovunque (media stagionale misurata:
        2,6 in ENG1 ma 3,4 in NED1). Qui il λ della scheda viene ordinato dentro la
        distribuzione della stessa quantità su tutte le partite della STESSA lega
        previste dal modello in stagione — così il lettore ottiene «tanto o poco per la
        sua serie» da un conteggio rifaicibile, non da un giudizio. Numeri e frazione
        sono ricalcolati a ogni build da predictions.parquet e verificati pagina per pagina.
        """
        lam = self._lambdas(prediction)
        if lam is None or self.preds.empty or "league_key" not in self.preds.columns:
            return None
        lg = prediction.get("league_key")
        if not lg:
            return None
        p = self.preds[self.preds.league_key == lg].sort_values("made_at").groupby("match_id").tail(1)
        tot = (p.lambda_home.astype(float) + p.lambda_away.astype(float))
        tot = tot[np.isfinite(tot)]
        n = len(tot)
        if n < 30:
            return None
        here = displayed_sum(lam[0], lam[1])   # la somma dei due λ stampati, non dei grezzi
        below = float((tot < here).mean())
        if below >= 0.75:
            label = "fra le partite che promettono più gol"
        elif below <= 0.25:
            label = "fra le partite più chiuse del campionato"
        else:
            label = "nella media del campionato"
        name = {x.key: x.name for x in leagues()}.get(str(lg), str(lg))
        # P2.3 (`docs/28` §3): la barra della posizione. La scala va dal 2° al 98° percentile
        # della distribuzione di lega (gli estremi veri sono code che schiaccerebbero tutto al
        # centro), il riempimento è il percentile già pubblicato in prosa e la tacca è la
        # mediana di lega: si vede a colpo d'occhio da che parte sta questa partita.
        lo_q, hi_q = float(tot.quantile(0.02)), float(tot.quantile(0.98))
        med = float(tot.median())

        def _pos(v: float) -> float:
            return round(min(100.0, max(0.0, 100.0 * (v - lo_q) / (hi_q - lo_q))), 2)

        # La barra è un extra della card, non la card: se la distribuzione di lega è troppo
        # stretta (nessuno spazio fra 2° e 98° percentile) il grafico non direbbe nulla e la
        # card resta com'era — la frase, che è il contenuto, non sparisce mai per un grafico.
        viz = ({"lo": round(lo_q, 2), "hi": round(hi_q, 2), "pct": _pos(here),
                "med_pct": _pos(med), "mean_pct": _pos(float(tot.mean()))}
               if hi_q - lo_q >= 0.2 else None)
        return {"here": here, "n": n, "below": below, "mean": float(tot.mean()),
                "median": med, "label": label, "league": name, "league_key": str(lg),
                "viz": viz}

    def league_over_avg(self, prediction: dict[str, Any] | None) -> dict[str, Any] | None:
        """Media Over 2,5 di lega per confronto (P2 §4): quanto vale 45% vs media."""
        if prediction is None or self.preds.empty or "league_key" not in self.preds.columns:
            return None
        lg = prediction.get("league_key")
        if not lg:
            return None
        p = self.preds[self.preds.league_key == lg].sort_values("made_at").groupby("match_id").tail(1)
        over = p.p_over25.astype(float)
        over = over[np.isfinite(over)]
        if len(over) < 30:
            return None
        here = float(prediction.get("p_over25")) if prediction.get("p_over25") is not None else None
        if here is None or not np.isfinite(here):
            return None
        name = {x.key: x.name for x in leagues()}.get(str(lg), str(lg))
        mean = float(over.mean())
        diff = here - mean
        label = "sopra media" if diff>0.05 else "sotto media" if diff<-0.05 else "in media"
        return {"here": here, "mean": mean, "diff": diff, "label": label, "league": name, "n": len(over)}

    # ---- errore misurato del modello (backtest fuori campione) ------------------------------
    def backtest_accuracy(self) -> dict[str, Any]:
        """RPS del modello sulle gare di verifica, in totale e per lega (misurato, non tipico).

        Serve alla riga «Modello statistico» dei Fattori (M1 di ``docs/55`` §6): la card
        pubblicava «RPS 0,20 tipico», una cifra scritta a mano che nessuno poteva verificare.
        Qui il punteggio si ricalcola dalla tabella ``backtest`` (previsioni fuori campione)
        con **la stessa formula del progetto** (``models/calibration.py``: somma dei quadrati
        delle differenze fra probabilità cumulate previste e osservate, diviso due). Il
        risultato è memorizzato: la riga lo chiede una volta per scheda e la tabella non
        cambia durante la build.
        """
        cache = getattr(self, "_backtest_accuracy_cache", None)
        if cache is not None:
            return cache
        out: dict[str, Any] = {"n": 0, "rps": None, "per_league": {}}
        bt = self.backtest
        if not bt.empty and {"p_home", "p_draw", "p_away", "outcome"} <= set(bt.columns):
            p = bt[["p_home", "p_draw", "p_away"]].to_numpy(dtype=float)
            y = pd.to_numeric(bt["outcome"], errors="coerce").to_numpy(dtype=float)
            ok = np.isfinite(p).all(axis=1) & np.isfinite(y)
            if ok.any():
                onehot = np.eye(3)[y[ok].astype(int)]
                rps_rows = ((np.cumsum(p[ok], axis=1) - np.cumsum(onehot, axis=1)) ** 2).sum(axis=1) / 2.0
                out["n"] = int(ok.sum())
                out["rps"] = float(rps_rows.mean())
                if "league_key" in bt.columns:
                    leghe = bt["league_key"].astype(str).to_numpy()[ok]
                    for lg in sorted(set(leghe)):
                        m = leghe == lg
                        out["per_league"][lg] = (float(rps_rows[m].mean()), int(m.sum()))
        self._backtest_accuracy_cache = out
        return out

    # ---- fascia storica del pronostico (backtest fuori campione) ---------------------------
    #: fasce di probabilità del favorito usate per dire «quando il favorito aveva questa
    #: forza, poi ha vinto così spesso». Bordi scelti una volta: 1/3 è il minimo possibile
    #: (tre esiti equiprobabili) e oltre 0,4 il favorito definisce il tipo di partita.
    FAVORITE_BANDS: tuple[tuple[float, float, str], ...] = (
        (0.33, 0.40, "fino al 40%"),
        (0.40, 0.50, "fra 40% e 50%"),
        (0.50, 0.60, "fra 50% e 60%"),
        (0.60, 0.75, "fra 60% e 75%"),
        (0.75, 1.001, "oltre il 75%"),
    )

    def favorite_track_record(self, prediction: dict[str, Any] | None) -> dict[str, Any] | None:
        """Come è andata ogni fascia di pronostico nel backtest: tabella per la scheda.

        Per le 5 fasce di probabilità del favorito pubblica media prevista, frequenza
        osservata del favorito vincente, intervallo di Wilson 95% e numerosità — sempre
        dalla tabella ``backtest`` (previsioni fuori campione, nessun risultato visto).
        Riga ``current=True`` sulla fascia in cui cade QUESTA partita. Include nota bias
        quando |obs-pred| ≥3pp (P1 audit: modello prudente in fascia 60-75%).
        """
        if prediction is None or self.backtest.empty or "outcome" not in self.backtest.columns:
            return None
        p = self.backtest[["p_home", "p_draw", "p_away"]].to_numpy(dtype=float)
        fav = p.max(axis=1)
        hit = p.argmax(axis=1) == self.backtest["outcome"].to_numpy()
        here = float(max(prediction["p_home"], prediction["p_draw"], prediction["p_away"]))
        out = []
        bias_note = None
        for lo, hi, label in self.FAVORITE_BANDS:
            m = (fav >= lo) & (fav < hi)
            n = int(m.sum())
            if n < 30:
                continue
            k = int(hit[m].sum())
            wl, wh = wilson_interval(k, n)
            pred_mean = float(fav[m].mean())
            obs = k / n
            bias = obs - pred_mean
            current = bool(lo <= here < hi)
            row = {"lo": lo, "hi": hi, "label": label, "n": n, "k": k,
                        "obs": obs, "wil_lo": wl, "wil_hi": wh,
                        "pred_mean": pred_mean,
                        "bias": bias,
                        "current": current}
            out.append(row)
            if current and abs(bias) >= 0.03:
                # nota bias fascia favorita 60-75% (P1)
                if bias > 0:
                    bias_note = f"In questa fascia il modello storicamente sottostima di +{_f(bias*100,1)}pp ({_f(obs*100,1)}% osservato vs {_f(pred_mean*100,1)}% previsto) — possibile valore su favorita."
                else:
                    bias_note = f"In questa fascia il modello storicamente sovrastima di {_f(bias*100,1)}pp ({_f(obs*100,1)}% osservato vs {_f(pred_mean*100,1)}% previsto) — favorita meno affidabile."
        if not any(r["current"] for r in out):
            return None
        # anni reali del campione: il template scriveva «2020→2026» a mano, ma il backtest
        # parte dal 2024-01-20 (docs/48 §4.2.3)
        anni = None
        if "date" in self.backtest.columns:
            d = pd.to_datetime(self.backtest["date"], errors="coerce").dropna()
            if not d.empty:
                anni = f"{d.min().year}→{d.max().year}"
        return {"rows": out, "n_tot": len(fav), "fav": here, "bias_note": bias_note, "anni": anni}

    # ---- forma recente da calendario --------------------------------------------------------
    def form(self, team_id: int, before: datetime, n: int = 5) -> list[dict[str, Any]]:
        fx = self.fixtures
        if fx.empty:
            return []
        played = fx[(fx.status == "finished") & (fx.utc_kickoff < before)
                    & ((fx.home_id == team_id) | (fx.away_id == team_id))].sort_values("utc_kickoff").tail(n)
        out = []
        for r in played.itertuples(index=False):
            is_home = r.home_id == team_id
            gf, ga = (r.home_goals, r.away_goals) if is_home else (r.away_goals, r.home_goals)
            res = "V" if gf > ga else ("N" if gf == ga else "P")
            opp = r.away_name if is_home else r.home_name
            out.append({"date": r.utc_kickoff, "opponent": opp, "home": is_home, "gf": int(gf), "ga": int(ga), "res": res})
        return out

    ELO_MIN_TEAMS: ClassVar[int] = 10  # riferimento di lega, mai due sole avversarie

    def _elo_series(self) -> dict[str, tuple[list[int], list[float]]]:
        """Elo **prima** di ogni gara, in una passata sullo storico (docs/66).

        Stessa libreria e stessi parametri del modello, nomi canonici fra mirror e
        calendario. L'ultimo punto, a +infinito, conserva il rating dopo l'ultima gara:
        fra due gare vale il rating PRIMA della successiva, non quello prima della
        precedente (che perderebbe un risultato). Nessun fit per scheda né rete.
        """
        cache = getattr(self, "_elo_series_cache", None)
        if cache is not None:
            return cache
        series: dict[str, tuple[list[int], list[float]]] = {}
        self._elo_series_cache = series
        cols = {"date", "home", "away", "home_goals", "away_goals"}
        if self.history.empty or not cols <= set(self.history.columns):
            return series
        hist = self.history.assign(date=pd.to_datetime(self.history.date, utc=True,
                                                       errors="coerce"))
        hist = hist.dropna(subset=sorted(cols)).sort_values("date", kind="stable")
        elo = pb.ratings.Elo(k=EloModel.k,
                             home_field_advantage=EloModel.home_field_advantage)
        for row in hist.itertuples(index=False):
            home, away = canonical(row.home), canonical(row.away)
            for team in (home, away):
                dates, values = series.setdefault(team, ([], []))
                dates.append(row.date.value)
                values.append(float(elo.get_team_rating(team)))
            result = 0 if row.home_goals > row.away_goals else (
                1 if row.home_goals == row.away_goals else 2)
            elo.update_ratings(home, away, result)
        for team, (dates, values) in series.items():
            dates.append(pd.Timestamp.max.value)
            values.append(float(elo.get_team_rating(team)))
        return series

    def team_elo(self, name: str, before: datetime) -> float | None:
        """Rating alla vigilia, con ricerca binaria; mai l'Elo di oggi su gare passate.

        A parità di istante il risultato è escluso. I CSV più vecchi danno solo la data
        (mezzanotte): per quei punti non si usa il risultato durante lo stesso giorno,
        del quale non conosciamo l'ora di gioco. Squadra non censita → nessun numero.
        """
        series = self._elo_series().get(canonical(name))
        cut = pd.to_datetime(before, utc=True)
        if series is None or pd.isna(cut) or cut.value < series[0][0]:
            return None
        dates, values = series
        day = cut.normalize().value
        index = bisect_left(dates, day)
        if dates[index] != day:
            index = bisect_left(dates, cut.value)
        return values[index]

    def league_elo(self, league_id: Any, before: datetime) -> dict[str, Any] | None:
        """Media, sd di popolazione e ranghi Elo delle squadre della lega alla stessa data.

        Il calendario identifica la lega (non ``match_info``, docs/64); non si mescolano
        leghe né si usa la classifica odierna. I pari rating hanno lo stesso rango.
        """
        cut = pd.to_datetime(before, utc=True)
        cache = getattr(self, "_league_elo_cache", None)
        if cache is None:
            cache = self._league_elo_cache = {}
        key = (league_id, cut)
        if key in cache:
            return cache[key]
        cache[key] = None
        if league_id is None or pd.isna(cut) or self.fixtures.empty \
                or "league_id" not in self.fixtures.columns:
            return None
        fx = self.fixtures[self.fixtures.league_id == league_id]
        names = {canonical(t) for t in pd.concat([fx.home_name, fx.away_name]).dropna()}
        ratings = {t: value for t in sorted(names)
                   if (value := self.team_elo(t, cut)) is not None}
        if len(ratings) < self.ELO_MIN_TEAMS:
            return None
        ranks = {}
        rank, previous = 0, None
        for index, (team, value) in enumerate(
                sorted(ratings.items(), key=lambda item: (-item[1], item[0])), 1):
            if value != previous:
                rank = index
            ranks[team] = rank
            previous = value
        values = list(ratings.values())
        out = {"avg": float(np.mean(values)), "sd": float(np.std(values)),
               "n": len(values), "ratings": ratings, "ranks": ranks}
        cache[key] = out
        return out

    def form_strength(self, team_id: int, before: datetime, n: int = 5) -> dict[str, Any]:
        """La stessa forma, arricchita con la forza di chi c'era dall'altra parte.

        Avversari valutati prima di **ognuna delle loro gare** della striscia; riferimento
        di lega alla vigilia della partita descritta. La soglia è sd_lega/√gare effettive,
        non un numero di punti arbitrario. Se manca un Elo, non si spaccia la media di un
        sottoinsieme per quella dell'intera striscia (i ranghi noti restano leggibili).
        """
        rows = self.form(team_id, before, n=n)
        league_id = self._team_league_id(team_id)
        for row in rows:
            row["opp_elo"] = self.team_elo(row["opponent"], row["date"])
            league = self.league_elo(league_id, row["date"])
            row["opp_rank"] = (league["ranks"].get(canonical(row["opponent"]))
                               if league else None)
        out = {"form": rows, "n": len(rows), "avg": None, "league_avg": None,
               "diff": None, "se": None, "label": None}
        ref = self.league_elo(league_id, before)
        if not rows or not ref or any(row["opp_elo"] is None for row in rows):
            return out
        avg = float(np.mean([row["opp_elo"] for row in rows]))
        diff = avg - ref["avg"]
        se = ref["sd"] / math.sqrt(len(rows))
        label = (("più duro della media" if diff > 0 else "più morbido della media")
                 if abs(diff) > se else None)
        out.update(avg=avg, league_avg=ref["avg"], diff=diff, se=se, label=label)
        return out

    def form_insights(self, team_id: int, kickoff: Any, team_name: str) -> list[dict[str, Any]]:
        """Fatti di forma recente **nostri** per una squadra (campionato), con la squadra.

        Le chiavi sono quelle attese da :func:`select_insights` (``kind``/``team_id``/``priority``)
        più ``source="dati"``, che il template usa per il gruppo «dai nostri risultati».
        """
        if kickoff is None:
            return []
        giocate = [(r["gf"], r["ga"]) for r in self.form(int(team_id), kickoff, n=FORM_FACTS_N)]
        return [dict(r, team=team_name, team_id=int(team_id), source="dati")
                for r in form_facts(giocate)]

    def porta_inviolata_record_ok(self, team_id: int, kickoff: Any, n: int,
                                  league_id: Any) -> bool:
        """Il record FotMob «maggior numero di porte inviolate del campionato (N)» regge?

        Si pubblica solo se il numero è **esattamente** quello ricalcolato dai nostri risultati
        di campionato *prima* di questa gara ed è il massimo del campionato: così una fotografia
        vecchia (il record di un'altra giornata) non resta in pagina. Misurato il 2026-10-07:
        i 14 record pubblicati tornavano tutti; il controllo li protegge dal prossimo collect.
        """
        if kickoff is None or league_id is None or self.fixtures.empty \
                or not hasattr(self.fixtures, "league_id"):
            return False
        fin = self.fixtures[(self.fixtures.league_id == league_id)
                            & (self.fixtures.status == "finished")
                            & (self.fixtures.utc_kickoff < kickoff)]
        if fin.empty:
            return False
        conta: dict[int, int] = {}
        for r in fin.itertuples(index=False):
            if r.away_goals == 0:
                conta[int(r.home_id)] = conta.get(int(r.home_id), 0) + 1
            if r.home_goals == 0:
                conta[int(r.away_id)] = conta.get(int(r.away_id), 0) + 1
        if not conta:
            return False
        massimo = max(conta.values())
        return n == conta.get(int(team_id), 0) == massimo

    def rest_days(self, team_id: int, kickoff: datetime) -> int | None:
        fx = self._rest_source()
        if fx.empty:
            return None
        prev = fx[(fx.utc_kickoff < kickoff) & (fx.status == "finished")
                  & ((fx.home_id == team_id) | (fx.away_id == team_id))]
        if prev.empty:
            return None
        return int((kickoff - prev.utc_kickoff.max()).total_seconds() // 86400)

    def _rest_source(self) -> pd.DataFrame:
        """Gare di campionato + coppe europee: il riposo vero conta anche i turni europei.

        Prima (docs/21 Q4) contava solo il campionato: una squadra in campo il martedì
        di Champions mostrava «6 giorni di riposo» nella scheda del sabato. Le coppe
        vivono in ``cup_fixtures`` (calendario raccolto da ``collect_cups``); se la
        tabella non esiste ancora (run precedenti) si degrada al solo campionato.
        """
        fx = self.fixtures
        if fx.empty or self.cup_fixtures.empty:
            return fx if not fx.empty else (self.cup_fixtures if not self.cup_fixtures.empty else fx)
        cup = self.cup_fixtures.copy()
        for col in fx.columns:
            if col not in cup.columns:
                cup[col] = pd.NA
        keep = [c for c in fx.columns] + (["cup_name"] if "cup_name" in cup.columns else [])
        cup = cup[keep]
        return pd.concat([fx, cup], ignore_index=True, sort=False)

    def rest_last(self, team_id: int, kickoff: datetime) -> str | None:
        """Data dell'ultima gara giocata dalla squadra prima di ``kickoff`` («18/09»), o ``None``.

        Sta accanto ai giorni di riposo in «Le due squadre»: un «21 giorni di riposo» senza la
        data fa pensare a un dato vecchio, mentre la data mostra che è la **sosta** del
        campionato (l'ultimo turno è stato il 19-20/09 e il prossimo è il 09-11/10 — misurato su
        due fonti indipendenti, `docs/57` §2). Stessa base di ``rest_days``: calendario di
        stagione + coppe (`_rest_source`), non la finestra dei dettagli.
        """
        src = self._rest_source()
        if src.empty:
            return None
        prev = src[(src.utc_kickoff < kickoff) & (src.status == "finished")
                   & ((src.home_id == team_id) | (src.away_id == team_id))]
        if prev.empty:
            return None
        return pd.Timestamp(prev.utc_kickoff.max()).strftime("%d/%m")

    def rest_cup(self, team_id: int, kickoff: datetime) -> str | None:
        """Nome della coppa se l'ultima gara giocata dalla squadra era europea, altrimenti None."""
        src = self._rest_source()
        if src.empty or "cup_name" not in src.columns:
            return None
        prev = src[(src.utc_kickoff < kickoff) & (src.status == "finished")
                   & ((src.home_id == team_id) | (src.away_id == team_id))]
        if prev.empty:
            return None
        last = prev.loc[prev.utc_kickoff.idxmax()]
        name = last["cup_name"]
        return None if pd.isna(name) or not str(name) else str(name)

    def next_commitment(self, team_id: int, after: datetime) -> dict[str, Any] | None:
        """Prima gara ufficiale dopo ``after`` (campionato + coppe): card post-partita.

        Principio di utilità (docs/21 §9): a fine gara la prima domanda è «quando si
        rigioca e con quanto riposo». Il calendario è lo stesso di ``rest_days``
        (``_rest_source``: campionato + coppe europee); contano solo le gare
        ``scheduled`` — rinviate e annullate non danno un prossimo impegno certo.
        """
        src = self._rest_source()
        if src.empty:
            return None
        fut = src[(src.utc_kickoff > after) & (src.status == "scheduled")
                  & ((src.home_id == team_id) | (src.away_id == team_id))]
        if fut.empty:
            return None
        nxt = fut.loc[fut.utc_kickoff.idxmin()]
        is_home = int(nxt.home_id) == team_id
        opp = str(nxt.away_name if is_home else nxt.home_name)
        cup = nxt["cup_name"] if "cup_name" in src.columns else None
        comp = _competition_it(cup) if cup is not None and not pd.isna(cup) and str(cup).strip() else "Campionato"
        rest = int((pd.Timestamp(nxt.utc_kickoff) - pd.Timestamp(after)).total_seconds() // 86400)
        tz = ZoneInfo(load_leagues_config().get("timezone_display", "Europe/Rome"))
        line = (f"{comp} · {opp} {'in casa' if is_home else 'in trasferta'} · "
                f"{it_day_time(nxt.utc_kickoff, tz)} · {rest} {'giorni' if rest != 1 else 'giorno'} di riposo")
        return {"line": line, "rest": rest, "is_cup": comp != "Campionato", "opponent": opp}

    # ---- panchina e posta in gioco (docs/21, P0-1) ------------------------------------------
    def coach(self, team_id: int, kickoff: datetime | None = None) -> dict[str, Any] | None:
        """Allenatore in panchina e da quanto, dagli snapshot FotMob già raccolti.

        Il coach arriva dalla distinta (``role="coach"``): non serve nessuna fonte nuova.
        Il **cambio di panchina** si rileva dalla storia: se negli snapshot raccolti la
        squadra ha avuto due id allenatore diversi, quello corrente è subentrato e
        ``matches`` conta le gare da calendario giocate/disputande da allora fino a
        ``kickoff``. ``prev_name`` è il nome di chi è stato sostituito. Nessun dato
        inventato: se la squadra non ha righe coach, si ritorna ``None`` e la scheda
        mostra un segnaposto onesto.
        """
        if self.lineup.empty or self.fixtures.empty:
            return None
        co = self.lineup[(self.lineup.team_id == team_id) & (self.lineup.role == "coach")]
        if co.empty:
            return None
        ko = self.fixtures.drop_duplicates("match_id").set_index("match_id")["utc_kickoff"]
        co = co[co.match_id.isin(ko.index)].copy()
        if co.empty:
            return None
        co["ko"] = pd.to_datetime(co.match_id.map(ko), utc=True)
        co = co.sort_values("ko", kind="stable")
        if kickoff is not None:
            co = co[co.ko <= pd.Timestamp(kickoff)]
            if co.empty:
                return None
        last = co.iloc[-1]
        cur_id = last.player_id
        if pd.isna(cur_id):
            return {"id": None, "name": str(last.player_name), "matches": 1,
                    "prev_name": None, "first_seen": last.ko}
        streak, prev_name = 0, None
        for pid, name in zip(co.player_id.iloc[::-1], co.player_name.iloc[::-1]):
            if pid == cur_id:
                streak += 1
            else:
                prev_name = str(name)
                break
        return {"id": int(cur_id), "name": str(last.player_name), "matches": int(streak),
                "prev_name": prev_name, "first_seen": co[co.player_id == cur_id].ko.min()}

    def _indice_ko_unito(self) -> pd.Series:
        """match_id → calcio d'inizio su **stagione e storico** (per gli incroci in panchina).

        Le partite dello storico non stanno in ``fixtures`` (scelta di `docs/80`: il resto del
        sito non deve vederle); questo indice è l'unico punto in cui le due fonti si uniscono.
        """
        parti = []
        for df in (self.fixtures, self.storico):
            if not df.empty and {"match_id", "utc_kickoff"} <= set(df.columns):
                parti.append(df[["match_id", "utc_kickoff"]])
        if not parti:
            return pd.Series(dtype="datetime64[ns, UTC]")
        tutti = pd.concat(parti, ignore_index=True).dropna(subset=["utc_kickoff"])
        serie = tutti.drop_duplicates("match_id").set_index("match_id")["utc_kickoff"]
        return pd.to_datetime(serie, utc=True)

    def _risultati_uniti(self) -> pd.DataFrame:
        """Gare finite con squadre e gol su **stagione e storico** (per gli incroci)."""
        colonne = ["match_id", "home_id", "away_id", "home_goals", "away_goals", "status"]
        parti = [df[colonne] for df in (self.fixtures, self.storico)
                 if not df.empty and set(colonne) <= set(df.columns)]
        if not parti:
            return pd.DataFrame(columns=colonne)
        return pd.concat(parti, ignore_index=True).drop_duplicates("match_id")

    def conditional_stakes(self, home_name: str, away_name: str) -> dict[str, Any] | None:
        """Titolo, UCL e retrocessione di entrambe le squadre **se** la gara finisce 1, X o 2.

        Le altre gare sono simulate per intero (`season_sim.simulate_conditions`), quindi la cifra
        è la probabilità condizionata, non la posizione a punti fermi della riga «virtuale».
        Tutto o niente: se manca un esito o una squadra, non si mostra una tabella a metà.
        """
        cs = getattr(self, "season_sim_cond", None)
        if cs is None or cs.empty or "cond_outcome" not in cs.columns:
            return None
        h, a = canonical(home_name), canonical(away_name)
        sub = cs[(cs.cond_home.map(canonical) == h) & (cs.cond_away.map(canonical) == a)]
        if sub.empty:
            return None
        righe = []
        for o, etich in (("1", f"vince {home_name}"), ("X", "pareggio"), ("2", f"vince {away_name}")):
            parte = sub[sub.cond_outcome == o]
            if parte.empty:
                return None
            cella: dict[str, Any] = {"outcome": etich}
            for lato, nome in (("home", h), ("away", a)):
                r = parte[parte.team.map(canonical) == nome]
                if r.empty:
                    return None
                r = r.iloc[0]
                ucl = None if pd.isna(r.p_top_n) else mc_percent_str(float(r.p_top_n))
                cella[lato] = {"title": mc_percent_str(float(r.p_title)), "ucl": ucl,
                               "rel": mc_percent_str(float(r.p_rel))}
            righe.append(cella)
        ucl_n = sub.top_n.iloc[0] if "top_n" in sub.columns else None
        return {"rows": righe, "home": home_name, "away": away_name,
                "ucl_spots": None if ucl_n is None or pd.isna(ucl_n) else int(ucl_n),
                "n_sims": int(sub.n_sims.iloc[0])}

    def stakes(self, team_name: str) -> dict[str, Any] | None:
        """Cosa vale la stagione della squadra: Monte Carlo di ``season_sim``.

        Gli snapshot P1.7 portano ``p_top_n`` e ``top_n`` dalla configurazione della
        lega. Quelli storici con ``p_top4`` restano leggibili come migrazione, ma non
        vengono più interpretati come soglia universale per tutte le competizioni.
        """
        if self.season_sim.empty or "team" not in self.season_sim.columns:
            return None
        canon = canonical(team_name)
        rows = self.season_sim[self.season_sim.team.map(canonical) == canon]
        if rows.empty:
            return None
        r = rows.iloc[0]
        p_t = float(r.p_title)
        # `p_rel` è la probabilità di finire nei posti rossi della lega (REL_COUNTS: dirette +
        # spareggio dove previsto, `season_sim.py`) — la colonna «Retro» di Proiezioni. Va
        # stampata come «retrocessione», mai come «salvezza»: «salvezza N%» invertiva il
        # significato della coda (`docs/78` §6, misurato il 2026-10-11 su 208 celle).
        p_r = float(r.p_rel)
        raw_top = r.get("p_top_n")
        legacy_top = raw_top is None or pd.isna(raw_top)
        if legacy_top:
            raw_top = r.get("p_top4")
        if raw_top is None or pd.isna(raw_top):
            p_e = None
            legacy_top = False
        else:
            p_e = float(raw_top)
        raw_n = r.get("top_n")
        top_n = None if raw_n is None or pd.isna(raw_n) else int(raw_n)
        if top_n is None and p_e is not None:
            top_n = 4  # vecchio snapshot: il nome p_top4 documenta la soglia
        if p_t >= 0.15:
            label = "corsa al titolo"
        elif p_e is not None and p_e >= 0.35:
            # Il numero pubblicato due righe sotto è la probabilità di chiudere nei posti
            # UCL ordinari della lega: con 4 posti quel traguardo è la Champions, non
            # «l'Europa». La vecchia inversione (`top_n < 4`) etichettava «corsa all'Europa»
            # 23 celle che stampavano «UCL (prime 4) 36–99%» — Dortmund primo con 92%
            # compreso (`docs/78` §2).
            label = "corsa alla Champions"
        elif p_r >= 0.35:
            label = "lotta salvezza"
        elif p_r >= 0.15:
            label = "zona salvezza non lontana"
        else:
            # Nessuna postura in bilico: al posto di un aggettivo di posizione che poteva
            # contraddire la classifica stampata accanto (metà classifica su 47 celle su
            # 101 fuori dall'intervallo 7ª–13ª, `docs/78` §2) va il numero della
            # simulazione, lo stesso «Media pos.» della pagina Proiezioni.
            # `_dec1` è la stessa formattazione del filtro `dec(1)` che la pagina Proiezioni usa
            # per «Media pos.»: un solo posto decide la cifra pubblicata (`docs/78` §12).
            label = f"proiezione: {_dec1(r.pos_mean)}º posto in media"
        # Stessa convenzione della pagina Proiezioni (`mc_percent_str`: mezzo in su, mai il
        # banker's rounding di Python; «<1» sotto il mezzo punto invece di «0»). Con
        # `round()` 0,5% diventava «0%» e 62,5% «62%» mentre Proiezioni stampava «1%» e
        # «63%»: 4 numeri diversi fra le due pagine nella build del 2026-10-11
        # (`docs/78` §12).
        p_e_pct = None if p_e is None else mc_percent_str(p_e)
        # La CLI consente numerosità diverse dal default. Non dichiarare sempre 10.000
        # né un SE di 0,5 pp: il massimo MC è 50/√N pp, distinto dall'incertezza del modello.
        raw_ns = r.get("n_sims")
        try:
            ns = float(raw_ns)
        except (TypeError, ValueError):
            ns = float("nan")
        n_sims = (int(ns) if math.isfinite(ns) and ns > 0 and ns.is_integer()
                  and not isinstance(raw_ns, (bool, np.bool_)) else None)
        if n_sims is not None:
            # Arrotondare verso l'alto: con 9.000 estrazioni il massimo è 0,527…,
            # quindi «fino a 0,5» prometterebbe una precisione che non abbiamo.
            se_max_pp = math.ceil(500 / math.sqrt(n_sims)) / 10
            n_text = f"{n_sims:,}".replace(",", ".")
            mc_line = (f"{n_text} simulazioni Monte Carlo del resto del campionato: "
                       f"errore standard fino a {_dec1(se_max_pp)} punti percentuali")
        else:
            mc_line = ("simulazioni Monte Carlo del resto del campionato: numerosità non dichiarata, "
                       "precisione non quantificabile")
        return {"p_title": p_t, "p_top_n": p_e, "p_top4": p_e, "p_rel": p_r,
                "n_sims": n_sims, "mc_precision_line": mc_line,
                "ucl_spots": top_n, "ucl_legacy": legacy_top,
                "p_title_pct": mc_percent_str(p_t),
                "p_top_n_pct": p_e_pct, "p_top4_pct": p_e_pct,
                "p_rel_pct": mc_percent_str(p_r),
                "pos_mean": float(r.pos_mean), "exp_points": float(r.exp_points),
                "label": label, "played": int(r.played)}

    def bench_side(self, team_id: int, team_name: str,
                   avg_age: Any = None) -> dict[str, Any] | None:
        """Blocco «Panchina e posta in gioco» di una squadra (coach + stakes + età media)."""
        coach = self.coach(team_id)
        stakes = self.stakes(team_name)
        age = None if avg_age is None or pd.isna(avg_age) else float(avg_age)
        if coach is None and stakes is None and age is None:
            return None
        return {"coach": coach, "stakes": stakes, "avg_age": age}

    # Nazionalità degli allenatori → italiano (i codici ISO grezzi non vanno a schermo).
    # La mappa copre **tutti** i 116 codici presenti nelle distinte raccolte (misura del
    # 2026-10-11, `docs/78` §5): con le 35 voci di prima nove celle stampavano il codice
    # grezzo («· 45 anni · ROU», «· 49 anni · BIH», «· 48 anni · USA»...). Un codice nuovo
    # non mappato non finisce a schermo: `country_it()` restituisce None e la cella mostra
    # solo l'età, come quando la fonte la nazione non la pubblica affatto.
    _COUNTRY_IT: ClassVar[dict[str, str]] = {
        "ALB": "Albania", "ALG": "Algeria", "ANG": "Angola", "ARG": "Argentina",
        "ARM": "Armenia", "AUS": "Australia", "AUT": "Austria", "BDI": "Burundi",
        "BEL": "Belgio", "BEN": "Benin", "BFA": "Burkina Faso",
        "BIH": "Bosnia ed Erzegovina", "BOL": "Bolivia", "BRA": "Brasile",
        "BUL": "Bulgaria", "CAN": "Canada", "CGO": "Congo", "CHI": "Cile", "CHL": "Cile",
        "CIV": "Costa d'Avorio", "CMR": "Camerun", "COD": "RD del Congo", "COL": "Colombia",
        "COM": "Comore", "CPV": "Capo Verde", "CRC": "Costa Rica", "CRO": "Croazia",
        "CTA": "Repubblica Centrafricana", "CUW": "Curaçao", "CYP": "Cipro",
        "CZE": "Repubblica Ceca", "DEN": "Danimarca", "DNK": "Danimarca", "DOM": "Repubblica Dominicana",
        "ECU": "Ecuador", "EGY": "Egitto", "ENG": "Inghilterra",
        "EQG": "Guinea Equatoriale", "ESP": "Spagna", "EST": "Estonia", "FIN": "Finlandia",
        "FRA": "Francia", "GAB": "Gabon", "GAM": "Gambia", "GEO": "Georgia",
        "GER": "Germania", "GHA": "Ghana", "GLP": "Guadalupa", "GNB": "Guinea-Bissau",
        "GRE": "Grecia", "GUI": "Guinea", "HAI": "Haiti", "HON": "Honduras",
        "HUN": "Ungheria", "IDN": "Indonesia", "IRL": "Irlanda", "IRN": "Iran",
        "IRQ": "Iraq", "ISL": "Islanda", "ISR": "Israele", "ITA": "Italia",
        "JAM": "Giamaica", "JOR": "Giordania", "JPN": "Giappone", "KEN": "Kenya",
        "KOR": "Corea del Sud", "KSA": "Arabia Saudita", "KVX": "Kosovo", "LIB": "Libano",
        "LTU": "Lituania", "LUX": "Lussemburgo", "LVA": "Lettonia", "MAR": "Marocco",
        "MAS": "Malaysia", "MEX": "Messico", "MKD": "Macedonia del Nord", "MLI": "Mali",
        "MNE": "Montenegro", "MOZ": "Mozambico", "MTN": "Mauritania", "MTQ": "Martinica",
        "NED": "Paesi Bassi", "NGA": "Nigeria", "NIG": "Niger", "NIR": "Irlanda del Nord",
        "NOR": "Norvegia", "NZL": "Nuova Zelanda", "PAR": "Paraguay", "PER": "Perù",
        "PHI": "Filippine", "POL": "Polonia", "POR": "Portogallo", "PUR": "Porto Rico",
        "ROU": "Romania", "RSA": "Sudafrica", "RUS": "Russia", "SCO": "Scozia",
        "SEN": "Senegal", "SLE": "Sierra Leone", "SRB": "Serbia", "SUI": "Svizzera",
        "SUR": "Suriname", "SVK": "Slovacchia", "SVN": "Slovenia", "SWE": "Svezia",
        "TAN": "Tanzania", "THA": "Thailandia", "TOG": "Togo", "TUN": "Tunisia",
        "TUR": "Turchia", "UKR": "Ucraina", "URU": "Uruguay", "USA": "Stati Uniti",
        "UZB": "Uzbekistan", "VEN": "Venezuela", "WAL": "Galles", "ZAM": "Zambia",
    }

    @classmethod
    def country_it(cls, code: Any) -> str | None:
        """Nome italiano del codice nazione della distinta, ``None`` se non mappato."""
        if not isinstance(code, str) or not code.strip():
            return None
        return cls._COUNTRY_IT.get(code.strip().upper())

    def bench_deep(self, team_id: int, team_name: str, opp_id: int, opp_name: str,
                   kickoff: datetime, avg_age: Any = None) -> dict[str, Any] | None:
        """La panchina e la posta in gioco come informazioni *utili*, non anagrafica.

        Tutto derivato dai Parquet già raccolti (nessuna fonte nuova, nessun numero
        inventato); ogni riga dichiara il proprio campione:

        - **profilo allenatore**: età e nazionalità dalla distinta, frase di permanenza
          (subentro rilevato dal cambio di id, mai da voci);
        - **rendimento**: punti/gara sulle partite *finite* con l'allenatore corrente
          (le future non contano);
        - **precedenti dell'allenatore**: le sue gare in panchina (con qualunque club)
          contro la squadra avversaria, e gli incroci con l'allenatore avversario — gare in
          cui i due si sono trovati su panchine opposte: entrambi dalle nostre distinte,
          sempre **prima** di questa partita. Il bilancio fra i due **club** sta nella card
          «Precedenti» e non viene mai attribuito all'allenatore;
        - **posta in gioco di classifica**: distacco reale dalla zona retrocessione
          (retrocessioni dirette: 18ª posizione su 20 squadre, 17ª su 18), dalla salvezza
          diretta (17ª su 20, 15ª su 18 con spareggio) e dall'ultimo posto UCL configurato,
          dalla classifica FotMob viva; pari punti non cambia la zona del rango;
        - **cosa succede**: posizione virtuale in caso di vittoria/pareggio/sconfitta, per punti e
          differenza reti con le altre partite in sospeso (etichettato «virtuale»);
        - **probabilità di stagione** da ``season_sim`` (Monte Carlo) come prima.
        """
        coach = self.coach(team_id, kickoff)
        stakes = self.stakes(team_name)
        age = None if avg_age is None or pd.isna(avg_age) else float(avg_age)
        out: dict[str, Any] = {"coach": coach, "stakes": stakes, "avg_age": age,
                               "coach_age": None, "coach_country_it": None,
                               "coach_ppg_line": None, "coach_ppg_absent": False,
                               "coach_goals_line": None, "season_line": None,
                               "coach_vs_opp_line": None,
                               "coach_vs_coach_line": None, "tenure_line": None,
                               "table_line": None, "virtual_line": None}
        # I punti attesi della simulazione non comparivano da nessuna parte nella scheda
        # (0/82 pagine, misurato il 2026-10-11) e la posizione media solo quando l'etichetta
        # era già «proiezione:»: la riga li pubblica, senza ripetere il numero due volte
        # nella stessa cella (`docs/78` §12).
        if stakes is not None:
            ep, pm = stakes.get("exp_points"), stakes.get("pos_mean")
            if ep is not None and pm is not None:
                etichetta = str(stakes.get("label") or "")
                out["season_line"] = (
                    f"stima di fine stagione: {_dec1(ep)} punti attesi"
                    if etichetta.startswith("proiezione:") else
                    f"stima di fine stagione: {_dec1(ep)} punti attesi · "
                    f"{_dec1(pm)}º posto in media")
        # ---- profilo e rendimento dell'allenatore -------------------------------------------
        if coach is not None and not self.lineup.empty:
            ko = self.fixtures.drop_duplicates("match_id").set_index("match_id")["utc_kickoff"] \
                if not self.fixtures.empty else pd.Series(dtype="datetime64[ns, UTC]")
            ct = self.lineup[(self.lineup.team_id == team_id) & (self.lineup.role == "coach")]
            if not ct.empty and not ko.empty:
                ct = ct[ct.match_id.isin(ko.index)].copy()
                ct["ko"] = pd.to_datetime(ct.match_id.map(ko), utc=True)
                ct = ct[(ct.ko <= pd.Timestamp(kickoff))].sort_values("ko", kind="stable")
                if not ct.empty:
                    last = ct.iloc[-1]
                    age_v, country_v = last.get("age"), last.get("country")
                    if age_v is not None and not pd.isna(age_v):
                        out["coach_age"] = int(age_v)
                    out["coach_country_it"] = self.country_it(country_v)
                    cur = last.player_id
                    fin = self.fixtures[(self.fixtures.status == "finished")
                                        & ((self.fixtures.home_id == team_id)
                                           | (self.fixtures.away_id == team_id))].copy()
                    fin["ko"] = pd.to_datetime(fin.utc_kickoff, utc=True)
                    # Rigorosamente *prima*: con ``<=`` la partita stessa (che può essere
                    # già finita nel calendario mentre la scheda è ancora pre-partita)
                    # entrava nel rendimento e nei precedenti (`docs/78` §7-§8).
                    k19 = pd.Timestamp(kickoff)
                    fin = fin[fin.ko < k19]
                    ids = set(ct.loc[(ct.player_id == cur) & (ct.ko < k19), "match_id"])
                    mine = fin[fin.match_id.isin(ids)]
                    if not mine.empty:
                        pts = sum(
                            3 if ((r.home_id == team_id and r.home_goals > r.away_goals)
                                  or (r.away_id == team_id and r.away_goals > r.home_goals))
                            else 1 if r.home_goals == r.away_goals else 0
                            for r in mine.itertuples(index=False))
                        ppg = pts / len(mine)
                        out["coach_ppg_line"] = (
                            f"{ppg:.1f}".replace(".", ",") +
                            (" punti/gara su 1 gara finita" if len(mine) == 1
                             else f" punti/gara su {len(mine)} gare finite"))
                        # Il rendimento da solo non dice *come*: i gol delle sue partite
                        # (produzione e concessione) sono già nei Parquet e lo contestualizzano
                        # (`docs/78` §12).
                        gf_tot = sum(int(r.home_goals) if int(r.home_id) == team_id
                                     else int(r.away_goals) for r in mine.itertuples(index=False))
                        ga_tot = sum(int(r.away_goals) if int(r.home_id) == team_id
                                     else int(r.home_goals) for r in mine.itertuples(index=False))
                        out["coach_goals_line"] = (
                            f"con lui {_dec1(gf_tot / len(mine))} gol fatti e "
                            f"{_dec1(ga_tot / len(mine))} subiti a gara")
                    else:
                        # Un subentro appena avvenuto non ha gare concluse: senza questa riga
                        # la cella taceva e il lettore non distingueva «dato perso» da
                        # «nessuna partita ancora diretta» (misurato il 2026-10-11 su 6 celle
                        # pre-partita, `docs/78` §3).
                        out["coach_ppg_absent"] = True
                    # bilancio dell'**allenatore** con l'avversaria: le sue gare in
                    # panchina (con qualunque club) contro questa squadra, finite, prima
                    # di questa partita. Mai il bilancio fra i due **club** — quello è nella
                    # card «Precedenti» e sotto il nome dell'allenatore si legge come suo:
                    # una prima stesura (2026-10-11) pubblicò lì «bilancio con Venezia: 4V
                    # 1N 0P su 5 gare», cioè l'albo d'oro di Atalanta–Venezia dal 2021, che
                    # Sarri non ha mai allenato (`docs/78` §10, revisione su segnalazione).
                    if pd.notna(cur) and not self.fixtures.empty:
                        sue = self.lineup[(self.lineup.role == "coach")
                                          & (self.lineup.player_id == cur)]
                        fxi = self.fixtures.drop_duplicates("match_id").set_index("match_id")
                        n_a = w_a = d_a = l_a = 0
                        for r in sue.itertuples(index=False):
                            if r.match_id not in fxi.index or pd.isna(r.team_id):
                                continue
                            g = fxi.loc[r.match_id]
                            if (str(g.status) != "finished"
                                    or pd.isna(g.home_goals) or pd.isna(g.away_goals)
                                    or pd.Timestamp(g.utc_kickoff) >= pd.Timestamp(kickoff)):
                                continue
                            casa = int(r.team_id) == int(g.home_id)
                            if (int(g.away_id) if casa else int(g.home_id)) != opp_id:
                                continue
                            gf, ga = ((g.home_goals, g.away_goals) if casa
                                      else (g.away_goals, g.home_goals))
                            n_a += 1
                            if gf > ga:
                                w_a += 1
                            elif gf == ga:
                                d_a += 1
                            else:
                                l_a += 1
                        if n_a:
                            out["coach_vs_opp_line"] = (
                                f"da allenatore contro {opp_name}: 1 gara nel nostro "
                                f"archivio ({w_a}V {d_a}N {l_a}P)" if n_a == 1 else
                                f"da allenatore contro {opp_name}: {n_a} gare nel nostro "
                                f"archivio ({w_a}V {d_a}N {l_a}P)")
                    # incroci in panchina con l'allenatore avversario: le gare del nostro
                    # archivio panchine in cui i due si sono trovati su panchine **opposte**,
                    # su qualunque coppia di club — sono i precedenti tra i due allenatori,
                    # non la sfida tra i due club (che sta nella riga qui sopra, con
                    # l'archivio testa-a-testata). Fino al 2026-10-11 questa riga contava le
                    # gare del *club* col coach avversario e, col filtro inclusivo sulla data,
                    # finiva per contare **la partita stessa** su 22 schede: il risultato
                    # della gara in corso spacciato per precedente (`docs/78` §7).
                    if pd.notna(cur):
                        opp_coach = self.coach(opp_id, kickoff)
                        opp_cid = (opp_coach or {}).get("id")
                        if opp_cid is not None and not pd.isna(opp_cid):
                            # panchine su stagione **e storico** (`docs/80`): l'archivio del
                            # collector copre poche giornate e nessuna coppia si è ancora
                            # incontrata due volte; con le stagioni precedenti gli incroci
                            # esistono davvero.
                            ko_st = self.ko_unito
                            lc = self.lineup[(self.lineup.role == "coach")
                                             & (self.lineup.match_id.isin(ko_st.index))].copy()
                            lc["ko"] = pd.to_datetime(lc.match_id.map(ko_st), utc=True)
                            lc = lc[lc.ko < pd.Timestamp(kickoff)]
                            miei = lc[lc.player_id == cur]
                            suoi = lc[lc.player_id == opp_cid]
                            incontri = []
                            for m in set(miei["match_id"]) & set(suoi["match_id"]):
                                tm = set(miei.loc[miei.match_id == m, "team_id"])
                                to = set(suoi.loc[suoi.match_id == m, "team_id"])
                                if tm and to and not (tm & to):
                                    incontri.append(m)   # stessa panchina = dato anomalo
                            if incontri:
                                ris = self.risultati_uniti
                                gare = ris[(ris.match_id.isin(incontri))
                                           & (ris.status == "finished")]
                                w = d = l = 0
                                for r in gare.itertuples(index=False):
                                    tm = set(miei.loc[miei.match_id == r.match_id, "team_id"])
                                    gf, ga = ((r.home_goals, r.away_goals) if r.home_id in tm
                                              else (r.away_goals, r.home_goals))
                                    if pd.isna(gf) or pd.isna(ga):
                                        continue
                                    if gf > ga:
                                        w += 1
                                    elif gf == ga:
                                        d += 1
                                    else:
                                        l += 1
                                n_inc = w + d + l
                                if n_inc:
                                    out["coach_vs_coach_line"] = (
                                        f"un solo incrocio in panchina con {opp_coach['name']}: "
                                        f"{w}V {d}N {l}P" if n_inc == 1 else
                                        f"incroci in panchina con {opp_coach['name']}: "
                                        f"{w}V {d}N {l}P su {n_inc} gare")
            # La permanenza dichiara anche **da quando**: la data della prima gara in
            # archivio (o dell'ultima del predecessore) è nei Parquet e toglie l'ambiguità
            # del «da N gare» senza finestra temporale (`docs/78` §12).
            ct_d = self.lineup[(self.lineup.team_id == team_id) & (self.lineup.role == "coach")]
            if not ct_d.empty:
                ko_d = (self.fixtures.drop_duplicates("match_id").set_index("match_id")["utc_kickoff"]
                        if not self.fixtures.empty else pd.Series(dtype="datetime64[ns, UTC]"))
                ct_d = ct_d[ct_d.match_id.isin(ko_d.index)].copy()
                ct_d["ko"] = pd.to_datetime(ct_d.match_id.map(ko_d), utc=True)
                ct_d = ct_d[ct_d.ko <= pd.Timestamp(kickoff)]
            if coach.get("prev_name"):
                dal = None
                if not ct_d.empty:
                    prec = ct_d[ct_d.player_id != coach.get("id")]
                    if not prec.empty:
                        dal = _ggmm_cella(prec["ko"].max())
                out["tenure_line"] = (
                    f"panchina nuova: {coach['matches']}ª gara dal subentro "
                    f"a {coach['prev_name']}" + (f" (dopo la gara del {dal})" if dal else ""))
            else:
                dal = None
                if not ct_d.empty and pd.notna(coach.get("id")):
                    same = ct_d[ct_d.player_id == coach["id"]]
                    if not same.empty:
                        dal = _ggmm_cella(same["ko"].min())
                out["tenure_line"] = (
                    f"panchina invariata da {coach['matches']} "
                    f"{'gara' if coach['matches'] == 1 else 'gare'} nel nostro archivio"
                    + (f" (dal {dal})" if dal else ""))
        # ---- posta in gioco di classifica + posizione virtuale -------------------------------
        st = self.standing(team_name)
        if st and not self.fm_standings.empty:
            code = st.get("league_code")
            tab = self.fm_standings[self.fm_standings.league_code == code] if code else self.fm_standings
            tab = tab.drop_duplicates("team_id")
            n_teams = len(tab)
            if n_teams >= 4 and st.get("points") is not None and not pd.isna(st["points"]):
                pts, gd, rank = int(st["points"]), int(st.get("goal_diff") or 0), int(st["rank"])
                releg_start = n_teams - 2 if n_teams == 20 else n_teams - 1
                last_safe = releg_start - 1
                if n_teams == 18 and code in {"GER1", "FRA1", "NED1", "POR1"}:
                    last_safe -= 1  # il 16º è lo spareggio, il 15º l'ultima salvezza diretta
                by_rank = tab.set_index("rank")
                if releg_start in by_rank.index and rank < releg_start:
                    marg = pts - int(by_rank.loc[releg_start, "points"])
                    gap_rel = (f"{marg} {'punto' if marg == 1 else 'punti'} sopra la zona "
                               f"retrocessione" if marg > 0 else "a pari punti con la zona retrocessione")
                elif rank >= releg_start and last_safe in by_rank.index:
                    need = int(by_rank.loc[last_safe, "points"]) - pts
                    if need > 0:
                        gap_rel = f"{need} {'punto' if need == 1 else 'punti'} dalla salvezza diretta"
                    elif need == 0:
                        # Il rango resta in zona retrocessione: pari punti non significa salva.
                        gap_rel = f"a pari punti con il {last_safe}º posto (salvezza diretta)"
                    else:
                        # Classifica non monotona per punti: non inventare una distanza o salvezza.
                        gap_rel = "in zona retrocessione diretta"
                else:
                    gap_rel = None
                ucl_n = self.ucl_spots(code)
                if ucl_n is not None and ucl_n in by_rank.index:
                    if rank <= ucl_n:
                        # «in zona UCL (prime N)» e non «in zona Europa»: la riga sopra
                        # stampa «UCL (prime N) X%», e con 4 posti il 4º posto È la
                        # Champions — la vecchia etichetta si contraddiceva da sola su 23
                        # celle delle 4 leghe a 4 posti (`docs/78` §2). L'etichetta è
                        # composta da `ucl_label` (fonte unica): con un solo posto (POR1)
                        # diventa «in zona UCL (1ª)», non «in zona UCL (prime 1)»
                        # (`docs/102`, misurato il 2026-10-13).
                        gap_eur = "in zona " + ucl_label(ucl_n)
                    else:
                        ge = int(by_rank.loc[ucl_n, "points"]) - pts
                        gap_eur = (
                            f"{ge} {'punto' if ge == 1 else 'punti'} dal {ucl_n}º posto"
                            if ge > 0 else f"a pari punti col {ucl_n}º posto"
                        )
                else:
                    gap_eur = None
                # concordanza: «1º con 1 punti» non è italiano; due righe più sopra lo stesso
                # file concordava già «1 punto / 2 punti dal Nº posto» (audit 18/09/2026)
                parts = [f"{rank}º con {it_plural(pts, 'punto', 'punti')}"]
                if gap_rel:
                    parts.append(gap_rel)
                if gap_eur:
                    parts.append(gap_eur)
                out["table_line"] = " · ".join(parts)

                def _virtual(my_delta: int, opp_delta: int) -> int:
                    """Posizione virtuale se questa partita finisce così.

                    I punti del risultato vanno applicati a **entrambe** le squadre di questa
                    partita: nella sconfitta l'avversaria incassa i 3 punti e può scavalcare —
                    il vecchio calcolo li lasciava fermi e su 36 celle su 208 la posizione
                    stampata era una in più del vero (`docs/78` §1). Le altre gare restano in
                    sospeso e la differenza reti è quella attuale (il margine del risultato
                    non è noto).
                    """
                    my = pts + my_delta
                    better = 0
                    for r in tab.itertuples(index=False):
                        rid = int(r.team_id)
                        if rid == int(st.get("team_id", -1)):
                            continue
                        op = int(r.points) + (opp_delta if rid == int(opp_id) else 0)
                        og = int(r.goal_diff or 0)
                        if op > my or (op == my and og > gd):
                            better += 1
                    return better + 1

                pw, pn, pl = _virtual(3, 0), _virtual(1, 1), _virtual(0, 3)
                out["virtual_line"] = (f"con una vittoria {pw}º · con un pareggio {pn}º · "
                                       f"con una sconfitta {pl}º "
                                       f"(classifica virtuale, altre gare in sospeso)")
        if all(out[k] is None for k in ("coach", "stakes", "avg_age", "table_line", "virtual_line")):
            return None
        return out

    # ---- clima del club (docs/21 P2-6, direttiva «sezioni utilissime») ------------------------
    # Soglie dichiarate e pubblicate nella nota della card: niente punteggio sintetico,
    # ogni riga è un fatto misurato col proprio criterio (regola B8: prima si dimostra).
    MOOD_LOSS_STREAK = 3        # perse consecutive → «crisi di risultati»
    MOOD_NOWIN = 4              # gare senza vittoria → «non vince da»
    MOOD_UNBEATEN = 5           # gare senza sconfitte → clima sereno
    MOOD_DRY = 3                # gare consecutive senza segnare
    # Le strisce si contano sull'**intera stagione** di campionato, non sulla finestra di
    # cinque gare di `form()`: con `tail(5)` ogni striscia più lunga usciva come «5», un
    # pavimento travestito da numero (misurato il 2026-10-11: 14 celle su 82 schede —
    # Inter «imbattuta da 5» contro 6 vere, Barcelona «5» contro 8; docs/81 §1).
    MOOD_STREAK_N = 60          # abbastanza per una stagione intera (max 38 gare di lega)
    # «Panchina nuova» solo se l'allenatore è in carica da poche gare: la stessa soglia della
    # voce «Panchina nuova» in «Da sapere» (`news_sapere`, ≤3) e del conteggio stampato in
    # «Panchina e posta in gioco». Senza soglia la riga restava accesa per tutta la stagione
    # (misurato il 2026-10-11: Estrela da Amadora, 7ª gara dal subentro; docs/81 §3).
    MOOD_COACH_NEW = 3
    # lo scarto punti−xPTS non ha più una soglia propria: usa la banda di rumore misurata
    # (`XPTS_NOISE_SD`, `xpts_reading`), la stessa della card «Le due squadre» e della
    # narrativa pre-partita — docs/64 §2.2
    MOOD_ABSENT_N = 4           # assenti → infermeria pesante
    MOOD_ABSENT_STARTERS = 2    # titolari abituali fuori → infermeria pesante
    MOOD_ABSENT_CONTRIB = 0.5   # xG+xA/gara portati via dagli assenti
    MOOD_REST_SHORT = 3         # giorni di riposo → corto
    MOOD_REST_VERY_SHORT = 2    # ≤2 → bad, 3 → warn
    MOOD_CONGEST_DAYS = 10      # finestra di congestione
    MOOD_CONGEST_N = 3          # gare giocate nella finestra → congestione
    MOOD_HEAVY_DEFEAT = 3       # scarto di una sconfitta → «sconfitta pesante»

    # ---- clima del club, secondo blocco (docs/82 §5, opzione A): la settimana secondo la
    # stampa e la pressione da aspettative. La card «Stato della squadra» (ex «Clima del club»,
    # rinominata l'11/10/2026) tiene forma, disponibilità e calendario; qui entrano l'ambiente
    # e le aspettative, che sono un'altra cosa e avevano un nome sbagliato.
    CLIMA_SETTIMANA = 7         # giorni di finestra prima del fischio d'inizio
    CLIMA_CALDA_N = 3           # voci di pressione in 7 giorni → «settimana calda»
    CLIMA_VALORE_MIN = 3        # gare minime con valore dei titolari per entrare nel rango
    CLIMA_VALORE_MIN_LEGA = 8   # squadre minime nel rango di lega, altrimenti niente riga
    CLIMA_VALORE_DELTA = 5      # |classifica − rango per valore| → riga di aspettative
    # temi di clima: quelli di ambiente. Infortuni, squalifiche e mercato hanno le loro card e
    # non si contano qui (docs/30: un dato in un posto); squadra/dichiarazioni/club sono troppo
    # generici (misurato il 2026-10-11: 156+91+38 voci su 14 giorni, senza potere di clima).
    CLIMA_TEMI = ("allenatore", "spogliatoio", "societa", "tifo", "stadio", "fuoricampo")
    # sottoinsieme che misura **pressione**: panchina, spogliatoio, società, tifoseria. Stadio e
    # fuori dal campo sono ambiente, non tensione (misura: con questa soglia si accendono 22
    # celle su 154, `docs/82` §4a).
    CLIMA_PRESSIONE = ("allenatore", "spogliatoio", "societa", "tifo")
    # Le voci **elencate** (l'elenco è la prova dei conteggi, richiesta dall'utente l'11/10/2026):
    # si pubblicano le più recenti fino a questo tetto per squadra; oltre, il resto è dichiarato
    # col numero (`elencate`/`oltre`). Oggi il massimo osservato è 19 su un lato, quindi il tetto
    # non taglia nulla: è una guardia, non una regola di pubblicazione.
    CLIMA_VOCI_MAX = 24
    #: Il «fatto della settimana»: fra le voci contate, quella che pesa di più. Il peso è
    #: quello dichiarato dei temi (`TOPIC_WEIGHTS`: 5 panchina/spogliatoio/società, 4 fuori
    #: dal campo, 3 tifoseria/stadio) più 3 se il titolo dice un **fatto grave** — scontri,
    #: daspo, sciopero, esonero, inchiesta, debiti… —, non un'opinione: a +2 lo sciopero
    #: della curva pareggiava con una voce di società qualunque e decideva l'ora, non il fatto.
    #: A parità di peso, la più recente. Il riconoscitore è
    #: :func:`fda.sources.news.fatto_grave` — una sola copia della lista, e **senza** le
    #: citazioni fra virgolette: «Esonero Inter? Ho vacillato» è la frase di un altro club,
    #: non un fatto di questo (`docs/83` §4). Verificata dall'oracolo [49].
    #: Peso minimo per pubblicare un «fatto della settimana»: 4 = fuori dal campo, 5 = panchina,
    #: spogliatoio, società, oppure 3 + fatto grave. Il solo tema di tifoseria o di stadio
    #: (peso 3) non basta: misurato l'11/10/2026 sugli 8 lati che pubblicavano un fatto di peso
    #: 3, erano tutti cose che non spostano nulla — una petizione dei tifosi per una maglia
    #: ritirata, un listicle «le 10 migliori vittorie», «polemiche dei tifosi sui social», un
    #: incontro politico sullo stadio — e nessuno di quei lati aveva un fatto più pesante da
    #: mettere al posto loro: la riga esce solo quando c'è davvero qualcosa, altrimenti tace
    #: (`docs/83` §4).
    CLIMA_FATTO_MIN = 4

    def ultima_gara_campionato(self, team_id: int, kickoff: datetime) -> dict[str, Any] | None:
        """L'ultima gara di **campionato** prima di ``kickoff``: punteggio, sconfitta, espulsioni.

        Serve ai due segnali di «Clima del club» introdotti il 2026-10-11 (`docs/81` §9): una
        sconfitta per 3+ gol è uno shock di morale che la forma («P») non racconta, e
        un'espulsione spiega perché la squadra ha chiuso in inferiorità numerica (e chi è
        squalificato per questa gara). I cartellini vengono da ``events`` (FotMob, la stessa
        fonte della cronaca della scheda); il match_id non esce dal calendario di lega, quindi
        il perimetro è il campionato — lo stesso delle strisce. Con la tabella eventi assente,
        o senza quella partita, il solo segnale delle espulsioni manca (mai inventato).
        """
        fx = self.fixtures
        if fx.empty or "utc_kickoff" not in fx.columns:
            return None
        d = fx.assign(_ko=pd.to_datetime(fx.utc_kickoff, utc=True, errors="coerce"))
        d = d[(d.status == "finished") & (d._ko < pd.Timestamp(kickoff))
              & ((d.home_id == team_id) | (d.away_id == team_id))]
        if d.empty:
            return None
        r = d.loc[d._ko.idxmax()]
        casa = int(r.home_id) == int(team_id)
        gf, ga = (r.home_goals, r.away_goals) if casa else (r.away_goals, r.home_goals)
        if pd.isna(gf) or pd.isna(ga):
            return None
        out: dict[str, Any] = {"gf": int(gf), "ga": int(ga),
                               "pesante": int(ga) - int(gf) >= self.MOOD_HEAVY_DEFEAT,
                               "espulsione": None}
        if self.events.empty or not {"match_id", "card", "is_home"} <= set(self.events.columns):
            return out
        ev = self.events[(self.events.match_id == int(r.match_id))
                         & self.events.card.astype(str).str.lower().isin(("red", "yellowred"))
                         & self.events.is_home.notna()
                         & (self.events.is_home.astype(bool) == casa)]
        if ev.empty:
            return out
        ev = ev.sort_values(["minute", "minute_added"], kind="stable")
        m = ev.iloc[0]
        minuto = None
        if pd.notna(m.get("minute")):
            extra = m.get("minute_added")
            coda = f"+{int(extra)}" if pd.notna(extra) and float(extra) > 0 else ""
            minuto = f"{int(m.minute)}{coda}'"
        out["espulsione"] = minuto or ""
        return out

    def club_mood(self, match_id: int, team_id: int, team_name: str,
                  kickoff: datetime) -> list[dict[str, Any]]:
        """Il «clima del club» come fatti misurati, non come aggettivi.

        Segnali derivati solo da dati già raccolti (forma, xPTS, panchina, infermeria,
        riposo e congestione anche coppe), ognuno con la propria soglia dichiarata nella
        nota della card; toni: ``bad`` (allarme), ``warn`` (attenzione), ``good`` (sereno).
        **Perimetro dichiarato** (`docs/81` §2): le strisce contano le sole gare di
        campionato — la stessa base della riga «Forma» — mentre riposo e congestione
        includono le coppe; le righe lo dicono («in campionato») perché con le coppe dentro
        la stessa squadra avrebbe un altro verdetto su 22 celle su 154 (misurato).
        Soglia riposo: corto da ≤3 giorni (``MOOD_REST_SHORT``); la ricerca PubMed indica un
        aumento del rischio di infortunio già da ≤4 giorni (RR 1,32 vs ≥6), quindi la soglia
        pubblicata è la fascia più corta e conservativa — l'ambiguità sta nella nota, non in
        un numero.
        Se nessun segnale supera le soglie la squadra resta senza righe: la card lo dice
        («nessun segnale anomalo») invece di inventare un clima neutro a parole.
        """
        out: list[dict[str, Any]] = []
        # stagione intera, non `tail(5)`: vedi `MOOD_STREAK_N`
        f = self.form(team_id, kickoff, n=self.MOOD_STREAK_N)
        seq = [r["res"] for r in f]
        lose = nowin = unbeaten = dry = 0
        for r in reversed(seq):
            if r == "P":
                lose += 1
            else:
                break
        for r in reversed(seq):
            if r == "V":
                break
            nowin += 1
        for r in reversed(seq):
            if r == "P":
                break
            unbeaten += 1
        for r in reversed(f):
            if r["gf"] == 0:
                dry += 1
            else:
                break
        if lose >= self.MOOD_LOSS_STREAK:
            out.append({"tone": "bad",
                        "text": f"crisi di risultati: {lose} sconfitte consecutive in campionato"})
        elif nowin >= self.MOOD_NOWIN:
            nd = sum(1 for r in seq[-nowin:] if r == "N")
            out.append({"tone": "warn",
                        "text": f"non vince da {nowin} gare in campionato ({nd} N, {nowin - nd} P)"})
        elif unbeaten >= self.MOOD_UNBEATEN:
            out.append({"tone": "good",
                        "text": f"imbattuta da {unbeaten} gare in campionato: clima di fiducia"})
        if dry >= self.MOOD_DRY:
            out.append({"tone": "bad",
                        "text": f"attacco a secco: {dry} gare senza segnare in campionato"})
        # Ultima gara di campionato (`docs/81` §9): la forma mostra l'esito («P»), non la sua
        # gravità né cosa è successo in campo. Due fatti misurati e non pubblicati altrove:
        # una sconfitta per 3+ gol (shock di morale) e un'espulsione (inferiorità numerica,
        # e il giocatore salta questa partita). Soglie e perimetro nella nota della card.
        ult = self.ultima_gara_campionato(team_id, kickoff)
        if ult:
            if ult["pesante"]:
                out.append({"tone": "warn",
                            "text": f"sconfitta pesante nell'ultima gara di campionato: "
                                    f"{ult['gf']}-{ult['ga']}"})
            if ult["espulsione"]:
                al = f" al {ult['espulsione']}" if ult["espulsione"] else ""
                out.append({"tone": "warn",
                            "text": f"espulsione nell'ultima gara di campionato{al}"})
        xg = self.season_xg(team_name, team_id, kickoff)
        if xg and (lettura := xg.get("xpts_read")) and lettura.get("verdict") in ("sopra", "sotto"):
            # M2 (`docs/55` §6, regola di `docs/30`): il numero sta **solo** nella card della
            # squadra («xPTS vs punti reali»); qui resta il segnale, col rimando.
            # docs/64 §2.2: la soglia è la banda di rumore misurata (1σ = 1,13×√gare), la
            # stessa che usano la card e la narrativa — prima qui c'era un ±2 fisso.
            if lettura["verdict"] == "sotto":
                out.append({"tone": "warn",
                            "text": "raccoglie meno punti di quanto crea (xPTS): calo di "
                                    "concretezza o sfortuna — i numeri in «Le due squadre»"})
            else:
                out.append({"tone": "warn",
                            "text": "rende più di quanto crea (xPTS): rendimento sopra la "
                                    "qualità del gioco, regressione possibile — i numeri in "
                                    "«Le due squadre»"})
        coach = self.coach(team_id, kickoff)
        if coach and coach.get("prev_name") and (coach.get("matches") or 0) <= self.MOOD_COACH_NEW:
            # Il numero (quale gara dal subentro, e da chi) è un dato della card «Panchina e
            # posta in gioco»: qui resta il segnale, col rimando — stesso schema del segnale
            # xPTS due righe sopra (docs/30, e docs/78 §4 per la misura: 11 schede
            # ripetevano lo stesso conteggio in due card della stessa pagina).
            out.append({"tone": "warn",
                        "text": "panchina nuova: il cambio di allenatore è una variabile di "
                                "shock — i dettagli in «Panchina e posta in gioco»"})
        ab = self.absences_weight(match_id, team_id)
        if ab and (ab["n"] >= self.MOOD_ABSENT_N
                   or ab["starters_out"] >= self.MOOD_ABSENT_STARTERS
                   or (ab.get("contrib_lost_p90") or 0) >= self.MOOD_ABSENT_CONTRIB):
            # concordanza: la soglia di questa riga NON è il numero di assenti (bastano 2
            # titolari abituali fuori, o 0,5 xG+xA/gara in meno), quindi con un solo
            # indisponibile la frase stampava «infermeria pesante: 1 assenti» — il gate
            # verify_site del 19/09/2026 l'ha fermata su partite/5749682.html. È lo stesso
            # helper usato due righe sotto per «di cui 1 titolare abituale».
            # «Infermeria» solo quando fra gli indisponibili ci sono **soli infortuni**:
            # con uno squalificato la parola sarebbe sbagliata (`docs/81` §10, 10 celle
            # dell'archivio al 2026-10-11 contavano almeno una squalifica fra gli assenti).
            tipi = {str(u.get("type") or "").strip().lower()
                    for u in self.unavailable(match_id, team_id)}
            etichetta = "infermeria pesante" if tipi <= {"infortunio"} else "assenze pesanti"
            bits = [etichetta + ": " + it_plural(ab["n"], "assente")]
            if ab["starters_out"]:
                # concordanza: con un solo titolare «di cui 1 titolari abituali» non è italiano
                # (25 occorrenze su 22 schede, audit 18/09). it_plural è lo stesso helper che
                # match.html:284 e _sapere_assenze usano già per la stessa frase.
                bits.append("di cui " + it_plural(ab["starters_out"], "titolare abituale",
                                                  "titolari abituali"))
            if ab.get("contrib_lost_p90"):
                bits.append(f"≈ {str(round(ab['contrib_lost_p90'], 1)).replace('.', ',')} "
                            f"xG+xA a partita in meno")
            value = sum(u.get("value") or 0 for u in self.unavailable(match_id, team_id))
            if value >= 30_000_000:
                # stesso formattatore degli importi di mercato (docs/24 §4): «148 M€»,
                # non un arrotondamento a parte che sotto il milione stamperebbe «0».
                bits.append(f"≈ {self.fee_it(value)} di mercato ai box")
            out.append({"tone": "warn", "text": ", ".join(bits)})
        rest = self.rest_days(team_id, kickoff)
        if rest is not None and rest <= self.MOOD_REST_SHORT:
            cup = self.rest_cup(team_id, kickoff)
            tone = "bad" if rest <= self.MOOD_REST_VERY_SHORT else "warn"
            out.append({"tone": tone,
                        "text": f"riposo corto: {rest} {'giorno' if rest == 1 else 'giorni'}"
                                + (f", con un turno di {cup} in mezzo" if cup else "")})
        src = self._rest_source()
        if not src.empty:
            lo = pd.Timestamp(kickoff) - pd.Timedelta(days=self.MOOD_CONGEST_DAYS)
            rec = src[(src.status == "finished")
                      & (pd.to_datetime(src.utc_kickoff, utc=True) >= lo)
                      & (pd.to_datetime(src.utc_kickoff, utc=True) < pd.Timestamp(kickoff))
                      & ((src.home_id == team_id) | (src.away_id == team_id))]
            if len(rec) >= self.MOOD_CONGEST_N:
                out.append({"tone": "warn",
                            "text": f"congestione: {len(rec)} gare giocate negli ultimi "
                                    f"{self.MOOD_CONGEST_DAYS} giorni"})
        return out

    # ---- clima del club (`docs/82` §5): la settimana della stampa e le aspettative ----------
    def club_week(self, team_id: int, team_name: str, kickoff: datetime,
                  visti: set[str] | None = None) -> dict[str, Any]:
        """La settimana del club secondo la stampa raccolta: i conteggi **e le voci contate**.

        Fino alla mattina dell'11/10/2026 pubblicava solo i conteggi; su richiesta dell'utente
        («rendi in grado il sito di fornirmi queste voci con esattezza cosa dicono») pubblica
        anche **l'elenco delle voci**, che è la prova del numero: titolo, testata, data e link,
        raggruppate per tema, dentro una tendina. Un «15 voci di pressione» che non si può
        aprire non è verificabile dal lettore.

        Regole (misurate e dichiarate nella nota della card):

        - perimetro `kickoff − 7 giorni ≤ data ≤ kickoff`, **lingua italiana** e
          :func:`fda.sources.news.classify_news` negli stessi temi di prima (`CLIMA_TEMI`);
        - **tre gate di pertinenza**, gli stessi tre della card «Vita del club» (`docs/83` §3):
          fonte non a bassa reputazione (``fuori_fonte``), tema **nel titolo** (``fuori_titolo``,
          che è il testo che la card pubblica) e **club nel titolo** (``fuori_soggetto``) —
          quest'ultimo riconosce anche i nomi d'edicola (`fda.sources.news.soggetto_tokens`:
          «Juve», «Colonia», «Gladbach»). Senza, il 2026-10-11 contavano come clima della Lazio
          due titoli sul Latina e come «fatto» della Juventus un'intervista a un direttore
          sportivo che non nominava la Juventus (misure in `docs/83` §3);
        - **una voce per titolo** (``news_title_key``, la stessa chiave del dedup di
          `team_news`): il 2026-10-11 undici righe dell'archivio erano lo stesso titolo
          ripetuto e gonfiavano i conteggi di 5 lati (97 righe → 86 voci);
        - le voci in ``visti`` (i titoli pubblicati in «Vita del club» sulla stessa pagina)
          escono **marcate**: l'elenco resta completo, ma il lettore sa quali sono già
          raccontate sopra (`docs/30`: qui si contano, lì si raccontano);
        - elenco ordinato dal più recente, con tetto ``CLIMA_VOCI_MAX`` per squadra: oltre il
          tetto il resto è **dichiarato col numero** (``elencate``/``oltre``), mai perso in
          silenzio.

        Soglie (invariate): «settimana calda» da 3 voci di pressione in 7 giorni
        (``CLIMA_CALDA_N``), «pressione in settimana» da 1, «settimana tranquilla» con voci ma
        nessuna di pressione. Zero voci → nessuna riga, e la card lo dice con una frase.
        """
        out: dict[str, Any] = {"righe": [], "voci": 0, "pressione": 0, "temi": [],
                               "vuota": True, "finestra": self.CLIMA_SETTIMANA,
                               "elencate": 0, "oltre": 0, "in_vita": 0,
                               "fuori_fonte": 0, "fuori_titolo": 0, "fuori_soggetto": 0,
                               "fatto": None}
        if self.news_df.empty or "title" not in self.news_df.columns:
            return out
        ko = pd.Timestamp(kickoff)
        pa = pd.to_datetime(self.news_df.published_at, utc=True, errors="coerce")
        df = self.news_df[(self.news_df.team_id == team_id)
                          & (pa >= ko - pd.Timedelta(days=self.CLIMA_SETTIMANA))
                          & (pa <= ko)].assign(pubblicata=pa)
        df = df.dropna(subset=["pubblicata"]).sort_values("pubblicata", ascending=False,
                                                          kind="stable")
        voci: list[dict[str, Any]] = []
        viste: set[str] = set()
        fuori_fonte = 0        # scartate: fonte a bassa reputazione
        fuori_titolo = 0       # scartate: il tema non è nel titolo
        fuori_soggetto = 0     # scartate: il club non è nel titolo
        soggetto = soggetto_tokens(team_name)
        for r in df.itertuples(index=False):
            title = str(getattr(r, "title", "") or "").strip()
            if not title:
                continue
            desc = getattr(r, "description", None)
            desc = "" if desc is None or pd.isna(desc) else str(desc)
            if not is_italian_news(title, desc):
                continue
            fonte = str(getattr(r, "source", "") or "")
            # due gate di pertinenza, gli stessi di «Vita del club» (`docs/83` §2):
            # la fonte a bassa reputazione (fan site, fantacalcio, aggregatori) e il tema
            # **nel titolo** — che è il testo che la card pubblica: una citazione di un
            # altro club o una lista TV non fa «clima» solo perché il brano la contiene.
            if is_low_reputation(fonte):
                fuori_fonte += 1
                continue
            chiave, _prova = classify_news(title, "", fonte)
            if chiave not in self.CLIMA_TEMI:
                fuori_titolo += 1
                continue
            # il club nel titolo e non come oggetto altrui: una notizia della stessa città
            # o dello stesso giro (il Latina per la Lazio, un'altra panchina per il Torino,
            # il Real Madrid «a pochi giorni dalla Roma») non è la settimana di questa
            # squadra. Con l'insieme vuoto il nome non identifica nessuno (nomi finti delle
            # prove) e il gate non giudica: lasciar passare è l'errore minore.
            if not club_nel_titolo(title, soggetto):
                fuori_soggetto += 1
                continue
            tk = news_title_key(title)
            if not tk or tk in viste:
                continue          # lo stesso titolo due volte non è una voce in più
            viste.add(tk)
            url = str(getattr(r, "url", "") or "")
            voci.append({"key": chiave, "title": title, "url": url, "source": fonte,
                         "published_at": getattr(r, "pubblicata", None),
                         "in_vita": bool(visti) and tk in visti})
        conta: Counter[str] = Counter(v["key"] for v in voci)
        pressione = sum(conta[k] for k in self.CLIMA_PRESSIONE)
        ordine = {k: i for i, k in enumerate(self.CLIMA_TEMI)}
        temi = sorted(conta, key=lambda k: (-conta[k], ordine[k]))
        elencate = voci[: self.CLIMA_VOCI_MAX]
        per_tema: dict[str, list[dict[str, Any]]] = {}
        for v in elencate:
            per_tema.setdefault(v["key"], []).append(v)

        def dettaglio(chiavi: list[str]) -> str:
            return " · ".join(f"{TOPIC_LABELS.get(k, k).lower()} {conta[k]}" for k in chiavi)

        righe: list[dict[str, Any]] = []
        if pressione >= self.CLIMA_CALDA_N:
            righe.append({"tone": "bad",
                          "text": f"settimana calda: {pressione} voci di pressione in "
                                  f"{self.CLIMA_SETTIMANA} giorni "
                                  f"({dettaglio([k for k in temi if k in self.CLIMA_PRESSIONE])})"})
        elif pressione:
            righe.append({"tone": "warn",
                          "text": f"pressione in settimana: {it_plural(pressione, 'voce')} "
                                  f"({dettaglio([k for k in temi if k in self.CLIMA_PRESSIONE])})"})
        elif len(voci):
            righe.append({"tone": "good",
                          "text": f"settimana tranquilla: {it_plural(len(voci), 'voce')}, "
                                  f"nessuna di pressione ({dettaglio(temi)})"})
        temi_out = [{"key": k, "label": TOPIC_LABELS.get(k, k), "n": int(conta[k]),
                     "voci": per_tema.get(k, [])} for k in temi]
        # il fatto della settimana: peso del tema + 2 se il titolo dice un fatto grave,
        # a parità la voce più recente (l'elenco è già ordinato per data decrescente)
        fatto = None
        if voci:
            def _peso(v: dict[str, Any]) -> int:
                return (TOPIC_WEIGHTS.get(v["key"], 1)
                        + (3 if fatto_grave(v["title"]) else 0))
            # solo se pesa abbastanza: tifoseria o stadio da soli non sono «il fatto»
            # (`CLIMA_FATTO_MIN`). A parità vince la più recente: `max` tiene il primo e
            # l'elenco è già ordinato per data decrescente.
            pesante = max((v for v in voci if _peso(v) >= self.CLIMA_FATTO_MIN),
                          key=_peso, default=None)
            if pesante is not None:
                fatto = {k: pesante[k] for k in ("title", "url", "source", "published_at",
                                                 "key") if k in pesante}
        out.update({"righe": righe, "voci": len(voci), "pressione": pressione,
                    "temi": temi_out, "vuota": not voci,
                    "elencate": sum(len(t["voci"]) for t in temi_out),
                    "oltre": len(voci) - sum(len(t["voci"]) for t in temi_out),
                    "in_vita": sum(1 for v in elencate if v["in_vita"]),
                    "fuori_fonte": fuori_fonte, "fuori_titolo": fuori_titolo,
                    "fuori_soggetto": fuori_soggetto, "fatto": fatto})
        return out

    def expectation_gap(self, team_id: int, team_name: str,
                        kickoff: datetime) -> dict[str, Any] | None:
        """Pressione da aspettative: rango della rosa per **valore dei titolari** vs classifica.

        La definizione operativa di pressione che non dipende dalla stampa (parità piena fra
        le 7 leghe, `docs/82` §4b): il valore dei titolari di ogni gara è già in
        ``match_info`` (mediana sulle gare finite **prima** di questa partita, la stessa
        regola «fermi alla vigilia» del resto della scheda), la classifica viene dallo stesso
        snapshot usato da «Panchina e posta in gioco». Si pubblica solo se lo scarto fra
        posizione in classifica e rango per valore è di almeno ``CLIMA_VALORE_DELTA``
        posizioni — sotto quella soglia è rumore (misurato: con la soglia a 5 si accendono
        58 celle su 154, 27 sotto le attese e 31 sopra; scarto mediano |Δ| = 3).

        Servono almeno ``CLIMA_VALORE_MIN`` gare misurate per entrare nel rango e
        ``CLIMA_VALORE_MIN_LEGA`` squadre classificate nella lega: con meno, il rango è un
        caso e la riga non esce (la card dichiara la soglia, non l'assenza).
        """
        if self.info.empty or self.fm_standings.empty:
            return None
        cols = ("home_starters_value_eur", "away_starters_value_eur")
        if any(c not in self.info.columns for c in cols):
            return None
        st = self.standing(team_name)
        if not st or st.get("league_code") is None or st.get("rank") is None:
            return None
        code = str(st["league_code"])
        fin = self._gare_finite(kickoff)
        if fin.empty or "match_id" not in fin.columns:
            return None
        info = self.info[self.info.match_id.isin({int(x) for x in fin.match_id})]
        if info.empty:
            return None
        valori: dict[int, list[float]] = {}
        for r in info.itertuples(index=False):
            for tid, col in ((int(r.home_id), cols[0]), (int(r.away_id), cols[1])):
                v = getattr(r, col, None)
                if v is None or pd.isna(v):
                    continue
                try:
                    fv = float(v)
                except (TypeError, ValueError):
                    continue
                if fv > 0:
                    valori.setdefault(tid, []).append(fv)
        medie = {t: float(pd.Series(v).median()) for t, v in valori.items()
                 if len(v) >= self.CLIMA_VALORE_MIN}
        lega = self.fm_standings[self.fm_standings.league_code == code].drop_duplicates("team_id")
        in_lega = sorted({int(t) for t in lega.team_id} & set(medie))
        if team_id not in medie or len(in_lega) < self.CLIMA_VALORE_MIN_LEGA:
            return None
        ordinati = sorted(in_lega, key=lambda t: (-medie[t], t))
        rango = ordinati.index(team_id) + 1
        posizione = int(st["rank"])
        delta = posizione - rango
        if abs(delta) < self.CLIMA_VALORE_DELTA:
            return None
        return {"rango": rango, "posizione": posizione, "delta": delta, "n": len(ordinati),
                "soglia": self.CLIMA_VALORE_DELTA, "gare": len(valori[team_id])}

    def club_climate(self, team_id: int, team_name: str, kickoff: datetime,
                     visti: set[str] | None = None) -> dict[str, Any]:
        """La card «Clima del club» per una squadra: settimana della stampa + aspettative.

        Le due parti rispondono alle stesse domande per tutte e 7 le leghe nel modo possibile:
        la stampa dove c'è (col vuoto dichiarato dove non c'è), le aspettative sempre, perché
        i numeri sono nostri. Le righe escono nell'ordine di lettura: prima la settimana
        (l'ambiente vissuto), poi la pressione da aspettative (la distanza dalle risorse).
        """
        sett = self.club_week(team_id, team_name, kickoff, visti=visti)
        righe = list(sett["righe"])
        gap = self.expectation_gap(team_id, team_name, kickoff)
        if gap:
            if gap["delta"] > 0:
                righe.append({"tone": "warn",
                              "text": f"pressione da aspettative: rosa da {gap['rango']}ª per "
                                      f"valore dei titolari, in classifica {gap['posizione']}ª"})
            else:
                righe.append({"tone": "good",
                              "text": f"sopra le attese: in classifica {gap['posizione']}ª con una "
                                      f"rosa da {gap['rango']}ª per valore dei titolari"})
        return {"righe": righe, "vuota": sett["vuota"], "voci": sett["voci"],
                "pressione": sett["pressione"], "temi": sett["temi"], "gap": gap,
                "finestra": sett["finestra"], "elencate": sett["elencate"],
                "oltre": sett["oltre"], "in_vita": sett["in_vita"], "fatto": sett["fatto"],
                "fuori_fonte": sett["fuori_fonte"], "fuori_titolo": sett["fuori_titolo"],
                "fuori_soggetto": sett["fuori_soggetto"]}

    # ---- tre misure per la card «Fattori» (docs/58 §3-§4): sede, cartellini, arbitro ----------

    def _hist_venue(self) -> pd.DataFrame:
        """Lo specchio dei risultati preparato per lo split di sede (una volta sola).

        ``history.parquet`` nomina le squadre come il mirror dei risultati, non come FotMob: i
        nomi passano da :func:`canonical`, la stessa normalizzazione usata dai modelli, così
        «Nottm Forest» del calendario e «Nott'm Forest» dello specchio sono la stessa squadra.
        Senza quel passaggio lo split di sede copriva 31 gare su 67 invece di 48.
        """
        if self._hist_venue_df is not None:
            return self._hist_venue_df
        h = self.history
        if h.empty or not {"home", "away", "date", "home_goals", "away_goals"} <= set(h.columns):
            self._hist_venue_df = pd.DataFrame()
            return self._hist_venue_df
        # ``league_key`` serve al riferimento di lega della riga di sede (docs/59): senza, il PPG
        # della squadra è un numero assoluto che il lettore non sa collocare.
        has_lg = "league_key" in h.columns
        d = h[["home", "away", "date", "home_goals", "away_goals"]
              + (["league_key"] if has_lg else [])].copy()
        d["date"] = pd.to_datetime(d["date"], utc=True)
        d["hc"] = d["home"].map(canonical)
        d["ac"] = d["away"].map(canonical)
        pari = d.home_goals == d.away_goals
        d["ph"] = np.where(d.home_goals > d.away_goals, 3, np.where(pari, 1, 0))
        d["pa"] = np.where(d.away_goals > d.home_goals, 3, np.where(pari, 1, 0))
        keep = ["date", "hc", "ac", "ph", "pa"] + (["league_key"] if has_lg else [])
        self._hist_venue_df = d[keep].dropna(subset=["date"])
        return self._hist_venue_df

    def venue_form(self, team_name: str, kickoff: datetime) -> dict[str, Any] | None:
        """Punti/gara **in casa** e **in trasferta** nei ``FACTOR_VENUE_WINDOW`` giorni precedenti.

        Ritorna ``{"casa": (pt/gara, n_gare), "trasferta": (pt/gara, n_gare)}`` per le sedi con
        almeno una gara nella finestra; ``None`` se la squadra non compare. La finestra finisce
        al calcio d'inizio, quindi nessuna gara futura entra nel numero.

        Perché lo specchio e non la stagione in corso: a ottobre ogni squadra ha 2-3 gare
        casalinghe giocate, e un PPG su due gare è rumore (3,00 per chi ha vinto l'unica). Su
        365 giorni le gare per sede sono ~19, e il confronto «come rende in casa» contro «come
        rende in trasferta l'avversaria» diventa leggibile (misura in `docs/58` §3).
        """
        hv = self._hist_venue()
        if hv.empty:
            return None
        nm = canonical(team_name)
        fine = pd.Timestamp(kickoff)
        if fine.tzinfo is None:
            fine = fine.tz_localize("UTC")
        w = hv[(hv.date >= fine - pd.Timedelta(days=self.FACTOR_VENUE_WINDOW)) & (hv.date < fine)]
        if w.empty:
            return None
        c, t = w[w.hc == nm], w[w.ac == nm]
        out: dict[str, Any] = {}
        if len(c):
            out["casa"] = (float(c.ph.mean()), len(c))
        if len(t):
            out["trasferta"] = (float(t.pa.mean()), len(t))
        # Riferimento di lega (docs/59): il PPG per sede **della stessa lega** nella finestra, così
        # il numero della squadra si legge contro la sua base — 1,22 in casa è sotto la media se la
        # lega sta a 1,55. Senza, la cella dà un valore assoluto che il lettore non sa collocare.
        if "league_key" in w.columns:
            lg = set(c.league_key.dropna()) | set(t.league_key.dropna())
            lw = w[w.league_key.isin(lg)] if lg else w.iloc[:0]
            if len(lw):
                out["lega_casa"] = (float(lw.ph.mean()), len(lw))
                out["lega_trasferta"] = (float(lw.pa.mean()), len(lw))
        return out or None

    def cards_season(self, team_id: int, kickoff: datetime) -> dict[str, Any] | None:
        """Gialli e falli per gara della squadra nelle gare finite della stagione prima del fischio.

        Fonte ``team_stats`` (statistiche gara di FotMob), solo le gare ``finished`` con calcio
        d'inizio precedente: lo stesso vincolo anti-futuro di :meth:`venue_form`.
        """
        if self.team_stats.empty or self.info.empty:
            return None
        ko = pd.Timestamp(kickoff)
        if ko.tzinfo is None:
            ko = ko.tz_localize("UTC")
        fin = self._finite_nel_calendario()
        fin = fin[pd.to_datetime(fin.utc_kickoff, utc=True) < ko]
        if fin.empty:
            return None
        ids = set(fin.match_id.astype(int))
        ts = self.team_stats[(self.team_stats.team_id == team_id)
                             & (self.team_stats.period == "All")
                             & (self.team_stats.match_id.isin(ids))
                             & (self.team_stats.key.isin(["yellow_cards", "fouls"]))]
        if ts.empty:
            return None
        val = ts.assign(v=pd.to_numeric(ts.value, errors="coerce")).dropna(subset=["v"])
        if val.empty:
            return None
        n = int(val.match_id.nunique())
        return {"gialli": float(val.loc[val.key == "yellow_cards", "v"].sum()) / max(n, 1),
                "falli": float(val.loc[val.key == "fouls", "v"].sum()) / max(n, 1),
                "n": n}

    def referee_edge(self, match_id: int) -> dict[str, Any] | None:
        """Profilo arbitrale con lo scarto dalla media di lega delle designazioni in archivio.

        La media di carriera pubblicata dalla fonte **non** è la previsione dei cartellini di
        questa gara (sulle 333 gare in archivio la media dichiarata è 4,12 e quella reale 3,49:
        campionati e stagioni diversi), ma ordina gli arbitri fra loro — ed è quello che la
        card usa, confrontandola con la media delle designazioni della stessa lega.
        """
        prof = self.referee_profile(match_id)
        if not prof:
            return None
        y, ly = _val(prof, "yellows"), _val(prof, "league_yellows")
        if not y or not ly or float(ly) <= 0:
            return None
        return {**prof, "dev": float(y) / float(ly) - 1.0}

    # ---- fattori che spostano la partita (audit 2026-09-20: valore quantitativo pre-partita) ----

    def laboratorio(self, match_id: int, home_id: int, away_id: int, kickoff: datetime,
                    prediction: dict[str, Any] | None) -> dict[str, Any] | None:
        """Il card «laboratorio»: le tre idee misurate e **non usate** su questa partita.

        Raccoglie gli input per-partita (giorni di riposo dal calendario campionato + coppe,
        valore dei titolari da ``match_info``, xG+xA/90 persi dagli indisponibili) e
        delega il what-if a :func:`fda.site.laboratorio.laboratorio`: λ inclinata e 1X2
        ricalcolata con la stessa griglia Dixon-Coles dell'audit, partendo dalla previsione
        **salvata** (il card legge, non scrive).

        La distinzione che conta, qui come altrove: «0 assenti con la distinta pubblicata»
        è uno zero **misurato**, mentre «distinta non pubblicata» è un dato mancante e in
        pagina esce come «dato non disponibile» (regola del progetto, docs/73 §5.3).
        """
        if not prediction:
            return None

        def _perso(tid: int) -> float | None:
            try:
                ab = self.absences_weight(match_id, tid)
            except Exception:
                ab = None
            if ab is not None:
                v = ab.get("contrib_lost_p90")
                try:
                    return float(v) if v is not None else 0.0
                except (TypeError, ValueError):
                    return None
            # nessun indisponibile: se la distinta c'è, è uno zero misurato; altrimenti è
            # un dato che la fonte non pubblica e tale resta (nessuno «0» inventato).
            try:
                if ((self.lineup.match_id == match_id) & (self.lineup.team_id == tid)).any():
                    return 0.0
            except Exception:
                pass
            return None

        hv = av = None
        if not self.info.empty:
            riga = self.info[self.info.match_id == match_id]
            if not riga.empty:
                d = riga.iloc[0].to_dict()
                hv, av = _val(d, "home_starters_value_eur"), _val(d, "away_starters_value_eur")
        try:
            return whatif_laboratorio(
                prediction,
                rest_home=self.rest_days(home_id, kickoff),
                rest_away=self.rest_days(away_id, kickoff),
                valore_home=hv, valore_away=av,
                perso_home=_perso(home_id), perso_away=_perso(away_id),
            )
        except Exception:
            return None

    def fattori_chiave(self, match_id: int, home_id: int, home_name: str, away_id: int, away_name: str,
                       kickoff: datetime, prediction: dict[str, Any] | None) -> dict[str, Any] | None:
        """Fattori quantitativi che spostano la partita: **una riga per fattore**.

        Non tocca la previsione salvata (Dixon-Coles + Elo tilt calibrata): la spiega con numeri
        già raccolti, senza inventare nulla.

        Riscritta il 2026-10-07 (`docs/57` §2) dopo l'audit delle schede pre-partita. I difetti
        misurati nella versione precedente, tutti sulle 66 schede in finestra:

        * le righe erano **una per squadra**: 132 righe «Riposo …» e 82 «Infermeria …», ognuna con
          «—» nella colonna dell'altra squadra e un «Delta» che mescolava unità diverse
          (1,60×, «2 titolari», «21 giorni», «λ × 1,039»);
        * la barra-percentuale accanto al nome non era spiegata da nessuna parte ed era calcolata
          da un numero letto male («-0,9 xG+xA/90» → 0,0): una riga con 5 assenti e -0,9 xG+xA
          usciva al **0%** (`partite/5802947.html`);
        * la riga «Modello statistico» infilava RPS e ξ nelle colonne delle **due squadre**
          (57 schede su 66): non è un confronto fra casa e ospite;
        * il riposo ≥7 giorni scattava su **tutte** le 132 righe (19-23 giorni per ogni squadra
          delle 7 leghe: una sosta di campionato) e dava due verdetti opposti — verde alla casa,
          rosso alla trasferta — per la stessa situazione; una sosta uguale per tutti non sposta
          la partita, e il riposo delle due squadre è già in «Le due squadre»;
        * l'impatto del mercato era una percentuale inventata: ``abs(ratio - 1) * 10``, cioè
          «Casa +48% forza» con un rapporto 5,8× — un numero che nessuno ha misurato.

        Ogni riga ha ora: etichetta, i valori delle **due** squadre, un delta nella sua unità,
        l'impatto in parole e ``help`` (criterio e interpretazione, nel ⓘ). Le soglie stanno
        nelle costanti ``FACTOR_*``, così il testo della card non può raccontarne altre.

        Secondo giro di revisione il 2026-10-08 (`docs/58`), con le misure di
        ``scripts/audit_fattori.py`` sugli archivi già raccolti:

        * due fattori nuovi, entrambi misurati prima di entrare: **Rendimento per sede** (punti
          per gara in casa della casa contro quelli in trasferta dell'ospite, 365 giorni:
          68,2% di vittorie casalinghe con ≥1 punto di differenza, 10,6% nell'altro verso, su
          6.307 gare) e **Disciplina e arbitro** (gialli/gara delle due squadre più lo scarto
          dell'arbitro dalla media di lega: 3,80 gialli/gara degli arbitri sopra la mediana
          dichiarata contro 3,19, su 333 gare);
        * tre candidati **misurati e non pubblicati**, perché la misura non li sostiene: distanza
          della trasferta (punti dell'ospite 1,03-1,38 senza andamento, 375 gare), età media dei
          titolari (correlazione 0,017 con i punti della casa) e turnover per impegno ravvicinato
          (16 sole gare con un impegno entro 3 giorni, e più forti, quindi illeggibili);
        * il **numero di gare** entra nelle celle dei fattori di stagione (PPDA, sede, cartellini):
          a ottobre le medie sono su 5-7 gare e senza il campione il numero sembra più solido di
          quello che è;
        * le soglie dei fattori nuovi sono **misurate**, non scelte a occhio: 0,50 pt/gara di
          differenza di sede separa due schede su tre, 0,8 gialli/gara e ±10% sull'arbitro
          tengono la riga rara (13 schede su 67 con l'arbitro fuori media);
        * l'ordine delle righe è ``FACTOR_PRIORITY`` (fisso e dichiarato in pagina) invece di un
          peso ad hoc che faceva cambiare posizione allo stesso fattore da una scheda all'altra.
        """
        rows: list[dict[str, Any]] = []
        # fattori calcolabili ma sotto soglia: si nominano (con il valore e la soglia) invece
        # di sparire — è il vecchio «Fuori dai sei per impatto», ma per quello che è davvero.
        sotto: list[str] = []

        def _riga(icon: str, label: str, home: str, away: str, delta: str, impact: str,
                  tone: str, weight: float, help_: str) -> None:
            rows.append({"icon": icon, "label": label, "home": home, "away": away,
                         "delta": delta, "impact": impact, "tone": tone,
                         "weight": float(weight), "help": help_})

        def _calma(icon: str, label: str, home: str, away: str, delta: str, soglia: str,
                   help_: str, near: bool) -> None:
            """Fattore calcolato e **sotto soglia**: resta in tabella, grigio o ambra.

            Prima finiva in una frase («Sotto soglia…»), e il lettore non sapeva se il fattore fosse
            stato controllato o fosse mancante. Ora la riga dice «nei parametri» (grigia) o «vicino
            alla soglia» (ambra), con i valori delle due squadre.
            """
            stato = "vicino alla soglia" if near else "nei parametri"
            _riga(icon, label, home, away, delta, f"{stato} · {soglia}",
                  "near" if near else "calm", 0.0, help_)

        # 0. Contesto di classifica e forma recente (era «EPV pre-match»: seconda previsione
        #    col termine di sede costante, declassata a riga di contesto — docs/56 §4)
        try:
            cf = self.classifica_forma(home_name, home_id, away_name, away_id, kickoff)
        except Exception:
            cf = None
        if cf:
            def _cella_contesto(ppg: float, played: int, rank: int, gd3: int) -> str:
                # punti/gara (la classifica normalizzata) con le gare giocate, posizione, e la
                # differenza reti delle ultime 3: prima la cella diceva «6 pt · 1,20/gara · GD3 −4»,
                # con i punti totali che da soli fuorviano e «GD3» che è gergo (docs/59).
                parti = [f"{_f(ppg)} pt/gara ({it_plural(played, 'gara')})"]
                if rank:
                    parti.append(f"{rank}ª")
                parti.append(f"reti ult. 3 {_sgn(gd3, 0)}")
                return " · ".join(parti)
            ind = cf["indice"]
            if abs(ind) < self.FACTOR_CONTEXT_PARITY:
                impatto = f"contesto sostanzialmente pari (indice {_sgn(ind)})"
            else:
                impatto = (f"contesto a favore di {home_name if ind > 0 else away_name} "
                           f"(indice {_sgn(ind)})")
            _riga("📊", "Forma e classifica (contesto)",
                  _cella_contesto(cf["home_ppg"], cf["home_played"], cf["home_rank"], cf["home_gd3"]),
                  _cella_contesto(cf["away_ppg"], cf["away_played"], cf["away_rank"], cf["away_gd3"]),
                  f"PPG {_sgn(cf['ppg_diff'])}",
                  impatto, "neutral", 0.5,
                  "Contesto di classifica e forma recente, non un pronostico. Per squadra: punti "
                  "per gara (la classifica normalizzata per gare giocate; fra parentesi le gare), "
                  "posizione in classifica e differenza reti delle ultime 3 gare («reti ult. 3»). "
                  "Il Delta è lo scarto di punti per gara, sempre dal punto di vista della casa. "
                  "L'indice (da −1 a +1, 0 = pari) combina i tre numeri con pesi dichiarati a mano "
                  f"({cf['pesi']}); sotto ±{_f(self.FACTOR_CONTEXT_PARITY)} il contesto è "
                  "sostanzialmente pari e la riga non dichiara una direzione. È un contesto debole: "
                  "sul backtest fuori campione (5.164 gare) azzecca il favorito nel 49,3% dei casi "
                  "contro il 52,1% del modello pubblicato (scripts/audit_epv.py).")

        # 1. Valore di mercato dei titolari
        try:
            d = _first(self.info[self.info.match_id == match_id])
            home_val = _val(d, "home_starters_value_eur")
            away_val = _val(d, "away_starters_value_eur")
        except Exception:
            home_val = away_val = None
        if home_val and away_val and float(home_val) > 0 and float(away_val) > 0:
            ratio = float(home_val) / float(away_val)
            if ratio >= self.FACTOR_MARKET_RATIO or ratio <= 1 / self.FACTOR_MARKET_RATIO:
                casa = ratio >= 1
                favore = home_name if casa else away_name
                _riga("💰", "Valore di mercato titolari", self.fee_it(home_val), self.fee_it(away_val),
                      f"{_f(ratio if casa else 1 / ratio, 1)}×",
                      f"squilibrio a favore di {favore}", "good" if casa else "bad",
                      max(ratio, 1 / ratio),
                      f"Valore di mercato dei titolari (FotMob): {home_name} {self.fee_it(home_val)} "
                      f"contro {away_name} {self.fee_it(away_val)} — rapporto {_f(ratio, 2)}×. "
                      f"Soglia {_f(self.FACTOR_MARKET_RATIO, 2)}× (o 1/{_f(self.FACTOR_MARKET_RATIO, 2)}×). "
                      + self.market_sentence()
                      + "È un "
                      "prior verificato anche fuori dal nostro archivio (world-cup-predictor: "
                      "Brier 0,612 → 0,591) e non cambia la previsione salvata "
                      "(scripts/audit_fattori.py).")
            else:
                near = max(ratio, 1 / ratio) >= self.FACTOR_NEAR_SHARE * self.FACTOR_MARKET_RATIO
                _calma("💰", "Valore di mercato titolari", self.fee_it(home_val), self.fee_it(away_val),
                       f"{_f(max(ratio, 1 / ratio), 2)}×",
                       f"soglia {_f(self.FACTOR_MARKET_RATIO, 1)}×",
                       "Valore di mercato dei titolari (FotMob), rapporto fra le due formazioni. "
                       f"Soglia {_f(self.FACTOR_MARKET_RATIO, 2)}× (o 1/{_f(self.FACTOR_MARKET_RATIO, 2)}×). "
                       "Sotto la soglia il valore non segnala squilibrio: la riga c'è per dire che il "
                       "dato è stato controllato.", near)
        else:
            sotto.append("valore dei titolari non pubblicato dalla fonte")

        # 2. Indisponibili — una riga con le due squadre (prima: una riga per squadra)
        ab: dict[str, dict[str, Any] | None] = {}
        for side, tid in (("home", home_id), ("away", away_id)):
            try:
                ab[side] = self.absences_weight(match_id, tid)
            except Exception:
                ab[side] = None

        def _distinta(tid: int) -> bool:
            try:
                return bool(((self.lineup.match_id == match_id) & (self.lineup.team_id == tid)).any())
            except Exception:
                return False

        def _cella_assenti(a: dict[str, Any] | None, tid: int) -> str:
            if a is None or not a.get("n"):
                return "0 assenti" if _distinta(tid) else "distinta non pubblicata"
            parti = [it_plural(int(a["n"]), "assente")]
            if a.get("starters_out"):
                parti.append(it_plural(int(a["starters_out"]), "titolare", "titolari"))
            lost = a.get("contrib_lost_p90") or 0
            if lost:
                parti.append(f"\u2212{_f(lost)} xG+xA/90")
            return " · ".join(parti)

        def _sopra_soglia(a: dict[str, Any] | None) -> bool:
            return bool(a and (int(a.get("n") or 0) >= self.FACTOR_ABSENCE_MIN
                               or int(a.get("starters_out") or 0) >= 1
                               or float(a.get("contrib_lost_p90") or 0) >= self.FACTOR_ABSENCE_LOST))

        if _sopra_soglia(ab["home"]) or _sopra_soglia(ab["away"]):
            lh = float((ab["home"] or {}).get("contrib_lost_p90") or 0)
            la = float((ab["away"] or {}).get("contrib_lost_p90") or 0)
            diff = lh - la
            starters_max = max(int((ab["home"] or {}).get("starters_out") or 0),
                               int((ab["away"] or {}).get("starters_out") or 0))
            if lh == 0 and la == 0 and starters_max == 0:
                # la fonte non pubblica i minuti di chi è fuori: nessun impatto misurabile
                tone = "neutral"
                impact = "nessuna stima di rendimento disponibile"
            elif ab["home"] is None or ab["away"] is None:
                lato = "home" if _sopra_soglia(ab["home"]) else "away"
                tone = "bad" if lato == "home" else "good"
                impact = f"pesa su {home_name if lato == 'home' else away_name}"
            elif abs(diff) < self.FACTOR_HEAVY_LOST:
                tone, impact = "neutral", "equilibrio fra le due squadre"
            else:
                tone = "bad" if diff > 0 else "good"
                impact = f"pesa di più su {home_name if diff > 0 else away_name}"
            _riga("🏥", "Indisponibili", _cella_assenti(ab["home"], home_id),
                  _cella_assenti(ab["away"], away_id),
                  f"{_sgn(diff)} xG+xA/90" if ab["home"] is not None and ab["away"] is not None
                  and (lh or la) else "—",
                  impact, tone,
                  max(lh, la) or max(0.6 * starters_max, 0.12 * max(
                      int((ab["home"] or {}).get("n") or 0), int((ab["away"] or {}).get("n") or 0))),
                  "Assenze pesate sui numeri reali di stagione (gol+assist e xG+xA per 90, con la "
                  "stima stabilizzata sotto i 270′): «titolare abituale» = almeno metà dei minuti "
                  "medi per giocatore della squadra. Soglia: 2 assenti, oppure 1 titolare abituale, "
                  f"oppure {_f(self.FACTOR_ABSENCE_LOST)} xG+xA/90 persi. Δ = produzione offensiva "
                  "che manca alla squadra di casa meno quella che manca alla trasferta.")
        else:
            if ab["home"] is not None and ab["away"] is not None:
                lh0 = float(ab["home"].get("contrib_lost_p90") or 0)
                la0 = float(ab["away"].get("contrib_lost_p90") or 0)
                near = any(int((ab[k] or {}).get("n") or 0) >= 1
                           or float((ab[k] or {}).get("contrib_lost_p90") or 0)
                           >= self.FACTOR_NEAR_SHARE * self.FACTOR_ABSENCE_LOST
                           for k in ("home", "away"))
                _calma("🏥", "Indisponibili", _cella_assenti(ab["home"], home_id),
                       _cella_assenti(ab["away"], away_id),
                       f"{_sgn(lh0 - la0)} xG+xA/90" if (lh0 or la0) else "—",
                       f"soglia {self.FACTOR_ABSENCE_MIN} assenti o 1 titolare abituale",
                       "Assenze pesate sui numeri di stagione (gol+assist e xG+xA per 90). Soglia: "
                       f"{self.FACTOR_ABSENCE_MIN} assenti, oppure 1 titolare abituale, oppure "
                       f"{_f(self.FACTOR_ABSENCE_LOST)} xG+xA/90 persi. Sotto soglia la riga dice "
                       "quanti assenti ci sono e quanto pesano.", near)
            else:
                sotto.append("indisponibili non pubblicati (distinta non disponibile)")

        # 3. Riposo — solo quando è **corto** (≤4 giorni): dopo una sosta vale per tutti e non
        #    sposta niente; i giorni delle due squadre sono comunque in «Le due squadre».
        rests: dict[str, int | None] = {}
        for side, tid in (("home", home_id), ("away", away_id)):
            try:
                r = self.rest_days(tid, kickoff)
            except Exception:
                r = None
            rests[side] = None if r is None else int(r)
        rh, ra = rests["home"], rests["away"]
        corti = [s for s in ("home", "away") if rests[s] is not None and rests[s] <= self.FACTOR_REST_SHORT]
        if corti:
            if rh is None or ra is None:
                tone = "bad" if "home" in corti else "good"
            elif len(corti) == 2:
                tone = "neutral"
            else:
                tone = "bad" if corti[0] == "home" else "good"
            nomi = " e ".join(home_name if s == "home" else away_name for s in corti)
            _riga("🛌", "Riposo corto",
                  it_plural(rh, "giorno") if rh is not None else "n.d.",
                  it_plural(ra, "giorno") if ra is not None else "n.d.",
                  f"{_sgn(rh - ra, 0)} {'giorno' if abs(rh - ra) == 1 else 'giorni'}" if rh is not None and ra is not None else "—",
                  f"{nomi} " + ("hanno" if len(corti) == 2 else "ha") + " ≤4 giorni",
                  tone, 2.0 if min(x for x in (rh, ra) if x is not None) <= 2 else 1.5,
                  "Riposo dall'ultima gara (campionato e coppe): sotto i 5 giorni il rischio di "
                  "infortunio muscolare sale (RR 1,32, studio UEFA) e la creazione cala. Soglia "
                  "≤4 giorni. Sull'esito la misura non dà un segnale coerente: su 7.243 gare di 3 "
                  "stagioni la squadra di casa vince il 42,5% con ≥4 giorni di riposo in meno "
                  "(44,8% atteso dalle quote), il 41,6% con 2-3 giorni in più (34,7% atteso) e il "
                  "42,4% con ≥4 giorni in più (46,5% atteso) — segni contraddittori fra i gruppi, "
                  "quindi la riga sta sul rischio infortuni e sulla rotazione, non sul pronostico "
                  "(scripts/audit_fattori.py). Una sosta lunga uguale per le due squadre non è un "
                  "fattore: i giorni di entrambe sono nella card «Le due squadre».")
        else:
            # riga solo se una squadra è vicina alla soglia (ambra). Riposo lungo o normale per
            # entrambe: nella nota «sotto soglia», come da decisione documentata — la stessa sosta
            # non è un fattore (dava verdetti opposti alle due squadre).
            near = (rh is not None and ra is not None
                    and min(rh, ra) <= self.FACTOR_REST_SHORT / self.FACTOR_NEAR_SHARE)
            if near:
                _calma("🛌", "Riposo corto", it_plural(rh, "giorno"), it_plural(ra, "giorno"),
                       f"{_sgn(rh - ra, 0)} {'giorno' if abs(rh - ra) == 1 else 'giorni'}",
                       f"soglia ≤{self.FACTOR_REST_SHORT} giorni",
                       "Riposo dall'ultima gara (campionato e coppe). Sotto i 5 giorni il rischio "
                       "muscolare sale (studio UEFA, RR 1,32). La riga compare quando una squadra "
                       "è vicina alla soglia.", True)
            else:
                rtxt = (" e ".join(it_plural(x, "giorno") for x in (rh, ra)) if rh is not None and ra is not None
                        else "non calcolabile")
                sotto.append(f"riposo {rtxt} (soglia ≤{self.FACTOR_REST_SHORT})")

        # 4. Pressing (PPDA) — una riga, entrambe le colonne (il verso «ospite pressa di più»
        #    scatta quanto quello opposto: la vecchia soglia scritta a mano nel testo diceva
        #    solo ≤0,75× e non copriva il caso, che è la maggioranza delle righe pubblicate).
        try:
            hs = self.season_xg(home_name, home_id, kickoff) or {}
            aws = self.season_xg(away_name, away_id, kickoff) or {}
            if hs.get("ppda") and aws.get("ppda"):
                ratio = float(hs["ppda"]) / float(aws["ppda"])
                if ratio <= self.FACTOR_PRESS_RATIO or ratio >= 1 / self.FACTOR_PRESS_RATIO:
                    # il numero di gare entra in cella: il PPDA è una media di inizio stagione e
                    # su 4 gare si muove molto (docs/58 §2 — prima la cella diceva solo «21,3»)
                    _riga("🔥", "Pressing (PPDA)",
                          f"{_f(hs['ppda'], 1)} ({it_plural(hs.get('played') or 0, 'gara')})",
                          f"{_f(aws['ppda'], 1)} ({it_plural(aws.get('played') or 0, 'gara')})",
                          f"{_f(ratio, 2)}×",
                          f"{home_name if ratio < 1 else away_name} pressa di più", "neutral", 1.2,
                          f"PPDA (passaggi concessi per azione difensiva): più basso = pressing più "
                          f"alto. Valori di stagione di entrambe le squadre (Understat, con il "
                          f"numero di gare in cella): {home_name} {_f(hs['ppda'], 1)} contro "
                          f"{away_name} {_f(aws['ppda'], 1)}. Soglia: rapporto "
                          f"≤{_f(self.FACTOR_PRESS_RATIO, 2)}× (o ≥"
                          f"{_f(1 / self.FACTOR_PRESS_RATIO, 2)}×). Misurato sulle 162 gare in "
                          "archivio con PPDA per entrambe, divise per chi pressa: quando la casa "
                          f"pressa molto più dell'ospite (≤{_f(self.FACTOR_PRESS_RATIO, 2)}×, 40 "
                          "gare) la gara produce 3,43 xG e la casa fa 1,70 punti; quando è l'ospite "
                          f"a pressare molto (≥{_f(1 / self.FACTOR_PRESS_RATIO, 2)}×, 28 gare) gli "
                          "xG sono 3,03 e la casa 1,07; con pressing simile (36 gare) 3,10 xG. Chi "
                          "pressa di più crea più xG ma rischia il contropiede "
                          "(scripts/audit_fattori.py).")
                else:
                    # calcolabile ma vicino alla pari: si dice **anche questo**, altrimenti il
                    # fattore sparisce dalla scheda senza che il lettore possa distinguere
                    # «squadre simili» da «dato mancante» (19 schede su 66 il 7/10/2026).
                    near = (ratio <= self.FACTOR_PRESS_RATIO / self.FACTOR_NEAR_SHARE
                            or ratio >= (1 / self.FACTOR_PRESS_RATIO) * self.FACTOR_NEAR_SHARE)
                    _calma("🔥", "Pressing (PPDA)",
                           f"{_f(hs['ppda'], 1)} ({it_plural(hs.get('played') or 0, 'gara')})",
                           f"{_f(aws['ppda'], 1)} ({it_plural(aws.get('played') or 0, 'gara')})",
                           f"{_f(ratio, 2)}×",
                           f"soglia ≤{_f(self.FACTOR_PRESS_RATIO, 2)}× o ≥{_f(1 / self.FACTOR_PRESS_RATIO, 2)}×",
                           "PPDA (passaggi concessi per azione difensiva): più basso = pressing più alto. "
                           "Valori di stagione di entrambe le squadre (Understat, numero di gare in cella). "
                           "Sotto soglia: pressing simile, nessuna squadra pressa nettamente più dell'altra.",
                           near)
            else:
                sotto.append("pressing non calcolabile")
        except Exception:
            sotto.append("pressing non calcolabile")

        # 5. Rendimento per sede — nuovo (docs/58 §3): come rende la squadra di casa **in casa**
        #    contro come rende l'ospite **in trasferta**. Non è pubblicato in nessun'altra card
        #    («Le due squadre» e «Confronto di stagione» danno i totali, non lo split per sede).
        vf: dict[str, dict[str, Any] | None] = {}
        for side, nm in (("home", home_name), ("away", away_name)):
            try:
                vf[side] = self.venue_form(nm, kickoff)
            except Exception:
                vf[side] = None
        ph = (vf["home"] or {}).get("casa")
        pa = (vf["away"] or {}).get("trasferta")
        # riferimento di lega (docs/59): la base casa/trasferta della stessa lega nella finestra,
        # presa dal lato che ce l'ha (per una gara di campionato è la stessa lega da entrambe).
        vh, va = vf["home"] or {}, vf["away"] or {}
        lc = vh.get("lega_casa") or va.get("lega_casa")
        lt = vh.get("lega_trasferta") or va.get("lega_trasferta")
        if ph and pa and ph[1] >= self.FACTOR_VENUE_MIN and pa[1] >= self.FACTOR_VENUE_MIN:
            diff = ph[0] - pa[0]
            if abs(diff) >= self.FACTOR_VENUE_DELTA:
                casa_meglio = diff > 0
                ch = f"{_f(ph[0])} pt/gara in casa ({it_plural(ph[1], 'gara')}"
                ch += f" · lega {_f(lc[0])}" if lc else ""
                ca = f"{_f(pa[0])} pt/gara in trasferta ({it_plural(pa[1], 'gara')}"
                ca += f" · lega {_f(lt[0])}" if lt else ""
                _riga("🏟", "Rendimento per sede", ch + ")", ca + ")",
                      f"{_sgn(diff)} pt/gara",
                      f"squilibrio di sede a favore di {home_name if casa_meglio else away_name}",
                      "good" if casa_meglio else "bad", 1.0,
                      f"Punti per gara negli ultimi {self.FACTOR_VENUE_WINDOW} giorni di "
                      f"campionato, per sede: {home_name} in casa contro {away_name} in trasferta, "
                      f"con il numero di gare in cella (minimo {self.FACTOR_VENUE_MIN} per sede, "
                      f"sotto non si pubblica). «lega» è la media per sede della stessa lega nella "
                      f"finestra: il valore della squadra va letto contro quella base"
                      + (f" ({_f(lc[0])} in casa, {_f(lt[0])} in trasferta)" if lc and lt else "")
                      + f". Soglia: differenza ≥{_f(self.FACTOR_VENUE_DELTA)} "
                      "pt/gara. Misurato su 6.307 gare di 3 stagioni: con ≥1 punto di differenza a "
                      "favore della casa le sue vittorie sono il 68,2%, con ≥1 punto a favore "
                      "dell'ospite scendono al 10,6% — le quote dicono quasi lo stesso (70,4% e "
                      "12,0% di probabilità implicita normalizzata per l'overround), quindi è "
                      "contesto, non un vantaggio informativo (scripts/audit_fattori.py).")
            else:
                sotto.append(f"rendimento per sede {_sgn(diff)} pt/gara (soglia "
                             f"≥{_f(self.FACTOR_VENUE_DELTA)})")
        else:
            sotto.append(f"rendimento per sede non calcolabile (meno di {self.FACTOR_VENUE_MIN} "
                         "gare per sede nella finestra)")

        # 6. Disciplina e arbitro — nuovo (docs/58 §4): i cartellini che le due squadre prendono
        #    e quanto è severo chi arbitra, contro la media delle designazioni della stessa lega.
        cs: dict[str, dict[str, Any] | None] = {}
        for side, tid in (("home", home_id), ("away", away_id)):
            try:
                cs[side] = self.cards_season(tid, kickoff)
            except Exception:
                cs[side] = None
        try:
            ref = self.referee_edge(match_id)
        except Exception:
            ref = None
        ref_ok = bool(ref and int(_val(ref, "matches") or 0) >= self.FACTOR_REF_MIN
                      and abs(float(ref["dev"])) >= self.FACTOR_REF_DEV)
        ch, ca = cs["home"], cs["away"]
        if ch and ca and ch["n"] >= self.FACTOR_CARDS_MIN and ca["n"] >= self.FACTOR_CARDS_MIN:
            diff = ch["gialli"] - ca["gialli"]
            squadre_ok = abs(diff) >= self.FACTOR_CARDS_DELTA
        else:
            diff, squadre_ok = None, False
        if squadre_ok or ref_ok:
            if diff is None:
                cella_h = cella_a = "n.d."
                delta_txt = "—"
            else:
                cella_h = (f"{_f(ch['gialli'], 1)} gialli · {_f(ch['falli'], 1)} falli "
                           f"({it_plural(ch['n'], 'gara')})")
                cella_a = (f"{_f(ca['gialli'], 1)} gialli · {_f(ca['falli'], 1)} falli "
                           f"({it_plural(ca['n'], 'gara')})")
                delta_txt = f"{_sgn(diff, 1)} gialli/gara"
            if ref_ok:
                verso = "più severo" if ref["dev"] > 0 else "più permissivo"
                impatto = (f"arbitro {verso} della media di lega "
                           f"({_sgn(ref['dev'] * 100, 0)}%)")
                if diff is not None and abs(diff) >= self.FACTOR_CARDS_DELTA:
                    impatto += f" · più esposta {home_name if diff > 0 else away_name}"
            elif diff is not None:
                impatto = f"più esposta {home_name if diff > 0 else away_name}"
            else:
                impatto = "confronto fra le due squadre non calcolabile"
            _riga("🟨", "Disciplina e arbitro", cella_h, cella_a, delta_txt, impatto, "neutral", 0.9,
                  f"Gialli e falli per gara delle due squadre nelle gare finite della stagione "
                  f"(minimo {self.FACTOR_CARDS_MIN} gare) e scarto dell'arbitro dalla media delle "
                  f"designazioni della stessa lega (minimo {self.FACTOR_REF_MIN} gare in carriera). "
                  f"Soglie: differenza fra le squadre ≥{_f(self.FACTOR_CARDS_DELTA, 1)} gialli/gara "
                  f"oppure arbitro oltre ±{self.FACTOR_REF_DEV * 100:.0f}% dalla media di lega. "
                  "Misurato sulle 333 gare in archivio con l'arbitro: gli arbitri sopra la mediana "
                  "dichiarata dànno 3,80 gialli a gara contro 3,19 degli altri (correlazione 0,24 "
                  "fra media di carriera e gialli della gara). Sui rigori la media di carriera non "
                  "predice niente (0,27 contro 0,22 per gara, correlazione 0,05): per questo la "
                  "riga parla di cartellini e non di rigori (scripts/audit_fattori.py).")
        else:
            if diff is not None:
                sotto.append(f"disciplina {_sgn(diff, 1)} gialli/gara (soglia "
                             f"{_f(self.FACTOR_CARDS_DELTA, 1)})")
            else:
                sotto.append(f"disciplina non calcolabile (meno di {self.FACTOR_CARDS_MIN} gare "
                             "a squadra)")
            if ref:
                sotto.append(f"arbitro {_sgn(ref['dev'] * 100, 0)}% sulla media di lega (soglia "
                             f"±{self.FACTOR_REF_DEV * 100:.0f}%)")
            else:
                sotto.append("arbitro senza media pubblicata dalla fonte")

        # 7. Il modello **non** è una riga della tabella: non si confronta casa/ospite. È la
        #    nota in fondo alla card (M1 di docs/55: RPS misurato, ξ detto in parole).
        modello: dict[str, Any] | None = None
        try:
            if prediction:
                lg = prediction.get("league_key")
                try:
                    from ..models.predict import xi_for_league
                    xi = xi_for_league(str(lg)) if lg else None
                except Exception:
                    xi = None
                scale = prediction.get("lambda_scale")
                acc = self.backtest_accuracy()
                rps_lega = (acc.get("per_league") or {}).get(str(lg))
                rps_tot = acc.get("rps")
                if xi or scale or rps_tot:
                    peso = f"{100 * np.exp(-float(xi) * 30):.0f}%" if xi else None
                    nfit_s = f"{int(acc['n']):,}".replace(",", ".") if acc.get("n") else "—"
                    testo = ("Dixon-Coles + Elo (inclinazione 70/30), λ corrette del "
                             f"{_f((scale - 1) * 100, 1) if scale is not None else '—'}% dalla "
                             f"calibrazione. Errore del modello sulle gare di verifica fuori "
                             f"campione: RPS {_f(rps_tot, 3)} su {nfit_s} gare")
                    if rps_lega:
                        testo += f", {_f(rps_lega[0], 3)} su {int(rps_lega[1])} di questa lega"
                    if xi:
                        testo += (f". ξ {_f(xi, 4)} è il peso del passato recente: una gara di un "
                                  f"mese fa pesa {peso} di una di ieri.")
                    else:
                        testo += "."
                    modello = {"testo": testo}
        except Exception:
            modello = None

        if not rows and not modello and not sotto:
            return None
        # Ordine fisso e dichiarato (``FACTOR_PRIORITY``), non un peso ad hoc: due schede con gli
        # stessi fattori hanno le righe nello stesso ordine e l'ordine si può scrivere in pagina.
        # Prima era ``-weight`` con pesi eterogenei (il rapporto di mercato saliva a 10,1 e
        # scavalcava tutto), quindi lo stesso fattore cambiava posizione da una scheda all'altra.
        rows.sort(key=lambda r: (self.FACTOR_PRIORITY.get(r["label"], 99), r["label"]))
        # le soglie in una frase sola, dalla stessa fonte delle righe: il template la stampa
        # così com'è, e non può raccontare numeri diversi da quelli che accendono le righe.
        # La funzione è a livello di modulo perché è anche l'oggetto dell'invariante [41].
        return {"rows": rows, "n": len(rows), "modello": modello, "sotto_soglia": sotto,
                "soglie_testo": fattori_soglie_testo()}

    # ---- notizie per partita (docs/21 P1-5, rifatte in docs/24 §3 e §3.5) -------------------
    # ---- notizie per partita (docs/21 P1-5, rifatte in docs/24 §3 e §3.5) -------------------
    # Card «Vita del club»: le regole approvate il 2026-09-17 valgono per **ogni** partita in
    # programma, non per l'esempio su cui sono nate. Finestra di 7 giorni pesata sulle ore al
    # fischio d'inizio, rilevanza per questa partita, gate «il fatto deve poter spostare
    # qualcosa», diversità e trasparenza sui conteggi.
#: Soglie dei «Fattori che spostano la partita» — **una sola fonte**: il testo della card
    #: le cita da qui e l'invariante [41] di `verify_site.py` le confronta con la pagina, così
    #: il testo non può raccontare soglie diverse da quelle che accendono la riga (docs/57 §2).
    FACTOR_MARKET_RATIO: ClassVar[float] = 1.5    # valore titolari: 1,5× (o 1/1,5×)
    FACTOR_ABSENCE_MIN: ClassVar[int] = 2         # indisponibili: 2 assenti…
    FACTOR_ABSENCE_LOST: ClassVar[float] = 0.4    # …oppure 0,4 xG+xA/90 persi
    FACTOR_REST_SHORT: ClassVar[int] = 4          # riposo corto: ≤4 giorni (studio UEFA, RR 1,32)
    FACTOR_PRESS_RATIO: ClassVar[float] = 0.75    # pressing: rapporto PPDA ≤0,75× (o ≥1,33×)
    FACTOR_HEAVY_LOST: ClassVar[float] = 0.2      # sotto questa differenza gli indisponibili «pesano uguale»
    # Aggiunti il 2026-10-08 (`docs/58`): due fattori nuovi, entrambi con la soglia misurata
    # sull'archivio (script `scripts/audit_fattori.py`, riepilogo in `docs/58` §3-§4) invece che
    # scelta a occhio. I tre candidati bocciati dalla stessa misura (distanza della trasferta,
    # età media dei titolari, turnover per impegno ravvicinato) non hanno costanti: non entrano.
    FACTOR_VENUE_WINDOW: ClassVar[int] = 365      # finestra dello split di sede (giorni)
    FACTOR_VENUE_MIN: ClassVar[int] = 5           # gare minime per sede, sotto è rumore
    FACTOR_VENUE_DELTA: ClassVar[float] = 0.5     # differenza di pt/gara per pubblicare la riga
    FACTOR_CARDS_MIN: ClassVar[int] = 5           # gare minime per squadra sui cartellini
    FACTOR_CARDS_DELTA: ClassVar[float] = 0.8     # differenza di gialli/gara fra le due squadre
    FACTOR_REF_MIN: ClassVar[int] = 20            # gare in carriera dell'arbitro (fonte FotMob)
    FACTOR_REF_DEV: ClassVar[float] = 0.10        # scarto dalla media di lega delle designazioni
    #: Fascia «sostanzialmente pari» dell'indice di contesto (docs/59): sotto questa soglia la
    #: riga non dichiara una direzione. È debole per costruzione — sul backtest fuori campione
    #: azzecca il favorito nel 49,3% dei casi (`scripts/audit_epv.py`) — quindi una direzione si
    #: dichiara solo oltre il rumore. Misurata sulle 66 schede: 11 «pari», 55 con una direzione.
    FACTOR_CONTEXT_PARITY: ClassVar[float] = 0.15
    #: «vicino alla soglia»: il valore è entro il 20% della soglia (80% della distanza dal punto
    #: neutro). Regola dichiarata nel ⓘ della riga, non un giudizio: il colore descrive la distanza
    #: dalla soglia, non l'esito della partita.
    FACTOR_NEAR_SHARE: ClassVar[float] = 0.8
    #: Ordine fisso delle righe, dichiarato in pagina: prima ciò che toglie produzione misurabile,
    #: poi i fattori con effetto misurato sull'archivio (dal più forte), per ultimo il contesto.
    #: Le misure che hanno fissato l'ordine sono in `docs/58` §6 (script `audit_fattori.py`).
    FACTOR_PRIORITY: ClassVar[dict[str, int]] = {
        "Indisponibili": 0,
        "Valore di mercato titolari": 1,
        "Rendimento per sede": 2,
        "Pressing (PPDA)": 3,
        "Riposo corto": 4,
        "Disciplina e arbitro": 5,
        "Forma e classifica (contesto)": 6,
    }

    NEWS_WINDOW_DAYS: ClassVar[int] = 14         # finestra pre-partita: 14 giorni (pari a NEWS_RETENTION_DAYS)
    NEWS_OLD_HORIZON_DAYS: ClassVar[int] = 45    # quanto indietro si contano i «troppo vecchi»
    NEWS_LIMIT: ClassVar[int] = 3                # fatti pubblicati per squadra
    NEWS_CATEGORY_LIMIT: ClassVar[int] = 2       # non più di due fatti della stessa categoria
    NEWS_RESERVE_LIMIT: ClassVar[int] = 2        # «in riserva»: i primi che non entrano nei tre
    ESTERA_LIMIT: ClassVar[int] = 3              # voci della card «stampa in lingua originale»
    ESTERA_TEMA_LIMIT: ClassVar[int] = 2         # non più di due voci dello stesso tema
    # «Da sapere»: tetto alle righe derivate dai nostri dati. Oltre questa soglia la card
    # smette di essere un riassunto e diventa un elenco (docs/25 §5).
    SAPERE_MAX: ClassVar[int] = 8
    # temi che la scheda copre già altrove: ripeterli nella card non aggiunge nulla
    NEWS_ALTROVE: ClassVar[frozenset[str]] = frozenset({"infortuni", "squalifiche", "mercato"})

    def team_tokens(self, team_name: str) -> set[str]:
        """Token distintivi del nome squadra (per capire di chi parla un titolo)."""
        key = soft_key(team_name or "")
        drop = {"calcio", "club", "fc", "ac", "as", "ss", "ssc", "us", "sc", "cf", "afc",
                "cp", "cd", "sv", "vfl", "vfb", "tsg", "bsc", "de", "del", "ud", "ogc", "rcd"}
        base = {t for t in key.split() if len(t) >= 4 and t not in drop}
        return base | {t for t in soggetto_tokens(team_name) if t not in drop}

    def team_news(self, team_id: int, team_name: str, kickoff: datetime,
                  days: int | None = None, limit: int | None = None,
                  squad: list[dict[str, Any]] | None = None,
                  seen: set[str] | None = None,
                  opponent: str | None = None,
                  coach: str | None = None, *, now: Any = None,
                  lineup_type: str | None = None) -> dict[str, Any]:
        """Bollettino stampa della squadra: solo i fatti che possono spostare qualcosa.

        Rifatto in ``docs/24`` §3 e poi in §3.5 dopo il confronto con l'utente del
        2026-09-16/17. Difetti misurati nella versione precedente, tutti corretti qui:
        pubblicava per il 38% dirette, pronostici e «dove vederla»; non aveva un limite per
        categoria; non distingueva un fatto da un annuncio; e quando non c'era nulla non lo
        diceva con i numeri.

        Regole (deterministiche e verificabili):

        1. **finestra vera**: ``kickoff − 7 giorni ≤ data ≤ min(kickoff, now)``, senza recupero. Una
           notizia di tre settimane prima non entra: l'utente l'ha rifiutata due volte. Le
           righe più vecchie della finestra si **contano** (``vecchie``), così la card può
           dichiararle invece di far credere di non averle viste;
        2. **filtro e categoria** da :func:`fda.sources.news.classify_news` (dirette,
           pronostici, pagelle, biglietti e cronaca fuori), nelle lingue delle due edizioni;
        3. **già altrove**: infortuni, squalifiche e mercato hanno la loro card in questa
           pagina e qui non si ripetono (``NEWS_ALTROVE``);
        4. **gate del valore** da :func:`fda.sources.news.news_value`: annunci e logistica
           (``annunci``) e fatti senza frizione né decisione (``piatti``) restano fuori e
           vengono contati — è la correzione chiesta dall'utente («info non recentissime o
           non inerenti», «con queste notizie non ci faccio nulla»);
        5. **gate di soggetto**: il titolo deve parlare della squadra o citare un suo
           giocatore/allenatore;
        6. **punteggio**: categoria + sostanza (numeri e decisioni sopra le dichiarazioni) +
           freschezza (ore al calcio d'inizio) + rilevanza per questa partita (avversario,
           allenatore, giocatori della distinta di oggi; penalità se il titolo parla di
           un'altra squadra). Si ordina per punteggio, poi per data — la versione vecchia
           ordinava a parità di peso per data **crescente**;
        7. **diversità**: al massimo 3 fatti per squadra, 2 per categoria, 1 per soggetto;
           chi resta fuori per il limite dei tre non si perde: i primi due restano «in
           riserva» e la card li mostra come tali;
        8. **dedup**: per titolo normalizzato, con l'insieme condiviso fra le due squadre
           della stessa partita, così lo stesso pezzo non compare due volte in pagina.

        Docs/96: ordine deterministico delle versioni ammissibili, copie/soggetti duplicati
        conteggiati come tali, limiti di categoria e capienza distinti. Ogni voce esaminata
        ha un solo esito: pubblicata, in riserva o esclusa. Le vecchie restano fuori dal totale.
        Le date assolute e lo stato della finestra impediscono di chiamare «quiete» una
        rassegna ancora futura o incompleta. I filtri editoriali non certificano l'impatto.
        """
        days = self.NEWS_WINDOW_DAYS if days is None else days
        limit = self.NEWS_LIMIT if limit is None else limit
        out: dict[str, Any] = {"notizie": [], "riserva": [], "esaminate": 0, "pubblicate": 0,
                               "scartate": 0, "oltre": 0, "annunci": 0, "piatti": 0,
                               "altre": 0, "doppioni": 0, "vecchie": 0, "pertinenti": 0,
                               "lingua": 0, "bassa_reputazione": 0, "fuori_ambito": 0,
                               "oltre_categoria": 0, "oltre_capienza": 0, "senza_segnale": 0, "correlate": 0,
                               "finestra": days, "limite": limit,
                               "categoria_limite": self.NEWS_CATEGORY_LIMIT,
                               "riserva_limite": self.NEWS_RESERVE_LIMIT}
        ko = pd.to_datetime(kickoff, utc=True)
        as_of = pd.to_datetime(now, utc=True) if now is not None else pd.Timestamp.now(tz="UTC")
        start = ko - pd.Timedelta(days=days)
        out.update(window_start=start, window_end=ko, as_of=as_of,
                   window_state="future" if as_of < start else "open" if as_of < ko else "ended")
        if self.news_df.empty:
            return out
        pa = pd.to_datetime(self.news_df.published_at, utc=True, errors="coerce")
        miei = self.news_df.team_id == team_id
        df = self.news_df[miei & (pa >= start) & (pa <= min(ko, as_of))].copy()
        # Rappresentante deterministico della versione pubblicata: la copia più recente
        # non è un nuovo fatto. A pari data usiamo fonte/URL/titolo/brano, mai l'ordine fisico.
        df["published_at"] = pa.loc[df.index]
        df = df.sort_values(["published_at", "source", "url", "title", "description"],
                            ascending=[False, True, True, True, True], kind="stable")
        out["esaminate"] = len(df)
        # le righe più vecchie della finestra non si pubblicano ma si contano (fino a un
        # orizzonte utile): la card dice quante ne ha lasciate indietro, e il lettore sa che
        # non è che non le abbiamo viste
        fuori = self.news_df[miei & (pa >= ko - pd.Timedelta(days=self.NEWS_OLD_HORIZON_DAYS))
                             & (pa < start) & (pa <= as_of)]
        out["vecchie"] = len(fuori)
        tokens = self.team_tokens(team_name)
        avversario = self.team_tokens(opponent or "")
        # entità della squadra citabili in un titolo: nomi della distinta di questa partita
        # (titolari, panchina, indisponibili, allenatore) più i giocatori con presenze in
        # stagione: bastano per riconoscere «Zirkzee», «Abde», «Bordalás» in un titolo.
        squad = squad or []
        entities: dict[str, str] = {}
        for r in squad:
            full = str(r.get("name") or "").strip()
            if full:
                entities[full.lower()] = str(r.get("status") or "")
        for full in self.team_player_names(team_id):
            entities.setdefault(full.lower(), "")
        for full, status in list(entities.items()):
            last = full.split()[-1]
            if len(last) >= 5:
                entities.setdefault(last, status)
        if coach:
            entities.setdefault(str(coach).lower(), "coach")
            for part in soft_key(str(coach)).split():
                if len(part) >= 5:
                    entities.setdefault(part, "coach")

        # nomi propri di club: «Milan» in un titolo di Inter non è un soggetto interessante
        # (il club lo si cita sempre), i nomi di persona sì. Si escludono da _club_tokens i
        # prefissi condivisi fra più club («real», «borussia», «olympique», «sporting»,
        # «manchester», «madrid», «paris», «united», «city») e i nomi comuni italiani
        # («fortuna», «santa», «clara», «union», «ahead», «eagles», «saint»).
        if self._club_tokens is None:
            self._club_tokens = set()
            ambig = {"paris", "manchester", "madrid", "real", "borussia", "olympique",
                     "sporting", "united", "city", "union", "fortuna", "santa", "clara",
                     "ahead", "eagles", "saint"}
            if not self.fixtures.empty:
                for nm in pd.concat([self.fixtures.home_name, self.fixtures.away_name]).dropna():
                    self._club_tokens |= (self.team_tokens(str(nm)) - ambig)

        def subject_ok(title: str) -> bool:
            key = soft_key(title or "")
            if tokens and any(whole_phrase(key, t) for t in tokens):
                return True
            low = (title or "").lower()
            return any(whole_phrase(low, nm) for nm in entities if len(nm) >= 5)

        def nota(title: str) -> str:
            """Collegamento con i nostri dati: a chi si riferisce la notizia, e come stava."""
            low = (title or "").lower()
            for nm, status in sorted(entities.items(), key=lambda kv: -len(kv[0])):
                if len(nm) < 5 or not whole_phrase(low, nm):
                    continue
                nome = nm if nm[0].isupper() else nm.title()
                if status == "unavailable":
                    return f"«{nome}» è nella lista indisponibili di FotMob per questa gara"
                if status in {"starter", "sub"}:
                    role = "titolare" if status == "starter" else "a disposizione"
                    if lineup_type in {"confirmed", "official"}:
                        return f"«{nome}» compare come {role} nella distinta ufficiale raccolta"
                    if lineup_type in {"predicted", "probable"}:
                        return f"«{nome}» compare come {role} nella formazione prevista, non confermata"
                    if lineup_type == "lastStarting11":
                        return f"«{nome}» compare come {role} nell’ultima distinta disponibile, non in quella di questa gara"
                    return f"«{nome}» compare come {role} nella distinta raccolta; tipo non dichiarato"
                if status == "coach":
                    return f"«{nome}» è l'allenatore di questa squadra"
                return ""
            return ""

        def altra_squadra(title: str) -> str | None:
            """Il titolo parla di **un'altra** squadra del nostro archivio, non di questa.

            Misurato il 2026-09-17: «Indagine a Roma: pressioni su Lotito a cedere la
            Lazio» finiva nella colonna della Roma (Roma è la città, la procura e il club
            insieme). Se manca l'avversario, un nostro tesserato (allenatore o giocatore
            della distinta) e un token distintivo della squadra, l'unico aggancio è un
            altro club: la voce non riguarda questa gara e si conta a parte.
            """
            key = soft_key(title or "")
            prefix = soft_key(re.split(r"[,：:]", title, maxsplit=1)[0])
            if prefix != key and not any(whole_phrase(prefix, t) for t in tokens):
                owner = next((t for t in sorted(self._club_tokens or ())
                              if len(t) >= 5 and t not in tokens and whole_phrase(prefix, t)), None)
                if owner:
                    return owner
            if avversario and any(whole_phrase(key, t) for t in avversario):
                return None
            if coach and soft_key(str(coach)) in key:
                return None
            if any(whole_phrase(key, soft_key(str(nm))) for nm in entities if len(nm) >= 5):
                return None
            if any(whole_phrase(key, t) for t in tokens
                   if len(t) >= 5 or not re.search(rf"\ba\s+{re.escape(t)}\b", key)):
                return None
            for c in sorted(self._club_tokens or ()):
                if len(c) >= 5 and c not in tokens and c not in avversario and whole_phrase(key, c):
                    return c
            return None

        def rilevanza(title: str) -> float:
            """Quanto la notizia riguarda **questa** partita (docs/24 §3.5).

            +5 avversario o vigilia, +4 allenatore, +3 un giocatore della distinta, +2 la
            squadra; **−4** se il titolo nomina un altro club: una dichiarazione su
            un'altra squadra non è informazione per questa gara.
            """
            key = soft_key(title or "")
            low = (title or "").lower()
            p = 0.0
            if avversario and any(whole_phrase(key, t) for t in avversario):
                p += 5
            if re.search(r"previa|ante el |ante la |jornada \d|vigilia|vespera|preview|"
                         r"vorbericht|avant-?match|voorbeschouwing|pr[eé]via|partidazo",
                         title or "", re.IGNORECASE):
                p += 5
            if coach and (soft_key(str(coach)) in key or str(coach).lower() in low
                          or any(len(t) >= 5 and whole_phrase(key, t)
                                 for t in soft_key(str(coach)).split())):
                p += 4
            if any(whole_phrase(low, nm) for nm in entities if len(nm) >= 5):
                p += 3
            if tokens and any(whole_phrase(key, t) for t in tokens):
                p += 2
            altri = {c for c in (self._club_tokens or ())
                     if len(c) >= 5 and c not in tokens and c not in avversario}
            if any(whole_phrase(key, c) for c in altri):
                p -= 4
            return p

        rows = [r._asdict() for r in df.itertuples(index=False)]
        visti: set[str] = seen if seen is not None else set()
        scelte: list[dict[str, Any]] = []
        local_titles: set[str] = set()
        for r in rows:
            title = str(r.get("title") or "").strip()
            key = news_title_key(title)
            # La lingua viene **prima** di tutto (docs/25 §5): se il titolo non è
            # italiano, dire «servizio o cronaca» è falso — su Málaga-Villarreal la card
            # diceva «132 titoli esaminati · 131 servizio o cronaca» quando 116 di
            # quelli erano semplicemente in spagnolo o in inglese. Il motivo dello
            # scarto deve essere quello vero, e in italiano.
            if not title or not is_italian_news(title, r.get("description") or ""):
                out["lingua"] += 1
                continue
            if is_low_reputation(r.get("source")):
                out["bassa_reputazione"] += 1
                continue
            if altra_squadra(title):
                out["altre"] += 1
                continue
            signal = club_signal(title)
            if signal is None:
                # Vecchi filtri solo per spiegare l'esclusione; non possono autorizzare
                # la pubblicazione in assenza di segnale positivo.
                exclusion = title_exclusion(title)
                old_topic = classify_news(title, r.get("description"), r.get("source"))[0]
                old_reason = news_value(title, r.get("description"), r.get("source"))
                if exclusion:
                    out[exclusion] += 1
                elif old_topic is None or old_topic in self.NEWS_ALTROVE:
                    out["scartate"] += 1
                elif old_reason:
                    out["annunci" if old_reason == "annuncio" else "piatti"] += 1
                else:
                    out["senza_segnale"] += 1
                continue
            topic = signal.topic
            if not key or not subject_ok(title):
                out["scartate"] += 1
                continue
            if key in visti:
                out["doppioni"] += 1
                continue
            # Solo candidati idonei prenotano il titolo: una copia più recente ma
            # fuori lingua/a bassa reputazione non cancella la versione ammissibile.
            if key in local_titles:
                out["doppioni"] += 1
                continue
            local_titles.add(key)
            # L'insieme condiviso riceve solo ciò che verrà esposto: una candidatura
            # scartata in questa colonna non deve censurare la colonna avversaria.
            branch = self._news_branch(r)
            # «sintesi» solo se aggiunge qualcosa al titolo: per Google News il brano È il
            # titolo con la testata appiccicata, e ripeterlo era il difetto della vecchia card
            sintesi = branch if len(branch) >= 60 and title[:40].lower() not in branch.lower() else ""
            if sintesi and not is_italian_news(sintesi):
                sintesi = ""
            published = pd.to_datetime(r.get("published_at"), utc=True)
            ore = max(0.0, (ko - published).total_seconds() / 3600.0)
            punteggio = (TOPIC_WEIGHTS.get(topic, 0)
                         + news_substance(f"{title} {branch}")
                         + news_freshness(ore)
                         + rilevanza(title))
            scelte.append({"title": title, "source": str(r.get("source") or ""),
                           "url": str(r.get("url") or ""), "published_at": published,
                           "topic": topic, "topic_label": TOPIC_LABELS.get(topic, topic),
                           "sintesi": sintesi, "why": nota(title), "ore": ore,
                           "punteggio": punteggio, "_key": key,
                           "kind": signal.kind,
                           "kind_label": "Evento segnalato" if signal.kind == "event" else "Analisi / dichiarazione",
                           "signal_label": signal.label, "evidence": signal.evidence,
                           "signal_family": signal.family, "related": []})

        scelte.sort(key=lambda v: (-v["punteggio"], -v["published_at"].value))
        # Stesso segnale specifico = letture sul tema, NON identità provata dell'evento.
        # Tutti i titoli restano consultabili. Il solo nome di una persona non è dedup.
        groups: dict[tuple[str, str], dict[str, Any]] = {}
        tenute: list[dict[str, Any]] = []
        for voce in scelte:
            cue = re.sub(r"\bmultat[oaie]\b", "multa", soft_key(voce["evidence"]))
            # Daspo e misure cautelari sono letture sul tema dei provvedimenti,
            # non eventi indipendenti né conferme fra fonti: non si sommano i numeri.
            grouping = (voce["signal_family"], "provvedimenti" if voce["signal_family"] == "supporters_orders" else cue)
            if voce["kind"] == "event" and grouping in groups:
                groups[grouping]["related"].append(voce)
            else:
                tenute.append(voce)
                if voce["kind"] == "event":
                    groups[grouping] = voce
        out["pertinenti"] = len(scelte)
        # diversità: non più di due fatti della stessa categoria — il punteggio decide quali
        # due (prima i più freschi e più sostanziosi), e chi resta fuori si conta a parte
        pubblicabili: list[dict[str, Any]] = []
        per_categoria: dict[str, int] = {}
        for v in tenute:
            if per_categoria.get(v["topic"], 0) >= self.NEWS_CATEGORY_LIMIT:
                out["oltre_categoria"] += 1 + len(v["related"])
                continue
            per_categoria[v["topic"]] = per_categoria.get(v["topic"], 0) + 1
            pubblicabili.append(v)
        out["oltre_capienza"] = sum(1 + len(v["related"]) for v in pubblicabili[limit + self.NEWS_RESERVE_LIMIT:])
        out["oltre"] = out["oltre_categoria"] + out["oltre_capienza"]
        for v in pubblicabili[:limit + self.NEWS_RESERVE_LIMIT]:
            visti.add(v["_key"])
            for related in v["related"]:
                visti.add(related.pop("_key"))
            out["correlate"] += len(v["related"])
        for v in pubblicabili[:limit]:
            v.pop("_key", None)
            out["notizie"].append(v)
        for v in pubblicabili[limit:limit + self.NEWS_RESERVE_LIMIT]:
            v.pop("_key", None)
            out["riserva"].append(v)
        out["pubblicate"] = len(out["notizie"])
        return out

    @staticmethod
    def _estera_soggetto(titolo: str, nome: str, squad: list[dict[str, Any]] | None,
                         coach: str | None) -> bool:
        """Il titolo parla di questa squadra, di un suo giocatore o del suo allenatore.

        Serve perché il feed locale, senza virgolette, restituisce anche pezzi di lega che
        citano la squadra solo di sfuggita: senza questo controllo la card attribuirebbe a
        Heerenveen un titolo sul PSV.
        """
        key = soft_key(titolo)
        if not key:
            return False
        tokens = [t for t in soft_key(nome).split() if len(t) >= 3]
        if soft_key(nome) and whole_phrase(key, soft_key(nome)):
            return True
        if tokens and any(t in key.split() for t in tokens if len(t) >= 5):
            return True
        if coach:
            parti = [p for p in soft_key(coach).split() if len(p) >= 5]
            if parti and any(p in key for p in parti):
                return True
        for x in squad or []:
            nm = str(x.get("name") or x.get("player_name") or "")
            k = soft_key(nm)
            if len(k) >= 5 and whole_phrase(key, k):
                return True
        return False

    def stampa_estera(self, team_id: int, team_name: str, kickoff: datetime,
                      lega_news: dict[str, Any] | None = None,
                      squad: list[dict[str, Any]] | None = None,
                      coach: str | None = None, *, now: Any = None,
                      limit: int | None = None) -> dict[str, Any]:
        """Stampa del club in lingua originale, con sintesi in italiano scritta da noi.

        La card «Vita del club» non può riempire il vuoto delle leghe che la stampa
        italiana ignora (misurato il 2026-10-13: 0 voci su 9 schede di Eredivisie e 0 su 1
        di Liga Portugal). Qui si usano le edizioni locali **solo** se la lega le dichiara
        in `config/leagues.yaml`, e si pubblica:

        - l'etichetta italiana del tema (:func:`fda.site.estero.sintesi_estera`), presa
          da un vocabolario chiuso e con priorità fissa;
        - le parole originali che provano quel segnale, citate com'è;
        - testata, data e lingua dichiarata, con il titolo originale per intero.

        Nessuna traduzione, nessun riassunto, nessun titolo riscritto: chi legge vede cosa
        ha scritto la fonte e cosa abbiamo riconosciuto noi. Ogni voce esaminata ha un solo
        esito — pubblicata, fuori ambito (parla di un'altra squadra), non classificata,
        oltre la capienza o il limite di tema — e tutti gli esiti sono contati, perché un
        vuoto dichiarato vale più di un'etichetta inventata.
        """
        cfg = lega_news or {}
        codici = [str(c).lower() for c in (cfg.get("editions") or [])]
        lingua = str(cfg.get("lingua") or "").lower()
        label = str(cfg.get("label") or lingua)
        limit = self.ESTERA_LIMIT if limit is None else limit
        out: dict[str, Any] = {"attiva": False, "lingua": lingua, "label": label,
                               "voci": [], "esaminate": 0, "classificate": 0,
                               "non_classificate": 0, "fuori_ambito": 0, "doppioni": 0,
                               "senza_titolo": 0, "vecchie": 0, "oltre_capienza": 0,
                               "oltre_tema": 0, "pubblicate": 0,
                               "limite": limit, "tema_limite": self.ESTERA_TEMA_LIMIT,
                               "finestra": self.NEWS_WINDOW_DAYS}
        if not lingua or lingua not in codici:
            return out
        out["attiva"] = True
        ko = pd.to_datetime(kickoff, utc=True)
        as_of = pd.to_datetime(now, utc=True) if now is not None else pd.Timestamp.now(tz="UTC")
        start = ko - pd.Timedelta(days=self.NEWS_WINDOW_DAYS)
        out.update(window_start=start, window_end=ko, as_of=as_of,
                   window_state="future" if as_of < start else "open" if as_of < ko else "ended")
        if self.news_df.empty or "title" not in self.news_df.columns:
            return out
        if "language" in self.news_df.columns:
            lingue = self.news_df.language.fillna("it").astype(str).str.lower()
        else:
            # Archivio scritto prima della colonna (docs/106): quelle righe sono tutte
            # dell'edizione italiana, perché era l'unica interrogata.
            lingue = pd.Series("it", index=self.news_df.index)
        pa = pd.to_datetime(self.news_df.published_at, utc=True, errors="coerce")
        miei = (self.news_df.team_id == team_id) & (lingue == lingua)
        finestra = miei & (pa >= start) & (pa <= min(ko, as_of))
        out["vecchie"] = int((miei & (pa >= ko - pd.Timedelta(days=self.NEWS_OLD_HORIZON_DAYS))
                              & (pa < start)).sum())
        df = self.news_df[finestra].copy()
        if df.empty:
            return out
        df["published_at"] = pa.loc[df.index]
        # Rappresentante deterministico per URL: la stessa pagina ripubblicata non è un
        # secondo fatto (l'URL è la chiave della tabella `news` insieme a squadra e data).
        df = df.sort_values(["published_at", "source", "url", "title"],
                            ascending=[False, True, True, True])
        candidati: list[dict[str, Any]] = []
        visti: set[str] = set()
        righe = list(df.itertuples(index=False))
        istanti = df["published_at"].tolist()
        for r, ts in zip(righe, istanti, strict=True):
            out["esaminate"] += 1
            titolo = str(getattr(r, "title", "") or "").strip()
            if not titolo:
                out["senza_titolo"] += 1
                continue
            url = str(getattr(r, "url", "") or "")
            if url and url in visti:
                out["doppioni"] += 1
                continue
            if url:
                visti.add(url)
            if not self._estera_soggetto(titolo, team_name, squad, coach):
                out["fuori_ambito"] += 1
                continue
            s = sintesi_estera(titolo, lingua)
            if s is None:
                out["non_classificate"] += 1
                continue
            out["classificate"] += 1
            candidati.append({
                "chiave": s.chiave, "etichetta": s.etichetta, "nota": s.nota,
                "evidenza": s.evidenza, "titolo": titolo,
                "fonte": str(getattr(r, "source", "") or ""), "url": url,
                "data": ts, "lingua": lingua, "label": label})
        # Priorità del tema (l'ordine dichiarato in `site/estero.py`) e, a parità, la
        # voce più recente: nessun criterio nascosto.
        priorita = {t[0]: i for i, t in enumerate(TEMI_ESTERO)}
        candidati.sort(key=lambda v: (priorita.get(v["chiave"], 99),
                                      -(v["data"].timestamp() if v["data"] is not None else 0)))
        per_tema: dict[str, int] = {}
        for v in candidati:
            if v["data"] is None:
                continue
            if per_tema.get(v["chiave"], 0) >= self.ESTERA_TEMA_LIMIT:
                out["oltre_tema"] += 1
                continue
            if len(out["voci"]) >= limit:
                out["oltre_capienza"] += 1
                continue
            per_tema[v["chiave"]] = per_tema.get(v["chiave"], 0) + 1
            out["voci"].append(v)
        out["pubblicate"] = len(out["voci"])
        return out

    def news_sapere(self, match_id: int, home_id: int, home_name: str,
                    away_id: int, away_name: str, kickoff: datetime) -> list[dict[str, str]]:
        """Blocco «Da sapere»: fatti di contorno, derivati dai nostri dati (docs/24 §3.5).

        Due regole, entrambe verificabili e senza testo inventato:

        - **dove si gioca**: se lo stadio di questa partita non è quello delle ultime gare
          interne della squadra di casa, la card lo dice, con le due capienze. È il caso
          della stagione a La Cartuja: il dato della partita e quello delle gare precedenti
          raccontano due stadi diversi, e chi legge deve saperlo;
        - **panchina nuova**: se l'allenatore è in carica da poche gare (≤3), la panchina è
          appena cambiata — un fatto che pesa sulla lettura della partita.

        Niente da dire = nessun blocco: la card non riempie lo spazio.
        """
        out: list[dict[str, str]] = []
        if self.info.empty or self.fixtures.empty or "stadium_name" not in self.info.columns:
            return out
        oggi = self.info[self.info.match_id == match_id]
        if not oggi.empty:
            riga = _first(oggi)
            stadio = str(_val(riga, "stadium_name") or "").strip()
            capienza = _val(riga, "stadium_capacity")
            casa = self.fixtures[(self.fixtures.home_id == home_id)
                                 & (self.fixtures.status == "finished")]
            ids = {int(x) for x in casa.match_id}
            if stadio and ids:
                st = self.info[self.info.match_id.isin(ids) & self.info.stadium_name.notna()]
                if len(st) >= 2:
                    conteggio = st.stadium_name.astype(str).value_counts()
                    abituale = str(conteggio.index[0])
                    cap_ab = None
                    righe_ab = st[st.stadium_name.astype(str) == abituale]
                    if not righe_ab.empty:
                        cap_ab = _val(_first(righe_ab), "stadium_capacity")
                    if abituale and abituale != stadio:
                        def posti(cap: Any) -> str:
                            try:
                                return f" ({int(cap):,} posti)".replace(",", ".")
                            except (TypeError, ValueError):
                                return ""
                        out.append({
                            "titolo": "Dove si gioca",
                            "testo": (f"il dato di questa partita indica {stadio}{posti(capienza)}; "
                                      f"le ultime {len(st)} gare interne di {home_name} si sono "
                                      f"giocate a {abituale}{posti(cap_ab)}.")})
        for tid, nome, opp_name, verbo in (
            (home_id, home_name, away_name, "allenato"),
            (away_id, away_name, home_name, "guidato"),
        ):
            co = self.coach(tid, kickoff)
            if not co:
                continue
            cname = str(co.get("name") or "").strip()
            former = COACH_FORMER_CLUBS.get(cname, set())
            if former and any(f in soft_key(opp_name) for f in former):
                out.append({
                    "titolo": "Ex di turno",
                    "testo": f"partita speciale per {cname}: affronta {opp_name}, squadra che ha già {verbo} in carriera.",
                })
            gare = co.get("matches")
            try:
                gare = int(gare)
            except (TypeError, ValueError):
                continue
            if gare <= 3:
                # Il fatto resta (è vita del club), i numeri no: quale gara sia e da chi sia
                # subentrato è il dato della card «Panchina e posta in gioco», che li stampa
                # con la stessa soglia sulla stessa pagina (docs/30; docs/78 §4).
                out.append({"titolo": "Panchina nuova",
                            "testo": (f"{nome} ha cambiato allenatore da poco: "
                                      f"{co.get('name')} è la nuova guida — i dettagli in "
                                      f"«Panchina e posta in gioco».")})
        # Strisce aperte e digiuni di campionato (fatti oggettivi dai nostri dati) NON stanno
        # più qui: dal 2026-10-11 (`docs/81` §8) le strisce vivono solo nella card «Clima del
        # club», che le pubblica col tono, il numero intero e il perimetro dichiarato. Prima
        # erano in due card della stessa pagina su 45 celle su 154 (misurato: «Momento
        # delicato»/«Digiuno di vittorie»/«Striscia positiva» contro «crisi di risultati»/
        # «non vince da»/«imbattuta da»), con due soglie diverse (5 contro 4 gare). Regola
        # `docs/30`: un dato in un posto. Le altre voci di «Da sapere» (bilancio in casa e
        # fuori, uomo gol, porta inviolata, finale da brividi) restano: misurato che tutte le
        # 77 schede pre-partita hanno almeno una di queste anche senza le strisce.

        # Fatti di rendimento dentro le proprie mura (docs/25 §4): servono quando la
        # rassegna stampa in italiano non copre la squadra. Senza queste due righe, con
        # il filtro lingua del 17/09/2026 la card restava vuota nel 78% delle partite di
        # Ligue 1 e nel 67% di quelle di Bundesliga (misurato su 68 schede): la parità
        # fra le 7 leghe non può dipendere da quanto la stampa italiana scrive di Le
        # Havre o di Paderborn. Qui i numeri vengono dai nostri dati e valgono per tutti.
        for tid, nome, in_casa in ((home_id, home_name, True), (away_id, away_name, False)):
            record = self._sapere_campo(tid, nome, in_casa, kickoff)
            if record:
                out.append(record)
            bomber = self._sapere_bomber(match_id, tid, nome, kickoff)
            if bomber:
                out.append(bomber)
        # Fatti di rendimento «di dettaglio» (docs/25 §5): entrano solo se la card non è
        # già piena, così non spostano mai i fatti che la tengono in piedi.
        for tid, nome in ((home_id, home_name), (away_id, away_name)):
            for fatto in (self._sapere_porta(tid, nome, kickoff),
                          self._sapere_finale(tid, nome, kickoff)):
                if fatto and len(out) < self.SAPERE_MAX:
                    out.append(fatto)
        return out

    def _assist_giocatore(self, team_id: int, player_id: int, kickoff: datetime) -> int:
        """Assist del giocatore nelle gare già giocate di questo campionato (0 se nessuno).

        Serve a completare l'«uomo gol»: chi segna e fa segnare pesa due volte. Come per
        i gol, contano solo le partite finite prima del calcio d'inizio.
        """
        if self.player_stats.empty or "key" not in self.player_stats.columns:
            return 0
        fin = self._gare_finite(kickoff)
        if fin.empty:
            return 0
        giocate = {int(x) for x in fin.match_id}
        a = self.player_stats[(self.player_stats.team_id == team_id)
                              & (self.player_stats.player_id == player_id)
                              & (self.player_stats.key == "assists")
                              & self.player_stats.match_id.isin(giocate)]
        if a.empty:
            return 0
        try:
            return int(a["value"].sum())
        except (TypeError, ValueError):
            return 0

    def _sapere_porta(self, team_id: int, nome: str, kickoff: datetime) -> dict[str, str] | None:
        """«Porta inviolata»: quante volte la squadra ha finito la gara senza subire gol.

        Con una o due gare il dato non dice nulla; da **tre** in su distingue una difesa
        solida da una squadra che concede sempre qualcosa. Serve anche a spiegare il
        «Dentro le mura»: punti fatti spesso con le reti inviolate pesano diversamente.
        """
        fin = self._gare_finite(kickoff)
        if fin.empty:
            return None
        gare = fin[(fin.home_id == team_id) | (fin.away_id == team_id)]
        if len(gare) < 3:
            return None
        subiti = gare.apply(lambda r: r.away_goals if r.home_id == team_id else r.home_goals,
                            axis=1)
        chiuse = int((subiti == 0).sum())
        if chiuse < 2:
            return None
        if chiuse == len(gare):
            return {"titolo": "Porta inviolata",
                    "testo": (f"{nome} non ha ancora subito gol in campionato "
                              f"({it_plural(len(gare), 'gara')}).")}
        return {"titolo": "Porta inviolata",
                "testo": (f"{nome} ha chiuso la porta in {it_plural(chiuse, 'gara')} "
                          f"su {len(gare)}.")}

    def _sapere_finale(self, team_id: int, nome: str, kickoff: datetime) -> dict[str, str] | None:
        """«Finale da brividi»: quanti gol la squadra subisce **dopo il 75'**.

        Viene dagli eventi minuto per minuto, non da una media: è il dato che spiega
        perché una partita chiusa al 70' può ancora muoversi. Soglia: almeno **3** gol
        subiti nel finale e almeno un terzo del totale, altrimenti è un caso.
        """
        fin = self._gare_finite(kickoff)
        if self.events.empty or fin.empty or "is_home" not in self.events.columns:
            return None
        giocate = {int(x) for x in fin.match_id}
        ev = self.events[self.events.match_id.isin(giocate)
                         & (self.events.type == "Goal")
                         & self.events.minute.notna()]
        if ev.empty:
            return None
        m = ev.merge(fin[["match_id", "home_id", "away_id"]], on="match_id", how="inner")
        if m.empty:
            return None
        # il gol è «subito da» chi non l'ha segnato: is_home dice chi ha segnato
        m = m[m.apply(lambda r: (r.away_id if bool(r.is_home) else r.home_id) == team_id,
                      axis=1)]
        totale = len(m)
        if totale < 4:
            return None
        tardi = int((m.minute.astype(float) >= 75).sum())
        if tardi < 3 or tardi / totale < 0.34:
            return None
        return {"titolo": "Finale da brividi",
                "testo": (f"{nome} ha subito {tardi} dei {totale} gol dopo il 75' "
                          f"(il {pct_int(tardi / totale)}% di quelli presi fin qui).")}

    def _gare_finite(self, kickoff: datetime) -> Any:
        """Gare di campionato già giocate prima del calcio d'inizio (stagione corrente)."""
        if self.fixtures.empty or "status" not in self.fixtures.columns:
            return self.fixtures
        fin = self.fixtures[(self.fixtures.status == "finished")
                            & (self.fixtures.utc_kickoff < kickoff)]
        return fin

    def _sapere_campo(self, team_id: int, nome: str, in_casa: bool,
                      kickoff: datetime) -> dict[str, str] | None:
        """«Dentro le mura» / «Lontano da casa»: il rendimento nel proprio campo.

        Il «Confronto di stagione» dice quanto vale la squadra **in media**; qui si
        separa ciò che ha fatto dove si gioca questa partita: il vantaggio del campo
        non è una voce di colore, è metà del punteggio di una squadra di metà
        classifica. Pubblicato solo con almeno **3** gare giocate in quel ruolo:
        con una o due il bilancio è un caso, non un fatto.
        """
        fin = self._gare_finite(kickoff)
        if fin.empty:
            return None
        colonna = "home_id" if in_casa else "away_id"
        gare = fin[fin[colonna] == team_id]
        v = p = s = 0
        for _, r in gare.iterrows():
            hg, ag = r.home_goals, r.away_goals
            if hg is None or ag is None or pd.isna(hg) or pd.isna(ag):
                continue
            fatti, subiti = (hg, ag) if in_casa else (ag, hg)
            if fatti > subiti:
                v += 1
            elif fatti < subiti:
                s += 1
            else:
                p += 1
        n = v + p + s
        if n < 3:
            return None
        punti = 3 * v + p
        esito = (f"{it_plural(v, 'vittoria', 'vittorie')}, {it_plural(p, 'pareggio')} "
                 f"e {it_plural(s, 'sconfitta', 'sconfitte')}")
        titolo = "Dentro le mura" if in_casa else "Lontano da casa"
        dove = "in casa" if in_casa else "in trasferta"
        return {"titolo": titolo,
                "testo": (f"{nome} {dove}: {esito} in {it_plural(n, 'gara')} "
                          f"({it_plural(punti, 'punto', 'punti')} su {3 * n}, "
                          f"{_it2(punti / n)} a gara).")}

    def _sapere_bomber(self, match_id: int, team_id: int, nome: str,
                       kickoff: datetime) -> dict[str, str] | None:
        """«L'uomo gol»: chi ha segnato di più per quella squadra in questo campionato.

        Fatto sempre disponibile (basta un gol segnato) e mai ridondante: la scheda
        elenca la rosa in ordine di ruolo, non dice chi sta segnando. Se il giocatore
        risulta **indisponibile** per questa partita lo dice: «il miglior marcatore è
        fuori» è esattamente l'informazione che manca a chi legge, e nascondere il
        nome solo perché è infortunato sarebbe una verità a metà.
        """
        if self.player_stats.empty:
            return None
        ps = self.player_stats[(self.player_stats.team_id == team_id)
                               & (self.player_stats.key == "goals")]
        if ps.empty:
            return None
        fin = self._gare_finite(kickoff)
        if not fin.empty:
            giocate = {int(x) for x in fin.match_id}
            ps = ps[ps.match_id.isin(giocate)]
        if ps.empty:
            return None
        somme = ps.groupby("player_id")["value"].sum().sort_values(ascending=False,
                                                                   kind="mergesort")
        if somme.empty:
            return None
        pid = int(somme.index[0])
        # La fonte scrive lo stesso giocatore in due modi («Adzic» e «Adžić»): il nome
        # pubblicato è la grafia più frequente, non la prima riga capitata — altrimenti
        # la stessa scheda potrebbe chiamarlo in due modi diversi fra le sue sezioni.
        nomi = ps.loc[ps.player_id == pid, "player_name"].mode()
        pname = str(nomi.iloc[0]) if len(nomi) else ""
        if not pname:
            return None
        try:
            gol = int(somme.iloc[0])
        except (TypeError, ValueError):
            return None
        if gol < 1:
            return None
        assist = self._assist_giocatore(team_id, pid, kickoff)
        testo = (f"il miglior marcatore di {nome} in questo campionato è {pname} "
                 f"({it_plural(gol, 'gol')}"
                 + (f" e {it_plural(assist, 'assist')})" if assist else ")"))
        if not self.lineup.empty:
            fuori = self.lineup[(self.lineup.match_id == match_id)
                                & (self.lineup.team_id == team_id)
                                & (self.lineup.role == "unavailable")
                                & (self.lineup.player_id == pid)]
            if not fuori.empty:
                tipo = str(fuori.iloc[0].get("unavailability_type") or "").strip().lower()
                # unavailability_it() è lo stesso traduttore usato dalle righe 2529 e 3569:
                # qui era l'unico punto a stampare il valore grezzo della fonte, e a schermo
                # usciva «(injury)» / «(suspension)» in inglese (8 occorrenze, audit 18/09).
                testo += (", che però è indisponibile per questa gara"
                          + (f" ({unavailability_it(tipo)})"
                             if tipo in ("injury", "suspension") else ""))
        return {"titolo": "L'uomo gol", "testo": testo + "."}

    def _news_branch(self, row: dict[str, Any]) -> str:
        """Brano della notizia **senza la testata**: il nome della testata non è contenuto.

        Difetto misurato (docs/24 §3): la descrizione di Google News è «titolo + testata»,
        quindi classificando titolo+brano la categoria la decideva la testata — un pezzo di
        cronaca ripreso da TUTTOmercatoWEB risultava «Mercato» e un titolo di Calciomercato
        pure. Il brano si usa, ma ripulito dai riferimenti alla fonte.
        """
        desc = str(row.get("description") or "")
        src = str(row.get("source") or "").strip()
        for s in (src, "Google News", "ESPN"):
            if s:
                desc = re.sub(re.escape(s), " ", desc, flags=re.IGNORECASE)
        title = str(row.get("title") or "")
        if title and title.lower() in desc.lower():
            desc = desc.lower().replace(title.lower(), " ")
        return desc.strip()

    def match_squad(self, match_id: int, team_id: int) -> list[dict[str, Any]]:
        """Rosa della partita secondo FotMob: nome e stato (titolare, panchina, indisponibile).

        Serve al bollettino stampa per due cose: riconoscere un giocatore citato in un
        titolo e dire in che stato è registrato per **questa** partita (docs/24 §3).
        """
        if self.lineup.empty:
            return []
        rows = self.lineup[(self.lineup.match_id == match_id) & (self.lineup.team_id == team_id)
                           & self.lineup.role.isin(["starter", "sub", "unavailable"])]
        out = []
        for r in rows.itertuples(index=False):
            name = str(r.player_name or "").strip()
            if name:
                out.append({"name": name, "status": str(r.role)})
        return out

    # ---- mercato: arrivi e partenze (docs/21 P2-7, rifatto in docs/24 §4) ---------------------
    TRANSFER_GAP_DAYS: ClassVar[int] = 21
    TRANSFER_STALE_DAYS: ClassVar[int] = 90
    #: Entro quanti giorni due annunci dello stesso giocatore nella stessa direzione sono la
    #: stessa mossa ripubblicata con la data aggiornata. Misurato il 2026-10-07: le
    #: ri-pubblicazioni con data spostata stanno entro 25 giorni (0, 7, 11, 12, 13, 14, 15,
    #: 22, 24, 25), quindi la soglia tonda a 30 giorni non taglia nessun movimento vero.
    TRANSFER_REPUBLISH_DAYS: ClassVar[int] = 30
    #: alias della costante di modulo (vedi :data:`TRANSFER_DEDUP_HOURS`)
    TRANSFER_DEDUP_HOURS: ClassVar[int] = TRANSFER_DEDUP_HOURS

    @staticmethod
    def fee_eur(value: Any) -> float | None:
        """Importo in euro da come lo pubblica la fonte; ``None`` se non è un importo.

        La fonte scrive l'importo in cifre (``3500000``), la formula in lettere
        (``prestito``, ``gratuito``) o dichiara di non dirlo (``undisclosed``). Tollerante
        per sicurezza su ``€ 3.5M``/``3,5 mln``: se non è un numero, non si inventa nulla.
        """
        if value is None:
            return None
        if isinstance(value, (int, float)):
            return float(value) if value > 0 else None
        t = str(value).strip().lower().replace("€", "").replace("eur", "").strip()
        if not t:
            return None
        t = t.replace(" ", "")
        m = re.fullmatch(r"([0-9][0-9.,]*)(m|mln|milioni|k|mila)?", t)
        if not m:
            return None
        num = m.group(1)
        mult = 1.0
        if m.group(2) in ("m", "mln", "milioni"):
            mult = 1_000_000.0
        elif m.group(2) in ("k", "mila"):
            mult = 1_000.0
        if mult == 1.0 and "," in num and "." in num:
            num = num.replace(".", "").replace(",", ".")
        elif "," in num:
            num = num.replace(",", ".")
        try:
            v = float(num) * mult
        except ValueError:
            return None
        return v if v > 0 else None

    @staticmethod
    def fee_it(value: Any) -> str:
        """Importo leggibile: ``12500000`` → ``12,5 M€``; formule tradotte, mai inglese."""
        t = str(value or "").strip()
        low = t.lower()
        if low in ("", "undisclosed", "n/d", "non noto"):
            return "importo non noto"
        if low in ("prestito", "loan", "on loan"):
            return "prestito"
        if low in ("gratuito", "free", "free transfer", "svincolato"):
            return "gratuito"
        v = MatchAnalysis.fee_eur(value)
        if v is None:
            return t                      # testo della fonte non riconosciuto: si pubblica com'è
        if v >= 1_000_000:
            n = f"{v / 1_000_000:.1f}".replace(".", ",")
            return f"{n.rstrip('0').rstrip(',')} M€"
        if v >= 1_000:
            n = f"{v / 1_000:.0f}"
            return f"{n} k€"
        return f"{v:.0f} €"

    def transfer_window(self, team_id: int, match_id: int | None = None,
                        n: int = 4, *, now: Any = None) -> dict[str, Any] | None:
        """Ultimo gruppo di movimenti della squadra, ricavato dai dati FotMob.

        Rifatto in ``docs/24`` §4. La versione precedente pubblicava le 4 voci più recenti
        di tutta la tabella chiamandole «ultima finestra»: misurato sul sito del 2026-09-16,
        il 28% delle righe mostrate (1.187 su 4.231) veniva dalla stagione 2025-26, cioè
        dalla finestra di gennaio, e il tipo di movimento era tradotto con una mappa
        sbagliata (``contract`` → «rinnovo di contratto» su 630 righe su 1.115, che erano
        trasferimenti veri).

        Ora: la finestra è **ricavata dai dati** (dal movimento più recente all'indietro
        finché non passa più di :data:`TRANSFER_GAP_DAYS` fra due movimenti), si pubblicano
        gli estremi veri, e i movimenti si ordinano per importo pubblicato (a parità, per
        data) — cioè si vedono i colpi, non quattro voci qualunque. Gli importi si
        pubblicano in forma leggibile (``12,5 M€``) e in italiano.

        Se la fonte non ha movimenti recenti la card **non sparisce**: dice da quando non
        ne pubblica. ``now`` e, se noto, il kickoff delimitano le date prima della
        deduplicazione; non sono timestamp di conoscenza storica della fonte.
        Con ``match_id`` si incrociano **tutti** gli arrivi (``n`` è solo un limite grafico)
        con la distinta raccolta, distinguendo ufficiale, prevista e ultima disponibile.
        Gratuiti, prestiti senza cifra e dati non dichiarati sono categorie separate;
        il saldo è parziale e non si calcola inventando lo zero di un lato ignoto.
        """
        out: dict[str, Any] = {"arrivals": [], "departures": [], "n_in": 0, "n_out": 0,
                               "window_start": "", "window_end": "", "stale": False,
                               "spesa": None, "incasso": None, "saldo": None,
                               "importi_noti": 0, "importi_mancanti": 0, "in_campo": [],
                               "gratuiti": 0, "prestiti_senza_importo": 0,
                               "lineup_origin": self.transfer_lineup_origin(match_id),
                               "ultimo": ""}
        out["lineup_label"] = self.TRANSFER_LINEUP_LABELS[out["lineup_origin"]]
        if self.transfers.empty or "player_name" not in self.transfers.columns:
            return None
        df = self.transfers[self.transfers.team_id == team_id].copy()
        cutoff = pd.to_datetime(now, utc=True) if now is not None else pd.Timestamp.now(tz="UTC")
        if match_id is not None and not self.fixtures.empty:
            match = self.fixtures[self.fixtures.match_id == match_id]
            if not match.empty:
                ko = pd.to_datetime(match.iloc[0].utc_kickoff, utc=True, errors="coerce")
                if pd.notna(ko):
                    cutoff = min(cutoff, ko)
        # Prima della deduplica: una ripubblicazione futura non deve sostituire la voce pre-partita.
        df = df[parse_moments(df.get("date")) <= cutoff]
        if df.empty:
            return None
        # due difetti misurati il 2026-10-07 (docs/56 §2): le date della fonte hanno due
        # formati e il parser li azzerava in silenzio, e lo stesso movimento è pubblicato
        # più volte (ora locale vs UTC, diacritici nel nome) → una riga per movimento.
        df = dedup_transfers(df)
        df = df.rename(columns={"_dt": "_date"})
        if df.empty:
            return None
        df = df.sort_values("_date", ascending=False)
        dates = df._date.tolist()
        first = dates[0]
        for prev, cur in pairwise(dates):
            if (prev - cur) > pd.Timedelta(days=self.TRANSFER_GAP_DAYS):
                break
            first = cur
        finestra = df[df._date >= first]
        ultimo = pd.Timestamp(dates[0])
        out["ultimo"] = ultimo.strftime("%d/%m/%Y")
        out["window_start"] = pd.Timestamp(first).strftime("%d/%m/%Y")
        out["window_end"] = ultimo.strftime("%d/%m/%Y")
        if (cutoff - ultimo).days > self.TRANSFER_STALE_DAYS:
            out["stale"] = True
            return out

        def entries(direction: str) -> list[dict[str, Any]]:
            """Una riga per giocatore: la versione più recente pubblicata dalla fonte.

            La finestra è concatenata (finché fra due movimenti non passano più di
            :data:`TRANSFER_GAP_DAYS` giorni), quindi la stessa mossa può comparire due
            volte con date diverse o col nome del club scritto in modi diversi. Misurato il
            2026-10-07 sui 132 club in finestra: su 2.902 annunci (già deduplicati entro 3
            ore) le righe in più per lo stesso giocatore erano **111** — 103 la stessa mossa
            con la data aggiornata o il nome del club riscritto, 5 due versioni della stessa
            cessione (prestito e cessione definitiva), 3 l'importo pubblicato dopo — e
            **nessuna** era un secondo movimento vero nella stessa direzione (0 casi con
            controparte diversa e più di 30 giorni di distanza). Si tiene la riga più
            recente, con la sua data e il suo importo: mai campi mescolati da righe diverse.
            Due movimenti dello stesso giocatore verso club diversi a più di
            :data:`TRANSFER_REPUBLISH_DAYS` giorni restano due righe (misurato: nel finestra
            attuale non ce ne sono, ma la regola non li nasconde).
            """
            d = finestra[finestra.direction == direction]
            if d.empty:
                return []
            def riga(r: dict[str, Any]) -> dict[str, Any]:
                date = pd.Timestamp(r["_date"])
                amount = self.fee_eur(r.get("fee_text"))
                fee = self.fee_it(r.get("fee_text"))
                kind = ("numeric" if amount is not None else "free" if fee == "gratuito"
                        else "loan" if fee == "prestito" else "unknown")
                return {"name": str(r["player_name"]),
                        "counterpart": str(r.get("counterpart") or ""),
                        "fee": fee, "fee_eur": amount, "fee_kind": kind,
                        "is_loan": str(r.get("transfer_type") or "").lower() in {"on loan", "loan", "prestito"},
                        "date_it": date.strftime("%d/%m/%Y"),
                        "date": int(date.timestamp()),
                        "_club": soft_key(str(r.get("counterpart") or ""))}

            scelte: dict[str, dict[str, Any]] = {}
            for r in d.sort_values("_date", ascending=False).to_dict("records"):
                # dalla più recente: la versione pubblicata per ultima vince. Le righe più
                # vecchie dello stesso giocatore si fondono solo se sono la stessa mossa —
                # stesso club (anche scritto in modi diversi) o a meno di
                # :data:`TRANSFER_REPUBLISH_DAYS` giorni — altrimenti restano due movimenti.
                k = soft_key(str(r.get("player_name") or ""))
                nuova = riga(r)
                tenuta = scelte.get(k)
                if tenuta is None:
                    scelte[k] = nuova
                    continue
                stessa_mossa = (nuova["_club"] and nuova["_club"] == tenuta["_club"]) or \
                    (tenuta["date"] - nuova["date"]) <= self.TRANSFER_REPUBLISH_DAYS * 86400
                if not stessa_mossa:
                    # secondo movimento dello stesso giocatore nella stessa direzione
                    scelte[f"{k}|{nuova['date']}"] = nuova
            rows = list(scelte.values())
            # importo pubblicato prima, poi il più recente: i colpi si vedono
            rows.sort(key=lambda x: (-(x["fee_eur"] or 0.0), -x["date"]))
            return rows

        movimenti = {d: entries(d) for d in ("in", "out")}
        for direction, chiave, count in (("in", "arrivals", "n_in"), ("out", "departures", "n_out")):
            rows = movimenti[direction]
            out[chiave] = rows[:n]
            out[count] = len(rows)
        # Le formule sono informazioni, non importi mancanti indistinti (docs/95).
        all_moves = movimenti["in"] + movimenti["out"]
        out["importi_noti"] = sum(r["fee_kind"] == "numeric" for r in all_moves)
        out["gratuiti"] = sum(r["fee_kind"] == "free" for r in all_moves)
        out["prestiti_senza_importo"] = sum(r["fee_kind"] == "loan" for r in all_moves)
        out["importi_mancanti"] = sum(r["fee_kind"] == "unknown" for r in all_moves)

        def known_total(rows: list[dict[str, Any]]) -> float | None:
            numeric = [r["fee_eur"] for r in rows if r["fee_kind"] == "numeric"]
            if numeric:
                return float(sum(numeric))  # parziale: mai il costo complessivo del mercato
            # Senza cifre, solo gratuiti o nessun movimento sostengono lo zero.
            return 0.0 if all(r["fee_kind"] == "free" for r in rows) else None

        out["spesa"], out["incasso"] = known_total(movimenti["in"]), known_total(movimenti["out"])
        if out["spesa"] is not None and out["incasso"] is not None:
            out["saldo"] = out["spesa"] - out["incasso"]
        # Lo zero contabile non è un valore di mercato assente: non passarlo a fee_it(0).
        for key in ("spesa", "incasso", "saldo"):
            value = out[key]
            out[key + "_it"] = ("non quantificabile" if value is None else "0 €" if value == 0
                                else self.fee_it(abs(value)))
        out["saldo_segno"] = ("+" if out["saldo"] > 0 else "−") if out["saldo"] else ""
        # Il limite grafico di quattro righe non restringe i giocatori da incrociare.
        out["in_campo"] = self.arrivals_on_pitch(team_id, match_id, movimenti["in"]) if match_id else []
        return out

    TRANSFER_LINEUP_LABELS: ClassVar[dict[str, str]] = {
        "official": "distinta ufficiale", "predicted": "formazione prevista",
        "previous": "ultima distinta disponibile", "unknown": "distinta raccolta (tipo non dichiarato)",
    }

    def transfer_lineup_origin(self, match_id: int | None) -> str:
        if match_id is None or self.info.empty:
            return "unknown"
        rows = self.info[self.info.match_id == match_id]
        raw = str(rows.iloc[0].get("lineup_type", "")) if not rows.empty else ""
        return {"confirmed": "official", "official": "official", "predicted": "predicted",
                "probable": "predicted", "lastStarting11": "previous"}.get(raw, "unknown")

    def arrivals_on_pitch(self, team_id: int, match_id: int,
                          arrivals: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Arrivi riconosciuti per nome nella distinta raccolta, una volta per persona.

        Una distinta può essere prevista o essere l'ultima disponibile: lo stato non è
        una conferma di impiego. Il chiamante passa tutti gli arrivi, non il top-4 visibile.
        La tabella trasferimenti non fornisce ID: nessun abbinamento fuzzy inventato.
        """
        if not arrivals or self.lineup.empty:
            return []
        rows = self.lineup[(self.lineup.match_id == match_id) & (self.lineup.team_id == team_id)
                           & (self.lineup.role.isin(["starter", "sub"]))]
        if rows.empty:
            return []
        origin = self.transfer_lineup_origin(match_id)
        qualifiers = {"official": "", "predicted": " nella previsione",
                      "previous": " nell’ultima distinta", "unknown": " nella distinta raccolta"}
        per_nome: dict[str, dict[str, Any]] = {}
        for r in rows.itertuples(index=False):
            status = ("titolare" if r.role == "starter" else "a disposizione") + qualifiers[origin]
            per_nome[soft_key(str(r.player_name))] = {
                "name": str(r.player_name), "role": str(r.role),
                "value": float(r.market_value_eur) if pd.notna(r.market_value_eur) else 0.0,
                "status": status}
        out = []
        seen = set()
        for a in arrivals:
            name = soft_key(str(a["name"]))
            hit = per_nome.get(name)
            if hit and name not in seen:
                seen.add(name)
                out.append({"name": hit["name"], "status": hit["status"], "value": hit["value"]})
        out.sort(key=lambda x: (-x["value"], x["name"]))
        return out

    def team_player_names(self, team_id: int) -> list[str]:
        """Nomi dei giocatori della squadra visti in stagione (per riconoscerli nei titoli)."""
        if self.player_stats.empty or "player_name" not in self.player_stats.columns:
            return []
        cache = getattr(self, "_player_names_by_team", None)
        ps_len = len(self.player_stats)
        if cache is None or getattr(self, "_player_names_ps_len", -1) != ps_len:
            cache = {}
            sub = self.player_stats[["team_id", "player_name"]].dropna().drop_duplicates()
            for tid_k, grp in sub.groupby("team_id"):
                cache[int(tid_k)] = [str(n) for n in grp["player_name"].tolist()]
            self._player_names_by_team = cache
            self._player_names_ps_len = ps_len
        return cache.get(int(team_id), [])

    def unavailable_for_news(self, team_name: str) -> list[str]:
        """Nomi degli indisponibili più recenti della squadra (per selezionare le notizie)."""
        if self.lineup.empty:
            return []
        canon = canonical(team_name)
        ids = self.fixtures[self.fixtures.home_name.map(canonical) == canon].home_id
        ids = set(ids) | set(self.fixtures[self.fixtures.away_name.map(canonical) == canon].away_id)
        if not ids:
            return []
        un = self.lineup[(self.lineup.team_id.isin(ids)) & (self.lineup.role == "unavailable")]
        return sorted(un.player_name.dropna().unique().tolist())[:12]


    @staticmethod
    def form_summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
        """Forma compatta per le liste: sequenza V/N/P e punti, sempre dal più vecchio al più recente."""
        points = sum(3 if row["res"] == "V" else 1 if row["res"] == "N" else 0 for row in rows)
        return {"rows": rows, "sequence": "".join(row["res"] for row in rows),
                "points": points, "n": len(rows)}

    def list_context(self, match_id: int, home_id: int, away_id: int,
                     home_name: str, away_name: str, kickoff: pd.Timestamp) -> dict[str, Any]:
        """Contesto a colpo d'occhio per una riga della pagina «Oggi».

        È deliberatamente più leggero di :meth:`build`: usa solo segnali già raccolti e non
        costruisce grafici, cronaca o tabelle avanzate. In questo modo l'elenco può mostrare
        la profondità disponibile su tutte le partite senza duplicare la scheda completa.
        """
        home_st, away_st = self.standing(home_name), self.standing(away_name)
        info = _first(self.info[self.info.match_id == match_id]) if not self.info.empty else {}
        weather = self._weather(match_id, _val(info, "weather_desc"),
                                _val(info, "weather_temp_c"), _val(info, "weather_precip_chance"))
        weather["wind"] = _val(info, "weather_wind")
        # livello e motivi del meteo: una sola funzione, condivisa con `build` e con la
        # narrativa (prima le stesse soglie erano scritte in tre punti diversi, docs/56 §3)
        weather.update(weather_flags(weather))
        h2h_n = len(self._h2h_core(match_id, home_id, away_id, kickoff, n=60))
        # bilancio completo H2H per la card compatta (V/N/P dal punto di vista casa attuale, gol/gara, BTTS)
        try:
            h2h_pat = self.h2h_pattern(match_id, home_id, away_id, kickoff, n=60)
        except Exception:
            h2h_pat = None
        try:
            h2h_stat = self.h2h_stats(match_id, home_id, away_id, kickoff, n=5)
        except Exception:
            h2h_stat = None
        return {
            "home": {"standing": home_st,
                     "form": self.form_summary(self.form(home_id, kickoff, n=5))},
            "away": {"standing": away_st,
                     "form": self.form_summary(self.form(away_id, kickoff, n=5))},
            "prediction": self.prediction(match_id, home_name, away_name),
            "weather": weather,
            # una sola fonte per l'arbitro (P1.3, docs/19 §2.6): referee_profile() porta
            # anche il confronto con la media di lega; il dizionario scritto a mano qui
            # non l'aveva ed è lo schema che generava etichette sbagliate.
            "referee": self.referee_profile(match_id),
            "h2h_n": h2h_n,
            "h2h": h2h_pat,
            "h2h_recent": h2h_stat,
        }

    # ---- xG di stagione (Understat se c'è, altrimenti FotMob) ---------------------------------
    #
    # Scarto fra punti e xPTS: **banda di rumore misurata**, non una soglia a occhio.
    # Deviazione standard di (punti − xPTS) su una singola gara-squadra, misurata il 2026-10-09
    # sulle 502 gare-squadra di `understat_team_matches` della stagione in corso: **1,13 punti**
    # (media −0,02: gli xPTS non sono distorti). Lo scarto di stagione è una somma di n gare
    # indipendenti, quindi la banda cresce con √n: a 5 gare 1σ = 2,53 punti, a 7 gare 3,00.
    # La vecchia soglia fissa a ±2 punti (scritta nel template) pubblicava un verdetto su
    # 19 squadre su 64 il cui scarto era **sotto** il rumore, e contraddiceva la soglia ±3 della
    # narrativa su 24 squadre su 132 (docs/64 §2.2).
    XPTS_NOISE_SD: ClassVar[float] = 1.133     # σ di (punti − xPTS) su una gara-squadra
    XPTS_MIN_PLAYED: ClassVar[int] = 3         # sotto le 3 gare nessun verdetto: solo i numeri

    @classmethod
    def xpts_band(cls, played: Any) -> float | None:
        """Ampiezza della banda di rumore (1σ) dello scarto punti−xPTS dopo ``played`` gare."""
        try:
            n = int(played)
        except (TypeError, ValueError):
            return None
        if n < cls.XPTS_MIN_PLAYED:
            return None
        return cls.XPTS_NOISE_SD * math.sqrt(n)

    @classmethod
    def xpts_reading(cls, pts: Any, xpts: Any, played: Any) -> dict[str, Any] | None:
        """Lettura unica dello scarto punti−xPTS: usata da card, «Clima del club» e narrativa.

        Restituisce ``{"diff", "band", "verdict", "played"}`` con ``verdict`` in
        ``sopra`` / ``sotto`` / ``linea``. Una sola fonte per tutte le card della pagina:
        prima la stessa squadra poteva essere «sopra atteso» nella card e muta nell'analisi
        pre-partita, perché le due soglie (±2 e ±3) erano scritte in posti diversi.
        """
        if pts is None or xpts is None:
            return None
        try:
            diff = float(pts) - float(xpts)
        except (TypeError, ValueError):
            return None
        band = cls.xpts_band(played)
        if band is None:
            return {"diff": diff, "band": None, "verdict": None, "played": played}
        verdict = "sopra" if diff >= band else "sotto" if diff <= -band else "linea"
        return {"diff": diff, "band": band, "verdict": verdict, "played": played}

    @staticmethod
    def _poisson_xpts(lh: float, la: float) -> tuple[float, float]:
        """xPTS attesi di una partita dai soli xG (Poisson indipendente): (xPTS casa, trasferta).

        Probabilità P(vittoria casa), P(pareggio), P(vittoria trasferta) dalle λ = xG delle due
        squadre; xPTS = 3×P(vittoria) + P(pareggio). La coda oltre λ+12 gol è trascurabile.
        """
        g = np.arange(int(max(lh, la)) + 13)                 # gol possibili: 0..λ+12
        pa = poisson.pmf(g, la)                             # gol della squadra in trasferta
        p_draw = float((poisson.pmf(g, lh) * pa).sum())
        p_home = float((poisson.sf(g, lh) * pa).sum())      # la casa segna più di k
        p_away = float((poisson.cdf(g - 1, lh) * pa).sum()) # gol casa < k (cdf(-1) = 0)
        return 3 * p_home + p_draw, 3 * p_away + p_draw

    def _match_kickoffs(self) -> pd.Series:
        """``match_id`` → calcio d'inizio UTC, dal calendario (cache di istanza)."""
        s = getattr(self, "_ko_cache", None)
        if s is None:
            if self.fixtures.empty or "utc_kickoff" not in self.fixtures.columns:
                s = pd.Series(dtype="datetime64[ns, UTC]")
            else:
                fx = self.fixtures.drop_duplicates("match_id")
                s = pd.Series(pd.to_datetime(fx.utc_kickoff, utc=True, errors="coerce").to_numpy(),
                              index=fx.match_id.astype(int))
            self._ko_cache = s
        return s

    def _finite_nel_calendario(self) -> pd.DataFrame:
        """Righe ``match_info`` delle gare finite **nel calendario** (``fixtures``).

        Il calendario è l'autorità su «gara giocata» (docs/64 §7, invariante [44]
        ``gare_prima``): ``match_info`` può essere avanti — stato ``finished`` con xG
        mentre il calendario è ancora indietro, per una cache HTTP incoerente fra le
        fasi del collect (caso reale: daily ``38005701599``, issue #99) — e non deve
        gonfiare un campione pubblicato. Senza calendario si ripiega su ``match_info``.
        """
        if self.info.empty or self.fixtures.empty:
            return self.info
        cal = self.fixtures[self.fixtures.status == "finished"]
        return self.info[self.info.match_id.astype(int).isin(set(cal.match_id.astype(int)))]

    def _us_dates(self) -> pd.Series:
        """Date delle gare-squadra Understat come timestamp UTC (cache di istanza)."""
        s = getattr(self, "_usdt_cache", None)
        if s is None:
            s = (pd.to_datetime(self.us_team["date"], utc=True, errors="coerce")
                 if not self.us_team.empty and "date" in self.us_team.columns
                 else pd.Series(dtype="datetime64[ns, UTC]"))
            self._usdt_cache = s
        return s

    @staticmethod
    def _as_utc(when: Any) -> pd.Timestamp | None:
        """Normalizza un istante a UTC; ``None`` se non è una data utilizzabile."""
        if when is None:
            return None
        ts = pd.Timestamp(when)
        if pd.isna(ts):
            return None
        return ts.tz_localize("UTC") if ts.tzinfo is None else ts.tz_convert("UTC")

    #: Una squadra gioca al più una partita in 24 ore: una riga Understat delle squadre
    #: della gara descritta entro questa finestra dal calcio d'inizio è **quella** gara.
    US_STESSA_GARA: ClassVar[pd.Timedelta] = pd.Timedelta(hours=24)

    def _squadre_descritta(self, team_id: int, cut: pd.Timestamp | None) -> frozenset[str]:
        """Le due squadre della partita che la scheda descrive (insieme vuoto se non c'è).

        Serve a togliere la gara descritta dal campione «alla vigilia» di Understat:
        la fonte data la partita qualche minuto **prima** del calcio d'inizio FotMob
        (misurato il 2026-10-10 su 6 riquadri: Cagliari–Lecce 16:00 vs 16:30,
        Lille–PSG 18:45 vs 19:00, Atlético Madrid–Málaga 19:00 vs 19:05) e il taglio
        ingenuo ``date < before`` la lasciava entrare: la scheda pubblicava i numeri
        della partita stessa come se fossero «la stagione fino alla vigilia».
        """
        if cut is None or self.fixtures.empty or "utc_kickoff" not in self.fixtures.columns:
            return frozenset()
        fx = self.fixtures
        ko = pd.to_datetime(fx.utc_kickoff, utc=True, errors="coerce")
        righe = fx[((fx.home_id == team_id) | (fx.away_id == team_id)) & (ko == cut)]
        if righe.empty:
            return frozenset()
        r = righe.iloc[0]
        return frozenset({canonical(str(r.home_name)), canonical(str(r.away_name))})

    def _us_alla_vigilia(self, rows: pd.DataFrame, cut: pd.Timestamp | None,
                         descritta: frozenset[str] = frozenset()) -> pd.DataFrame:
        """Righe Understat **prima della vigilia** di ``cut``, gara descritta esclusa.

        ``descritta`` = squadre della partita che la scheda descrive
        (:meth:`_squadre_descritta`): le loro righe entro 24 ore dal calcio d'inizio
        sono la gara stessa e non entrano né nel campione della squadra né nella media
        di lega. Per le altre squadre il taglio resta ``date < before``.
        """
        if cut is None or rows.empty:
            return rows
        dt = self._us_dates().reindex(rows.index)
        keep = dt < cut
        if descritta:
            keep &= ~((dt >= cut - self.US_STESSA_GARA)
                      & rows.team_name.map(canonical).isin(descritta))
        return rows[keep]

    def _league_xg_reference(self, source: str, key: Any,
                             before: pd.Timestamp | None = None,
                             descritta: frozenset[str] = frozenset()) -> dict[str, float] | None:
        """Medie di lega per gara-squadra (xG e PPDA) **dalla stessa fonte** della squadra.

        Senza un riferimento, «xG creati 1,42» non dice se è tanto o poco: la card lo
        rapportava a nulla (docs/64 §2.3). Le due fonti non sono confrontabili fra loro —
        misurato il 2026-10-09: in Bundesliga Understat dà 1,96 xG per gara-squadra e FotMob
        1,79 — quindi il riferimento si calcola sempre con la fonte della squadra:

        * ``Understat`` → media su tutte le gare-squadra del campionato nella stagione in corso;
        * ``FotMob``    → media sulle gare finite con xG della lega (``match_info`` legato al
          calendario: ``match_info.league_id`` **non** è affidabile — sulle 73 gare di
          Eredivisie vale 937276, un id di fase, mai 57).

        ``before`` taglia il riferimento alla stessa data del campione della squadra
        (`docs/64` §7): confrontare 4 gare di una squadra con 7 giornate di campionato
        sarebbe un rapporto fra due finestre diverse.
        """
        cache = getattr(self, "_lg_xg_cache", None)
        if cache is None:
            cache = self._lg_xg_cache = {}
        ck = (source, key, before, descritta)
        if ck in cache:
            return cache[ck]
        out: dict[str, float] | None = None
        if source == "Understat" and not self.us_team.empty and key is not None:
            rows = self.us_team[self.us_team.league_slug == key]
            if before is not None:
                # anche la media di lega è «alla vigilia»: la gara descritta non entra
                # nel riferimento contro cui si rapporta la squadra (docs/76 §1)
                rows = self._us_alla_vigilia(rows, before, descritta)
            if len(rows) >= self.LEAGUE_REF_MIN_ROWS:
                out = {"xg_pm": float(rows.xg.mean()), "n": len(rows)}
                ppda = pd.to_numeric(rows.get("ppda"), errors="coerce").dropna() \
                    if "ppda" in rows.columns else pd.Series(dtype=float)
                if len(ppda):
                    out["ppda"] = float(ppda.mean())
        elif source == "FotMob" and key is not None and not self.info.empty and not self.fixtures.empty:
            mids = set(self.fixtures.loc[self.fixtures.league_id == key, "match_id"].astype(int))
            fin = self._finite_nel_calendario()
            fin = fin[fin.match_id.astype(int).isin(mids)]
            if before is not None:
                ko = fin.match_id.astype(int).map(self._match_kickoffs())
                fin = fin[ko < before]
            fin = fin.dropna(subset=["home_xg", "away_xg"])
            if len(fin) * 2 >= self.LEAGUE_REF_MIN_ROWS:
                out = {"xg_pm": float((fin.home_xg.sum() + fin.away_xg.sum()) / (2 * len(fin))),
                       "n": int(len(fin) * 2)}
        cache[ck] = out
        return out

    LEAGUE_REF_MIN_ROWS: ClassVar[int] = 20   # gare-squadra minime per pubblicare la media di lega
    XG_RATIO_MIN_GAMES: ClassVar[int] = 3    # gare minime della squadra per pubblicare il rapporto
    PPDA_SD: ClassVar[float] = 6.50          # sd del PPDA per gara-squadra (502 gare, 2026-10-09)

    def _team_league_id(self, team_id: int) -> Any:
        """``league_id`` della squadra dal calendario (unica fonte completa su tutte e 7 le leghe)."""
        if self.fixtures.empty or "league_id" not in self.fixtures.columns:
            return None
        rows = self.fixtures[(self.fixtures.home_id == team_id) | (self.fixtures.away_id == team_id)]
        if rows.empty:
            return None
        vals = rows.league_id.dropna()
        return vals.iloc[0] if len(vals) else None

    def _with_league_ref(self, out: dict[str, Any], source: str, key: Any,
                         before: pd.Timestamp | None = None,
                         descritta: frozenset[str] = frozenset()) -> dict[str, Any]:
        """Aggiunge a ``out`` il rapporto con la media di lega e la lettura dello scarto xPTS."""
        ref = self._league_xg_reference(source, key, before, descritta)
        if ref and ref.get("xg_pm"):
            out["league_xg_pm"] = ref["xg_pm"]
            out["league_n"] = ref["n"]
            # Il rapporto si pubblica solo con un campione che lo regga (`docs/64` §7): lo xG
            # per gara-squadra ha sd 1,04 su media 1,69, quindi l'errore standard del rapporto
            # vale ±0,61× dopo 1 gara e ±0,43× dopo 2 — un «2,74× la media» su una partita sola
            # sarebbe rumore stampato in grassetto. Da 3 gare (±0,35×) in su, come per la banda
            # dello scarto xPTS.
            if (out.get("played") or 0) < self.XG_RATIO_MIN_GAMES:
                out["ratio_short"] = True
            else:
                if out.get("xg_pm") is not None:
                    out["xg_ratio"] = float(out["xg_pm"]) / ref["xg_pm"]
                if out.get("xga_pm") is not None:
                    out["xga_ratio"] = float(out["xga_pm"]) / ref["xg_pm"]
            if ref.get("ppda") is not None:
                out["league_ppda"] = ref["ppda"]
        out["xpts_read"] = self.xpts_reading(out.get("pts"), out.get("xpts"), out.get("played"))
        return out

    def season_xg(self, team_name: str, team_id: int, before: Any = None) -> dict[str, Any] | None:
        """Numeri di stagione di una squadra: xG creati/concessi, xPTS, punti, PPDA.

        ``before`` è il calcio d'inizio della scheda che li pubblica: il campione si ferma
        **alla vigilia di quella partita** (`docs/64` §7). Senza il taglio, una scheda del
        30/08 mostrava medie che includevano le gare di settembre e ottobre — misurato il
        2026-10-09: **750 riquadri su 750** delle schede già giocate contenevano gare
        successive a quella descritta (mediana 3, fino a 7), con scostamenti fino a 3,39 xG
        per gara, mentre la riga «Forma» della stessa card si fermava correttamente alla
        vigilia. Sulle schede pre-partita il taglio non cambia nulla (il calcio d'inizio è nel
        futuro): i numeri restano quelli di tutta la stagione giocata finora.
        """
        canon = canonical(team_name)
        cut = self._as_utc(before)
        # La gara che la scheda descrive non entra nel proprio campione «alla vigilia»:
        # Understat la data qualche minuto prima del calcio d'inizio FotMob e il solo taglio
        # ``date < before`` la lascerebbe dentro (docs/76 §1, misurato su 6 riquadri).
        descritta = self._squadre_descritta(team_id, cut)
        if not self.us_team.empty:
            rows = self.us_team[self.us_team.team_name.map(canonical) == canon]
            if cut is not None and not rows.empty:
                rows = self._us_alla_vigilia(rows, cut, descritta)
            if not rows.empty:
                n = len(rows)
                out = {"source": "Understat", "played": n, "xg": rows.xg.sum(), "xga": rows.xga.sum(),
                       "xg_pm": rows.xg.mean(), "xga_pm": rows.xga.mean(), "xpts": rows.xpts.sum(),
                       "pts": rows.pts.sum(), "ppda": rows.ppda.mean()}
                for col, key in (("ppda_allowed", "ppda_allowed"), ("deep", "deep"),
                                 ("deep_allowed", "deep_allowed")):
                    if col in rows.columns:
                        out[key] = float(rows[col].mean())
                # incertezza del PPDA medio: le fasce dichiarate sono larghe 3 punti, ma
                # l'errore standard della media vale ±6,5 su una gara e ±3,8 su tre (sd 6,50
                # misurata su 502 gare-squadra). Sotto le 3 gare l'aggettivo non si pubblica,
                # sopra si pubblica dichiarando l'errore (`docs/64` §7).
                if out["ppda"] is not None and not pd.isna(out["ppda"]):
                    out["ppda_se"] = self.PPDA_SD / math.sqrt(n)
                    out["ppda_label_ok"] = n >= self.XG_RATIO_MIN_GAMES
                slug = rows.league_slug.iloc[0] if "league_slug" in rows.columns else None
                return self._with_league_ref(out, "Understat", slug, cut, descritta)
        if not self.info.empty:
            # [44] docs/64 §7: il campione è quello dell'oracolo del gate — gare finite
            # **nel calendario** prima della vigilia, con xG completo di entrambe le
            # squadre, così «xG creati» e «xG concessi» restano sulla stessa serie e il
            # numero stampato è quello ricontato dal calendario. Un disallineamento
            # match_info/calendario (daily 38005701599, issue #99) non gonfia il campione.
            fin = self._finite_nel_calendario()
            # Schema incompleto (FotMob cambia payload, o una fase del collect degrada):
            # meglio restare senza xG che rompere l'intero build — la card mostra i suoi
            # numeri, il clima/xPTS tace. Senza questa guardia un `match_info` non vuoto
            # ma senza colonne xG alzava un AttributeError (trovato dal test del 2026-10-11).
            if not {"home_id", "away_id", "home_xg", "away_xg"} <= set(fin.columns):
                fin = pd.DataFrame(columns=["match_id", "home_id", "away_id",
                                            "home_xg", "away_xg"])
            if cut is not None:
                fin = fin[fin.match_id.astype(int).map(self._match_kickoffs()) < cut]
            if {"home_xg", "away_xg"} <= set(fin.columns):
                fin = fin.dropna(subset=["home_xg", "away_xg"])
            h = fin[fin.home_id == team_id]
            a = fin[fin.away_id == team_id]
            xg = pd.concat([h.home_xg, a.away_xg]).dropna()
            xga = pd.concat([h.away_xg, a.home_xg]).dropna()
            if len(xg):
                xpts = pts = None
                # xPTS e punti reali solo dalle partite finite con xG completo (entrambe le λ);
                # senza i gol reali la riga xPTS resta assente (None) come prima.
                if {"home_goals", "away_goals"} <= set(self.info.columns):
                    ok = fin[(fin.home_id == team_id) | (fin.away_id == team_id)]
                    ok = ok.dropna(subset=["home_xg", "away_xg", "home_goals", "away_goals"])
                    if not ok.empty:
                        xpts_total = pts_total = 0
                        for r in ok.itertuples(index=False):
                            xh, xa = self._poisson_xpts(float(r.home_xg), float(r.away_xg))
                            team_home = int(r.home_id) == team_id
                            xpts_total += xh if team_home else xa
                            hg, ag = int(r.home_goals), int(r.away_goals)
                            signed = hg - ag if team_home else ag - hg
                            pts_total += 3 if signed > 0 else 1 if signed == 0 else 0
                        xpts, pts = round(xpts_total, 1), int(pts_total)
                out = {"source": "FotMob", "played": len(xg), "xg": xg.sum(),
                       "xga": xga.sum(), "xg_pm": xg.mean(), "xga_pm": xga.mean(),
                       "xpts": xpts, "pts": pts, "ppda": None}
                return self._with_league_ref(out, "FotMob", self._team_league_id(team_id),
                                             cut, descritta)
        return None

    def season_style(self, team_name: str, team_id: int,
                     before: Any = None) -> dict[str, Any] | None:
        """Stile di stagione: xG/xGA, split azione/palle inattive (FotMob), PPDA/deep (Understat).

        ``before``: stessa finestra di :meth:`season_xg` — i numeri di una scheda si fermano
        alla vigilia della partita che descrivono (`docs/64` §7).
        """
        base = dict(self.season_xg(team_name, team_id, before) or {})
        split = self._season_xg_split(team_id, before)
        if split:
            base.update(split)
        return base or None

    def _season_xg_split(self, team_id: int, before: Any = None) -> dict[str, Any]:
        """xG azione manovrata / palle inattive per gara, dalle partite finite FotMob."""
        if self.team_stats.empty or self.info.empty:
            return {}
        finite = self._finite_nel_calendario()
        cut = self._as_utc(before)
        if cut is not None:
            finite = finite[finite.match_id.astype(int).map(self._match_kickoffs()) < cut]
        fin = set(finite["match_id"].astype(int))
        ts = self.team_stats[(self.team_stats.team_id == team_id)
                             & (self.team_stats.period == "All")
                             & (self.team_stats.match_id.isin(fin))]
        if ts.empty:
            return {}

        def _mean(key: str) -> float | None:
            v = pd.to_numeric(ts.loc[ts.key == key, "value"], errors="coerce").dropna()
            return float(v.mean()) if len(v) else None

        out: dict[str, Any] = {}
        op, sp = _mean("expected_goals_open_play"), _mean("expected_goals_set_play")
        if op is not None:
            out["open_pm"] = op
        if sp is not None:
            out["set_pm"] = sp
        n = ts.loc[ts.key == "expected_goals", "match_id"].nunique()
        if n:
            out["split_played"] = int(n)
        return out

    #: Chiavi FotMob dell'indice di pressione: passaggi dell'avversario nella **sua** metà
    #: campo (la zona che si va ad aggredire) e azioni difensive della squadra.
    PRESS_PASSES_KEY: ClassVar[str] = "own_half_passes"
    PRESS_ACTION_KEYS: ClassVar[tuple[str, ...]] = (
        "matchstats.headers.tackles", "interceptions", "fouls")
    PRESS_GAME_SD: ClassVar[float] = 1.99     # sd per gara-squadra (750 gare, misura 2026-10-09)
    PRESS_GAME_MEAN: ClassVar[float] = 5.36   # media per squadra nella stessa misura
    PRESS_MIN_GAMES: ClassVar[int] = 3        # come XG_RATIO_MIN_GAMES: sotto, nessun rapporto

    def _press_rows(self) -> pd.DataFrame:
        """Passaggi concessi e azioni difensive per gara-squadra, da ``team_stats`` (FotMob).

        Una riga per squadra e partita: ``passes`` sono i passaggi che **l'avversario** ha
        giocato nella propria metà campo e ``actions`` i contrasti, gli intercetti e i falli
        della squadra. Il rapporto fra i due è la stessa idea del PPDA, con una fonte che
        copre tutte e 7 le leghe (Understat ne copre 5: Eredivisie e Liga Portugal restavano
        senza alcun numero di pressing, 288 caselle su 892 — `docs/64` §9).
        """
        cached = getattr(self, "_press_cache", None)
        if cached is not None:
            return cached
        empty = pd.DataFrame(columns=["match_id", "team_id", "passes", "actions"])
        if self.team_stats.empty:
            self._press_cache = empty
            return empty
        ts = self.team_stats[self.team_stats.period == "All"]
        keys = (self.PRESS_PASSES_KEY, *self.PRESS_ACTION_KEYS)
        ts = ts[ts.key.isin(keys)]
        if ts.empty:
            self._press_cache = empty
            return empty
        piv = ts.pivot_table(index=["match_id", "team_id"], columns="key", values="value",
                             aggfunc="first").reset_index()
        if self.PRESS_PASSES_KEY not in piv.columns:
            self._press_cache = empty
            return empty
        have = [k for k in self.PRESS_ACTION_KEYS if k in piv.columns]
        piv["actions"] = piv[have].sum(axis=1) if have else np.nan
        # i passaggi concessi sono quelli dell'**altra** squadra nella stessa partita
        opp = piv[["match_id", "team_id", self.PRESS_PASSES_KEY]].rename(
            columns={"team_id": "_opp", self.PRESS_PASSES_KEY: "passes"})
        rows = piv[["match_id", "team_id", "actions"]].merge(opp, on="match_id")
        rows = rows[rows.team_id != rows._opp]
        rows = rows.dropna(subset=["passes", "actions"])
        rows = rows[rows.actions > 0][["match_id", "team_id", "passes", "actions"]]
        self._press_cache = rows
        return rows

    def _press_window(self, before: Any = None) -> pd.DataFrame:
        """Righe di pressione delle sole gare **finite prima** di ``before`` (`docs/64` §7)."""
        rows = self._press_rows()
        cut = self._as_utc(before)
        if rows.empty or cut is None:
            return rows
        return rows[rows.match_id.astype(int).map(self._match_kickoffs()) < cut]

    def season_pressing(self, team_id: int, before: Any = None) -> dict[str, Any] | None:
        """Indice di pressione di stagione: passaggi concessi per azione difensiva.

        Più è **basso**, più la squadra aggredisce alta la costruzione avversaria. Il valore
        di stagione è un **rapporto di somme** (totale passaggi / totale azioni), non la media
        dei rapporti di gara: una partita con poche azioni difensive non pesa come una intera.

        Esce col rapporto sulla media della propria lega — calcolata sulla stessa finestra —
        e con un'etichetta solo quando lo scarto dal pari supera l'errore standard del
        campione (sd 1,99 per gara su media 5,36: dopo 5 gare vale ±0,17, dopo 7 ±0,14).
        Misurato il 2026-10-09: 39 squadre su 132 superano la soglia, da 2 a 8 per lega.
        """
        rows = self._press_window(before)
        if rows.empty:
            return None
        mine = rows[rows.team_id == team_id]
        n = int(mine.match_id.nunique())
        if not n:
            return None
        value = float(mine.passes.sum() / mine.actions.sum())
        out: dict[str, Any] = {"value": value, "games": n}
        league_id = self._team_league_id(team_id)
        if league_id is not None and not self.fixtures.empty:
            mids = set(self.fixtures.loc[self.fixtures.league_id == league_id,
                                         "match_id"].astype(int))
            lg = rows[rows.match_id.astype(int).isin(mids)]
            if len(lg) >= self.LEAGUE_REF_MIN_ROWS:
                ref = float(lg.passes.sum() / lg.actions.sum())
                out["league_value"] = ref
                out["league_n"] = len(lg)
                if ref and n >= self.PRESS_MIN_GAMES:
                    ratio = value / ref
                    se = self.PRESS_GAME_SD / math.sqrt(n) / self.PRESS_GAME_MEAN
                    out["ratio"] = ratio
                    out["se"] = se
                    if ratio < 1 - se:
                        out["label"] = "pressa alto"
                    elif ratio > 1 + se:
                        out["label"] = "lascia giocare"
        return out

    def attacco_contro_difesa(self, home_xg: dict[str, Any] | None,
                              away_xg: dict[str, Any] | None) -> dict[str, Any] | None:
        """Confronto incrociato attacco–difesa per la card «Le due squadre» (pre-partita).

        La prima stesura (`docs/76` §2) metteva in fila i quattro rapporti di lega e
        lasciava al lettore il conto; la revisione richiesta dall'utente (§7) pubblica la
        **sintesi**: la produzione offensiva attesa di ciascuna squadra, ``crea × concede
        l'avversaria`` (entrambi rapportati alla media del campionato, stessa fonte) — la
        combinazione moltiplicativa attacco×difesa che il modello usa coi parametri
        fittati, qui con gli xG di stagione; 1,00× vale una squadra media contro una
        difesa media. Si pubblica solo quando **entrambe** le squadre hanno i due rapporti
        di lega (campione ≥3 gare) e dalla **stessa fonte**: i due modelli xG hanno scale
        diverse (`docs/64` §2.3) e il confronto reggerebbe su numeri non confrontabili.
        """
        if not home_xg or not away_xg:
            return None
        if home_xg.get("source") != away_xg.get("source"):
            return None
        if any(x.get(c) is None for x in (home_xg, away_xg) for c in ("xg_ratio", "xga_ratio")):
            return None
        prod_home = float(home_xg["xg_ratio"]) * float(away_xg["xga_ratio"])
        prod_away = float(away_xg["xg_ratio"]) * float(home_xg["xga_ratio"])
        q = prod_home / prod_away
        # SE in scala log dei due prodotti e del loro rapporto (delta method sui 4 rapporti):
        # lo squilibrio fra i due attacchi si dichiara solo oltre 1σ, come la banda xPTS e
        # le etichette del pressing (docs/64 §2.2 e §9, docs/76 §7).
        se_ln_q = math.sqrt(sum((self.XG_RATIO_CV / (float(r) * math.sqrt(int(x["played"])))) ** 2
                                for x in (home_xg, away_xg)
                                for r in (x["xg_ratio"], x["xga_ratio"])))
        return {"source": home_xg["source"],
                "home_crea": float(home_xg["xg_ratio"]),
                "away_concede": float(away_xg["xga_ratio"]),
                "away_crea": float(away_xg["xg_ratio"]),
                "home_concede": float(home_xg["xga_ratio"]),
                "home_prod": prod_home, "away_prod": prod_away,
                "sbilancio": q, "oltre_rumore": bool(abs(math.log(q)) > se_ln_q),
                "q_lo": math.exp(math.log(q) - se_ln_q),
                "q_hi": math.exp(math.log(q) + se_ln_q)}

    #: sd/media dello xG per gara-squadra (misurata su 502 gare, docs/64 §7): l'errore
    #: standard di un rapporto «× la media» su n gare vale circa CV/√n.
    XG_RATIO_CV: ClassVar[float] = 1.036 / 1.692

    def standing(self, team_name: str) -> dict[str, Any] | None:
        """Classifica: prima FotMob (fonte primaria), poi ESPN come riserva."""
        canon = canonical(team_name)
        for df in (self.fm_standings, self.standings):
            if df.empty or "team_name" not in df.columns:
                continue
            rows = df[df.team_name.map(canonical) == canon]
            if not rows.empty:
                return rows.iloc[0].to_dict()
        return None

    @staticmethod
    def ucl_spots(league_code: Any) -> int | None:
        """Posizioni UCL ordinarie della lega configurata, senza indovinare fallback."""
        if league_code is None or pd.isna(league_code):
            return None
        for lg in leagues():
            if lg.key == str(league_code):
                return lg.ucl_spots
        return None

    # ---- confronto di stagione (tabella di lega) -----------------------------------------------
    @staticmethod
    def _cmp_row(label: str, h: str, a: str, key_h: float | None = None,
                 key_a: float | None = None, higher: bool = True,
                 title: str | None = None) -> dict[str, Any]:
        """Riga della card «Confronto di stagione»; evidenzia il lato migliore se confrontabile.

        ``title`` (docs/76 §8): spiegazione opzionale sull'etichetta della riga — la riga
        «Punti» la usa per dire che l'evidenziazione ragiona per punti/gara.
        """
        best = None
        if key_h is not None and key_a is not None and key_h != key_a:
            best = "h" if (key_h > key_a) == higher else "a"
        row = {"label": label, "h": h, "a": a, "best": best}
        if title:
            row["title"] = title
        return row

    def _league_averages(self, st: dict[str, Any]) -> dict[str, float] | None:
        """Media gol fatti/subiti per gara nel campionato, dalla stessa tabella della classifica."""
        for df in (self.fm_standings, self.standings):
            if df.empty or "played" not in df.columns or "goals_for" not in df.columns:
                continue
            rows = df
            if "league_code" in df.columns:
                code = st.get("league_code")
                rows = df[df.league_code == code] if code else df.iloc[0:0]
            played = pd.to_numeric(rows["played"], errors="coerce").sum()
            if played > 0:
                return {"gf": pd.to_numeric(rows["goals_for"], errors="coerce").sum() / played,
                        "ga": pd.to_numeric(rows["goals_against"], errors="coerce").sum() / played}
        return None

    def _n_squadre(self, st: dict[str, Any]) -> int | None:
        """Numero di squadre del campionato, contato nella stessa tabella della classifica.

        Serve a «Confronto di stagione» (docs/76 §8): la vecchia resa scriveva «Nª su 20»
        anche nelle leghe a 18 squadre (FRA1, GER1, NED1, POR1) e disegnava la barra della
        posizione sulla scala 1–20. Il conto viene dalla tabella, non da un'assunzione.
        """
        code = st.get("league_code")
        for df in (self.fm_standings, self.standings):
            if df.empty or "league_code" not in df.columns:
                continue
            n = int((df.league_code == code).sum())
            if n >= 2:
                return n
        return None

    def season_compare(self, home_st: dict[str, Any] | None,
                       away_st: dict[str, Any] | None) -> dict[str, Any] | None:
        """Card «Confronto di stagione»: classifica di entrambe le squadre (FotMob, riserva ESPN).

        Renderizzata anche con una sola squadra disponibile (l'altra mostra «—»);
        None se nessuna delle due ha classifica (la card non compare).
        """
        if not home_st and not away_st:
            return None
        try:
            def side(st: dict[str, Any] | None) -> dict[str, Any] | None:
                if not st:
                    return None
                p = float(st["played"])
                if p <= 0:
                    return None
                pts, gf, ga = float(st["points"]), float(st["goals_for"]), float(st["goals_against"])
                return {"rank": int(st["rank"]), "p": p, "ppg": pts / p, "gf_pg": gf / p,
                        "ga_pg": ga / p, "diff": int(st["goal_diff"]),
                        # concordanza: alla prima giornata ``played`` è 1 e la riga dei punti
                        # stampava «3 in 1 gare» (docs/40 §1, punto 2)
                        "pts_s": f"{pts:.0f} in {it_plural(p, 'gara')}",
                        "wdl": f"{int(st['wins'])}-{int(st['draws'])}-{int(st['losses'])}"}

            dash = "—"
            h, a = side(home_st), side(away_st)
            # Numero di squadre del campionato, contato nella tabella di classifica: la resa
            # scrive «Nª su <n>» e scala la barra su <n>, così le leghe a 18 squadre non
            # dicono «su 20» (docs/76 §8). Le due squadre sono dello stesso campionato.
            n_sq = self._n_squadre(home_st or away_st)
            rows = [
                self._cmp_row("Posizione", str(h["rank"]) if h else dash, str(a["rank"]) if a else dash,
                              key_h=h and h["rank"], key_a=a and a["rank"], higher=False),
                self._cmp_row("Punti", h["pts_s"] if h else dash, a["pts_s"] if a else dash,
                              key_h=h and h["ppg"], key_a=a and a["ppg"],
                              title="Il migliore è evidenziato per punti/gara: le due squadre "
                                    "possono avere una partita in più o in meno."),
                self._cmp_row("Punti/gara", _it2(h["ppg"]) if h else dash, _it2(a["ppg"]) if a else dash,
                              key_h=h and h["ppg"], key_a=a and a["ppg"]),
                self._cmp_row("Risultati (V-N-P)", h["wdl"] if h else dash, a["wdl"] if a else dash),
                self._cmp_row("Gol fatti/gara", _it2(h["gf_pg"]) if h else dash, _it2(a["gf_pg"]) if a else dash,
                              key_h=h and h["gf_pg"], key_a=a and a["gf_pg"]),
                self._cmp_row("Gol subiti/gara", _it2(h["ga_pg"]) if h else dash, _it2(a["ga_pg"]) if a else dash,
                              key_h=h and h["ga_pg"], key_a=a and a["ga_pg"], higher=False),
                self._cmp_row("Differenza reti", _signed_int(h["diff"]) if h else dash,
                              _signed_int(a["diff"]) if a else dash,
                              key_h=h and h["diff"], key_a=a and a["diff"]),
            ]
            avg = self._league_averages(home_st or away_st)
            if avg and avg["gf"] > 0 and avg["ga"] > 0:
                rows += [
                    self._cmp_row("Attacco (× media campionato)", _it2(h["gf_pg"] / avg["gf"]) if h else dash,
                                  _it2(a["gf_pg"] / avg["gf"]) if a else dash,
                                  key_h=h and h["gf_pg"] / avg["gf"], key_a=a and a["gf_pg"] / avg["gf"]),
                    self._cmp_row("Difesa (× media campionato)", _it2(h["ga_pg"] / avg["ga"]) if h else dash,
                                  _it2(a["ga_pg"] / avg["ga"]) if a else dash,
                                  key_h=h and h["ga_pg"] / avg["ga"], key_a=a and a["ga_pg"] / avg["ga"], higher=False),
                ]
                note = "Attacco e difesa rapportati alla media gol del campionato: attacco più alto e difesa più bassa è meglio."
            else:
                note = "Dalla classifica della stagione in corso."
            # docs/76 §8 — dichiarazione dell'orologio: la classifica è quella raccolta oggi,
            # non quella alla vigilia; su una gara già giocata comprende anche i turni dopo.
            note = ("Classifica raccolta oggi: su una gara già giocata comprende anche i turni "
                    "successivi. " + note)
            # Divario in punti (sintesi per il lettore: lo fa la scheda, non l'occhio).
            gap = None
            if h and a and home_st and away_st:
                try:
                    gap = round(float(home_st["points"]) - float(away_st["points"]))
                except (KeyError, TypeError, ValueError):
                    gap = None
            return {"rows": rows, "note": note, "n_squadre": n_sq, "gap": gap}
        except (KeyError, TypeError, ValueError, ZeroDivisionError):
            return None

    # ---- ruolo di un giocatore ----------------------------------------------------------------
    def _role_hist(self) -> dict[int, int]:
        """Ruolo abituale per ``player_id`` desunto dalle distinte in archivio (cache).

        Serve per gli indisponibili: FotMob non pubblica ``usualPosition`` su quelle righe
        (0/1340), quindi il ruolo si ricava dalle partite in cui il giocatore è stato
        schierato. Copre 99/248 assenti di oggi: dove non c'è, il ruolo resta vuoto.
        """
        if getattr(self, "_role_cache", None) is None:
            lu = self.lineup
            if lu.empty or "usual_position_id" not in lu.columns:
                self._role_cache = {}
            else:
                h = lu[lu.usual_position_id.notna()]
                self._role_cache = {int(k): int(v) for k, v in
                                    h.groupby("player_id").usual_position_id
                                     .agg(lambda x: x.astype(int).mode().iloc[0]).items()}
        return self._role_cache

    def _role_it(self, player_id: Any, usual: Any = None, pos: Any = None) -> str:
        """Ruolo in italiano: ``usualPosition`` → ``positionId`` mappato → storico distinte."""
        if usual is not None and pd.notna(usual) and int(usual) in POSITION_NAMES:
            return POSITION_NAMES[int(usual)]
        if pos is not None and pd.notna(pos) and int(pos) in POSITION_ID_ROLE:
            return POSITION_NAMES[POSITION_ID_ROLE[int(pos)]]
        if player_id is not None and pd.notna(player_id):
            r = self._role_hist().get(int(player_id))
            if r is not None:
                return POSITION_NAMES.get(r, "")
        return ""

    # ---- assenze ------------------------------------------------------------------------------
    def unavailable(self, match_id: int, team_id: int) -> list[dict[str, Any]]:
        if self.lineup.empty:
            return []
        rows = self.lineup[(self.lineup.match_id == match_id) & (self.lineup.team_id == team_id)
                           & (self.lineup.role == "unavailable")]
        rows = rows.sort_values("market_value_eur", ascending=False, na_position="last")
        return [{"name": r.player_name, "type": unavailability_it(_val(r._asdict(), "unavailability_type")),
                 "ret": _return_it(_val(r._asdict(), "expected_return")), "value": _val(r._asdict(), "market_value_eur"),
                 "pos": self._role_it(_val(r._asdict(), "player_id"), r.usual_position_id, r.position_id)}
                for r in rows.itertuples(index=False)]

    def starters(self, match_id: int, team_id: int) -> list[dict[str, Any]]:
        if self.lineup.empty:
            return []
        # FotMob elenca a volte lo stesso giocatore sia come titolare sia come
        # indisponibile: lo escludiamo dai titolari per non contraddire l'infermeria.
        unav = self.lineup[(self.lineup.match_id == match_id) & (self.lineup.team_id == team_id)
                           & (self.lineup.role == "unavailable")]
        unav_ids = set(unav.player_id.dropna())
        rows = self.lineup[(self.lineup.match_id == match_id) & (self.lineup.team_id == team_id)
                           & (self.lineup.role == "starter")
                           & (~self.lineup.player_id.isin(unav_ids))]
        # Una squadra schiera 11 giocatori. Se ne restano di più, il dato accumulato da
        # snapshot diversi è ambiguo: il voto di partita esiste solo nello snapshot
        # ufficiale post-gara, quindi i titolari con voto sono la formazione reale
        # (verificato: 11 esatti in 472 squadre-partita su 478). Senza voti (partita non
        # ancora giocata) non c'è criterio: si mostra l'elenco della fonte, mai un taglio
        # arbitrario.
        if len(rows) > XI_SIZE:
            rated = rows[rows.rating.notna()]
            if len(rated) >= XI_SIZE:
                rows = rated.head(XI_SIZE)
        # Media voto di stagione **ricalcolata da noi** dalle statistiche gara, non la
        # `seasonRating` della distinta: misurato il 2026-10-09 su 1.210 titolari pre-partita,
        # la nostra copre 1.195 (99%, dal 97% al 100% su tutte e 7 le leghe) e quella di FotMob
        # 827 (68%, con l'Italia al 38%). È la stessa base della classifica «Per media voto di
        # stagione» in «I giocatori che decidono»: due numeri diversi per lo stesso giocatore
        # nella stessa pagina non devono esistere (docs/64 §2.6).
        agg = self._season_player_stats(team_id)
        voti: dict[int, tuple[float, int]] = {}
        if not agg.empty and "rating_avg" in agg.columns:
            for r in agg.itertuples(index=False):
                v = getattr(r, "rating_avg", None)
                if v is not None and not pd.isna(v):
                    g = getattr(r, "games", None)
                    voti[int(r.player_id)] = (float(v), int(g) if g is not None and not pd.isna(g) else 0)
        out = []
        for r in rows.itertuples(index=False):
            rating = r.rating if not pd.isna(r.rating) else None
            season_rating = r.season_rating if not pd.isna(r.season_rating) else None
            num = int(r.shirt_number) if not pd.isna(r.shirt_number) else None
            # arricchisci con ruolo italiano e id per badge / prior shrunk
            try:
                pos_it = self._role_it(r.player_id, _val(r._asdict(), "usual_position_id"), _val(r._asdict(), "position_id"))
            except Exception:
                pos_it = None
            try:
                usual = int(r.usual_position_id) if not pd.isna(r.usual_position_id) else None
            except Exception:
                usual = None
            pid = int(r.player_id) if not pd.isna(r.player_id) else None
            voto, gare = voti.get(pid, (None, None)) if pid is not None else (None, None)
            out.append({"id": pid,
                        "name": r.player_name, "num": num, "rating": rating,
                        "season_rating": season_rating, "captain": bool(r.is_captain),
                        "pos": pos_it, "usual": usual,
                        # media voto di stagione nostra + campione su cui è calcolata
                        "rating_avg": round(voto, 2) if voto is not None else None,
                        "rating_games": gare})
        # ordina dal portiere: ruolo 0→3, poi numero maglia (1-99), poi nome
        # così la lista inizia sempre dal portiere come richiesto UX
        role_order = {0: 0, 1: 1, 2: 2, 3: 3}
        out.sort(key=lambda x: (role_order.get(x.get("usual"), 9), x["num"] is None, x["num"] if x["num"] is not None else 999, x["name"]))
        return out

    def subs(self, match_id: int, team_id: int) -> list[dict[str, Any]]:
        """Panchina: lista dei giocatori a disposizione (sub) per la partita."""
        if self.lineup.empty:
            return []
        rows = self.lineup[(self.lineup.match_id == match_id) & (self.lineup.team_id == team_id)
                           & (self.lineup.role == "sub")]
        out = []
        for r in rows.itertuples(index=False):
            out.append({"id": int(r.player_id) if not pd.isna(r.player_id) else None,
                        "name": str(r.player_name),
                        "num": int(r.shirt_number) if not pd.isna(r.shirt_number) else None,
                        "pos": self._role_it(r.player_id, _val(r._asdict(), "usual_position_id"), _val(r._asdict(), "position_id"))})
        # ordina per numero maglia poi nome
        out.sort(key=lambda x: (x["num"] is None, x["num"] if x["num"] is not None else 999, x["name"]))
        return out[:8]

    def _unavailable_next_match(self, team_id: int, now: Any | None = None) -> set[int]:
        """Giocatori indisponibili nella **prossima gara** della squadra (distinta FotMob).

        Le card pre-partita non devono mettere fra i decisivi chi non giocherà la gara in
        programma: esempio misurato su 2026-10-12, Locatelli è «unavailable» (infortunio, rientro
        «Late March 2027») nella distinta di Juventus–Lazio. La prossima gara è la prima con
        calcio d'inizio non passato da più di 3 ore: lo stato dei fixture resta «scheduled» anche
        dopo il fischio (Cagliari–Juventus dell'11/10 risulta ancora da giocare), quindi non si
        usa lo stato. Se la distinta della prossima gara non c'è, nessuno viene escluso.
        """
        fx, lu = self.fixtures, self.lineup
        if fx is None or fx.empty or lu is None or lu.empty:
            return set()
        if not {"match_id", "utc_kickoff", "home_id", "away_id"} <= set(fx.columns):
            return set()
        if not {"match_id", "team_id", "player_id", "role"} <= set(lu.columns):
            return set()
        k = pd.to_datetime(fx.utc_kickoff, utc=True, errors="coerce")
        soglia = pd.to_datetime(now, utc=True) if now is not None else pd.Timestamp.now(tz="UTC")
        soglia -= pd.Timedelta(hours=3)
        mine = fx[((fx.home_id == team_id) | (fx.away_id == team_id)) & (k >= soglia)]
        if mine.empty:
            return set()
        prossima = int(mine.assign(_k=k[mine.index]).sort_values("_k").match_id.iloc[0])
        righe = lu[(lu.match_id == prossima) & (lu.team_id == team_id) & (lu.role == "unavailable")]
        return {int(x) for x in righe.player_id.dropna()}

    #: Jolly dalla panchina. Misure del 2026-10-12 su 3.789 presenze da subentrato con minuti reali:
    #: media 20,1′ a presenza, 98 giocatori con almeno 5 subentri (1.829 con almeno una). Con soglia
    #: sul minutaggio di squadra il subentrante non passa mai (un jolly da 20′ a gara ne fa circa
    #: 500 a stagione contro i 2.500 del titolare): per questo la sezione ha una soglia propria.
    JOLLY_MIN_SUBS: ClassVar[int] = 5
    JOLLY_MIN_AVG_MIN: ClassVar[float] = 10.0   # sotto i 10′ medi la rata per 90 è solo rumore
    JOLLY_K_MIN: ClassVar[float] = 270.0        # minuti equivalenti dello shrinkage (3 gare intere)

    def _sub_pool_rate(self) -> float | None:
        """xG+xA per 90 di tutti i subentrati in archivio: il valore a cui si stabilizza un jolly."""
        cached = getattr(self, "_sub_pool_cache", "missing")
        if cached != "missing":
            return cached
        rate = None
        try:
            lu = self.lineup
            subs = lu[lu.role == "sub"][["match_id", "player_id"]]
            w = self._match_player_minutes_xg(subs)
            mins = float(w["min"].sum())
            if mins > 0:
                rate = float((w["xg"].fillna(0) + w["xa"].fillna(0)).sum() / (mins / 90.0))
        except Exception:                                  # archivio incompleto: nessun pool
            rate = None
        self._sub_pool_cache = rate
        return rate

    def _match_player_minutes_xg(self, keys: pd.DataFrame) -> pd.DataFrame:
        """Per (partita, giocatore) di ``keys``: minuti, xG, xA dalle statistiche partita FotMob."""
        ps = self.player_stats
        cols = ["match_id", "player_id", "min", "xg", "xa"]
        if ps is None or ps.empty or keys.empty:
            return pd.DataFrame(columns=cols)
        k = ps[ps.key.isin(["minutes_played", "expected_goals", "expected_assists"])
               & ps.match_id.isin(keys.match_id)]
        if k.empty:
            return pd.DataFrame(columns=cols)
        wide = (k.groupby(["match_id", "player_id", "key"]).value.first().unstack("key")
                .reindex(columns=["minutes_played", "expected_goals", "expected_assists"]).reset_index())
        wide = wide.rename(columns={"minutes_played": "min", "expected_goals": "xg",
                                    "expected_assists": "xa"})
        out = keys.merge(wide, on=["match_id", "player_id"], how="inner")
        return out[cols]

    def bench_jolly(self, team_id: int, n: int = 3, *, now: Any | None = None) -> list[dict[str, Any]]:
        """Jolly dalla panchina: subentrati ripetuti, con rata xG+xA/90 stabilizzata.

        Entrano solo i giocatori con almeno ``JOLLY_MIN_SUBS`` subentri **con minuti** e una media
        di ``JOLLY_MIN_AVG_MIN`` minuti; esclusi gli indisponibili della prossima gara. La rata è
        stabilizzata verso il pool dei subentrati (``JOLLY_K_MIN`` minuti equivalenti), non verso i
        titolari: un subentrante ha un ritmo diverso e il pool dei titolari lo gonfierebbe a torto.
        """
        try:
            if self.lineup is None or self.lineup.empty:
                return []
            subs = self.lineup[(self.lineup.team_id == team_id) & (self.lineup.role == "sub")]
            subs = subs[["match_id", "player_id", "player_name"]].drop_duplicates(["match_id", "player_id"])
            if subs.empty:
                return []
            w = self._match_player_minutes_xg(subs)
            w = w[w["min"].fillna(0) > 0]
            if w.empty:
                return []
            names = subs.drop_duplicates("player_id").set_index("player_id").player_name
            g = w.groupby("player_id").agg(n_sub=("match_id", "nunique"), avg_min=("min", "mean"),
                                           mins=("min", "sum"), xg=("xg", "sum"), xa=("xa", "sum"))
            g = g[(g.n_sub >= self.JOLLY_MIN_SUBS) & (g.avg_min >= self.JOLLY_MIN_AVG_MIN)]
            g = g[~g.index.isin(self._unavailable_next_match(team_id, now=now))]
            if g.empty:
                return []
            pool = self._sub_pool_rate()
            raw = (g.xg.fillna(0) + g.xa.fillna(0)) / (g.mins / 90.0)
            if pool is None:
                return []                                  # senza pool la stima non si calcola
            shr = (g.mins * raw + self.JOLLY_K_MIN * pool) / (g.mins + self.JOLLY_K_MIN)
            # «jolly» solo sopra la media dei subentrati: sotto, la parola sarebbe falsa
            shr = shr[shr >= pool]
            if shr.empty:
                return []
            out = []
            for pid in shr.sort_values(ascending=False).head(n).index:
                row = g.loc[pid]
                out.append({"id": int(pid), "name": str(names.get(pid, "")),
                            "n_sub": int(row.n_sub), "avg_min": round(float(row.avg_min), 1),
                            "minutes": int(row.mins), "raw90": round(float(raw.loc[pid]), 2),
                            "shrunk90": round(float(shr.loc[pid]), 2)})
            return out
        except Exception:                                  # la sezione è accessoria: mai bloccare la scheda
            return []

    def team_key_players(self, team_id: int, n: int = 3, *, now: Any | None = None) -> list[dict[str, Any]]:
        """Classifica per media voto di stagione (card «I giocatori che decidono»).

        Top ``n`` per media dei voti gara (``rating_avg`` da ``player_stats``, la stessa base
        della tabella dei decisivi), sopra la stessa soglia di minutaggio relativa della card
        (40% dei minuti del più impiegato, minimo 90'): senza soglia un voto alto in una sola
        gara guiderebbe la classifica. Prima leggeva ``season_rating`` dalla distinta, che la
        fonte pubblica quasi mai (73 righe su 18.445, 4 squadre su 132): la classifica
        promessa in testata usciva su 4 schede su 66 (docs/58 D5).
        """
        agg = self._season_player_stats(team_id)
        if not agg.empty and "player_id" in agg.columns:
            agg = agg[~agg.player_id.isin(self._unavailable_next_match(team_id, now=now))]
        if agg.empty or "minutes_played" not in agg.columns:
            return []
        mins = agg.minutes_played.fillna(0.0)
        floor = max(90.0, 0.4 * float(mins.max()))
        ok = agg[(mins >= floor) & agg["rating_avg"].notna()].copy()
        if ok.empty:
            return []
        ok = ok.sort_values("rating_avg", ascending=False).head(n)
        out = []
        for r in ok.itertuples(index=False):
            d = r._asdict()
            out.append({
                "id": int(r.player_id),
                "name": r.player_name,
                "pos": self._role_it(r.player_id),
                "rating_avg": round(float(r.rating_avg), 2),
                "minutes": int(self._num(d, "minutes_played")),
                "goals": int(self._num(d, "goals")),
                "assists": int(self._num(d, "assists")),
            })
        return out


    # ---- profondità pre-partita: trend, precedenti, giocatori, assenze, arbitro ---------------
    def _season_player_stats(self, team_id: int) -> pd.DataFrame:
        """Una riga per giocatore della squadra con i totali di stagione dalle statistiche gara.

        ``player_stats`` ha una riga per (partita, giocatore, chiave): il pivot per chiave dà
        i totali senza doppioni. Fonte FotMob, presente su tutte e 7 le leghe (Understat ne
        copre 5): è la base comune per le schede giocatori, quindi niente leghe di serie B.
        ``rating_avg`` è la media dei voti sulle partite in cui il voto c'è.

        Il risultato è messo in cache per ``team_id``: la stessa squadra viene interrogata da
        assenze, decisivi, classifica voti e distinta nella stessa scheda, e i Parquet non
        cambiano durante un build.
        """
        cache = getattr(self, "_sps_cache", None)
        if cache is None:
            cache = self._sps_cache = {}
        hit = cache.get(int(team_id))
        if hit is not None:
            return hit
        out = self._season_player_stats_uncached(int(team_id))
        cache[int(team_id)] = out
        return out

    def _season_player_stats_uncached(self, team_id: int) -> pd.DataFrame:
        if self.player_stats.empty:
            return pd.DataFrame()
        if not self.fixtures.empty:
            ids = set(self.fixtures.loc[self.fixtures.home_id == team_id, "match_id"]) \
                | set(self.fixtures.loc[self.fixtures.away_id == team_id, "match_id"])
            ps = self.player_stats[self.player_stats.match_id.isin(ids)]
        else:
            ps = self.player_stats
        ps = ps[(ps.team_id == team_id) & ps.value.notna()]
        if ps.empty:
            return pd.DataFrame()
        num = pd.to_numeric(ps.value, errors="coerce")
        ps = ps.assign(num=num)
        # unstack, non pivot_table(dropna=False): quest'ultimo espande l'indice al prodotto
        # cartesiano dei valori di ogni livello (18 giocatori → 324 righe con nomi incrociati)
        agg = ps.groupby(["player_id", "player_name", "key"]).num.sum().unstack("key")
        rated = ps[ps.key == "rating_title"].groupby(["player_id", "player_name"]).num.mean()
        games = ps[ps.key == "minutes_played"].groupby(["player_id", "player_name"]).num.count()
        out = agg.reset_index()
        key = pd.MultiIndex.from_arrays([out.player_id, out.player_name])
        out["rating_avg"] = pd.Series(rated.reindex(key).to_numpy(), index=out.index, dtype=float)
        out["games"] = pd.Series(games.reindex(key).to_numpy(), index=out.index, dtype=float)
        return out

    @staticmethod
    def _num(d: dict, key: str) -> float:
        """Valore numerico da un dizionario pivot: 0,0 se la chiave manca o non è un numero."""
        v = d.get(key)
        if v is None:
            return 0.0
        try:
            f = float(v)
        except (TypeError, ValueError):
            return 0.0
        return 0.0 if pd.isna(f) else f

    #: Scaglioni del rapporto di valore dei titolari (sempre ≥1: il lato più ricco).
    MARKET_EDGES: ClassVar[tuple[float, ...]] = (1.0, 1.5, 2.0, 3.0, 5.0, float("inf"))

    def _market_table(self) -> pd.DataFrame:
        """Gare finite con il valore dei titolari di entrambe le squadre: rapporto e vittoria del più ricco.

        Calcolato dall'archivio ad ogni build (mai una cifra scritta a mano nel testo). Cache per oggetto.
        """
        cached = getattr(self, "_market_cache", None)
        if cached is not None:
            return cached
        cols = ["rr", "rich_win"]
        try:
            m = self.info
            need = {"status", "home_goals", "away_goals", "home_starters_value_eur", "away_starters_value_eur"}
            if m is None or m.empty or not need <= set(m.columns):
                out = pd.DataFrame(columns=cols)
            else:
                m = m[(m.status == "finished") & m.home_goals.notna() & m.away_goals.notna()]
                hv = pd.to_numeric(m.home_starters_value_eur, errors="coerce")
                av = pd.to_numeric(m.away_starters_value_eur, errors="coerce")
                m = m[(hv > 0) & (av > 0)]
                ratio = hv[m.index] / av[m.index]
                rr = ratio.where(ratio >= 1, 1 / ratio)
                casa_ricca = ratio >= 1
                win = ((casa_ricca & (m.home_goals > m.away_goals))
                       | (~casa_ricca & (m.away_goals > m.home_goals)))
                out = pd.DataFrame({"rr": rr.astype(float), "rich_win": win.astype(bool)})
        except Exception:                                  # archivio incompleto: nessuna misura
            out = pd.DataFrame(columns=cols)
        self._market_cache = out
        return out

    @staticmethod
    def _market_label(lo: float, hi: float) -> str:
        if hi == float("inf"):
            return f"oltre {_f(lo, 0)}×"
        return f"{_f(lo, 1)}–{_f(hi, 1)}×"

    def market_bucket(self, ratio: float) -> dict[str, Any] | None:
        """Quante volte vince la squadra più ricca nello scaglione del rapporto dato (archivio)."""
        t = self._market_table()
        if t.empty or not ratio or ratio <= 0:
            return None
        rr = max(float(ratio), 1 / float(ratio))
        edges = self.MARKET_EDGES
        i = max(j for j in range(len(edges) - 1) if edges[j] <= rr)
        lo, hi = edges[i], edges[i + 1]
        sel = t[(t.rr >= lo) & (t.rr < hi)]
        n = len(sel)
        if n == 0:
            return None
        k = int(sel.rich_win.sum())
        a, b = _wilson(k, n)
        return {"lo": lo, "hi": hi, "label": self._market_label(lo, hi), "n": n,
                "p": k / n, "ci": (a, b)}

    def market_sentence(self) -> str:
        """Frase per la card dei fattori: la misura sull'archivio, con n e intervallo, senza «monotono»."""
        t = self._market_table()
        if t.empty:
            return "Misura sull'archivio non disponibile. "
        n = len(t)
        sopra = t[t.rr >= 1.5]
        sotto = t[t.rr < 1.5]

        def _pct(df: pd.DataFrame) -> tuple[int, float, float, float]:
            k, m_ = int(df.rich_win.sum()), len(df)
            a, b = _wilson(k, m_)
            return m_, (k / m_ if m_ else 0.0), a, b

        n1, p1, a1, b1 = _pct(sopra)
        n0, p0, _a0, _b0 = _pct(sotto)
        scaglioni = []
        for j in range(len(self.MARKET_EDGES) - 1):
            lo, hi = self.MARKET_EDGES[j], self.MARKET_EDGES[j + 1]
            sel = t[(t.rr >= lo) & (t.rr < hi)]
            if len(sel):
                scaglioni.append(f"{self._market_label(lo, hi)} {int(sel.rich_win.mean() * 100)}% ({len(sel)})")
        return (f"Misurato sulle {n} gare in archivio con i valori di entrambe le formazioni: "
                f"con rapporto ≥1,5× la squadra più ricca vince il {p1 * 100:.0f}% delle volte "
                f"(IC 95% {a1 * 100:.0f}–{b1 * 100:.0f}%, {n1} gare), sotto 1,5× il {p0 * 100:.0f}% "
                f"({n0} gare). Per scaglione: {'; '.join(scaglioni)}. "
                "Il rapporto non cresce in modo regolare: gli scaglioni hanno campioni piccoli. ")

    #: Rumore dell'xG per gara dentro una squadra: deviazione standard misurata su 554 gare-squadra
    #: Understat (stagioni con almeno 5 gare, 2026-10-12): 0,83. Serve a dire quando una differenza
    #: fra due medie è più grande del caso. Con 3 gare contro 2 la soglia è circa 1,4 xG/gara.
    #: Prima la soglia era ±0,15 fissa: con l'ordine delle gare mescolato a caso (nessun trend
    #: vero) la regola dava comunque «in crescita» o «in calo» nell'84% dei casi.
    XG_SD: ClassVar[float] = 0.83
    TREND_Z: ClassVar[float] = 2.0            # due errori standard della differenza di medie

    @staticmethod
    def _trend_label(diff: float, margin: float) -> str:
        """Direzione solo oltre il margine di significatività; dentro, nessuna direzione dichiarata."""
        if diff > margin:
            return "in crescita"
        if diff < -margin:
            return "in calo"
        return "nessuna tendenza chiara"

    def arrival_trend(self, team_name: str, team_id: int, n: int = 6) -> dict[str, Any] | None:
        """Come arriva la squadra: xG/xGA per gara, punti contro xPTS, PPDA, split casa/trasferta.

        Fonte primaria Understat (xG e PPDA per ogni gara, 5 leghe); dove non copre si usano
        le statistiche FotMob delle partite finite (xG su 7/7, senza PPDA). Se non si arriva
        a 3 gare con gli xG → None: la card non compare, nessun dato inventato.
        """
        rows: list[dict[str, Any]] = []
        source = None
        canon = canonical(team_name)
        # avversario per (data, casa/trasferta): serve perché Understat non lo pubblica
        opp_of: dict[tuple[str, bool], str] = {}
        if not self.fixtures.empty:
            tfx = self.fixtures[(self.fixtures.home_id == team_id) | (self.fixtures.away_id == team_id)]
            for r in tfx.itertuples(index=False):
                is_h = int(r.home_id) == team_id
                when = pd.Timestamp(r.utc_kickoff).date()
                opp_of[(str(when), is_h)] = r.home_name if not is_h else r.away_name
        if not self.us_team.empty:
            ut = self.us_team[self.us_team.team_name.map(canonical) == canon].copy()
            if not ut.empty:
                source = "Understat"
                ut["dt"] = pd.to_datetime(ut.date, utc=True, errors="coerce")
                ut = ut.dropna(subset=["dt"]).sort_values("dt").tail(n)
                for r in ut.itertuples(index=False):
                    gf, ga = int(r.goals), int(r.goals_against)
                    rows.append({"date": r.dt, "home": bool(r.is_home), "gf": gf, "ga": ga,
                                 "xg": float(r.xg), "xga": float(r.xga),
                                 "ppda": None if pd.isna(r.ppda) else float(r.ppda),
                                 "xpts": float(r.xpts), "pts": int(r.pts),
                                 "opp": opp_of.get((str(r.dt.date()), bool(r.is_home)), ""),
                                 "res": "V" if gf > ga else "N" if gf == ga else "P"})
        if not rows and not self.team_stats.empty and not self.fixtures.empty:
            source = "FotMob"
            fx = self.fixtures[(self.fixtures.status == "finished")
                               & self.fixtures.home_goals.notna()
                               & ((self.fixtures.home_id == team_id) | (self.fixtures.away_id == team_id))]
            fx = fx.sort_values("utc_kickoff")  # tutte: la coda si prende dopo il dedup
            ts = self.team_stats[(self.team_stats.period == "All") & (self.team_stats.key == "expected_goals")]
            xg_of = {(int(m), int(t)): float(v) for m, t, v in zip(ts.match_id, ts.team_id, ts.value)}
            for r in fx.itertuples(index=False):
                is_home = int(r.home_id) == team_id
                opp = int(r.away_id) if is_home else int(r.home_id)
                gf, ga = (r.home_goals, r.away_goals) if is_home else (r.away_goals, r.home_goals)
                mine, theirs = xg_of.get((int(r.match_id), team_id)), xg_of.get((int(r.match_id), opp))
                if mine is None or theirs is None or pd.isna(mine) or pd.isna(theirs):
                    continue
                gf, ga = int(gf), int(ga)
                pts = 3 if gf > ga else 1 if gf == ga else 0
                xh, xa = self._poisson_xpts(mine, theirs)
                rows.append({"date": r.utc_kickoff, "home": is_home, "gf": gf, "ga": ga,
                             "xg": mine, "xga": theirs, "ppda": None,
                             "xpts": xh if is_home else xa, "pts": pts,
                             "opp": r.home_name if not is_home else r.away_name,
                             "res": "V" if gf > ga else "N" if gf == ga else "P"})
                # niente break a n: il ciclo scorre in ordine di data e fermarsi qui terrebbe
                # le n più vecchie — la coda si prende dopo il dedup (docs/58 D1)
        # dedup: Understat+FotMob a volte duplicano la stessa gara (es. Lecce 07/09 @ Cagliari 16:00 e 16:30)
        # chiave: giorno + avversario + risultato (ignora ora, che varia per duplicati fonte)
        seen=set()
        uniq=[]
        for r in rows:
            d=r.get("date")
            try:
                day=str(d.date()) if hasattr(d, 'date') else str(d).split()[0]
            except Exception:
                day=str(d)
            key=(day, r.get("opp"), r.get("gf"), r.get("ga"), r.get("home"))
            if key not in seen:
                seen.add(key)
                uniq.append(r)
        rows = uniq[-n:]  # le n più recenti (il ramo Understat già prende la coda)
        if len(rows) < 3:
            return None
        xg = [r["xg"] for r in rows]
        xga = [r["xga"] for r in rows]
        ppda = [r["ppda"] for r in rows if r["ppda"] is not None]
        home_rows = [r for r in rows if r["home"]]
        away_rows = [r for r in rows if not r["home"]]
        trend = None
        trend_recent = trend_before = None
        trend_xga = trend_xga_recent = trend_xga_before = None
        trend_n_before = 0
        # La direzione del gioco recente è la sintesi unica di questa card (P1.2: i numeri di
        # stagione e gli xPTS stanno altrove). Prima servivano 6 gare e la tendenza restava fuori
        # da 38 schede su 66; con 5 (ultime 3 contro le 2 precedenti) la hanno 57 schede, e il
        # campione è dichiarato in pagina. Si legge su **entrambi** i lati — quanto crea e quanto
        # concede — perché una squadra può arrivare in crisi solo in difesa (docs/59).
        trend_margin = None
        if len(rows) >= 5:
            nb = len(xg) - 3
            trend_recent, trend_before = sum(xg[-3:]) / 3, sum(xg[:-3]) / nb
            trend_xga_recent, trend_xga_before = sum(xga[-3:]) / 3, sum(xga[:-3]) / nb
            trend_n_before = nb
            # margine di significatività: TREND_Z errori standard della differenza di medie
            trend_margin = self.TREND_Z * self.XG_SD * math.sqrt(1 / 3 + 1 / nb)
            if trend_before > 0:
                trend = self._trend_label(trend_recent - trend_before, trend_margin)
            if trend_xga_before > 0:
                trend_xga = self._trend_label(trend_xga_recent - trend_xga_before, trend_margin)
        # sparkline xG + strength avversario (P1 audit)
        spark_xg = [round(float(r["xg"]),2) for r in rows]
        spark_xga = [round(float(r["xga"]),2) for r in rows]
        # forza dell'avversario **alla vigilia di ognuna delle gare della tabella**
        # (docs/60 §5: prima era la classifica a punti di oggi, un anacronismo) —
        # rango nella graduatoria Elo del campionato alla data della gara ed Elo
        # storico nel tooltip: la stessa macchina della striscia «Forma» (docs/66),
        # non la classifica di oggi.
        league_id = self._team_league_id(team_id)
        for r in rows:
            opp = r.get("opp") or ""
            r["opp_elo"] = self.team_elo(opp, r["date"]) if opp else None
            league = (self.league_elo(league_id, r["date"])
                      if opp and league_id is not None else None)
            r["opp_rank"] = league["ranks"].get(canonical(opp)) if league else None
        return {"source": source, "played": len(rows), "rows": rows,
                "xg_pm": sum(xg) / len(xg), "xga_pm": sum(xga) / len(xga),
                "pts": sum(r["pts"] for r in rows), "xpts": round(sum(r["xpts"] for r in rows), 1),
                "ppda": sum(ppda) / len(ppda) if ppda else None,
                "home_pm": sum(r["xg"] for r in home_rows) / len(home_rows) if home_rows else None,
                "away_pm": sum(r["xg"] for r in away_rows) / len(away_rows) if away_rows else None,
                "trend": trend, "trend_recent": trend_recent, "trend_before": trend_before,
                "trend_xga": trend_xga, "trend_xga_recent": trend_xga_recent,
                "trend_xga_before": trend_xga_before, "trend_n_before": trend_n_before,
                "trend_threshold": None if trend_margin is None else round(trend_margin, 2),
                "spark_xg": spark_xg, "spark_xga": spark_xga}

    def h2h_pattern(self, match_id: int, home_id: int, away_id: int,
                    kickoff: pd.Timestamp, n: int = 60) -> dict[str, Any] | None:
        """Pattern sugli scontri diretti: tutti i precedenti disponibili, non solo gli ultimi 5.

        Esiti dal punto di vista della squadra di casa **attuale**. In archivio ci sono
        precedenti per 75/77 partite future, in media 19 a incontro (min 2, max 43):
        abbastanza per frequenze, non per conclusioni — ogni valore riporta il numero di casi.
        """
        rows = self._h2h_core(match_id, home_id, away_id, kickoff, n)
        if len(rows) < 3:
            return None
        w = d = l = 0
        vw = vd = vl = 0                     # sotto-serie: la casa attuale era di casa
        vgoals = 0
        margins: list[int] = []
        scorelines: dict[str, int] = {}
        btts = over25 = 0
        last_draw = None
        for i, r in enumerate(rows):
            was_home = r["home_id"] == home_id
            signed = (r["hg"] - r["ag"]) if was_home else (r["ag"] - r["hg"])
            if signed > 0:
                w += 1
            elif signed == 0:
                d += 1
                if last_draw is None:
                    last_draw = i          # 0 = l'ultimo scontro è stato un pareggio
            else:
                l += 1
            if was_home:                   # lo stesso scenario di campo di QUESTA gara
                vw += int(signed > 0)
                vd += int(signed == 0)
                vl += int(signed < 0)
                vgoals += r["hg"] + r["ag"]
            margins.append(signed)
            key = f"{r['hg']}-{r['ag']}" if was_home else f"{r['ag']}-{r['hg']}"
            scorelines[key] = scorelines.get(key, 0) + 1
            btts += int(r["hg"] > 0 and r["ag"] > 0)
            over25 += int(r["hg"] + r["ag"] > 2.5)
        total = len(rows)
        top = sorted(scorelines.items(), key=lambda kv: (-kv[1], kv[0]))[:3]
        # sotto-serie «con la casa attuale in casa»: pubblicata solo da 8 casi —
        # sotto una doppia cifra di precedenti la frequenza non regge una frase (docs/20 §11).
        # `venue_n` esce sempre (anche sotto soglia): la scheda la usa per dire *perché* la
        # sotto-serie non c'è invece di tacerla (M6, docs/103 §3) — misurato il 13/10/2026:
        # 13 schede con 2-7 casi non spiegavano l'assenza della riga.
        venue = None
        nv = vw + vd + vl
        if nv >= 8:
            venue = {"n": nv, "wins": vw, "draws": vd, "losses": vl, "gpg": vgoals / nv}
        return {"n": total, "wins": w, "draws": d, "losses": l,
                "gpg": sum(r["hg"] + r["ag"] for r in rows) / total,
                "margin": sum(margins) / total,
                "btts": btts / total, "over25": over25 / total, "draw_drought": last_draw,
                "top_scores": [{"score": s, "n": c, "share": c / total} for s, c in top],
                "venue": venue, "venue_n": nv,
                "last": rows[0]["utc"], "first": rows[-1]["utc"]}

    # ---- gruppi di pari per le rate su campioni piccoli (docs/19 §1.10) ----------------------
    def _league_of(self, team_id: int) -> int | None:
        """Id della lega di una squadra dal calendario (``None`` se la squadra non c'è)."""
        if self.fixtures.empty or "league_id" not in self.fixtures.columns:
            return None
        sub = self.fixtures[(self.fixtures.home_id == team_id) | (self.fixtures.away_id == team_id)]
        if sub.empty or pd.isna(sub.iloc[-1]["league_id"]):
            return None
        return int(sub.iloc[-1]["league_id"])

    def _contrib_pools(self) -> dict[tuple[int | None, int | None], dict[str, Pool]]:
        """Medie dei pari di «xG+xA per 90» per (lega, ruolo), misurate sui dati del run.

        La scheda partita pubblica due rate su campioni piccoli — il contributo offensivo per 90
        di ``key_players_deep`` e il peso dell'infermeria di ``absences_weight`` — e prima del
        2026-09-16 la contrazione usava la costante di ruolo dell'xG+xA con peso fisso 180′
        (docs/19 §1.10): un numero scelto a mano, sbagliato di unità e applicato anche dove la
        statistica non c'entrava. Qui media e peso si misurano dal run, come nelle schede
        giocatore: stessa funzione, stesso contratto.
        """
        if self._pools_cache is not None:
            return self._pools_cache
        pools: dict[tuple[int | None, int | None], dict[str, Pool]] = {}
        ps, fx, lu = self.player_stats, self.fixtures, self.lineup
        if not ps.empty and not fx.empty and not lu.empty:
            chiavi = ["expected_goals", "expected_assists", "minutes_played"]
            q = ps[ps.key.isin(chiavi) & ps.value.notna()].copy()
            q["num"] = pd.to_numeric(q.value, errors="coerce")
            wide = q.groupby(["player_id", "key"]).num.sum().unstack("key")
            if "minutes_played" in wide.columns:
                wide = wide.rename(columns={"minutes_played": "minutes"})
                teams = pd.concat([
                    fx[["home_id", "league_id"]].rename(columns={"home_id": "team_id"}),
                    fx[["away_id", "league_id"]].rename(columns={"away_id": "team_id"}),
                ]).dropna().drop_duplicates("team_id", keep="last").set_index("team_id")["league_id"]
                lu2 = lu[lu.role != "coach"].dropna(subset=["player_id"]).sort_values("match_id")
                ident = lu2.groupby("player_id").last()[["team_id", "usual_position_id"]]
                groups = pd.DataFrame({
                    "league_id": ident["team_id"].map(teams),
                    "position": ident["usual_position_id"],
                }).reindex(wide.index)
                pools = player_pools(wide, groups,
                                     {"contrib": ["expected_goals", "expected_assists"]},
                                     minutes_col="minutes")
        self._pools_cache = pools
        return pools

    def _contrib_pool(self, player_id: int, team_id: int | None) -> tuple[Pool, str] | None:
        """Gruppo dei pari per un giocatore della scheda partita, con l'etichetta leggibile."""
        role = self._role_hist().get(int(player_id))
        league = self._league_of(int(team_id)) if team_id is not None else None
        trovato = pool_lookup(self._contrib_pools(), league, role, "contrib")
        if trovato is None:
            return None
        pool, (lg, rl) = trovato
        return pool, group_label(lg, rl)

    def key_players_deep(self, team_id: int, n: int = 3, *, now: Any | None = None) -> dict[str, Any] | None:
        """Giocatori decisivi di stagione: contributo offensivo per 90 minuti (di stagione).

        Metrica (xG + xA) per 90: FotMob pubblica ``expected_goals`` e ``expected_assists``
        in tutte e 7 le leghe, quindi la card è identica ovunque. Due regole di qualità:
        - entrano in classifica solo i giocatori con **almeno un dato xG/xA**: chi non ha
          righe xG non è "a zero", è senza dato, e verrebbe penalizzato per errore;
        - soglia di minutaggio **relativa alla squadra** (40% dei minuti del più impiegato,
          minimo 90'): a inizio stagione una soglia assoluta (es. 270') lascerebbe fuori i
          più produttivi e premierebbe chi ha giocato tutto senza creare nulla.
        Sotto queste condizioni nessun giocatore → None, e la card non compare.
        """
        agg = self._season_player_stats(team_id)
        if not agg.empty and "player_id" in agg.columns:
            agg = agg[~agg.player_id.isin(self._unavailable_next_match(team_id, now=now))]
        if agg.empty or "minutes_played" not in agg.columns:
            return None
        mins = agg.minutes_played.fillna(0.0)
        floor = max(90.0, 0.4 * float(mins.max()))
        played = agg[mins >= floor].copy()
        if played.empty:
            return None
        empty = pd.Series(index=played.index, dtype=float)
        xg = played.get("expected_goals", empty)
        xa = played.get("expected_assists", empty)
        # senza almeno una riga xG/xA il giocatore non ha un dato, non ha zero contributo
        mask = xg.notna() | xa.notna()
        played = played[mask]
        if played.empty:
            return None
        xg, xa = played.get("expected_goals", empty), played.get("expected_assists", empty)
        p90 = played.minutes_played / 90.0
        contrib = xg.fillna(0.0) + xa.fillna(0.0)
        played = played.assign(p90=p90, contrib=contrib, contrib_p90=contrib / p90)
        eligible = len(played)
        played = played.sort_values("contrib_p90", ascending=False).head(n)
        out = []
        for r in played.itertuples(index=False):
            d = r._asdict()
            gx, ax = d.get("expected_goals"), d.get("expected_assists")
            mins = float(self._num(d, "minutes_played"))
            contrib = float(r.contrib)
            # stima stabilizzata (docs/19 §1.10): media dei pari e peso misurati dal run
            gruppo = self._contrib_pool(int(r.player_id), team_id)
            contrib_shrunk = gruppo[0].per90(contrib, mins) if gruppo and mins else None
            out.append({
                "id": int(r.player_id), "name": r.player_name,
                "pos": self._role_it(r.player_id),
                "minutes": int(self._num(d, "minutes_played")), "games": int(self._num(d, "games")),
                "goals": int(self._num(d, "goals")), "assists": int(self._num(d, "assists")),
                "xg": None if gx is None or pd.isna(gx) else round(float(gx), 2),
                "xa": None if ax is None or pd.isna(ax) else round(float(ax), 2),
                "contrib_p90": float(r.contrib_p90),
                "pubblicabile": bool(mins >= MIN_DEN_FOR_RATE),
                "contrib_p90_shrunk": round(float(contrib_shrunk), 2) if contrib_shrunk is not None else None,
                "est_note": gruppo[0].note(gruppo[1]) if gruppo else None,
                "chances": int(self._num(d, "chances_created")),
                "big_chances": int(self._num(d, "big_chance_created_team_title")),
                "rating": None if pd.isna(r.rating_avg) else round(float(r.rating_avg), 2)})
        return {"rows": out, "floor": int(floor), "eligible": eligible}

    def absences_weight(self, match_id: int, team_id: int) -> dict[str, Any] | None:
        """Quanto pesa l'infermeria: gol, assist e xG+xA per 90 che gli assenti portano via.

        Ogni assente è pesato sui suoi numeri reali di stagione. «Titolare abituale» =
        almeno metà dei minuti medi per giocatore della squadra (minuti totali / 11).

        La rata pubblicata è **stabilizzata** (docs/19 §1.10): con il valore grezzo un assente
        con un minuto giocato pubblicava «15,30 xG+xA a partita», e quel numero entrava nella
        somma dell'infermeria. Sotto i 90′ si pubblica solo la stima, dichiarata come tale.

        `contrib_lost_p90` è la somma **dei valori pubblicati riga per riga** e `con_dati` dice
        su quanti assenti è calcolata: gli altri non hanno ancora minuti in stagione e nella
        colonna escono «n.d.», quindi non possono entrare nel totale (`docs/64` §8).
        """
        unav = self.unavailable(match_id, team_id)
        if not unav:
            return None
        agg = self._season_player_stats(team_id)
        stats: dict[int, dict[str, float]] = {}
        team_minutes = 0.0
        if not agg.empty:
            for r in agg.itertuples(index=False):
                d = r._asdict()
                mins = self._num(d, "minutes_played")
                stats[int(r.player_id)] = {
                    "minutes": mins, "goals": self._num(d, "goals"), "assists": self._num(d, "assists"),
                    "contrib": self._num(d, "expected_goals") + self._num(d, "expected_assists")}
                team_minutes += mins
        # minuti medi per giocatore: la somma dei minuti divisa per gli 11 in campo
        per_player = team_minutes / XI_SIZE if team_minutes else 0.0
        lu = self.lineup[(self.lineup.match_id == match_id) & (self.lineup.team_id == team_id)
                         & (self.lineup.role == "unavailable") & self.lineup.player_id.notna()]
        by_name = {str(r.player_name): int(r.player_id) for r in lu.itertuples(index=False)}
        players, starters_out, contrib_lost, con_dati = [], 0, 0.0, 0
        for u in unav:
            pid = by_name.get(str(u["name"]))
            s = stats.get(pid, {}) if pid is not None else {}
            mins = float(s.get("minutes", 0.0))
            gruppi = self._contrib_pool(pid, team_id) if pid is not None else None
            grezzo = (s.get("contrib", 0.0) / (mins / 90.0)) if mins else None
            stima = gruppi[0].per90(s.get("contrib", 0.0), mins) if gruppi and mins else None
            pubblicabile = bool(mins >= MIN_DEN_FOR_RATE)
            if stima is None:
                # nessun gruppo di pari utilizzabile (stagione appena iniziata, dati scarni):
                # si pubblica il grezzo senza inventare una stima che non sapremmo calcolare
                pubblicabile = True
            is_starter = bool(per_player and mins >= 0.5 * per_player)
            starters_out += int(is_starter)
            # Il totale è la somma **dei numeri che la card pubblica**, non di una grandezza
            # diversa (`docs/64` §8): prima sommava la stima stabilizzata anche dove la riga
            # mostrava il grezzo, e il totale non tornava con la colonna sotto in **101
            # pannelli su 118 (86%)**, con scarti fino a 0,67 xG+xA (1,34 pubblicato contro
            # 2,01 delle righe). Regola del progetto: una somma stampata dev'essere la somma
            # delle cifre stampate (docs/22, invariante [31]).
            pubblicato = grezzo if pubblicabile else stima
            # `displayed`: si sommano le cifre **arrotondate come la tabella le stampa**,
            # la stessa convenzione di `displayed_sum` (docs/22, misura del 2026-09-16),
            # altrimenti con cinque righe l'arrotondamento accumulato riapre lo scarto.
            contrib_lost += displayed(pubblicato, 2) if pubblicato is not None else 0.0
            con_dati += int(pubblicato is not None)
            players.append({**u, "minutes": int(mins) or None, "games": None,
                            "goals": int(s.get("goals", 0.0)), "assists": int(s.get("assists", 0.0)),
                            "contrib_p90": pubblicato,
                            "contrib_raw": grezzo, "contrib_est": stima,
                            "pubblicabile": pubblicabile,
                            "est_note": gruppi[0].note(gruppi[1]) if gruppi else None,
                            "starter": is_starter})
        players.sort(key=lambda p: (-(p["contrib_p90"] or 0.0), -(p["minutes"] or 0)))
        return {"players": players, "n": len(players), "starters_out": starters_out,
                # somma esatta della colonna «impatto» pubblicata in tabella, e quanti degli
                # assenti ci entrano davvero (gli altri non hanno minuti in stagione)
                "contrib_lost_p90": contrib_lost or None, "con_dati": con_dati,
                "has_stats": bool(stats)}

    def referee_profile(self, match_id: int) -> dict[str, Any] | None:
        """Profilo dell'arbitro con il confronto sulla media del campionato.

        Le medie di lega sono calcolate sulle designazioni FotMob in archivio
        (``match_info``): dove i dati statistici dell'arbitro mancano la card mostra solo il
        nome, senza stime.
        """
        row = self.info[self.info.match_id == match_id]
        if row.empty:
            return None
        d = row.iloc[0].to_dict()
        if not _val(d, "referee_name"):
            return None
        league_id = _val(d, "league_id")
        if league_id is None:
            lg = self.info
        else:
            lg = self.info[self.info.league_id == league_id]
        lg = lg[pd.to_numeric(lg.get("referee_yellows_per_match"), errors="coerce").notna()] \
            if "referee_yellows_per_match" in lg.columns else lg.iloc[:0]

        def _mean(col: str) -> float | None:
            if lg.empty or col not in lg.columns:
                return None
            v = pd.to_numeric(lg[col], errors="coerce").dropna()
            return float(v.mean()) if len(v) else None

        return {"name": _val(d, "referee_name"), "matches": _val(d, "referee_matches"),
                "yellows": _val(d, "referee_yellows_per_match"), "reds": _val(d, "referee_reds_total"),
                "pens": _val(d, "referee_penalties_total"), "fouls": _val(d, "referee_fouls_per_match"),
                "league_yellows": _mean("referee_yellows_per_match"),
                "league_fouls": _mean("referee_fouls_per_match"),
                "league_matches": len(lg) if not lg.empty else None}

    def _weather(self, match_id: int, desc: Any, temp: Any, precip: Any) -> dict[str, Any]:
        """Meteo della gara: FotMob primario, Open-Meteo (previsionale) come fallback."""
        if desc:
            return {"desc": _weather_it(desc), "temp": temp, "precip": precip, "source": "FotMob"}
        if not self.weather_forecast.empty:
            row = self.weather_forecast[self.weather_forecast.match_id == match_id]
            if not row.empty:
                d = row.iloc[0].to_dict()
                return {"desc": _val(d, "desc"), "temp": _val(d, "temp_c"),
                        "precip": _val(d, "precip_prob"), "source": "Open-Meteo"}
        return {"desc": None, "temp": None, "precip": None, "source": None}

    # ---- statistiche post-partita ----------------------------------------------------------------
    def key_stats(self, match_id: int, home_id: int, away_id: int) -> list[dict[str, Any]]:
        if self.team_stats.empty:
            return []
        wanted = [("BallPossesion", "Possesso palla"), ("expected_goals", "xG"), ("expected_goals_on_target", "xGOT"),
                  ("total_shots", "Tiri"), ("ShotsOnTarget", "Tiri in porta"), ("big_chance", "Grandi occasioni"),
                  ("big_chance_missed_title", "Grandi occasioni fallite"), ("accurate_passes", "Passaggi riusciti"),
                  ("corners", "Calci d'angolo"), ("fouls", "Falli"), ("yellow_cards", "Ammonizioni"),
                  ("red_cards", "Espulsioni"), ("touches_opp_box", "Tocchi in area avversaria")]
        return self._stat_rows(match_id, home_id, away_id, wanted, "All")

    def detail_stats(self, match_id: int, home_id: int, away_id: int) -> list[dict[str, Any]]:
        """Statistiche di dettaglio: le chiavi FotMob non comprese nel riquadro principale.

        Stessa fonte e stessa formattazione di ``key_stats`` (testo della fonte, decimali con
        la virgola): una riga compare solo se **entrambe** le squadre hanno il dato, quindi
        nessun segnaposto. Copertura misurata su 239 partite finite, 7/7 leghe.
        """
        wanted = [("shots_inside_box", "Tiri da dentro l'area"), ("shots_outside_box", "Tiri da fuori area"),
                  ("expected_goals_open_play", "xG azione manovrata"),
                  ("expected_goals_set_play", "xG palle inattive"),
                  ("expected_goals_non_penalty", "xG senza rigori"),
                  ("duel_won", "Duelli vinti"), ("ground_duels_won", "Duelli a terra vinti"),
                  ("aerials_won", "Duelli aerei vinti"), ("interceptions", "Intercetti"),
                  ("clearances", "Rinvii"), ("blocked_shots", "Tiri bloccati"),
                  ("shot_blocks", "Contrasti su tiro"), ("dribbles_succeeded", "Dribbling riusciti"),
                  ("accurate_crosses", "Cross riusciti"), ("long_balls_accurate", "Lanci lunghi riusciti"),
                  ("passes", "Passaggi totali"), ("opposition_half_passes", "Passaggi metà campo avversaria"),
                  ("own_half_passes", "Passaggi nella propria metà"), ("keeper_saves", "Parate del portiere"),
                  ("shots_woodwork", "Legni"), ("Offsides", "Fuorigioco"),
                  ("player_throws", "Rimesse laterali"), ("ShotsOffTarget", "Tiri fuori")]
        return self._stat_rows(match_id, home_id, away_id, wanted, "All")

    def _stat_rows(self, match_id: int, home_id: int, away_id: int,
                   wanted: list[tuple[str, str]], period: str) -> list[dict[str, Any]]:
        """Righe di confronto casa/trasferta per una lista di chiavi, su un periodo."""
        if self.team_stats.empty:
            return []
        ts = self.team_stats[(self.team_stats.match_id == match_id) & (self.team_stats.period == period)]
        if ts.empty:
            return []
        out = []
        for key, label in wanted:
            h = ts[(ts.team_id == home_id) & (ts.key == key)]
            a = ts[(ts.team_id == away_id) & (ts.key == key)]
            if not h.empty and not a.empty:
                out.append({"label": label, "home": _stat_text_it(h.iloc[0].text),
                            "away": _stat_text_it(a.iloc[0].text)})
        return out

    def half_split(self, match_id: int, home_id: int, away_id: int) -> dict[str, Any] | None:
        """Primo e secondo tempo a confronto: xG, tiri, tiri in porta, possesso, angoli.

        FotMob pubblica le stesse chiavi per periodo (``FirstHalf``/``SecondHalf``) su
        239 partite finite, 7/7 leghe: serve a vedere **quando** una partita si è decisa.
        """
        wanted = [("expected_goals", "xG"), ("total_shots", "Tiri"), ("ShotsOnTarget", "Tiri in porta"),
                  ("BallPossesion", "Possesso palla"), ("corners", "Calci d'angolo"),
                  ("big_chance", "Grandi occasioni")]
        cols = []
        for period, label in (("FirstHalf", "Primo tempo"), ("SecondHalf", "Secondo tempo")):
            rows = self._stat_rows(match_id, home_id, away_id, wanted, period)
            if rows:
                cols.append({"label": label, "rows": rows})
        if len(cols) < 2:
            return None
        # righe comuni a entrambi i tempi, nello stesso ordine: la tabella resta allineata
        labels = [r["label"] for r in cols[0]["rows"]]
        cols[1]["rows"] = [r for r in cols[1]["rows"] if r["label"] in labels]
        if len(cols[1]["rows"]) != len(labels):
            return None
        return {"cols": cols, "labels": labels}

    def keeper_stats(self, match_id: int, home_id: int, away_id: int) -> dict[str, Any] | None:
        """Portieri a confronto: parate, gol prevenuti, errori, rigori parati.

        Il portiere è identificato dai dati, non dal ruolo in distinta: è il giocatore con
        righe ``saves``/``goals_prevented`` in ``player_stats``. Copertura 239 partite per le
        parate e i gol prevenuti, 93 per gli errori che hanno portato a un gol.
        """
        keys = ("saves", "goals_prevented", "errors_led_to_goal", "saved_penalties",
                "conceded_penalties", "penalties_won")
        sides = {}
        for side, team_id in (("home", home_id), ("away", away_id)):
            ps = self._match_player_stats(match_id, team_id)
            if ps.empty:
                continue
            # il portiere è chi ha statistiche **da portiere**: saves/goals_prevented.
            # Usare anche errors_led_to_goal o penalties_won pescava i difensori
            # (Arsenal-Coventry 11/09: van Ewijk, terzino, al posto del portiere).
            gk_keys = [k for k in ("saves", "goals_prevented") if k in set(ps.columns)]
            if not gk_keys:
                continue
            keepers = ps[ps[gk_keys].notna().any(axis=1)]
            if keepers.empty:
                continue
            if "minutes_played" in keepers.columns:      # il titolare è chi ha più minuti
                keepers = keepers.sort_values("minutes_played", ascending=False, na_position="last")
            r = keepers.iloc[0].to_dict()
            sides[side] = {"name": r["player_name"], "id": int(r["player_id"]),
                           **{k: (None if pd.isna(r.get(k, np.nan)) else float(r[k])) for k in keys}}
        if len(sides) < 2:
            return None
        return {"home": sides["home"], "away": sides["away"], "keys": keys}

    def physical_stats(self, match_id: int, home_id: int, away_id: int) -> dict[str, Any] | None:
        """Dati fisici: distanza, sprint, metri in sprint, giocatore più veloce.

        FotMob li pubblica solo per una parte delle partite (la copertura cresce con
        l'archivio e non è fissa): la card compare solo quando i dati ci sono, senza
        stime al posto dei numeri mancanti.
        """
        keys = ("physical_metrics_distance_covered", "physical_metrics_number_of_sprints",
                "physical_metrics_sprinting", "physical_metrics_topspeed")
        sides = {}
        for side, team_id in (("home", home_id), ("away", away_id)):
            ps = self._match_player_stats(match_id, team_id)
            if ps.empty or not set(keys) <= set(ps.columns):
                continue
            # pandas 3: con colonne di dtype 'str' l'indicizzazione con una *tupla* dà
            # KeyError anche quando le etichette ci sono → si passa sempre una lista
            have = ps[ps[list(keys)].notna().any(axis=1)]
            if have.empty:
                continue
            fastest = have.dropna(subset=["physical_metrics_topspeed"]).sort_values(
                "physical_metrics_topspeed", ascending=False)
            top = fastest.iloc[0] if not fastest.empty else None
            sides[side] = {
                "km": float(have.physical_metrics_distance_covered.sum() / 1000.0),
                "sprints": int(have.physical_metrics_number_of_sprints.fillna(0).sum()),
                "sprint_m": int(have.physical_metrics_sprinting.fillna(0).sum()),
                "players": len(have),
                "fastest": None if top is None else str(top.player_name),
                "topspeed": None if top is None else float(top.physical_metrics_topspeed)}
        if len(sides) < 2:
            return None
        return {"home": sides["home"], "away": sides["away"]}

    def _match_player_stats(self, match_id: int, team_id: int) -> pd.DataFrame:
        """Una riga per giocatore della squadra in questa partita (chiavi → colonne)."""
        if self.player_stats.empty:
            return pd.DataFrame()
        ps = self.player_stats[(self.player_stats.match_id == match_id) & (self.player_stats.team_id == team_id)]
        ps = ps[ps.value.notna()]
        if ps.empty:
            return pd.DataFrame()
        ps = ps.assign(num=pd.to_numeric(ps.value, errors="coerce"))
        wide = ps.groupby(["player_id", "player_name", "key"]).num.sum().unstack("key")
        return wide.reset_index()

    def timeline(self, match_id: int) -> list[dict[str, Any]]:
        """Cronaca essenziale (gol, cartellini, sostituzioni) con il punteggio **dopo** ogni gol.

        Semantica FotMob verificata sui dati (226 partite finite, di cui 22 con autogol):
        - ``homeScore``/``awayScore`` di un evento gol sono il punteggio **prima** del gol
          (226/226: mai quello dopo);
        - ``isHome`` indica la squadra **a cui il gol è attribuito**, già al netto degli
          autogol (22/22 partite con autogol: usando ``isHome`` tal quale il conteggio
          finale coincide col risultato; ribaltandolo sugli autogol 0/22).

        Da qui: il punteggio mostrato è ricostruito contando i gol in ordine, e un evento
        gol il cui «punteggio prima» non coincide con la sequenza viene scartato — è il
        caso dei gol duplicati dalla fonte (es. Union Berlin–Schalke 04 del 11/09: 46' e
        48' con gli stessi campi punteggio), che altrimenti finirebbero sia in cronaca sia
        nelle probabilità in-play.
        """
        if self.events.empty:
            return []
        ev = self.events[(self.events.match_id == match_id) & (self.events.type.isin(["Goal", "Card", "Substitution"]))]
        ev = ev.sort_values(["minute", "minute_added"], na_position="first")
        names = self._match_player_names(match_id)
        out = []
        hg = ag = 0
        for r in ev.itertuples(index=False):
            d = r._asdict()
            swap = _val(d, "swap")
            if isinstance(swap, str):
                try:
                    swap = ast.literal_eval(swap)
                except (ValueError, SyntaxError):
                    swap = None
            added = _val(d, "minute_added")
            scored_home = bool(_val(d, "is_home", False))   # squadra a cui il gol è attribuito
            own_goal = bool(_val(d, "own_goal", False))
            score = None
            if r.type == "Goal":
                before_h, before_a = _val(d, "home_score"), _val(d, "away_score")
                if before_h is not None and before_a is not None:
                    try:
                        if (int(before_h), int(before_a)) != (hg, ag):
                            continue   # evento duplicato o fuori sequenza: scartato
                    except (TypeError, ValueError):
                        pass
                if scored_home:
                    hg += 1
                else:
                    ag += 1
                score = f"{hg}-{ag}"
            kind = ""
            if r.type == "Goal" and not own_goal:
                kind = GOAL_KIND_IT.get(str(_val(d, "goal_description") or ""), "")
            aid = _val(d, "assist_player_id") if r.type == "Goal" else None
            out.append({"type": r.type, "minute": _val(d, "minute"), "added": int(added) if added is not None else None,
                        "home": scored_home, "scorer_home": scored_home != own_goal,
                        "player": _val(d, "player_name"), "kind": kind,
                        "assist": names.get(int(aid)) if aid is not None and pd.notna(aid) else None,
                        "card": _val(d, "card"), "own_goal": own_goal, "score": score,
                        "swap_in": swap[0][1] if swap and len(swap) > 0 else None,
                        "swap_out": swap[1][1] if swap and len(swap) > 1 else None})
        return out

    def _match_player_names(self, match_id: int) -> dict[int, str]:
        """``player_id" → nome dalla distinta della partita.

        Serve agli assist: FotMob pubblica ``assistPlayerId`` su 535/753 gol e il nome è
        risolvibile nel 100% dei casi attraverso la distinta (titolari, panchina e
        indisponibili stanno tutti nella tabella ``lineup``).
        """
        if self.lineup.empty:
            return {}
        lu = self.lineup[(self.lineup.match_id == match_id) & self.lineup.player_id.notna()]
        return {int(r.player_id): str(r.player_name) for r in lu.itertuples(index=False)}

    def top_players(self, match_id: int, home_id: int, away_id: int,
                    n: int = 3) -> dict[str, list[dict[str, Any]]]:
        """Top giocatori per squadra (rating partita FotMob) con gol, assist e minuti della gara.

        Restituisce ``{"home": [...], "away": [...]}``: per ciascuna squadra i migliori ``n``
        titolari/subentrati per rating, arricchiti con gol/assist/minuti dalle statistiche
        partita (``player_stats``). I giocatori non scesi in campo (ruolo diverso da
        starter/sub) sono esclusi; se il rating manca la lista resta vuota (nessun dato inventato).
        """
        out: dict[str, list[dict[str, Any]]] = {"home": [], "away": []}
        if self.lineup.empty:
            return out
        rated = self.lineup[(self.lineup.match_id == match_id)
                            & (self.lineup.role.isin(["starter", "sub"]))
                            & self.lineup.rating.notna()]
        if rated.empty:
            return out

        stat_of: dict[tuple[int, str], float] = {}
        if not self.player_stats.empty:
            ps = self.player_stats[self.player_stats.match_id == match_id]
            for row in ps.itertuples(index=False):
                stat_of[(int(row.player_id), str(row.key))] = row.value

        def _num(player_id: int, key: str) -> float | None:
            v = stat_of.get((player_id, key))
            return float(v) if v is not None and pd.notna(v) else None

        def _rows(team_id: int) -> list[dict[str, Any]]:
            sel = rated[rated.team_id == team_id].sort_values("rating", ascending=False).head(n)
            players = []
            for r in sel.itertuples(index=False):
                minutes = _num(int(r.player_id), "minutes_played")
                players.append({
                    "id": int(r.player_id),
                    "name": r.player_name,
                    "rating": float(r.rating),
                    "goals": int(_num(int(r.player_id), "goals") or 0),
                    "assists": int(_num(int(r.player_id), "assists") or 0),
                    "minutes": int(minutes) if minutes is not None else None,
                    "season_rating": float(r.season_rating) if pd.notna(r.season_rating) else None,
                })
            return players

        out["home"] = _rows(home_id)
        out["away"] = _rows(away_id)
        return out

    def shot_summary(self, match_id: int, team_id: int) -> dict[str, Any]:
        if self.shots.empty:
            return {}
        s = self.shots[(self.shots.match_id == match_id) & (self.shots.team_id == team_id)]
        # autogol esclusi: restano nella lista tiri FotMob ma non nei suoi aggregati di
        # squadra (tiri totali 475/478 e tiri in porta 476/478 concordano solo escludendoli)
        s = s[~s.is_own_goal.fillna(False).astype(bool)]
        if s.empty:
            return {}
        big = s[s.xg >= 0.3]
        return {"n": len(s), "xg": float(s.xg.sum()), "on_target": int(_on_target(s).sum()),
                "inside_box": int(s.is_inside_box.fillna(False).sum()), "big_chances": len(big),
                # quante grandi occasioni sono diventate gol: la conversione di serata
                # distingue «ha creato poco» da «ha sprecato» (utile per la gara successiva)
                "big_goals": int((big.event_type == "Goal").sum()),
                "goals": int((s.event_type == "Goal").sum()),
                "best": _first(s.sort_values("xg", ascending=False)[["player_name", "xg", "minute", "event_type"]])}

    def shot_map(self, match_id: int, team_id: int) -> list[dict[str, Any]]:
        """Tiri di una squadra pronti per l'SVG: mezzo campo offensivo 105×68 m → 420×272 px (porta a destra)."""
        if self.shots.empty:
            return []
        s = self.shots[(self.shots.match_id == match_id) & (self.shots.team_id == team_id)].dropna(subset=["x", "y"])
        out = []
        for r, on_tgt in zip(s.itertuples(index=False), _on_target(s), strict=True):
            xg = float(r.xg) if pd.notna(r.xg) else 0.0
            goal = r.event_type == "Goal"
            blocked = bool(r.is_blocked) if pd.notna(r.is_blocked) else False
            kind = "goal" if goal else "blocked" if blocked else "target" if on_tgt else "miss"
            out.append({"px": round(min(max((float(r.x) - 52.5) * 8.0, 4.0), 412.0), 1),
                        "py": round(min(max(float(r.y) * 4.0, 8.0), 264.0), 1),
                        "r": round(2.5 + 8.5 * xg ** 0.5, 1),
                        "xg": xg, "kind": kind, "player": r.player_name,
                        "minute": int(r.minute) if pd.notna(r.minute) else None})
        out.sort(key=lambda d: -d["xg"])  # i tiri più piccoli vengono disegnati sopra
        return out

    def momentum(self, match_id: int) -> dict[str, Any] | None:
        """Serie momentum per l'SVG: valore FotMob -100..100 (positivo = preme la squadra di casa)."""
        if self.momentum_df.empty:
            return None
        m = self.momentum_df[self.momentum_df.match_id == match_id].dropna(subset=["value"])
        if m.empty:
            return None
        m = m.sort_values("minute")
        pts = [{"minute": float(r.minute), "v": float(r.value)} for r in m.itertuples(index=False)]
        pos = sum(1 for p in pts if p["v"] > 0)
        return {"points": pts, "pos_share": pos / len(pts), "n": len(pts)}

    def _h2h_core(self, match_id: int, home_id: int, away_id: int, kickoff: pd.Timestamp,
                  n: int = 5) -> list[dict[str, Any]]:
        """Ultime n gare precedenti fra le due squadre, valide (squadre attuali, gol presenti)."""
        if self.h2h_df.empty:
            return []
        h = self.h2h_df[self.h2h_df.match_id == match_id].dropna(subset=["utc", "home_goals", "away_goals"])
        h = h[pd.to_datetime(h.utc, utc=True) < kickoff].sort_values("utc", ascending=False).head(n)
        out = []
        for r in h.itertuples(index=False):
            if int(r.home_id) not in (home_id, away_id) or int(r.away_id) not in (home_id, away_id):
                continue  # riga anomala (terza squadra): scartata
            out.append({"home_id": int(r.home_id), "away_id": int(r.away_id), "utc": pd.Timestamp(r.utc),
                        "hg": int(r.home_goals), "ag": int(r.away_goals), "league": r.league})
        return out

    def h2h_list(self, match_id: int, home_id: int, away_id: int, home_name: str, away_name: str,
                 kickoff: pd.Timestamp, n: int = 5) -> list[dict[str, Any]]:
        """Ultimi n precedenti fra le due squadre (solo gare giocate prima di questa)."""
        names = {home_id: home_name, away_id: away_name}
        out = []
        for r in self._h2h_core(match_id, home_id, away_id, kickoff, n):
            hg, ag = r["hg"], r["ag"]
            # esito dal punto di vista della squadra di casa ATTUALE (home_id del match in corso)
            if hg == ag:
                res = "N"
            else:
                # vittoria della casa attuale: se era in casa ha vinto chi ha più gol in casa,
                # se era in trasferta ha vinto chi ha più gol in trasferta
                cur_home_was_home = r["home_id"] == home_id
                res = "V" if (hg > ag) == cur_home_was_home else "P"
            out.append({"date": r["utc"].strftime("%d/%m/%Y"), "league": _competition_it(r["league"]),
                        "home": names[r["home_id"]], "away": names[r["away_id"]],
                        "score": f"{hg}-{ag}", "res": res})
        return out

    def match_insights(self, match_id: int, home_id: int, away_id: int, home_name: str,
                       away_name: str, kickoff: pd.Timestamp, n: int = 5,
                       league_id: Any = None) -> list[dict[str, Any]]:
        """Fatti rilevanti della scheda: **due origini**, una sola selezione, mai inglese.

        - ``source="dati"``: forma recente ricalcolata dai **nostri** risultati di campionato
          (:meth:`form_insights`) — «N gol nelle ultime K», strisce di vittorie/sconfitte,
          imbattibilità, porta inviolata. Sono gli unici numeri che possiamo garantire
          aggiornati: li rifà a ogni build il verificatore [42] dai Parquet.
        - ``source="fotmob"``: testa-a-testa, capocannoniere, rigori, record di stagione,
          media gol, posizione: dati che il nostro archivio non sa produrre. Sono la
          **fotografia del momento in cui la gara è stata raccolta** e invecchiano: la card
          lo dichiara accanto al gruppo.

        La famiglia «forma recente» non viene più pubblicata da FotMob (``_INSIGHT_FORM_RE``):
        al posto suo va il ricalcolo. Il record delle porte inviolate si pubblica solo se il
        numero regge al ricalcolo (:meth:`porta_inviolata_record_ok`). I testi non traducibili
        e i fatti «hype» restano scartati.
        """
        out: list[dict[str, Any]] = []
        for tid, nome in ((int(home_id), home_name), (int(away_id), away_name)):
            out += self.form_insights(tid, kickoff, nome)
        if not self.insights_df.empty and "text" in self.insights_df.columns:
            rows = self.insights_df[self.insights_df.match_id == match_id]
            names = {int(home_id): home_name, int(away_id): away_name}
            seen_text: set[str] = set()
            for r in rows.itertuples(index=False):
                d = r._asdict()
                tid = _val(d, "team_id")
                if tid is None or pd.isna(tid):
                    continue
                try:
                    team_id = int(tid)
                except (TypeError, ValueError):
                    continue
                if team_id not in names:
                    continue
                raw = _val(d, "text")
                testo = raw.strip() if isinstance(raw, str) else ""
                if _INSIGHT_FORM_RE.fullmatch(testo):
                    INSIGHT_SEEN["forma_ricalcolata"] += 1
                    continue
                rec = _INSIGHT_RECORD_CS_RE.fullmatch(testo)
                if rec and not self.porta_inviolata_record_ok(team_id, kickoff, int(rec.group(1)),
                                                              league_id):
                    INSIGHT_SEEN["record_rifiutati"] += 1
                    continue
                tr = translate_insight(testo)
                if not tr:
                    INSIGHT_SEEN["scartati"] += 1
                    continue
                body = tr["text"]
                if _INSIGHT_EN_LEAK.search(body):
                    continue  # rete di sicurezza: mai inglese a schermo
                if body in seen_text:
                    continue
                seen_text.add(body)
                INSIGHT_SEEN["tradotti"] += 1
                out.append({"team": names[team_id], "team_id": team_id,
                            "side": "home" if team_id == home_id else "away",
                            "text": body, "kind": tr["kind"], "priority": tr["priority"],
                            "source": "fotmob"})
        return select_insights(out, n=n)

    def h2h_stats(self, match_id: int, home_id: int, away_id: int, kickoff: pd.Timestamp,
                  n: int = 5) -> dict[str, float] | None:
        """Sintesi sui precedenti mostrati: gol/gara, BTTS e Over 2.5."""
        rows = self._h2h_core(match_id, home_id, away_id, kickoff, n)
        if not rows:
            return None
        return {"n": len(rows),
                "gpg": sum(r["hg"] + r["ag"] for r in rows) / len(rows),
                "btts": sum(1 for r in rows if r["hg"] > 0 and r["ag"] > 0) / len(rows),
                "over25": sum(1 for r in rows if r["hg"] + r["ag"] > 2.5) / len(rows)}

    # ---- previsione ---------------------------------------------------------------------------------
    def prediction(self, match_id: int, home_name: str | None = None,
                   away_name: str | None = None) -> dict[str, Any] | None:
        if self.preds.empty:
            return None
        p = self.preds[self.preds.match_id == match_id].sort_values("made_at").tail(1)
        if p.empty:
            return None
        d = p.iloc[0].to_dict()
        top = d.get("top_scores")
        if isinstance(top, str):
            try:
                top = ast.literal_eval(top)
            except (ValueError, SyntaxError):
                top = {}
        d["top_scores"] = top or {}
        d["meta"] = prediction_meta(d, home_name, away_name)
        return d

    @staticmethod
    def _lambdas(pred: dict[str, Any] | None) -> tuple[float, float, float] | None:
        """λ casa, λ trasferta e ρ della previsione, oppure None se la previsione non ha λ.

        Nello store i valori mancanti arrivano come NaN (non None): una λ non finita deve
        far sparire il blocco, non generare una distribuzione di NaN pubblicata in scheda.
        """
        if not pred:
            return None
        try:
            lh, la = float(pred.get("lambda_home")), float(pred.get("lambda_away"))
        except (TypeError, ValueError):
            return None
        if not (np.isfinite(lh) and np.isfinite(la)) or lh < 0 or la < 0:
            return None
        rho = pred.get("dc_rho")
        try:
            rho = 0.0 if rho is None or pd.isna(rho) else float(rho)
        except (TypeError, ValueError):
            rho = 0.0
        if not np.isfinite(rho):
            rho = 0.0
        return lh, la, rho

    def score_matrix(self, pred: dict[str, Any] | None) -> dict[str, Any] | None:
        """Matrice 0–5 dei punteggi dalla λ e ρ della previsione (None se manca λ)."""
        lam = self._lambdas(pred)
        return None if lam is None else score_matrix(*lam)

    def goals_view(self, pred: dict[str, Any] | None) -> dict[str, Any] | None:
        """Distribuzione dei gol totali + dotplot quantile (None se la previsione non ha λ)."""
        lam = self._lambdas(pred)
        return None if lam is None else goals_view(*lam)

    def clash(self, home_name: str, home_id: int, away_name: str, away_id: int,
              pred: dict[str, Any] | None, before: Any = None) -> dict[str, Any] | None:
        return style_rows(self.season_style(home_name, home_id, before),
                          self.season_style(away_name, away_id, before), pred)

    def clash_ranks(self, home_name: str, away_name: str) -> dict[str, Any] | None:
        """Graduatorie attacco/difesa e «duello chiave» da UNA sola fonte: la classifica.

        Perché la classifica e non gli xG: graduatorie e rapporti «× media campionato»
        devono confrontare quantità omogenee, e la classifica FotMob è un'unica fonte per
        tutte le squadre della lega, mentre gli xG mescolano fornitori (regola di purezza
        già dichiarata nella card «Scontro tattico»). Il duello chiave è il lato più
        sbilanciato del match: attacco casa × difesa ospite contro attacco ospite ×
        difesa casa, misurato come prodotto dei rapporti sulla media gol della lega.
        """
        if self.fm_standings.empty:
            return None
        h, a = self.standing(home_name), self.standing(away_name)
        if not h or not a or h.get("league_code") != a.get("league_code"):
            return None
        tab = self.fm_standings[self.fm_standings.league_code == h["league_code"]]
        tab = tab.drop_duplicates("team_id")
        n = len(tab)
        if n < 4 or not h.get("played") or not a.get("played"):
            return None
        att_rank = {int(r.team_id): i for i, r in enumerate(
            tab.sort_values(["goals_for", "goal_diff"], ascending=[False, False])
               .itertuples(index=False), 1)}
        def_rank = {int(r.team_id): i for i, r in enumerate(
            tab.sort_values("goals_against", kind="stable").itertuples(index=False), 1)}
        avg_gf = tab.goals_for.sum() / tab.played.sum()
        avg_ga = tab.goals_against.sum() / tab.played.sum()
        if not avg_gf or not avg_ga:
            return None

        def ratios(row: dict[str, Any]) -> tuple[float, float]:
            pg = int(row["played"]) or 1
            return (row["goals_for"] / pg) / avg_gf, (row["goals_against"] / pg) / avg_ga

        h_att, h_def = ratios(h)
        a_att, a_def = ratios(a)
        fmt = _it2
        if h_att * a_def >= a_att * h_def:
            duel = (f"duello chiave: attacco {home_name} ({fmt(h_att)}× la media gol della lega) "
                    f"contro difesa {away_name} ({fmt(a_def)}× la media gol subiti): il lato più "
                    f"sbilanciato del match")
        else:
            duel = (f"duello chiave: attacco {away_name} ({fmt(a_att)}× la media gol della lega) "
                    f"contro difesa {home_name} ({fmt(h_def)}× la media gol subiti): il lato più "
                    f"sbilanciato del match")
        return {
            "n": n,
            "home_line": (f"{att_rank[int(h['team_id'])]}º attacco · "
                          f"{def_rank[int(h['team_id'])]}ª difesa per gol in campionato (su {n})"),
            "away_line": (f"{att_rank[int(a['team_id'])]}º attacco · "
                          f"{def_rank[int(a['team_id'])]}ª difesa per gol in campionato (su {n})"),
            "duel_line": duel,
            "h_att": h_att, "h_def": h_def, "a_att": a_att, "a_def": a_def,
        }

    def clash_radar(self, home_name: str, home_id: int, away_name: str, away_id: int,
                    before: Any = None) -> dict[str, Any] | None:
        """Radar stile 5 metriche normalizzate 0–100 su **ancore fisse** (P1 audit).

        Le ancore sono scelte a mano e dichiarate riga per riga (``helps``): la classifica non
        è un percentile di lega, quindi 100 significa «estremo alto della scala», non «miglior
        squadra del campionato» (la vecchia riga lo diceva: docs/57 §8). Un dato mancante resta
        ``None``: prima diventava un ``50`` neutro, che in pagina è un numero inventato — 80
        celle su 441 schede (Feyenoord–AZ: pressing e profondità n.d. in tutte e due le colonne).
        """
        try:
            h_style = self.season_style(home_name, home_id, before) or {}
            a_style = self.season_style(away_name, away_id, before) or {}
            h_st = self.standing(home_name); a_st = self.standing(away_name)
            if not h_st or not a_st:
                return None
            avg = self._league_averages(h_st or a_st)
            if not avg:
                return None
            # metriche grezze
            # attacco × media lega (da season_compare logic)
            h_gf_pg = float(h_st["goals_for"]) / float(h_st["played"]) if h_st.get("played") else None
            a_gf_pg = float(a_st["goals_for"]) / float(a_st["played"]) if a_st.get("played") else None
            h_ga_pg = float(h_st["goals_against"]) / float(h_st["played"]) if h_st.get("played") else None
            a_ga_pg = float(a_st["goals_against"]) / float(a_st["played"]) if a_st.get("played") else None
            if h_gf_pg is None or a_gf_pg is None:
                return None
            h_att = h_gf_pg / avg["gf"] if avg["gf"] else 1
            a_att = a_gf_pg / avg["gf"] if avg["gf"] else 1
            h_def_ratio = h_ga_pg / avg["ga"] if avg["ga"] and h_ga_pg is not None else 1
            a_def_ratio = a_ga_pg / avg["ga"] if avg["ga"] and a_ga_pg is not None else 1
            # normalizzazione 0–100 su ancore fisse: attacco 0.5→0, 1.5→100
            def norm_att(r): return max(0, min(100, (r - 0.5) / 1.0 * 100))
            def norm_def(r): return max(0, min(100, (1.5 - r) / 1.0 * 100))  # invertito: meno subiti meglio
            # PPDA: 8→100, 20→0 (n.d. resta n.d.: mai un 50 neutro)
            def norm_ppda(v):
                if v is None: return None
                return max(0, min(100, (20 - v) / 12 * 100))
            # deep: 2→0, 10→100
            def norm_deep(v):
                if v is None: return None
                return max(0, min(100, (v - 2) / 8 * 100))
            # set-piece quota: 10%→0, 60%→100
            def norm_set(v):
                if v is None: return None
                return max(0, min(100, (v - 10) / 50 * 100))
            h_ppda = h_style.get("ppda"); a_ppda = a_style.get("ppda")
            h_deep = h_style.get("deep"); a_deep = a_style.get("deep")
            # PPDA e profondità vengono entrambi da Understat, che non copre tutte le leghe e può
            # avere il dato per una sola squadra. Un asse con una squadra sola non si confronta:
            # si mostra n.d. per entrambe (regola «entrambe o nessuna», decisione del 2026-10-12).
            ppda_ok = h_ppda is not None and a_ppda is not None
            deep_ok = h_deep is not None and a_deep is not None
            if not ppda_ok:
                h_ppda = a_ppda = None
            if not deep_ok:
                h_deep = a_deep = None
            # quota set-piece da season_style split
            def _quota(st):
                op = st.get("open_pm"); sp = st.get("set_pm")
                if op is None or sp is None or (op+sp)<=0: return None
                return 100*sp/(op+sp)
            h_set = _quota(h_style); a_set = _quota(a_style)
            labels = ["Attacco × media", "Difesa × media (inv)", "Pressing PPDA (inv)", "Profondità", "Palle inattive %"]
            h_vals = [norm_att(h_att), norm_def(h_def_ratio), norm_ppda(h_ppda), norm_deep(h_deep), norm_set(h_set)]
            a_vals = [norm_att(a_att), norm_def(a_def_ratio), norm_ppda(a_ppda), norm_deep(a_deep), norm_set(a_set)]
            # ogni riga dichiara la sua ancora e il verso: la scala è fissa, non un percentile
            helps = [
                "Rapporto fra gol fatti a gara e media gol della lega: ancora 0,5×→0 e 1,5×→100 (più alto = più prolifico)",
                "Rapporto fra gol subiti a gara e media gol subiti della lega, invertito: 1,5×→0 e 0,5×→100 (più alto = subisce meno)",
                ("PPDA (Understat) invertito: 8→100 e 20→0 (più alto = pressing più alto). "
                 + ("" if ppda_ok else "Non mostrato: il dato manca per almeno una squadra, quindi non si confronta.")),
                ("Passaggi profondi a gara (Understat): 2→0 e 10→100 (più alto = arriva più vicino all'area). "
                 + ("" if deep_ok else "Non mostrato: il dato manca per almeno una squadra, quindi non si confronta.")),
                "Quota degli xG creati da palle inattive (FotMob): 10%→0 e 60%→100 — più alta = più dipendenza dalle palle inattive, non un giudizio di qualità",
            ]
            return {"labels": labels, "helps": helps, "home": h_vals, "away": a_vals,
                    "home_raw": {"att": h_att, "def": h_def_ratio, "ppda": h_ppda, "deep": h_deep, "set": h_set},
                    "away_raw": {"att": a_att, "def": a_def_ratio, "ppda": a_ppda, "deep": a_deep, "set": a_set}}
        except Exception:
            return None

    def classifica_forma(self, home_name: str, home_id: int, away_name: str, away_id: int,
                         kickoff) -> dict[str, Any] | None:
        """Contesto di classifica e forma recente: i tre numeri, con un indice dichiarato.

        Sostituisce l'«EPV pre-match» uscito dall'audit del 2026-09-20 (docs/55 §4.2,
        docs/56 §4). L'EPV di quel primo getto era un **secondo pronostico**: somma pesata di
        PPG, differenza reti recenti e posizione, con un termine di sede **costante** (+0,15
        fissi alla squadra di casa) e un'etichetta («vantaggio casa/trasferta EPV»,
        «equilibrata») che **contraddiceva il favorito pubblicato in 20 schede su 66 (30%)**.
        Misurato sul backtest fuori campione (5.164 gare, ``scripts/audit_epv.py``, rieseguibile
        offline): il favorito di questo indice azzecca il **49,3%** delle gare, il modello
        pubblicato il **52,1%**; quando i due sono in disaccordo il modello ha ragione nel
        **40,1%** dei casi contro il 32,1%. Aggiunto come variabile al modello l'indice non
        porta informazione nuova (log-loss +0,002, RPS +0,015: peggio). Il vecchio EPV, con la
        sede costante, dava un verdetto «casa» nel 53,8% delle gare contro il 43,8% di questo
        indice — la metà del disaccordo con le probabilità pubblicate veniva da lì. Da qui la
        scelta: **niente verdetto**, restano i numeri e un
        indice di contesto con pesi dichiarati a mano (non stimati) — 50% punti per gara, 30%
        differenza reti delle ultime tre, 20% posizione — e **senza** il termine di sede, che
        era una costante uguale in ogni partita. Anche la vecchia riga «EPV attesi 2,90 tot
        (media lega 1,45)» è sparita: confrontava un totale con una media per squadra, e i due
        numeri venivano da costanti scritte a mano (0,18/0,12/0,04) mai misurate.
        """
        try:
            h_st = self.standing(home_name); a_st = self.standing(away_name)
            if not h_st or not a_st:
                return None
            h_ppg = float(h_st["points"])/float(h_st["played"]) if h_st.get("played") else 0
            a_ppg = float(a_st["points"])/float(a_st["played"]) if a_st.get("played") else 0
            ppg_diff = h_ppg - a_ppg
            point_diff = float(h_st.get("points", 0)) - float(a_st.get("points", 0))
            pos_diff = int(a_st.get("rank", 0)) - int(h_st.get("rank", 0))  # positivo = casa meglio
            h_form = self.form(home_id, kickoff, n=3)
            a_form = self.form(away_id, kickoff, n=3)
            h_gd3 = sum(r["gf"]-r["ga"] for r in h_form) if h_form else 0
            a_gd3 = sum(r["gf"]-r["ga"] for r in a_form) if a_form else 0
            gd_diff = h_gd3 - a_gd3
            # normalizzazioni invariate rispetto al primo getto (così i numeri restano
            # confrontabili con quelli già misurati); pesi nuovi e senza la costante di sede
            norm_ppg = max(-1.5, min(1.5, ppg_diff))/1.5
            norm_gd = max(-2, min(2, gd_diff/3))/2
            norm_pos = max(-1, min(1, pos_diff/10))
            indice = 0.5*norm_ppg + 0.3*norm_gd + 0.2*norm_pos
            return {
                "home_points": int(h_st.get("points", 0)), "away_points": int(a_st.get("points", 0)),
                "point_diff": int(point_diff), "ppg_diff": round(ppg_diff, 2),
                "home_ppg": round(h_ppg, 2), "away_ppg": round(a_ppg, 2),
                "home_played": int(h_st.get("played", 0)), "away_played": int(a_st.get("played", 0)),
                "pos_diff": int(pos_diff), "home_rank": int(h_st.get("rank", 0)),
                "away_rank": int(a_st.get("rank", 0)),
                "home_gd3": int(h_gd3), "away_gd3": int(a_gd3), "gd_diff": int(gd_diff),
                "indice": round(indice, 3),
                "pesi": "50% punti/gara · 30% differenza reti ultime 3 · 20% posizione",
            }
        except Exception:
            return None

    def key_status(self, match_id: int, team_id: int) -> dict[int, dict[str, Any]]:
        """Giocherà? Stato di ogni giocatore della distinta: titolare, panchina o assente.

        Incrocio diretto dei ruoli FotMob della partita (starter/sub/unavailable); per gli
        assenti la nota è motivo+rientro tradotti, come nell'infermeria. Se la fonte elenca
        lo stesso giocatore sia titolare sia indisponibile vince l'indisponibilità (regola
        già usata in ``starters``): dire «titolare probabile» di un infortunato è un falso.
        """
        if self.lineup.empty:
            return {}
        rows = self.lineup[(self.lineup.match_id == match_id) & (self.lineup.team_id == team_id)
                           & (self.lineup.role.isin(["starter", "sub", "unavailable"]))
                           & self.lineup.player_id.notna()]
        out: dict[int, dict[str, Any]] = {}
        for r in rows.itertuples(index=False):
            if r.role == "unavailable":
                note = unavailability_it(_val(r._asdict(), "unavailability_type"))
                ret = _return_it(_val(r._asdict(), "expected_return"))
                out[int(r.player_id)] = {"status": "unavailable",
                                         "note": note + (f" · {ret}" if ret else "")}
        for r in rows.itertuples(index=False):
            pid = int(r.player_id)
            if r.role != "unavailable" and pid not in out:
                out[pid] = {"status": "starter" if r.role == "starter" else "sub"}
        return out

    def match_xg_race(self, match_id: int, home_id: int, away_id: int) -> dict[str, Any] | None:
        if self.shots.empty:
            return None
        return xg_race(self.shots[self.shots.match_id == match_id], home_id, away_id)

    def match_shot_quality(self, match_id: int, team_id: int) -> dict[str, Any] | None:
        if self.shots.empty:
            return None
        return shot_quality(self.shots[self.shots.match_id == match_id], team_id)

    def match_wp(self, pred: dict[str, Any] | None, timeline: list[dict[str, Any]]) -> dict[str, Any] | None:
        """Traiettoria 1X2 dopo ogni gol; None senza previsione o senza gol."""
        if not pred or pred.get("lambda_home") is None or pred.get("lambda_away") is None:
            return None
        goals = [e for e in timeline if e.get("type") == "Goal"]
        if not goals:
            return None
        rho = pred.get("dc_rho") or 0.0
        try:
            rho = 0.0 if rho is None or (isinstance(rho, float) and pd.isna(rho)) else float(rho)
        except (TypeError, ValueError):
            rho = 0.0
        pts = wp_path(goals, float(pred["lambda_home"]), float(pred["lambda_away"]), rho)
        if len(pts) < 2:
            return None
        return {
            "points": pts,
            "poly_h": " ".join(f"{p['x']},{p['y_h']}" for p in pts),
            "poly_d": " ".join(f"{p['x']},{p['y_d']}" for p in pts),
            "poly_a": " ".join(f"{p['x']},{p['y_a']}" for p in pts),
        }

    # ---- testo analitico ----------------------------------------------------------------------------
    @staticmethod
    def narrative(ctx: dict[str, Any]) -> list[str]:
        """Frasi in italiano derivate dai numeri (regole esplicite)."""
        s: list[str] = []
        h, a = ctx["home_name"], ctx["away_name"]
        p = ctx.get("prediction")
        if p:
            meta = p.get("meta") or prediction_meta(p, h, a)
            top_key = meta["top_key"] if meta else None
            top_name = meta["top_name"] if meta else None
            pf = meta["top_probability"] if meta else max(p["p_home"], p["p_draw"], p["p_away"])
            if top_key == "X":
                s.append(f"Il pareggio è l'esito più probabile ({_pct(pf)}), ma resta una gara aperta.")
            elif pf >= 0.60:
                # P2.4 (docs/19 §2.8): «nettamente favorito» al 60% è più forte del dato —
                # a quella probabilità il favorito perde comunque 4 volte su 10, e contraddice
                # la cura dichiarata in prediction_meta(). Si pubblica la **frequenza naturale**
                # («su 100 partite così, N finiscono in quel modo»), formato che la letteratura
                # sulla comunicazione del rischio indica come meglio compreso delle percentuali
                # ed è già la filosofia del dotplot dei gol.
                s.append(f"Il modello indica {top_name} come esito più probabile ({_pct(pf)}): "
                         f"su 100 partite così, {pct_int(pf)} finiscono in quel modo.")
            elif pf >= 0.45:
                s.append(f"Il modello indica {top_name} ({_pct(pf)}), "
                         f"con margine contenuto sul secondo esito.")
            else:
                s.append(f"Partita equilibrata secondo il modello: {h} {_pct(p['p_home'])}, pareggio "
                         f"{_pct(p['p_draw'])}, {a} {_pct(p['p_away'])}.")
            tot = p["lambda_home"] + p["lambda_away"]
            if tot >= 3.0:
                s.append(f"Attesa una gara aperta: {_f(tot)} gol attesi complessivi, Over 2,5 al {_pct(p['p_over25'])}.")
            elif tot <= 2.2:
                s.append(f"Gara da pochi gol: {_f(tot)} gol attesi complessivi, Under 2,5 al {_pct(1 - p['p_over25'])}.")
            if p.get("p_btts") is not None and p["p_btts"] >= 0.58:
                s.append(f"Entrambe a segno probabile ({_pct(p['p_btts'])}).")
        # «un dato in un posto» (P1.2 di `docs/28`, §2 di `docs/57`): quando la riga esiste
        # nella tabella dei Fattori — che la stampa con i due valori e il rapporto — la
        # narrativa non la ricopia. Resta qui per le gare finite, dove la card non c'è.
        fattori_labels = {r["label"] for r in (ctx.get("fattori_chiave") or {}).get("rows", [])}
        clash = ctx.get("clash")
        if clash:
            by = {r["label"]: r for r in clash["rows"]}
            ppda = by.get("PPDA (↓ = più pressing)")
            if "Pressing (PPDA)" not in fattori_labels and ppda and ppda["h"] is not None and ppda["a"] is not None:
                if ppda["h"] <= 0.75 * ppda["a"]:
                    s.append(f"{h} preme molto più di {a} (PPDA {_f(ppda['h'], 1)} vs {_f(ppda['a'], 1)}).")
                elif ppda["a"] <= 0.75 * ppda["h"]:
                    s.append(f"{a} preme molto più di {h} (PPDA {_f(ppda['a'], 1)} vs {_f(ppda['h'], 1)}).")
            # quote interne alla stessa fonte (FotMob): sono la scomposizione coerente,
            # leggibile come «42% del totale» senza sommare fonti diverse (docs/20 §4)
            st = by.get("xG da palle inattive (quota)")
            if st and st["h"] is not None and st["h"] >= 40:
                s.append(f"{h} crea una quota alta di xG su palla inattiva ({dec(st['h'], 0)}% del totale).")
            if st and st["a"] is not None and st["a"] >= 40:
                s.append(f"{a} crea una quota alta di xG su palla inattiva ({dec(st['a'], 0)}% del totale).")
        for side, name in (("home", h), ("away", a)):
            f = ctx.get(f"{side}_form") or []
            if len(f) >= 3:
                pts = sum(3 if x["res"] == "V" else 1 if x["res"] == "N" else 0 for x in f)
                # la forma è un contenuto obbligatorio, non un'eccezione da segnalare: se non
                # è estrema si dice comunque, con i numeri (parità fra le 7 leghe, docs/20 §13)
                if pts >= 2.4 * len(f):
                    giudizio = "grande forma"
                elif pts <= 0.6 * len(f):
                    giudizio = "in difficoltà"
                else:
                    giudizio = "andamento nella norma"
                # P2.5 (`docs/28` §3): la serie lettera per lettera non si ripete più qui — sta
                # nel badge in testa alla scheda, sotto il nome della squadra (e, per esteso,
                # nella card della squadra). La riga tiene i numeri e il giudizio: è la lettura,
                # non la trascrizione della serie (docs/20 §13 resta soddisfatta).
                s.append(f"{name}: {it_plural(pts, 'punto', 'punti')} nelle ultime "
                         f"{len(f)} — {giudizio}.")
            xg = ctx.get(f"{side}_xg")
            # la lettura si ricalcola qui se il contesto non la porta già (`season_xg` la
            # mette in `xpts_read`): così la frase vale anche per i contesti costruiti a mano
            lettura = ((xg or {}).get("xpts_read")
                       or MatchAnalysis.xpts_reading((xg or {}).get("pts"), (xg or {}).get("xpts"),
                                                     (xg or {}).get("played"))
                       or {}) if xg else {}
            if lettura.get("verdict") in ("sopra", "sotto"):
                # P2.4 (docs/19 §2.8): `dec(diff, plus=True)` con valore negativo produceva
                # «ha -3,0 punti rispetto agli xPTS» — in italiano si dice «ha 3,0 punti in
                # meno». Il segno si porta nelle parole, non davanti al numero: il valore
                # assoluto va in cifre e il verso nella frase.
                # docs/64 §2.2: la soglia non è più ±3 scritta qui, è la banda di rumore
                # misurata di `xpts_reading` — la stessa della card e di «Clima del club».
                if lettura["verdict"] == "sopra":
                    # M2: la frase dice il fatto senza ripetere il numero di stagione, che
                    # vive nella card della squadra (prima lo stesso dato stava in 4 riquadri)
                    s.append(f"{name} rende più di quanto crei: rendimento sopra la qualità del "
                             f"gioco prodotto, regressione possibile (punti contro xPTS in «Le due squadre»).")
                else:
                    s.append(f"{name} rende meno di ciò che crea: segnale di sottovalutazione "
                             f"(punti contro xPTS in «Le due squadre»).")
            un = ctx.get(f"{side}_unavailable") or []
            if un:
                # «Giocatore di peso» = titolare abituale (minuti >= metà della media squadra):
                # criterio interno alla squadra, lo stesso per tutte e 7 le leghe — la soglia
                # fissa a 15M€ di valore marcava per definizione quasi solo la Premier League
                # (POR1: 5 rose su 77; verificato 2026-09-15, docs/20 §13). Se mancano i minuti
                # di stagione si ripiega sul valore di mercato; se manca anche quello, lo si dice.
                ab = ctx.get(f"{side}_absences")
                if ab and ab.get("has_stats"):
                    heavy = [p for p in ab["players"] if p.get("starter")]
                else:
                    heavy = [u for u in un if u.get("value") and u["value"] >= 15_000_000]
                # P2.4 (docs/19 §2.8): «Assenze Inter: 3 (tra cui 2 giocatori di peso) —
                # Lautaro, Barella, Calhanoglu» è un formato elenco-dati, non una frase.
                # Si scrive in italiano corrente, con la congiunzione prima dell'ultimo nome.
                # Il criterio di «peso» NON cambia: resta «titolare abituale» (docs/20 §13).
                quanti = it_plural(len(un), "assente")
                if heavy:
                    # con un solo assente «1 assente, uno dei quali titolare» stona:
                    # l'unico indisponibile È il titolare, e la frase lo dice per esteso.
                    if len(un) == 1:
                        peso = ", titolare abituale"
                    elif len(heavy) == 1:
                        peso = ", uno dei quali titolare abituale"
                    else:
                        peso = f", {len(heavy)} dei quali titolari abituali"
                elif not (ab and ab.get("has_stats")) and all(not u.get("value") for u in un):
                    peso = " (peso non valutabile: fonte senza minuti né valori di mercato)"
                else:
                    peso = ""
                # P2.2 (`docs/28` §3): i nomi e l'impatto stanno nella tabella dell'infermeria
                # della squadra (minuti, gol+assist, xG+xA per 90 stabilizzato, motivo e
                # rientro); ripeterne qui i primi quattro era la stessa informazione due volte,
                # e la seconda meno informata della prima. La frase tiene quello che la tabella
                # non dice in una riga: *quanto* pesa l'assenza — quanti, quanti titolari
                # abituali, quanta produzione offensiva manca — e manda al dettaglio.
                #
                # Solo pre-partita, però: a gara finita la tabella dell'infermeria **non c'è**
                # (la fonte riporta le assenze una volta su due, quindi la pagina non può
                # distinguere «nessuno fuori» da «non raccolto»: vedi il commento nel template).
                # Lì la narrativa resta l'unico posto dove i nomi compaiono, e li tiene.
                if ctx.get("status") == "finished":
                    elenco = _elenco_it([u["name"] for u in un[:4]])
                    coda = "…" if len(un) > 4 else ""
                    s.append(f"{name} deve rinunciare a {quanti}{peso}: {elenco}{coda}.")
                else:
                    s.append(f"{name} deve rinunciare a {quanti}{peso} — nomi e impatto in "
                             f"«Indisponibili».")
            rest = ctx.get(f"{side}_rest")
            if rest is not None and rest <= 4:
                cup = ctx.get(f"{side}_rest_cup")
                tail = f", con un turno di {cup} in mezzo" if cup else ""
                riposo = "un solo giorno" if rest == 1 else f"soli {rest} giorni"
                s.append(f"{name} gioca dopo {riposo} di riposo{tail}.")
            # mercato squilibrio in narrativa quando ratio ≥2 (fattore #1 per audit)
            if side == "home":
                hv = ctx.get("home_value"); av = ctx.get("away_value")
                if hv and av and hv>0 and av>0 and "Valore di mercato titolari" not in fattori_labels:
                    ratio = float(hv)/float(av) if av else 0
                    if ratio >= 2 or ratio <= 0.5:
                        if ratio >= 1:
                            s.append(f"{h} vale {_f(ratio,1)}× {a} nei titolari ({MatchAnalysis.fee_it(hv)} vs {MatchAnalysis.fee_it(av)}) — squilibrio mercato.")
                        else:
                            s.append(f"{a} vale {_f(1/ratio,1)}× {h} nei titolari ({MatchAnalysis.fee_it(av)} vs {MatchAnalysis.fee_it(hv)}) — squilibrio mercato.")
        ref = ctx.get("referee")
        if ref and ref.get("name"):
            y, ly = ref.get("yellows"), ref.get("league_yellows")
            n = int(ref.get("matches") or 0)
            if y is not None and n >= MIN_REFEREE_MATCHES:
                # Soglie RELATIVE alla lega (P1.2, docs/19 §2.6): in Liga Portugal la media
                # è 5,04 gialli/partita, in Ligue 1 3,85 — un valore assoluto (≥5 = «molto
                # severo») chiamava «molto severo» un arbitro portoghese nella media.
                # Senza media di lega si pubblicano i numeri, non il giudizio.
                if ly is None:
                    pens = (f", {it_plural(ref['pens'], 'rigore')} in {it_plural(n, 'gara')}"
                            if ref.get("pens") is not None else "")
                    s.append(f"Arbitro {ref['name']}: {_f(y, 1)} ammonizioni a partita su "
                             f"{it_plural(n, 'gara')} designate{pens}.")
                else:
                    tone = ("sopra la media del campionato" if y >= 1.15 * ly
                            else "sotto la media del campionato" if y <= 0.85 * ly
                            else "nella media del campionato")
                    s.append(f"Arbitro {ref['name']}: {_f(y, 1)} ammonizioni a partita, {tone} "
                             f"({_f(ly, 1)} la media di lega)"
                             + (f", {it_plural(ref['pens'], 'rigore')} in {it_plural(n, 'gara')}."
                                if ref.get("pens") is not None else "."))
            elif y is not None:
                # campione ridotto (mediana 33, minimo 6): la media ha un errore standard
                # grande → si pubblica il numero, mai l'aggettivo (P1.2, docs/19 §2.6);
                # i rigori compaiono comunque nella card «Contesto», qui non servono
                s.append(f"Arbitro {ref['name']}: {_f(y, 1)} ammonizioni a partita su "
                         f"{it_plural(n, 'gara')} designate (campione ridotto, nessuna valutazione).")
        w = ctx.get("weather") or {}
        if w.get("desc") and w.get("segnalazioni"):
            # solo i numeri col criterio che li segnala: l'aggettivo («estremo», «campo
            # pesante») è sparito perché non era misurato (docs/55 §4.3). Il livello si dice
            # **una volta** e il testo delle soglie non si ripete qui: sta nella card
            # «Arbitro e meteo», che è il posto del dettaglio (fix del 2026-10-07, `docs/57` §1:
            # prima la stessa riga diceva «oltre la soglia di impatto» due volte e il 50% due volte).
            s.append(f"Meteo previsto: {w['desc']}, {_f(w.get('temp'), 0)}°C"
                     f" — {w.get('livello_testo') or 'sopra la soglia di segnalazione'}: "
                     f"{', '.join(w['segnalazioni'])}.")
            # senza valori oltre soglia il meteo non occupa riga in narrativa (checklist
            # BettorBoss: il meteo conta solo quando è estremo)
        if ctx.get("status") == "finished":
            hx, ax = ctx.get("home_xg_match"), ctx.get("away_xg_match")
            hg, ag = ctx.get("home_goals"), ctx.get("away_goals")
            if hx is not None and ax is not None and hg is not None and ag is not None:
                exp_w = h if hx > ax + 0.5 else a if ax > hx + 0.5 else None
                real_w = h if hg > ag else a if ag > hg else None
                if exp_w and real_w and exp_w != real_w:
                    s.append(f"Risultato contro il flusso di gioco: xG {_f(hx)}–{_f(ax)} a favore di {exp_w}, "
                             f"ma ha vinto {real_w}.")
                elif exp_w is None and real_w:
                    s.append(f"Gara equilibrata negli xG ({_f(hx)}–{_f(ax)}): {real_w} ha fatto la differenza nei dettagli.")
                else:
                    s.append(f"Risultato coerente con gli xG ({_f(hx)}–{_f(ax)}).")
            if p and hg is not None and ag is not None:
                ph = p["p_home"] if hg > ag else p["p_draw"] if hg == ag else p["p_away"]
                s.append(f"Il modello assegnava {_pct(ph)} all'esito verificatosi"
                         + (" (esito atteso)." if ph >= 0.4 else " (sorpresa)." if ph < 0.25 else "."))
            mom = ctx.get("momentum")
            if mom and mom["n"] >= 10:
                if mom["pos_share"] >= 0.60:
                    s.append(f"Momentum quasi sempre dalla parte di {h}: "
                             f"pressione a proprio favore nel {_pct(mom['pos_share'])} dei minuti.")
                elif mom["pos_share"] <= 0.40:
                    s.append(f"Momentum quasi sempre dalla parte di {a}: "
                             f"pressione a proprio favore nel {_pct(1 - mom['pos_share'])} dei minuti.")
        return s

    # ---- contesto completo ----------------------------------------------------------------------------
    def build(self, match_id: int, now: Any | None = None) -> dict[str, Any] | None:
        fx = self.fixtures[self.fixtures.match_id == match_id] if not self.fixtures.empty else pd.DataFrame()
        if fx.empty:
            return None
        f = fx.iloc[0].to_dict()
        info = _first(self.info[self.info.match_id == match_id]) if not self.info.empty else {}
        kickoff = pd.Timestamp(f["utc_kickoff"])
        home_id, away_id = int(f["home_id"]), int(f["away_id"])
        # Le due tabelle possono essere fotografie discordanti. Una partita è finita se lo
        # dichiara una delle due fonti; per il punteggio si preferisce la fonte che dichiara il
        # finale, altrimenti i dettagli con fallback alle fixture. La stessa regola alimenta le
        # liste, così status e risultato non cambiano attraversando il link della card.
        state = effective_match_state(f, info, now=now)
        status = state["status"]
        weather = self._weather(match_id, _val(info, "weather_desc"),
                                _val(info, "weather_temp_c"), _val(info, "weather_precip_chance"))
        weather["wind"] = _val(info, "weather_wind")
        # livello e motivi del meteo: stessa funzione usata da `list_context` e dalla narrativa
        weather.update(weather_flags(weather))
        prediction = self.prediction(match_id, f["home_name"], f["away_name"])
        # insieme condiviso dalle due colonne del bollettino stampa (docs/24 §3): lo stesso
        # articolo non deve comparire due volte nella stessa pagina
        news_seen: set[str] = set()
        news_as_of = pd.Timestamp.now(tz="UTC")
        # allenatori in panchina (servono alla rilevanza delle notizie e al blocco «Da sapere»)
        home_coach = (self.coach(home_id, kickoff) or {}).get("name")
        away_coach = (self.coach(away_id, kickoff) or {}).get("name")
        # Bollettini stampa calcolati **qui** e non dentro il contesto: servono anche alla card
        # «Clima del club» per marcare le voci che «Vita del club» racconta già (docs/82` §9).
        # L'ordine conta: `news_seen` deduplica la stessa notizia fra le due squadre.
        home_news = (self.team_news(home_id, f["home_name"], kickoff,
                                    squad=self.match_squad(match_id, home_id),
                                    seen=news_seen, opponent=f["away_name"],
                                    coach=home_coach, lineup_type=_val(info, "lineup_type"), now=news_as_of)
                     if status != "finished" else _no_news())
        away_news = (self.team_news(away_id, f["away_name"], kickoff,
                                    squad=self.match_squad(match_id, away_id),
                                    seen=news_seen, opponent=f["home_name"],
                                    coach=away_coach, lineup_type=_val(info, "lineup_type"), now=news_as_of)
                     if status != "finished" else _no_news())
        # Stampa in lingua originale (docs/106): solo per le leghe che dichiarano
        # un'edizione locale. Stessa finestra della rassegna italiana, stessi dati grezzi —
        # ma etichetta italiana nostra, titolo originale citato, fonte e lingua dichiarate.
        lega_news = self.news_edizioni.get(int(f["league_id"]), {})
        home_estera = (self.stampa_estera(home_id, str(f["home_name"]), kickoff, lega_news,
                                          squad=self.match_squad(match_id, home_id),
                                          coach=home_coach, now=news_as_of)
                       if status != "finished" else _no_estera())
        away_estera = (self.stampa_estera(away_id, str(f["away_name"]), kickoff, lega_news,
                                          squad=self.match_squad(match_id, away_id),
                                          coach=away_coach, now=news_as_of)
                       if status != "finished" else _no_estera())
        # `team_news` deduplica le due squadre con `news_seen`; il marcatore deve però
        # seguire gli stessi titoli globali che il verificatore e la card «Clima» vedono
        # nella scheda, non solo quelli attribuiti alla stessa squadra. Un articolo condiviso
        # (es. Frosinone–Sassuolo) può essere pubblicato una volta nel bollettino di casa
        # e contare anche nel clima dell'ospite: il marcatore «già in Vita» deve seguire
        # la pagina intera, altrimenti i due lati raccontano lo stesso articolo in modo
        # contraddittorio e il gate [49] fallisce.
        visti_pagina = {
            news_title_key(str(n.get("title") or ""))
            for bollettino in (home_news, away_news)
            for n in bollettino["notizie"]
        }
        # P2.5 (`docs/28` §3): la forma sale in testa alla scheda — serie e punti in un micro-badge
        # sotto il nome di ogni squadra, con le stesse classi della pagina «Oggi» (`_matchlist.html`).
        # Calcolata una volta sola: la riusa anche la narrativa, che non ripete più la serie per
        # lettere. Il badge compare da 3 gare giocate in su, come la riga obbligatoria della
        # narrativa (`docs/20` §13): due pallini non sono una forma.
        home_strength = self.form_strength(home_id, kickoff)
        away_strength = self.form_strength(away_id, kickoff)
        home_form, away_form = home_strength["form"], away_strength["form"]
        ctx: dict[str, Any] = {
            "match_id": match_id, "league_id": int(f["league_id"]), "round": _val(f, "round"),
            "utc_kickoff": kickoff, "status": status,
            "home_id": home_id, "away_id": away_id,
            "home_name": f["home_name"], "away_name": f["away_name"],
            "home_goals": state["home_goals"], "away_goals": state["away_goals"],
            "home_form": home_form, "away_form": away_form,
            "home_form_strength": home_strength, "away_form_strength": away_strength,
            "home_form_badge": self.form_summary(home_form) if len(home_form) >= 3 else None,
            "away_form_badge": self.form_summary(away_form) if len(away_form) >= 3 else None,
            "home_rest": self.rest_days(home_id, kickoff), "away_rest": self.rest_days(away_id, kickoff),
            "home_rest_cup": self.rest_cup(home_id, kickoff), "away_rest_cup": self.rest_cup(away_id, kickoff),
            "home_rest_on": self.rest_last(home_id, kickoff),
            "away_rest_on": self.rest_last(away_id, kickoff),
            # post-partita: quando si rigioca (campionato + coppe) e con quanto riposo
            "home_next": self.next_commitment(home_id, kickoff) if status == "finished" else None,
            "away_next": self.next_commitment(away_id, kickoff) if status == "finished" else None,
            # docs/64 §7: i numeri di stagione della scheda si fermano alla vigilia di questa
            # partita, come la riga «Forma» accanto — una scheda vecchia non si riscrive con le
            # gare successive a quella che racconta.
            "home_xg": self.season_xg(f["home_name"], home_id, kickoff),
            "away_xg": self.season_xg(f["away_name"], away_id, kickoff),
            # docs/64 §9: indice di pressione da FotMob, l'unica fonte che copre tutte e 7 le
            # leghe (il PPDA di Understat ne copre 5: 288 caselle su 892 restavano senza
            # alcun numero di pressing, tutte di Eredivisie e Liga Portugal).
            "home_press": self.season_pressing(home_id, kickoff),
            "away_press": self.season_pressing(away_id, kickoff),
            "home_standing": self.standing(f["home_name"]), "away_standing": self.standing(f["away_name"]),
            "season_compare": self.season_compare(self.standing(f["home_name"]), self.standing(f["away_name"])),
            "home_unavailable": self.unavailable(match_id, home_id), "away_unavailable": self.unavailable(match_id, away_id),
            "home_starters": self.starters(match_id, home_id), "away_starters": self.starters(match_id, away_id),
            "home_key_players": self.team_key_players(home_id, now=now),
            "away_key_players": self.team_key_players(away_id, now=now),
            "insights": (self.match_insights(match_id, home_id, away_id,
                                             f["home_name"], f["away_name"], kickoff, n=5,
                                             league_id=f.get("league_id"))
                         if status != "finished" else []),
            "home_arrival": self.arrival_trend(f["home_name"], home_id) if status != "finished" else None,
            "away_arrival": self.arrival_trend(f["away_name"], away_id) if status != "finished" else None,
            "h2h_pattern": (self.h2h_pattern(match_id, home_id, away_id, kickoff)
                            if status != "finished" else None),
            "home_key_deep": self.key_players_deep(home_id, now=now) if status != "finished" else None,
            "home_jolly": self.bench_jolly(home_id, now=now) if status != "finished" else [],
            "away_jolly": self.bench_jolly(away_id, now=now) if status != "finished" else [],
            "away_key_deep": self.key_players_deep(away_id, now=now) if status != "finished" else None,
            "clash_ranks": self.clash_ranks(f["home_name"], f["away_name"])
                           if status != "finished" else None,
            "home_key_status": self.key_status(match_id, home_id) if status != "finished" else {},
            "away_key_status": self.key_status(match_id, away_id) if status != "finished" else {},
            "home_absences": self.absences_weight(match_id, home_id) if status != "finished" else None,
            "away_absences": self.absences_weight(match_id, away_id) if status != "finished" else None,
            "home_bench": self.bench_deep(home_id, f["home_name"], away_id, f["away_name"],
                                          kickoff, _val(info, "home_avg_starter_age"))
                          if status != "finished" else None,
            "away_bench": self.bench_deep(away_id, f["away_name"], home_id, f["home_name"],
                                          kickoff, _val(info, "away_avg_starter_age"))
                          if status != "finished" else None,
            "cond_stakes": (self.conditional_stakes(f["home_name"], f["away_name"])
                            if status != "finished" else None),
            "home_mood": self.club_mood(match_id, home_id, f["home_name"], kickoff)
                          if status != "finished" else [],
            "away_mood": self.club_mood(match_id, away_id, f["away_name"], kickoff)
                          if status != "finished" else [],
            # clima del club, secondo blocco (`docs/82` §5): la settimana secondo la stampa
            # (conteggi, mai titoli) e la pressione da aspettative dai nostri dati
            "home_clima": self.club_climate(home_id, f["home_name"], kickoff,
                                             visti=visti_pagina)
                          if status != "finished" else None,
            "away_clima": self.club_climate(away_id, f["away_name"], kickoff,
                                            visti=visti_pagina)
                          if status != "finished" else None,
            # mercato (docs/21 P2-7, rifatto in docs/24 §4): finestra ricavata dai dati,
            # arrivi collegati alla distinta di questa partita
            "home_market": self.transfer_window(home_id, match_id, now=now) if status != "finished" else None,
            "away_market": self.transfer_window(away_id, match_id, now=now) if status != "finished" else None,
            # bollettino stampa (docs/24 §3): filtrato, categorizzato e deduplicato; l'insieme
            # `visti` è condiviso dalle due squadre, così lo stesso articolo non compare due volte
            "home_news": home_news,
            "away_news": away_news,
            "home_estera": home_estera,
            "away_estera": away_estera,
            # blocco «Da sapere» della card (docs/24 §3.5): derivato dai nostri dati
            "news_sapere": (self.news_sapere(match_id, home_id, f["home_name"], away_id,
                                             f["away_name"], kickoff)
                            if status != "finished" else []),
            "lineup_type": _val(info, "lineup_type"),
            "home_formation": _val(info, "home_formation"), "away_formation": _val(info, "away_formation"),
            "home_value": _val(info, "home_starters_value_eur"), "away_value": _val(info, "away_starters_value_eur"),
            "home_subs": self.subs(match_id, home_id), "away_subs": self.subs(match_id, away_id),
            # un unico profilo arbitro (P1.3, docs/19 §2.6): la chiave separata
            # «referee_profile» era una seconda fonte per lo stesso dato, meno informata
            # (senza il confronto con la media di lega).
            "referee": self.referee_profile(match_id),
            "stadium": {"name": _val(info, "stadium_name"), "city": _val(info, "stadium_city"),
                        "attendance": _val(info, "attendance")},
            "weather": weather,
            "h2h": (_val(info, "h2h_home_wins"), _val(info, "h2h_draws"), _val(info, "h2h_away_wins")),
            "h2h_list": self.h2h_list(match_id, home_id, away_id, f["home_name"], f["away_name"], kickoff),
            "h2h_stats": self.h2h_stats(match_id, home_id, away_id, kickoff),
            "momentum": self.momentum(match_id) if status == "finished" else None,
            "prediction": prediction,
            "home_xg_match": _val(info, "home_xg"), "away_xg_match": _val(info, "away_xg"),
            "home_xgot_match": _val(info, "home_xgot"), "away_xgot_match": _val(info, "away_xgot"),
            "key_stats": self.key_stats(match_id, home_id, away_id) if status == "finished" else [],
            "timeline": self.timeline(match_id) if status == "finished" else [],
            "top_players": self.top_players(match_id, home_id, away_id) if status == "finished"
                           else {"home": [], "away": []},
            "home_shots": self.shot_summary(match_id, home_id) if status == "finished" else {},
            "away_shots": self.shot_summary(match_id, away_id) if status == "finished" else {},
            "home_shotmap": self.shot_map(match_id, home_id) if status == "finished" else [],
            "away_shotmap": self.shot_map(match_id, away_id) if status == "finished" else [],
            "generated_at": datetime.now(UTC),
        }
        # docs/76 §2: l'incrocio attacco–difesa che il lettore faceva a mente sulle quattro
        # caselle; solo pre-partita e solo quando entrambi i campioni lo reggono
        ctx["attacco_difesa"] = (self.attacco_contro_difesa(ctx["home_xg"], ctx["away_xg"])
                                 if status != "finished" else None)
        if status == "finished":
            ctx["detail_stats"] = self.detail_stats(match_id, home_id, away_id)
            ctx["half_split"] = self.half_split(match_id, home_id, away_id)
            ctx["keepers"] = self.keeper_stats(match_id, home_id, away_id)
            ctx["physical"] = self.physical_stats(match_id, home_id, away_id)
        # market chip per hero (ratio ≥2)
        try:
            hv = ctx.get("home_value"); av = ctx.get("away_value")
            market_chip = None
            if hv and av and hv>0 and av>0:
                ratio = float(hv)/float(av) if av else 0
                if ratio >= 2 or ratio <= 0.5:
                    if ratio >= 1:
                        market_chip = {"text": f"💰 {_f(ratio,1)}× valore titolari", "ratio": ratio,
                                       "detail": f"{f['home_name']} {self.fee_it(hv)} vs {f['away_name']} {self.fee_it(av)}",
                                       "side": "home"}
                    else:
                        market_chip = {"text": f"💰 {_f(1/ratio,1)}× valore titolari", "ratio": 1/ratio,
                                       "detail": f"{f['away_name']} {self.fee_it(av)} vs {f['home_name']} {self.fee_it(hv)}",
                                       "side": "away"}
            if market_chip is not None:
                b = self.market_bucket(market_chip["ratio"])
                if b is not None:
                    a_, b_ = b["ci"]
                    market_chip["effect"] = (
                        f"Con un rapporto {b['label']} la squadra più ricca ha vinto il "
                        f"{b['p'] * 100:.0f}% delle {b['n']} gare in archivio "
                        f"(IC 95% {a_ * 100:.0f}–{b_ * 100:.0f}%)")
            ctx["market_chip"] = market_chip
        except Exception:
            ctx["market_chip"] = None
        # radar stile
        try:
            ctx["clash_radar"] = self.clash_radar(f["home_name"], home_id, f["away_name"], away_id, kickoff) if status != "finished" else None
        except Exception:
            ctx["clash_radar"] = None
        # contesto di classifica e forma (era «EPV pre-match», docs/56 §4)
        try:
            ctx["classifica_forma"] = (self.classifica_forma(f["home_name"], home_id,
                                                             f["away_name"], away_id, kickoff)
                                       if status != "finished" else None)
        except Exception:
            ctx["classifica_forma"] = None
        # h2h trend BTTS/Over
        try:
            hp = ctx.get("h2h_pattern"); hs = ctx.get("h2h_stats")
            trend_note = None
            if hp and hs and hp.get("n") and hs.get("n"):
                btts_all = hp.get("btts"); btts_rec = hs.get("btts")
                over_all = hp.get("over25"); over_rec = hs.get("over25")
                notes = []
                if btts_all is not None and btts_rec is not None and abs(btts_all - btts_rec) > 0.20:
                    if btts_rec < btts_all:
                        notes.append(f"trend recente più chiuso: BTTS {btts_rec*100:.0f}% nelle ultime {hs['n']} vs {btts_all*100:.0f}% su {hp['n']}")
                    else:
                        notes.append(f"trend recente più aperto: BTTS {btts_rec*100:.0f}% nelle ultime {hs['n']} vs {btts_all*100:.0f}% su {hp['n']}")
                if over_all is not None and over_rec is not None and abs(over_all - over_rec) > 0.20:
                    if over_rec < over_all:
                        notes.append(f"Over 2,5 in calo: {over_rec*100:.0f}% ultime {hs['n']} vs {over_all*100:.0f}% su {hp['n']}")
                    else:
                        notes.append(f"Over 2,5 in crescita: {over_rec*100:.0f}% ultime {hs['n']} vs {over_all*100:.0f}% su {hp['n']}")
                if notes:
                    trend_note = " · ".join(notes)
            ctx["h2h_trend_note"] = trend_note
        except Exception:
            ctx["h2h_trend_note"] = None

        ctx["fattori_chiave"] = (self.fattori_chiave(match_id, home_id, f["home_name"], away_id, f["away_name"], kickoff, prediction)
                                if status != "finished" else None)
        ctx["score_matrix"] = self.score_matrix(ctx["prediction"])
        # riga unica della card «Vita del club» quando non c'è nulla da pubblicare (docs/28 §2
        # P1.1): costruita qui perché è un fatto della partita (due squadre), non di una colonna
        ctx["news_quiet"] = (news_quiet_line(ctx["home_news"], ctx["away_news"],
                                             f["home_name"], f["away_name"],
                                             estera=home_estera["pubblicate"] + away_estera["pubblicate"])
                             if status != "finished" else None)
        ctx["goals"] = self.goals_view(ctx["prediction"])
        ctx["prob_steps"] = probability_steps(ctx["prediction"])
        ctx["prob_summary"] = probability_summary(ctx["prob_steps"], f["home_name"], f["away_name"])
        # card «laboratorio» (docs/73): idee misurate e non usate, solo sulle partite ancora
        # da giocare — su una gara finita il «cosa cambierebbe» non ha più senso di essere
        # mostrato accanto al risultato.
        ctx["laboratorio"] = (self.laboratorio(match_id, home_id, away_id, kickoff, ctx["prediction"])
                              if status != "finished" else None)
        ctx["fav_record"] = self.favorite_track_record(ctx["prediction"])
        ctx["league_pos"] = self.league_goals_percentile(ctx["prediction"])
        ctx["league_over"] = self.league_over_avg(ctx["prediction"])
        ctx["first_goal"] = self.first_goal_clock(ctx["prediction"])
        ctx["clash"] = self.clash(f["home_name"], home_id, f["away_name"], away_id, ctx["prediction"], kickoff)
        ctx["xg_race"] = self.match_xg_race(match_id, home_id, away_id) if status == "finished" else None
        ctx["home_shotq"] = self.match_shot_quality(match_id, home_id) if status == "finished" else None
        ctx["away_shotq"] = self.match_shot_quality(match_id, away_id) if status == "finished" else None
        ctx["wp_path"] = self.match_wp(ctx["prediction"], ctx["timeline"]) if status == "finished" else None
        ctx["narrative"] = self.narrative(ctx)
        return ctx