# Verifica circoscritta della Premier e tutela della cronologia

## Dati letti e confronto

La data indicata dalla sessione è il 5 dicembre 2026; l'orologio del sistema di esecuzione indica invece l'11 dicembre e le risposte di alcune fonti contengono aggiornamenti successivi al 5. La cronologia di queste osservazioni non è quindi certificata. I confronti che seguono sono retrospettivi, non prova della disponibilità dei dati al 5 dicembre.

Il catalogo OpenLigaDB include almeno due voci chiamate Premier League con sigle diverse (`pl` e `pl1`) e una voce Eredivisie (`ERE`) per la stagione 2026: non scegliere una lega solo perché il nome assomiglia. Per `pl`, la [giornata 14](https://api.openligadb.de/getmatchdata/pl/2026/14) contiene, fra gli altri, Chelsea–Liverpool 3–0 e Bournemouth–Hull City 0–2. I due risultati coincidono rispettivamente con [Reuters](https://www.reuters.com/sports/soccer/chelsea-outclass-liverpool-3-0-lift-gloom-2026-12-05/) e [Sky Sport](https://www.skysports.com/football/bournemouth-vs-hull-city/report/559575). Sono due confronti manuali, non la copertura della giornata o della lega. La risposta elenca anche dati di soggetti terzi, inclusi stemmi e immagini inline, che non sono stati importati.

### Attenzione all'orario locale

Per Bournemouth–Hull il campo `matchDateTime` della risposta riporta 16:00 e `timeZoneID` riporta `GMT Standard Time`, mentre `matchDateTimeUTC` riporta 15:00 UTC. Sky indica 15:00 ora del Regno Unito. Per questo esempio il campo UTC concorda con il riferimento, mentre interpretare l'altro valore come orario britannico porterebbe a un'ora sbagliata. Non si può generalizzare dal campione: lo strumento offline usa esclusivamente il campo UTC esplicito, ma un timestamp numerico non dimostra che l'orario sia ufficiale o definitivamente fissato.

## Non retrodatare le fotografie

Per le due gare, `lastUpdateDateTime` della risposta indica una data successiva al 5 dicembre. Il campo non ha un fuso esplicito e non dimostra quando il risultato sia apparso per la prima volta. **Non possiamo usare la risposta attuale come prova di ciò che era disponibile il 5 dicembre** o per un backtest che presume di conoscere solo i dati di allora.

Questa precisazione vale anche per il campione Bundesliga in [docs/135](135_verifica_openligadb_campione.md): il controllo a quattro partite era retrospettivo e il tempo passato all'esempio serviva solo a verificare la distanza dal calcio d'inizio; **non era la data effettiva e verificata di acquisizione della risposta**. Non era un backtest prospettico, non ha prodotto previsioni e non ha scritto lo storico. Per riprodurre valutazioni temporali occorrono vere osservazioni datate e conservate con provenienza e permessi adeguati.

L'audit offline tratta ora `--al` come istante reale della lettura dichiarato, non come un modo per retrodatare una risposta. Un `--prima-di` facoltativo rifiuta un'osservazione dichiarata dopo il cutoff; l'ultimo aggiornamento del provider, se presente, blocca anche una data incompatibile con la lettura dichiarata, considerando per un orario privo di fuso un margine massimo prudente di 14 ore. Quando il campo manca o il suo fuso è ignoto, il controllo **non certifica** la data della fotografia né la veridicità della data dichiarata dal chiamante. In particolare, sul campione Chelsea la lettura dichiarata al 5 dicembre viene ora rifiutata perché il campo fonte riporta il 9 dicembre. I file locali superiori a 10 MB vengono rifiutati prima del caricamento.

Nessun dato è stato collegato al sito, nessuna raccolta automatica attivata, nessun dato della fonte salvato nel repository. La disponibilità e attualità delle altre cinque leghe non sono state accertate; i risultati o la presenza in catalogo non certificano la completezza.
