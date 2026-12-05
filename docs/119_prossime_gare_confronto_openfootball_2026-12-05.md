# Prossime gare: confronto OpenFootball e archivio — 5 dicembre 2026

## Scopo

L'utente ha dato priorità alle partite in programma. Il controllo usa i sette file
OpenFootball già acquisiti il 5 dicembre (vedi `docs/116`) e le fixture versionate:
non scarica altre partite, non effettua modifiche all'archivio né pubblica contenuti.
Finestra confrontata: **6–12 dicembre compresi**. L'archivio è fermo all'ultimo
aggiornamento riuscito, perciò non è un riferimento ufficiale o una fonte di verità.

## Metodo e limiti

`scripts/audit_prossime_openfootball.py` conta le righe e gli orari assenti/non validi
per campionato. Il confronto produce soltanto **candidati** quando lega, data e nomi
delle squadre normalizzati coincidono univocamente: rispetta casa/trasferta ed esclude
collisioni. La data dell'archivio è in UTC; quella del JSON non ha fuso verificato, e
le differenze di giorno possono derivare da fuso, rinvii o errori. Alias non riconosciuti,
partite extra, tempi diversi e fonti obsolete provocano falsi mancati abbinamenti.
Un candidato non conferma identità, stato, correttezza o orario; una riga JSON non è
necessariamente un evento programmato valido. Il campo ora sintatticamente presente
non significa che il fuso, l'ora o la gara siano corretti. Il conteggio include righe
con campo score segnalate separatamente, senza attribuirvi significato.

## Campione osservato

| Lega | Righe JSON nella finestra | Orario mancante/non valido | Righe archivio nella finestra UTC | Candidati data + nomi | Senza candidato |
|---|---:|---:|---:|---:|---:|
| Serie A | 10 | 10 | 10 | 2 | 8 |
| Premier | 10 | 0 | 7 | 4 | 6 |
| LaLiga | 10 | 10 | 11 | 2 | 8 |
| Bundesliga | 9 | 9 | 8 | 4 | 5 |
| Ligue 1 | 8 | 8 | 9 | 2 | 6 |
| Eredivisie | 7 | 0 | 8 | 3 | 4 |
| Liga Portugal | 9 | 9 | 9 | 3 | 6 |

In totale 46 delle 63 righe JSON non hanno un orario sintatticamente valido, 20 hanno
un candidato univoco e 43 no. Non si tratta di percentuali di errore: è una misura di
abbinate strette, influenzata dagli alias e dai limiti sopra. Nessuna riga nella finestra
presenta un campo score non nullo. Date, nomi e risultati non sono stati verificati
uno per uno contro fonti ufficiali.

Esempio specifico: Schalke–Dortmund è datata 5/12 senza orario in OpenFootball, mentre
l'archivio e un singolo risultato OpenLigaDB la indicano il 6/12 alle 14:30 UTC. Una
[pagina indipendente](https://twaslnews1.twaslnews.com/8758096/) riporta anch'essa 6/12
14:30 GMT; la [pagina Bundesliga di luglio](https://www.bundesliga.com/en/bundesliga/news/revierderby-return-borussia-dortmund-schalke-2026-27-37946)
dava solo la finestra 4–6 dicembre, non l'orario. Questo supporta il dubbio sul JSON,
ma il confronto non certifica l'intero calendario o eventuali variazioni successive.

## Riproduzione e test

```bash
python -m scripts.audit_prossime_openfootball \
  --input-dir data/cache/openfootball-audit --data data/processed \
  --start 2026-12-06 --days 7
python -m pytest -q tests/test_audit_prossime_openfootball.py
```

I file in cache sono temporanei e ignorati; prima di ripetere occorre procurarli nel
rispetto di licenze e limiti, senza considerare la data del download come freschezza.
Sei test mirati coprono limiti della finestra, assenza di fuso, punteggi, nomi, duplicati,
errori e mancato accesso ai file. Ruff e `pip check` sono verdi. Il primo tentativo della
suite completa si è fermato per timeout a oltre il 99%, senza riepilogo finale: non è
un test completo riuscito. La ripetizione in background è riuscita: **1.084 test passati** in 184,82 s.

## Conclusione e prossimo passo

Questa fotografia OpenFootball non è sufficiente per orari pre-gara affidabili: oltre
ai risultati vecchi (`docs/116`), mancano molti orari e c'è almeno una discrepanza di
data supportata da un altro riferimento. Continuare la ricerca su OpenLigaDB e altre
fonti autorizzate, con verifica delle sette leghe, copertura di calendario e cambi di
data; prima di integrare serve verificare diritti, identità, freschezza e testare
l'eventuale impatto sul sito. Nessuna selezione di scommesse o cambiamento al modello.
