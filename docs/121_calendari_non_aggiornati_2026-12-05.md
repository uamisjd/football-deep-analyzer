# Avviso sui calendari e fonte senza account — 5 dicembre 2026

## Decisione dell'utente

Continuare senza registrazioni e senza spese. La priorità è avere informazioni
pre-partita affidabili nelle sette leghe, non ripubblicare dati sospetti.

## Avviso più utile sul sito

La data della build e la data dei dati **non coincidono necessariamente**. Prima, una
nuova build offline dei vecchi Parquet risultava recente e l'avviso basato solo sull'età
della pagina rimaneva nascosto. L'avviso aggiuntivo confronta l'ultimo report FotMob di
ciascuna delle sette leghe: se un report è mancante, fallito, senza righe o non
interpretabile, oppure il più vecchio è oltre 24 ore, indica che i calendari vanno
verificati. È visibile anche senza JavaScript quando i dati sono già vecchi alla build;
con JavaScript il controllo continua mentre la pagina resta aperta.

È un segnale prudente, **non certifica che i calendari siano freschi, completi o
corretti**: un report recente può contenere dati da cache o errori non rilevati. Al
contrario, un guasto nei dettagli FotMob può causare un avviso anche quando le fixture
sono state raccolte. L'avviso non sostituisce una fonte valida e non aggiorna nulla.
Non è sul sito pubblico fino a revisione, PR, decisione di merge e deploy riuscito.

Sui Parquet locali, il più vecchio degli ultimi report FotMob delle sette leghe era il
30/11 alle 23:22 UTC; una build del 5/12 mostra quindi l'avviso, anche se appena
costruita. Dodici test mirati controllano date, fallimenti, conflitti e rendering;
i controlli browser richiedono CI con Chromium. Suite completa 1.100 test passati; Ruff e `git diff --check` puliti. Build offline
riuscita; verificatore 338.500 controlli senza problemi, parità 111 schede e 39.423
misure a 375 px senza problemi. Le misure offline non sostituiscono il browser.

## Verifica di una fonte accessibile senza chiave

Il servizio [worldcup26.ir](https://worldcup26.ir/football-api), collegato al progetto
[livescoreFootball](https://github.com/rezarahiminia/livescoreFootball), dichiara API
senza chiave e un archivio aggiornato da un listener separato. Il codice del server e
la disponibilità dell'API **non sono una licenza sui dati upstream**: il
[contratto upstream](https://github.com/rezarahiminia/livescoreFootball/blob/master/UPSTREAM-LIVE-DATA.md)
non identifica la fonte. I diritti di riutilizzo/pubblicazione restano da chiarire.

Sondaggio web singolo del 5/12, finestra 6–12/12, filtri `status=scheduled`, `limit=1`:

| Lega | Esito della risposta |
|---|---|
| Serie A | zero eventi con questi filtri |
| Premier League | `count=10`, un evento restituito per il limite della pagina |
| LaLiga | `count=5`, un evento restituito per il limite della pagina, con ora indicata come TBD nei dettagli |
| Bundesliga | zero eventi con questi filtri |
| Ligue 1 | HTTP 502 nello strumento web; causa non accertata |
| Eredivisie | zero eventi con questi filtri |
| Liga Portugal | zero eventi con questi filtri |

La risposta `coverage` nel contesto filtrato dice zero anche per leghe che restituiscono
un evento: non usarla come misura globale senza chiarirne la semantica. Il servizio
riporta una sincronizzazione recente nei metadati, che non dimostra freschezza di ogni
riga, né la presenza di sette campionati realmente coperti. Non è stata verificata la
correttezza di ogni partita, l'applicabilità dei filtri a tutte le leghe, l'intero
calendario o il riuso lecito. Zero eventi in questa richiesta non dimostra che la lega
sia sempre priva di dati. Nessuna raccolta automatica o dato pubblicato.

## Prossimo passo

La nuova fonte non è un sostituto dimostrato per le sette leghe; proseguire la ricerca
senza account e verificare permessi e affidabilità prima di collegare qualsiasi dato.
Nel frattempo le modifiche sul branch sono protettive: non ripristinano FotMob né
risolvono il blocco delle pubblicazioni.
