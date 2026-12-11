# OpenLigaDB: primo confronto indipendente, senza importazione

## Obiettivo e limiti

Trovare un sostituto sostenibile senza account e senza costi, partendo da un confronto circoscritto; **non è una fonte attivata**. OpenLigaDB è una banca dati comunitaria, non una fonte ufficiale, e il proprio gestore non garantisce completezza, correttezza o aggiornamento. I dati sono sotto [ODbL 1.0](https://www.openligadb.de/lizenz): la visualizzazione pubblica richiede attribuzione, mentre una banca dati modificata pubblicata richiede analisi e rispetto delle condizioni di condivisione. Non usare loghi o immagini delle squadre senza diritti separati. Le [condizioni API](https://www.openligadb.de/nutzungsbedingungen) chiedono fra l'altro richieste parsimoniose, cache, `getlastchangedate` e backoff; il catalogo non dimostra che ogni lega sia aggiornata.

## Campione Bundesliga

**Precisazione successiva:** questo confronto è retrospettivo; il tempo passato allo script per la prova non è una data di acquisizione verificata. Non prova quali dati fossero disponibili in passato. Vedi [docs/136](136_openligadb_premier_e_cronologia.md).

Dalla risposta [OpenLigaDB, giornata 12](https://api.openligadb.de/getmatchdata/bl1/2026/12), quattro finali sono stati trascritti manualmente in memoria e confrontati con il [resoconto DPA pubblicato da Süddeutsche Zeitung](https://www.sueddeutsche.de/sport/fussball-bundesliga-bayern-verfolger-patzen-leipzig-verliert-freiburg-remis-dpa.urn-newsml-dpa-com-20090101-261205-930-102048). Per Freiburg–Hoffenheim e Bayern–Paderborn abbiamo anche consultato rispettivamente [Bundesliga](https://www.bundesliga.com/en/bundesliga/news/sport-club-freiburg-hoffenheim-match-report-highlights-matchday-12-40297) e [FC Bayern](https://fcbayern.com/en/news/matchreports/2026/12/match-report-bundesliga-fc-bayern-v-sc-paderborn-041226).

| Gara | Finale OpenLigaDB e riferimento |
|---|---|
| Freiburg–Hoffenheim | 1–1 |
| Bayern München–Paderborn | 1–0 |
| RB Leipzig–Mainz | 1–3 |
| Leverkusen–Mönchengladbach | 3–1 |

Il confronto in memoria, con una mappatura squadra esplicita preparata manualmente per questo solo campione, ha contato **4 coppie candidate e 4 risultati concordanti**. Gli orari non sono stati confrontati con i resoconti. Le quattro partite risultano tuttora `scheduled` nel Parquet locale e l'orario archiviato coincide con quello OpenLigaDB; è una fotografia, non significa che il Parquet sia stato aggiornato o che i nomi costituiscano ID cross-provider verificati. Il campione non dimostra completezza, affidabilità continua, copertura di altre giornate/leghe né idoneità alle previsioni. Nessuna risposta grezza viene conservata nel repository.

Un secondo esame della [giornata 13 Bundesliga](https://api.openligadb.de/getmatchdata/bl1/2026/13) ha trovato le nove coppie anche nella [pagina ufficiale della Bundesliga](https://www.bundesliga.com/en/bundesliga/matchday/2026-2027/13); non si è interpretato il fuso mostrato dalla pagina ufficiale né certificata l'esattezza dei nove orari. La [giornata 16 Eredivisie](https://api.openligadb.de/getmatchdata/ERE/2026/16) contiene un incontro spostato fuori dal fine settimana: un numero di giornata non è una finestra temporale completa. Nessuna fonte è stata dichiarata migliore per questo solo confronto.

## Strumento

`scripts/audit_openligadb_offline.py` accetta un JSON **già disponibile** e un istante esplicito con fuso, non fa richieste né scrive archivi. Convalida lega, stagione, ID, squadre, date UTC, duplicati e seleziona solo il risultato del tipo `After90Minutes`/tipo 2, mai il primo tempo. `matchIsFinished=false` resta **non conclusa e non verificata**, non viene promossa a gara programmata. Il confronto opzionale in memoria richiede mappatura esplicita e univoca degli ID verso una seconda fonte e distingue accordi, differenze, dati assenti e orari non confrontati. Non collega le squadre per nomi simili, non aggiorna il modello e non autorizza pubblicazioni.

I test usano dati sintetici. I quattro riscontri reali qui sopra sono stati trascritti e confrontati in memoria a parte: non dimostrano l'automazione della raccolta o del confronto con la fonte esterna. Prossimo passo: verificare selettivamente copertura e attualità per ciascuna lega e progettare una raccolta centrale rispettosa dei limiti; qualsiasi ingresso nello storico o pubblicazione richiede verifiche e diritti appropriati.
