# Perché si è fermato FotMob

## Riscontro nel progetto

L'ultimo daily riuscito prima del guasto osservato è il [run 46622922810](https://github.com/uamisjd/football-deep-analyzer/actions/runs/46622922810), partito il 1° dicembre alle 10:04 UTC; anche il deploy è riuscito. Il [run 46760147736](https://github.com/uamisjd/football-deep-analyzer/actions/runs/46760147736), partito il 1° dicembre alle 22:28 UTC, è fallito nella raccolta e non ha pubblicato. La [issue #159](https://github.com/uamisjd/football-deep-analyzer/issues/159) riporta `HTTP 401` per gli endpoint FotMob `fixtures` e `leagues`.

Il [confronto GitHub fra i due commit](https://github.com/uamisjd/football-deep-analyzer/compare/7d7bb79b64daaee0d637a94b473a9532e7da0827...073774b9b96c1cb65adec654820a2520d0a8a898) mostra un solo commit intermedio, che modifica `data/processed/prospettico.parquet`: **nessuna modifica al codice del client o della raccolta** fra quei due run. Questo non esclude una differenza ambientale o di cache fra i run.

## Riscontro esterno e limite della diagnosi

Un [altro progetto pubblico, issue #2514](https://github.com/sergeykuznetsov1995/data-platform-football/issues/2514), il 2 dicembre segnala `HTTP 401` sugli stessi percorsi `/api/data/*` e riporta l'header di risposta `x-mas-rejected: missing`, attribuendolo a un nuovo controllo di firma. È un **resoconto di terzi**, non una risposta ricevuta dal nostro run. Il nostro client usa gli endpoint non documentati e non invia quel campo; l'allerta storica conserva il codice 401 ma non gli header. La spiegazione è quindi **fortemente plausibile, non provata per il nostro specifico 401**. Un [altro progetto](https://github.com/Tatanelprr/pronos-ligue1/issues/9) ha segnalato un 401 FotMob il 3 dicembre, senza determinarne la causa.

Il client sul branch ora include nel messaggio di errore solo il marcatore esatto `x-mas-rejected: missing`, quando presente su una risposta FotMob 401. Non copia altri header o il corpo della risposta; si ferma comunque al primo 401/403/429 e non aggiunge richieste, firme o ritentativi. I test usano risposte sintetiche: **il marcatore non è stato osservato nel nostro ambiente**. La modifica è diagnostica, non ripristina l'accesso e non è stata distribuita sul sito pubblico.

## Verifica delle indicazioni della fonte

Il [robots.txt pubblicato da FotMob](https://www.fotmob.com/robots.txt) contiene `User-agent: *` e `Disallow: /api/*`, con eccezioni specifiche per alcuni crawler nominati. Il nostro client non è uno di questi e usa proprio `/api/data/*`. Il file è un'indicazione per i crawler, non dimostra da solo quali siano i diritti legali né la causa tecnica del 401; **non indica un'eccezione per uso personale**. La [FAQ FotMob](https://www.fotmob.com/faq) offre un contatto di assistenza ma non documenta una API pubblica per l'uso automatico del progetto. Non è stato verificato un permesso specifico né un canale ufficiale gratuito per tale accesso.

La issue esterna descrive una soluzione basata sulla riproduzione della firma web e dichiara un recupero per il proprio progetto. Questo non dimostra che il nostro 401 dipenda dallo stesso dettaglio, né che la soluzione sia autorizzata o stabile per questo sito. Non è stata implementata o provata qui.

Non è stata contattata FotMob e non è stata aggirata la protezione. Serve chiarire direttamente con FotMob se sia disponibile un accesso automatico autorizzato per questo uso, le sue eventuali condizioni e limiti, oppure usare una fonte alternativa sostenibile. Il ripristino dei soli test o della generazione HTML non dimostrerebbe che i dati siano tornati correnti. Nessuna modifica allo storico o deploy è stata effettuata.
