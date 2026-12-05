# Fonti alternative e ripresa delle verifiche — 5 dicembre 2026

## Diagnosi del gate [23]

Per la scheda 5868158 (`Rayo Vallecano–Levante`, kickoff 15:15 UTC), la generazione
precedente alla soglia delle 18:15 UTC escludeva gli indisponibili della partita; il
verificatore, eseguito dopo quella soglia, selezionava la gara successiva. Ricalcolo sui
Parquet: alle 18:00 i primi tre delle due squadre non erano marcati indisponibili;
alle 18:16 entravano Sergio Camello e Iván Romero, entrambi indisponibili per 5868158.
Questo spiega i due errori rilevati il 5/12. Non è un confronto con dati live.

La build ora passa il proprio istante alla selezione degli indisponibili per contributo,
voto e jolly e lo pubblica nel tag `time`; il gate [23] usa quell'istante. Il fallback
per vecchie pagine senza timestamp mantiene il comportamento precedente. Un test copre
il passaggio della soglia. Per il blocco prolungato di un sito statico, un avviso
client-side compare dopo 24 ore dalla generazione (non misura l'età delle fonti); senza
JavaScript la data è sempre ricordata. Le pagine già pubblicate non ne beneficeranno
finché non sarà possibile effettuare un deploy valido.

## Ricerca delle alternative (fonti consultate il 5 dicembre 2026)

Questi confronti sono preliminari: nessuna API è stata interrogata con una chiave e non
è dimostrata la disponibilità reale di ogni campo per ogni partita, né la compatibilità
con l'archivio attuale. Prezzi e condizioni possono cambiare. Non è consulenza legale.

| Opzione | Informazioni confermate dalla fonte | Limiti e verifiche prima di scegliere |
| --- | --- | --- |
| [football-data.org](https://www.football-data.org/coverage) | La pagina del provider include tutte le sette leghe del progetto e la Champions nel piano gratuito; [€0, 10 chiamate/minuto, calendari/classifiche e risultati ritardati](https://www.football-data.org/pricing). | Non equivale ai dettagli FotMob: formazioni e altri dati approfonditi compaiono nei piani a pagamento. Registrazione necessaria; il [testo dei termini](https://www.football-data.org/client/register), riportato dalla ricerca, richiede attribuzione e limita l'uso dopo cancellazione; chiarire diritti e pubblicazione dei dati nel repository con il provider. Il ritardo esatto e la qualità vanno misurati. |
| [API-Football](https://www.api-football.com/pricing) | Il provider pubblicizza un piano gratuito di 100 richieste/giorno con accesso agli endpoint, incluse partite, live, infortuni e formazioni; le stagioni disponibili nel piano gratuito sono limitate. | La presenza di un endpoint non garantisce copertura effettiva nei sette campionati. Il quota budget è stretto per il dettaglio di molte partite. I [termini](https://www.api-football.com/terms) precisano che il provider non concede licenze per la pubblicazione e che eventuali permessi competono all'utente; vietano la rivendita diretta. Verificare compatibilità con pubblicazione pubblica e Git prima di procedere. |
| [OpenLigaDB](https://www.openligadb.de/) | Fonte comunitaria gratuita; la [licenza ODbL](https://www.openligadb.de/lizenz) richiede attribuzione, con obblighi di condivisione per database derivati pubblicati. La licenza non copre stemmi e loghi. | Completamento e tempestività dipendono dalla comunità e variano per lega; non è stato dimostrato che copra tutti i sette campionati né le statistiche avanzate. L'integrazione richiederebbe anche esaminare i termini di accesso e gli obblighi ODbL applicabili alla struttura concreta del progetto. |

**Raccomandazione preliminare:** se il vincolo rimane costo zero e sono accettabili
risultati ritardati e meno dettagli, valutare per primi calendario/classifiche di
football-data.org, con una prova limitata e verifiche dei termini. Se invece la priorità
è mantenere dettagli e risultati prossimi al live, studiare il budget e i diritti di
API-Football prima di assumerlo come sostituto. Nessuna fonte è stata scelta o attivata.
Gli ID di partite, squadre e giocatori differiscono tra provider: una migrazione richiede
mappatura verificata, provenienza per dato, gestione di ambiguità e vecchi ID; non è
sicuro sovrascrivere i Parquet FotMob o presentare i dati vecchi come nuovi.

## Azioni prima del rilascio

- Test completo, build offline nuova, gate e browser; documentare i risultati reali.
- Decidere con il proprietario requisiti di costo, ritardo, profondità e uso previsto.
- Solo dopo: prototipo su una fonte scelta, con identità e provenienza esplicite, prova
  di copertura e autorizzazioni, senza chiavi in Git o in chat.

## Esito dei controlli sul ramo

- Build offline sui dati versionati: 762 schede, 2.364 fixture, 7.970 giocatori
  riportati dal builder. `verify_site`: **338.500 controlli**, zero problemi; parità:
  111 schede senza differenze; resa a 375 px: 39.423 misure, zero problemi.
- Il primo passaggio del verificatore ha individuato altri tre falsi allarmi sui voti
  [43], per la stessa dipendenza dall'orologio: anche questo controllo ora usa l'istante
  della pagina. Ripetuto l'intero verificatore con esito sopra riportato.
- Suite Python: 1.059 test passati; dopo l'ultima modifica al solo verificatore,
  ripetuti 105 test mirati con successo. Ruff, `pip check` e `git diff --check` puliti.
- Il test Chromium non è stato eseguito: il binario scaricato per la prova non parte in
  questo ambiente, privo delle librerie NSS/NSPR (`libnss3.so`, `libnspr4.so`).
  Il nuovo test browser dell'avviso a 23/25 ore è aggiunto ma **non verificato** qui.
  Non assumere superati browser, axe o accessibilità: eseguirli in CI con le dipendenze
  di sistema. La build usa dati vecchi e non dimostra il ripristino di FotMob o del sito.
