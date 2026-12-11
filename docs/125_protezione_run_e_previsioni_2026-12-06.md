# Protezione del run e delle previsioni — 6 dicembre 2026

Modifiche sul branch, non ancora pubblicate.

## FotMob: fermarsi quando blocca

Il client FotMob sospende ulteriori richieste **e letture dalla sua cache** nel run corrente al primo HTTP 401, 403 o 429; non ritenta il blocco, e un nuovo client/run può provare di nuovo. Gli errori 404, 5xx e di rete non attivano questa sospensione: rimangono le politiche esistenti di gestione/retry. Gli altri client non sono interessati. La raccolta interrompe le fasi successive non appena termina la fase in corso, segnala il blocco e `collect` esce con errore anche se tutti i calendari fossero già arrivati da cache. Alcune attività di altre fonti possono ancora concludersi all'interno della fase corrente. Nessuna sospensione persiste fra run, perché lo stato dei run falliti non è affidabilmente conservato. Questo non aggira i limiti o l'autorizzazione della fonte e non risolve il 401.

## Gate delle previsioni nel daily

Dopo `predict`, il daily normale controlla le gare programmate nei prossimi 30 giorni di tutte le leghe presenti nella build: la previsione più recente deve esistere, essere stata fatta nelle ultime 24 ore e prima della gara, riferirsi alla stessa lega, squadre e ora, ed avere probabilità 1X2 finite nell'intervallo [0,1] con somma 1. Una data gara non verificabile o ID programmati duplicati bloccano; una stagione senza gare programmate non viene automaticamente considerata fallita. Un errore generale in `predict` blocca e gli errori per lega che `predict` isola sono intercettati se lasciano previsioni assenti o vecchie nella finestra. **Aggiornamento successivo:** `--skip-predict` non esclude più il gate, perché il workflow manuale poteva altrimenti pubblicare vecchie previsioni. Salta soltanto il calcolo; il controllo resta obbligatorio per tutte le leghe della build. Vedi [docs/138](138_guardia_automazione.md).

Questo gate **non** dimostra che la fonte sia aggiornata o completa, che nessuna gara sia stata omessa, che il modello sia accurato, che dati di dettagli/simulazioni/backtest siano freschi, o che un file storico non vuoto sia completo. Un calendario falso ma plausibile o una previsione ricalcolata su storico vecchio potrebbero superarlo: restano problemi aperti. Il gate può anche fermare la pubblicazione su orari non determinati o un guasto temporaneo. Per una verifica empirica in sola lettura, applicato ai Parquet locali il 6 dicembre ha segnalato 221 previsioni non fresche; non aggiorna quei dati. La soglia 24 ore è un limite operativo, non una garanzia statistica.

## Verifiche e stato

Suite locale: 1.156 test passati, Ruff e `pip check` puliti. Test mirati coprono blocco e cache, errori diversi, interruzione dopo l'ultima lega, previsioni assenti/vecchie/incoerenti e fine stagione. Nessuna fonte nuova integrata e nessun deploy: il sito non è dichiarato ripristinato. I run di produzione precedenti erano falliti per FotMob. Serve una fonte corrente autorizzata e verificabile per ripristinarlo davvero; SportScore e altre alternative mantengono i limiti descritti nei documenti 123 e 124.
