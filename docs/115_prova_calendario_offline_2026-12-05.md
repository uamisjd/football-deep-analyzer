# Prova offline: calendario alternativo — 5 dicembre 2026

## Scopo e limiti

Il sito serve a studiare le partite con analisi profonde e comparabili su sette leghe,
non soltanto a mostrare risultati. Un calendario alternativo potrebbe ripristinare parte
del servizio, ma non sostituisce automaticamente xG, formazioni, assenze, dati giocatore
o altre informazioni oggi dipendenti da FotMob. Uso personale, costo zero, rispetto di
limiti e diritti; decisioni importanti concordate con l'utente.

Questa prova prepara **solo** un confronto locale con il formato documentato dell'API
football-data.org v4. Nessuna richiesta di rete, chiave, nuovo servizio, pubblicazione,
modifica ai Parquet o decisione definitiva sulle fonti. Nessun dato reale del provider
è stato scaricato: i campioni sono sintetici e non dimostrano copertura, freschezza o
permessi. Il formato e i termini devono essere verificati prima dell'uso reale.

## Cosa fa

`scripts/audit_calendario_alternativo.py` legge un JSON locale con lista `matches` e le
fixture di un archivio locale. Distingue esplicitamente i codici delle sette competizioni
v4 da quelli di football-data.co.uk; separa ID della fonte alternativa e ID esistenti;
considera un possibile abbinamento solo con **lega, data/ora UTC, casa e trasferta**
coerenti, usando gli alias preesistenti. I risultati sono **candidati**, non identità
accertate. Una collisione di ID o chiavi è segnalata e non produce un candidato; le
partite rinviate o con nomi/orari diversi richiedono revisione, non matching approssimato.

Ignora punteggi non finali o incompleti, non trasforma dati mancanti in zeri e mantiene
`unknown` per stati sconosciuti. Rifiuta timestamp senza fuso e righe malformate; il
confronto non scrive alcun file. Non valida le autorizzazioni o la corrispondenza delle
squadre, e non è collegato a `collect`, `daily`, modelli, pagine o deploy.

Esecuzione eventuale, solo su un file locale ottenuto nel rispetto dei termini:

```bash
python -m scripts.audit_calendario_alternativo --input percorso/locale.json --data data/processed
```

Il comando stampa solo conteggi; il JSON sorgente non deve entrare in Git senza un
controllo dei diritti. Non contiene alcuna logica di raccolta remota o uso di credenziali.

## Prove

- 13 test offline: codici 7/7, punteggi assenti/non validi, fusi orari, ordine casa/ospite,
  collisioni della fonte e dell'archivio, assenza di scritture e righe malformate.
- Prova su 2.364 righe **sintetiche costruite dalle stesse 2.364 fixture versionate**:
  2.364 candidate, 0 scarti. È una prova di funzionamento interno, **non** una misura
  di corrispondenza tra provider, che richiede dati indipendenti reali e autorizzati.
- Suite completa 1.073 test passati, Ruff e `pip check` puliti. I gate della build e il
  browser non sono stati rieseguiti perché questa prova non cambia il generatore sito;
  l'ultimo test browser resta non eseguito (`docs/114`).

## Prossimo passo

Prima di collegare una fonte a produzione servono scelta condivisa sui compromessi,
conferma delle condizioni d'uso e una prova limitata e autorizzata sulla copertura reale,
su orari/alias/ID e limiti delle richieste. Definire inoltre come conservare l'archivio
senza spacciare dettagli FotMob vecchi per dati attuali e come rappresentare le parti che
la fonte sostitutiva non copre. Nessun dato o previsione viene aggiornato da questa prova.
