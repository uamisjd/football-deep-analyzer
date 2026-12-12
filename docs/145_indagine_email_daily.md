# Indagine sulle email di errore del daily

## Cosa indica l'email

La schermata mostra `daily / run` fallito, `daily / notify` riuscito e `daily / deploy` saltato, sul commit `c7260c4` di `main`. `notify` riuscito significa che il job di segnalazione è terminato: **non** significa che i dati siano stati aggiornati. Il deploy è saltato perché dipende da `run`. Gli orari indicati qui sono quelli riportati da GitHub, indipendentemente dalla data locale della sessione.

La [issue #159](https://github.com/uamisjd/football-deep-analyzer/issues/159) conserva i messaggi di errore delle esecuzioni. Per esempio, nel [run 48967932913](https://github.com/uamisjd/football-deep-analyzer/actions/runs/48967932913), GitHub riporta `HTTP 401` per i calendari e le classifiche FotMob. L'API GitHub dei job conferma `run: failure`, `deploy: skipped`, `notify: success`. Il controllo del sito, il commit dei dati e la preparazione dell'artefatto Pages sono stati saltati. Il log completo dell'artefatto non è stato verificato per il problema EOF già documentato: la diagnostica è quella riportata nella issue e dall'API dei job.

Il workflow `daily` su `main` ha cinque cron al giorno; ogni esecuzione fallita può generare una notifica. La issue accumula inoltre commenti sullo stesso incidente: non sono necessariamente guasti diversi. L'ultimo run verde precedente osservato è il [46622922810](https://github.com/uamisjd/football-deep-analyzer/actions/runs/46622922810); il successivo [46760147736](https://github.com/uamisjd/football-deep-analyzer/actions/runs/46760147736) è fallito. Il [confronto](https://github.com/uamisjd/football-deep-analyzer/compare/7d7bb79b64daaee0d637a94b473a9532e7da0827...073774b9b96c1cb65adec654820a2520d0a8a898) mostra soltanto una modifica a un Parquet tra i due commit, non al client FotMob. Questo non esclude differenze ambientali o di cache.

Un [progetto indipendente](https://github.com/sergeykuznetsov1995/data-platform-football/issues/2514) descrive un controllo di firma negli stessi endpoint e un `401` con un header specifico. È una causa plausibile, **non dimostrata per i nostri run**, i cui messaggi conservati non contengono quell'header. Gli endpoint utilizzati non sono documentati e il [robots.txt FotMob](https://www.fotmob.com/robots.txt) esclude `/api/*` per i crawler generici. Non sono state effettuate nuove richieste FotMob né aggirate protezioni. Dettagli: [141](141_indagine_401_fotmob.md).

## Correzione prudente sul branch

Quando il calendario FotMob è la prima richiesta e riceve `401`, `403` o `429`, il branch ora interrompe immediatamente la raccolta della lega: evita richieste alle altre fonti e scritture parziali inutili, registra l'errore e lascia fallire il daily. I test usano soltanto risposte sintetiche. La protezione preesistente ferma anche il client FotMob per il resto del run. La modifica **non** elimina il 401, **non** fa diventare verde il workflow, non modifica il workflow su `main` e non ferma le email in produzione.

## Alternativa verificata

[OpenFootball](https://github.com/openfootball/football.json) dichiara dati CC0, senza chiave, e presenta file per tutte e sette le leghe. La sua documentazione avverte che la conversione automatica giornaliera non garantisce aggiornamenti giornalieri dei dati a monte. Nella copia `openfootball/football.json` esaminata, la directory della stagione 2026/27 risulta aggiornata al commit `e6744429` del 22 settembre. Alla soglia **5 dicembre 2026**, tra le partite con data precedente a tale soglia, quelle con punteggio finale sono:

| File lega | Con punteggio / con data precedente al 5/12 | Ultima data con punteggio |
| --- | ---: | --- |
| Serie A | 50 / 130 | 20/09 |
| Premier | 50 / 130 | 20/09 |
| Bundesliga | 36 / 99 | 20/09 |
| Liga | 69 / 140 | 20/09 |
| Ligue 1 | 45 / 108 | 20/09 |
| Eredivisie | 63 / 127 | 20/09 |
| Primeira Liga | 62 / 108 | 20/09 |

Conteggio descrittivo del contenuto JSON, non prova indipendente che ogni gara senza risultato sia stata giocata: rinvii e dati mancanti non sono distinguibili dal solo file. Gli orari non sono certificati e l'assenza di risultati recenti non permette di aggiornare il modello. La pagina cita anche un robot separato, ma il repository `yorobot/football.json` verificato non conteneva la directory `2026-27`. Non sostituire automaticamente la pipeline con questa fotografia. OpenLigaDB è stata valutata in [143](143_prova_openligadb_bundesliga.md) e [144](144_ricerca_web_e_limiti.md): copertura limitata verificata, fonte senza garanzie e non idonea automaticamente a sostenere previsioni per usi in cui errori possano causare danni.

## Riduzione delle email e ripristino

Disabilitare temporaneamente `daily` è reversibile secondo la [documentazione GitHub](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/disable-and-enable-workflows), ma sospende i trigger di quel workflow, compreso un eventuale recupero automatico. Non è una riparazione e non cancella né aggiorna il sito: serve decisione dell'utente. Non è stato disabilitato. Le impostazioni personali di notifica sono un'altra possibilità, ma potrebbero nascondere guasti di altri workflow.

Il ripristino richiede fonte autorizzata e sostenibile, verifica indipendente di identità, risultati, orari e freschezza per ciascuna lega, controlli sul modello e un run completo con raccolta, verifiche e deploy riusciti. Non saltare i gate per ottenere un run apparentemente verde. Storico e grafica rimangono invariati.
