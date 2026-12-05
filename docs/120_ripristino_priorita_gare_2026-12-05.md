# Ripristino: priorità alle gare in programma — 5 dicembre 2026

## Cosa è stato fatto

Il daily ora richiede un report con almeno una fixture per **ogni** campionato
selezionato: campionati mancanti, report vuoti e coppe non possono essere mascherati
da una lega riuscita. Casi testati: report assente, vuoto, duplicato con un fallimento
e tutti i campionati riusciti. È un controllo minimo: **una riga non dimostra freschezza,
completezza, correttezza o dettagli delle singole partite**. Può fermare l'intero daily
anche quando solo una lega ha problemi: è una scelta prudente, non un ripristino della
fonte. L'archivio può già essere stato scritto nella fase di raccolta locale; il blocco
avviene prima di calcolo/build e del commit/deploy nel workflow.

## Fonte candidata nuova: Sporting Events

[Sporting Events](https://sporting-events.org/data/) propone CSV/JSON gratuiti senza
account, dichiarando riuso con attribuzione. La lista consultata il 5/12 ha dataset per
le cinque grandi leghe; non è stata stabilita una copertura delle altre due. La licenza
presentata dal sito richiede collegamento alla fonte; provenienza e diritti delle fonti
a monte vanno comunque verificati.

La [pagina Serie A](https://sporting-events.org/data/serie-a/) indica ultimo aggiornamento
17 novembre e mostra dieci incontri del 6 dicembre tutti alle 20:00 UTC; il
[JSON](https://sporting-events.org/data/serie-a.json), generato il 5 dicembre, ripete
quel valore. Per Genoa–Torino un [riferimento giornalistico indipendente](https://www.calciomercato.com/notizie/genoa-torino-dove-vederla-in-tv-e-streaming-canale-orario-formazioni/bltee034a7ddbc8a541)
riporta 12:30 italiane, ossia 11:30 UTC, come anche l'archivio locale. La data di
rigenerazione non è una prova che le singole righe siano aggiornate. La causa degli
orari ripetuti non è verificata; non assumere siano confermati. Non si è integrata la
fonte e non si sono raccolte automaticamente o pubblicate le sue partite.

La [pagina ufficiale Bundesliga](https://www.bundesliga.com/en/bundesliga/matchday/2026-2027/12/fc-schalke-04-vs-borussia-dortmund)
conferma **il giorno 6 dicembre** per Schalke–Dortmund: rafforza il riscontro della
discrepanza OpenFootball segnalata in `docs/119`. L'orario visualizzato dal sito
ufficiale può dipendere dal fuso della pagina; non assumere senza verifica che sia UTC.

## Fonte già nel progetto: ESPN

Il progetto usa già scoreboard/classifiche ESPN tramite endpoint non ufficiali, ma il
calendario principale e i dettagli delle gare nel daily dipendono da FotMob: la presenza
del client ESPN non significa che possa sostituirlo automaticamente. I
[termini Disney statunitensi](https://disneytermsofuse.com/english/) vietano in generale
estrazione automatizzata e pubblicazione salvo autorizzazioni; il [supporto ESPN](https://support.espn.com/hc/en-us/articles/360035445091-Terms-of-Use)
rimanda ai termini Disney. La loro applicabilità esatta agli endpoint e alla situazione
italiana non è stata accertata: è un **rischio da chiarire**, non un giudizio legale e
non autorizza ad ampliare l'uso di ESPN come scorciatoia. Nessuna nuova chiamata ESPN
è stata fatta in questa verifica. Non si è disattivato il codice già esistente, per non
cambiare silenziosamente la copertura del sito; bisogna decidere come procedere.

## PR squadra e stato della pubblicazione

[PR #130](https://github.com/uamisjd/football-deep-analyzer/pull/130) è ancora aperta e
GitHub la segnala unibile; propone pagine squadra e altre migliorie, non il ripristino
delle fonti. I test nel suo testo sono storici, non prova che funzioni sullo stato attuale.
Non è inclusa nel branch corrente, né è stata modificata o fusa. L'ultimo daily su main
osservato è il [#535](https://github.com/uamisjd/football-deep-analyzer/actions/runs/47573948279):
fallito nella fase daily, deploy saltato, 401 FotMob nella diagnostica; il sito pubblico
resta fermo. I test GitHub del branch erano in corso alla verifica.

## Prossimo passo

Il blocco non è ancora concluso: occorrono una fonte autorizzata e attuale per i
calendari delle sette leghe e una strategia per dettagli e identificativi, oltre a
verifica delle condizioni ESPN già usate. I risultati storici delle alternative non
ripristinano automaticamente l'aggiornamento. Non fare deploy, né fondere PR, senza
accordo e verifica completa. Se nessuna fonte senza account è adeguata, chiedere
all'utente se rivalutare un account gratuito oppure accettare un sito limitato ma
trasparente, senza spacciarlo per aggiornato.
