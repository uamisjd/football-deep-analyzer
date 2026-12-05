# Ripresa del progetto — 5 dicembre 2026

Fotografia del ramo di lavoro basato su `073774b`. I documenti precedenti, compreso
`STATO.md`, descrivono verifiche storiche: non sono la situazione corrente.

## Priorità 0: pubblicazione ferma

- Al controllo del 5 dicembre, l'ultimo daily riuscito è il [run del 1 dicembre,
  completato alle 10:21 UTC](https://github.com/uamisjd/football-deep-analyzer/actions/runs/46622922810).
  I daily successivi visibili sono falliti e il deploy è stato saltato.
- L'[issue #159](https://github.com/uamisjd/football-deep-analyzer/issues/159) riporta
  HTTP 401 da FotMob sui calendari e sulle classifiche; è un problema osservato, non
  la prova che sia l'unica causa del fallimento. L'estratto automatico mostrava solo
  l'inizio del log. Non è stato possibile scaricare l'artefatto completo da questo
  ambiente, né verificare direttamente la homepage pubblica.
- Non aggirare il blocco di accesso, non qualificare come aggiornati dati vecchi e non
  disattivare i gate. Prima di ripristinare il servizio occorre una fonte di calendario
  e risultati effettivamente accessibile e utilizzabile, valutandone diritti, copertura,
  costo, identificativi e frequenza. Le riserve documentate in `docs/111` restano aperte.
  I dati nello snapshot locale non sono una verifica del sito live.

## Correzioni sul ramo

1. `fda collect` e quindi `daily` falliscono anche se tutte le risposte calendario sono
   vuote senza errori espliciti, o se non ci sono report. Non si finge un aggiornamento.
   Questo non risolve il 401 né controlla la freschezza di ogni singola lega.
2. L'allerta mostra l'inizio e la fine di log lunghi, così un errore gestito non nasconde
   necessariamente la conclusione. L'issue continua a linkare il run completo.
3. Liste e schede usano lo stesso istante di generazione per riconciliare lo stato gara:
   una build che supera la soglia dei 30 minuti non può presentare stati diversi per
   questo motivo. Aggiunta regressione con orologio e dati deterministici.
4. Vincoli CI aggiornati per `brotli` 1.2.1, `certifi` 2026.11.20 e `pillow` 13.0.0,
   dopo le segnalazioni di `pip-audit`. Non è un aggiornamento indiscriminato delle
   altre dipendenze.

## Verifiche e limiti

- Suite completa dopo le modifiche: **1.058 test passati**, Ruff e `pip check` puliti;
  `npm audit`: zero vulnerabilità. `pip-audit -r requirements-ci.txt` segnala ancora
  tre CVE su `soupsieve` 2.10 (CVE-2026-126190, CVE-2026-126191, CVE-2026-126193).
  Le versioni corrette indicate non erano disponibili sull'indice interrogato. Due
  richiedono selettori controllati dall'attaccante, la terza HTML molto annidato;
  l'esposizione effettiva va valutata, non assumere che sia assente.
- Build offline sui Parquet versionati **prima** della correzione dell'istante e mentre
  erano in corso gli aggiornamenti delle dipendenze: 762 schede, 2.364 fixture,
  7.970 giocatori riportati dal builder. Non è una raccolta live.
- Su quella build: parità 111 schede senza differenze; resa 375 px 39.423 misure,
  zero problemi; `verify_site` **fallito con 5 segnalazioni**, non un gate verde.
  Tre erano discordanze stato lista/scheda, compatibili con l'istante diverso ora
  corretto e coperto dal test. Due riguardavano il conteggio badge assenti e il relativo
  avviso nella scheda 5868158: da riprodurre e verificare dopo una build nuova. Una
  possibile causa da esaminare è che `_unavailable_next_match` usa l'ora corrente,
  mentre il verificatore viene eseguito dopo la generazione; non è ancora dimostrata.
- La build completa e i gate **non sono stati ripetuti dopo l'ultima correzione**;
  non sono stati eseguiti i controlli Chromium/axe. Occorrono CI e verifica browser su
  una nuova build prima di considerare il ramo pronto per la pubblicazione.

## Ordine consigliato

1. Risolvere il nodo fonte e diritti, quindi verificare raccolta e freschezza per ogni
   lega senza sostituire silenziosamente i dati mancanti.
2. Rigenerare il sito, indagare le due segnalazioni [23] e ripetere tutti i gate e il
   browser. Verificare anche comportamento e avviso per un sito statico rimasto fermo.
3. Riesaminare le PR aperte, inclusa [#130](https://github.com/uamisjd/football-deep-analyzer/pull/130)
   (i suoi test verdi risalgono a ottobre), senza assumere che i vecchi check coprano
   dati e stato attuali. Rivalutare gli avvisi di sicurezza rimasti e i vincoli CI.
4. Solo dopo controlli e decisioni sulle fonti, integrare e verificare un nuovo daily
   completo e il deploy pubblico; l'issue #159 si chiude automaticamente solo al
   successo end-to-end.
