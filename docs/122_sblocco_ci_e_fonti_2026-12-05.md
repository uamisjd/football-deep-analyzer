# Diagnosi dei controlli CI e fonte senza account — 5 dicembre 2026

## Stato della pubblicazione

Il sito pubblico è ancora quello del 1° dicembre. I run `daily` su `main` sono
falliti; gli estratti disponibili mostrano HTTP 401 dagli endpoint FotMob per
calendari e classifiche, ma non la causa terminale completa. Non sono stati fatti
merge, deploy, bypass del provider o attivazione di nuove fonti. Il problema della
raccolta è distinto dai problemi dei test offline descritti sotto.

## Guasti individuati nei test del branch

I log e gli artefatti sono normalmente irraggiungibili dal sandbox (EOF). Una
diagnosi temporanea su runner GitHub, in sola lettura e senza scritture su altri
branch, ha permesso di leggere gli esiti:

* Run `47580724663`: `verify_site` segnalava cinque link in Accuratezza verso
  schede non prodotte. I match risultavano finiti nel calendario, ma non tutti
  disponevano della pagina d'archivio quando uscivano dalla finestra delle schede.
  Ora la tabella conserva tutte le righe e i numeri, ma mette un link solo quando
  la scheda è stata realmente generata. Il verificatore continua a controllare
  anche le righe senza link; regressioni mirate per entrambi i casi.
* Run `47578770312`: Chromium ha completato 84 visite e segnalato due overflow
  della home a 375 px, uno per tema. Il contenuto arrivava a 416 px per una lunga
  etichetta di partita «da verificare» con `white-space: nowrap`. La correzione
  permette ai link-tag di andare a capo. Sulla stessa build fallita con il CSS
  corretto, un controllo mirato Chromium sul runner (`47583521497`) misura
  **375 px su viewport 375**, senza elementi fuori schermo. Aggiunto anche un
  caso con nomi lunghi allo smoke test browser.

La suite Python locale ha **1.102 test passati**, Ruff e `pip check` puliti;
questi risultati non implicano che il controllo browser completo o la CI più
recente siano già verdi. I gate completi GitHub sono da attendere. La diagnosi
browser mirata usa una build precedente, non verifica tutte le pagine e i temi.

## Football Charts: utile per studio, non adottata per il sito pubblico

[Documentazione API](https://www.football-charts.com/developers) dichiara 25
richieste al giorno per IP senza chiave, dati aggiornati giornalmente e calendari
solo alcuni giorni avanti. Un sondaggio dell'endpoint Premier restituiva 13 gare
in programma; non è una verifica delle sette leghe né di precisione o completezza.

I [termini](https://www.football-charts.com/terms) distinguono progetti privati e
analisi personali da app o siti usati da altre persone, per i quali richiedono il
piano Commercial anche se gratuiti; vietano inoltre la ridistribuzione delle
risposte o estratti sostanziali. L'utente precisa che CalcioMetro è usato solo da lui, a livello personale; il repository
GitHub è però tecnicamente pubblico e il progetto committa dati: non assumere che la
redistribuzione di dati nel repository sia permessa nel piano gratuito.
Nessun dato importato, nessun account o spesa. La disponibilità senza chiave non
risolve il problema dei diritti.

## Prossimo passo

Verificare l'esito dei controlli completi sul branch e continuare a cercare una
fonte aggiornata, autorizzata, senza account e sufficientemente completa per tutte
le sette leghe. I test del sito non sostituiscono una raccolta valida; solo un run
giornaliero e un deploy end-to-end riusciti possono confermare il ripristino.
