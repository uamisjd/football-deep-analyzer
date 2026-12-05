# Audit OpenFootball reale — 5 dicembre 2026

## Scopo

Valutare se un'alternativa gratuita e senza chiave possa ripristinare il calendario e i
risultati dei sette campionati. Non si è modificata la raccolta del sito, non si sono
scritti dati negli archivi di produzione e non è stata attivata alcuna fonte. Questa è
una misura di freschezza, **non** un controllo completo delle identità o dell'esattezza
sportiva delle partite.

## Fonte e acquisizione

Il repository [openfootball/football.json](https://github.com/openfootball/football.json)
è identificato da GitHub come CC0-1.0 e descrive i dataset come pubblico dominio. Il
[README](https://github.com/openfootball/football.json#frequently-asked-questions--answers)
precisa però che il JSON viene rigenerato giornalmente da sorgenti Football.TXT, che non
sono necessariamente aggiornate ogni giorno. La licenza non è una garanzia di qualità,
attualità o copertura di ogni informazione e non sostituisce una valutazione legale.

Il 5/12 sono stati letti una volta, tramite API GitHub, i sette file JSON di `2026-27`
e, per controllo, i sorgenti TXT di Italia e Inghilterra. Nessuna chiave sportiva,
servizio a pagamento, polling continuo o superamento intenzionale dei limiti; i file
sono in `data/cache/openfootball-audit/`, ignorata da Git. Per il repository JSON il
commit `e0819dc1af0f2e38c95e7c402529725d16316b71` è datato 3/12; **questo non
significa che i singoli risultati siano freschi**. Il file JSON Italia risulta modificato
per l'ultima volta nel commit `e6744429ee395bc86f247348c6184bb08d4eb361` del 22/09;
il TXT Italia nel commit `48954d163c312aa705efacb64f771267031fe6eb` del 21/09.

## Risultati

Data di riferimento 5/12. Il conteggio considera solo punteggi completi espliciti in
`score.ft`: **22 righe** con `score` in forma lista sono segnalate separatamente e
non interpretate; anche la più recente di queste è del 20/09. L'archivio del progetto
è un'altra fotografia, non una fonte di verità indipendente verificata: data dei suoi
finali in UTC. Nessun confronto uno-a-uno di partite, variazioni di calendario o orari.

| Lega | Gare JSON | Finali `score.ft` | Ultimo finale JSON | Finali archivio | Ultimo finale archivio UTC |
|---|---:|---:|---|---:|---|
| Serie A | 380 | 50 | 20/09 | 130 | 30/11 |
| Premier League | 380 | 45 | 20/09 | 120 | 29/11 |
| LaLiga | 380 | 64 | 20/09 | 139 | 30/11 |
| Bundesliga | 306 | 33 | 20/09 | 99 | 29/11 |
| Ligue 1 | 306 | 41 | 20/09 | 108 | 29/11 |
| Eredivisie | 306 | 62 | 20/09 | 126 | 29/11 |
| Liga Portugal | 306 | 58 | 20/09 | 107 | 30/11 |

**Verdetto:** pur offrendo file per tutte e sette le leghe, questo snapshot JSON non è
idoneo a ripristinare oggi i risultati aggiornati. Il controllo dei TXT di Italia e
Inghilterra non ha mostrato un recupero aggiornato; le altre sorgenti TXT non sono state
verificate in questa prova. Non si può inferire da questi file che i calendari futuri
siano corretti o che la fonte non potrà migliorare in seguito.

## Strumento e verifiche

`scripts/audit_openfootball.py` legge soltanto file locali, conta finali espliciti,
formati non supportati e date future, e confronta la data più recente con quella dei
Parquet locali. Richiede una data di riferimento esplicita; un file mancante o un payload
senza lista `matches` causa errore invece di una falsa copertura zero. Esempio:

```bash
python -m scripts.audit_openfootball --input-dir data/cache/openfootball-audit \
  --data data/processed --as-of 2026-12-05
```

Cinque test specifici, suite completa **1.078 test passati**, Ruff e `pip check` puliti.
Non sono stati rieseguiti browser, build e gate del sito, perché questo audit non cambia
la generazione o la pubblicazione delle pagine. Non è stato verificato il live.

## Prossimo passo

Proseguire con una prova limitata e autorizzata di una fonte che dichiari copertura delle
sette leghe, rispettando quote e condizioni. Il piano gratuito football-data.org resta
candidato per calendari, risultati ritardati e classifiche, **non** sostituisce i dati
approfonditi; accesso reale e qualità non ancora verificati (`docs/114` e `docs/115`).
Registrazione e accettazione dei termini spettano all'utente. Nessuna credenziale va
condivisa in chat; nessuna fonte verrà collegata o dato pubblicato prima della decisione.
