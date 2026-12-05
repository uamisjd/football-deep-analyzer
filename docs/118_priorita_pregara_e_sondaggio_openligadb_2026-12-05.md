# Priorità pre-gara e sondaggio OpenLigaDB — 5 dicembre 2026

## Esigenza dell'utente

Il sito serve soprattutto a valutare **partite in programma**, trovare informazioni
importanti prima della gara e supportare decisioni personali sulle scommesse. Non esiste
una partita garantita o un metodo che assicuri vincite: le stime descrivono incertezza,
non danno un consiglio finanziario né dimostrano valore di mercato. Non presentare come
«sicura» una gara o come vantaggio accertato una semplice previsione.

## Come usare lo storico

Non eliminare i risultati passati: servono, con dati disponibili prima della gara, a
stimare forma e caratteristiche delle squadre, addestrare e verificare il modello,
confrontare previsioni archiviate e risultati e valutare calibrazione e accuratezza
fuori campione. Distinguere campione recente, stagioni precedenti e possibili lacune;
nessun dato conosciuto solo dopo il calcio d'inizio deve entrare in una previsione
retrospettiva. Testare per lega e periodo e dichiarare intervalli e campioni piccoli.
Lo storico può essere secondario nella navigazione: la priorità del lettore è la scheda
pre-gara. Nessuna cancellazione o modifica al dataset è stata effettuata.

## Ordine di priorità proposto per le schede future

1. Calendario, orario e stato verificati, fonte e momento dell'ultimo aggiornamento;
   sospensioni e rinvii non vanno trattati come gare certe.
2. Forma e confronto casa/trasferta con campione e data, gol/xG quando disponibili,
   classifica e contesto senza deduzioni inventate.
3. Assenti, squalifiche e formazioni: fonte e data, distinguendo ufficiale, probabile e
   non disponibile; niente dati vecchi presentati come notizie attuali.
4. Probabilità del modello solo se prodotte con dati adeguati; spiegare incertezza,
   limiti e cosa manca. Una probabilità alta non equivale a una scommessa conveniente:
   il prezzo effettivo conta, e la stima stessa potrebbe essere errata.
5. Accesso alla valutazione storica del modello e ai dati mancanti; se le fonti sono
   stale, avvisare e non selezionare una partita come affidabile per default.

La decisione vigente è **non pubblicare quote bookmaker** (`docs/03` §4). L'utente ha
chiarito l'uso per scommesse, ma non ha chiesto di cambiare quella decisione: non
introdurre quote, suggerimenti o classifiche di valore senza accordo. Senza quote
attuali e confrontabili, non si può stabilire se una giocata abbia valore atteso positivo.
Anche con esse, una stima teorica non garantisce un profitto. Informare che giocare
comporta rischi e che scegliere di non scommettere è sempre un'opzione.

## Primo sondaggio mirato OpenLigaDB

Il 5/12 intorno alle 22:26 UTC è stato letto l'endpoint pubblico
`getnextmatchbyleagueshortcut` per quattro sigle: è un **singolo campione per lega**,
non un audit completo dei calendari. I risultati non sono stati confrontati con fonti
ufficiali e non autorizzano pubblicazione o integrazione.

- `bl1`: restituisce un incontro con calcio d'inizio 6/12 14:30 UTC e stato non concluso.
- `ERE`: restituisce un incontro con calcio d'inizio 6/12 11:15 UTC e stato non concluso.
  La presenza di Eredivisie nell'elenco non dimostra calendario completo o corretto.
- `pl`: restituisce un incontro con calcio d'inizio 5/12 20:00 UTC ancora non concluso,
  nonostante la prova dopo le 22 UTC. L'endpoint è dunque potenzialmente stale o il suo
  stato non è aggiornato: non è affidabile come prova che la partita sia futura.
- `la1`: la lettura tramite lo strumento web è fallita; causa non accertata.

L'elenco delle leghe letto parzialmente mostra `ERE` per 2026. Non è stato eseguito un
inventario completo dei codici delle sette leghe. Le chiamate sono soltanto occasionali;
l'accesso tramite lo strumento web non consente di impostare il User-Agent identificativo
richiesto dal gestore per un'applicazione. Qualsiasi integrazione o prova automatizzata
dovrà rispettare le [condizioni](https://www.openligadb.de/nutzungsbedingungen),
inclusi User-Agent, cache, cadenze e backoff. Non sono state prelevate né utilizzate le
immagini dei team.

## Prossimo passo

Verificare con una prova locale ripetibile copertura e freschezza **delle gare future**,
preferibilmente su tutte le sette leghe e rispetto a riferimenti indipendenti autorizzati;
particolare attenzione a orari, rinvii e partite dichiarate future quando già iniziate.
L'accesso di rete del sandbox non include direttamente il dominio API: va progettata una
prova rispettosa e verificabile senza confondere i risultati web con una prova in CI.
Prima di integrare qualsiasi fonte, concordare con l'utente gli eventuali compromessi e
non promettere aggiornamenti o informazioni che non siano state dimostrate.
