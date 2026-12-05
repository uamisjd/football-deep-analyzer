# Fonti senza registrazione — indagine del 5 dicembre 2026

## Mandato e perimetro

Ricerca di fonti gratuite senza registrazione, senza attivare raccolte automatiche,
modificare l'archivio o pubblicare dati. Il sito è personale e non commerciale, ma
**un sito pubblicamente accessibile non è necessariamente equivalente a uso privato**.
Condizioni e diritti vanno valutati prima della pubblicazione; le informazioni seguenti
non costituiscono consulenza legale. Non sono stati confrontati i risultati partita per
partita e non è stata verificata la qualità delle statistiche approfondite.

## OpenLigaDB

La [licenza ufficiale](https://www.openligadb.de/lizenz) attribuisce ai dati ODbL 1.0,
richiede indicazione della fonte per uso pubblico e, secondo la spiegazione del gestore,
la condivisione alle stesse condizioni della banca dati modificata pubblicata. I loghi e
immagini di terzi non sono coperti. Qualità, completezza e aggiornamento non sono
garantiti; non ci sono snapshot storici pubblici.

Le [condizioni dell'API](https://www.openligadb.de/nutzungsbedingungen) dichiarano
accesso gratuito e senza registrazione, chiedendo richieste centrali e parsimoniose,
cache, backoff, jitter, `getlastchangedate` e User-Agent riconoscibile. La
[documentazione API](https://api.openligadb.de/index.html) indica 60 richieste al minuto
per IP: un tetto, non un obiettivo di frequenza. Dati comunitari: non presumere che una
lega elencata sia aggiornata. Una [verifica indipendente del 3 novembre](https://footballapis.com/p/openligadb/)
riporta risultati e date recenti in Bundesliga, Premier e LaLiga ma anche giornate
mancanti; non conferma Serie A, Ligue 1 o Primeira Liga. Non è una nostra misurazione
attuale né un inventario completo: altre leghe possono essere presenti ma non verificate.
La risposta odierna dell'elenco leghe è molto lunga e non è stata analizzata interamente.
**Candidata parziale, non sostituzione dimostrata per sette leghe.**

## open-matchday e condizioni delle fonti

Il [repository](https://github.com/L1nu-X/open-matchday) elenca le sette leghe e le
rispettive fonti. Il suo `build_summary.json`, generato il 5 dicembre alle 06:29 UTC,
riporta le seguenti date massime e conteggi (dichiarazioni del riepilogo, non controlli
indipendenti delle singole righe):

| Lega | Risultati dichiarati | Fixture dichiarate | Ultimo risultato dichiarato |
|---|---:|---:|---|
| Serie A | 131 | 249 | 04/12 |
| Premier | 130 | 250 | 03/12 |
| LaLiga | 142 | 238 | 04/12 |
| Bundesliga | 100 | 206 | 04/12 |
| Ligue 1 | 109 | 197 | 04/12 |
| Eredivisie | 127 | 179 | 04/12 |
| Liga Portugal | 108 | 198 | 04/12 |

Per tutte le sette il riepilogo registra anche errori 401 nei corner FotMob. Non sono
state verificate l'accuratezza delle partite, la semantica temporale, la completezza dei
campi né la futura continuità. Il [disclaimer](https://github.com/L1nu-X/open-matchday/blob/master/DISCLAIMER.md)
dichiara uso informativo non commerciale e attribuzione, ma conferma esplicitamente che
valgono le condizioni dei fornitori originali: non basta la licenza o disponibilità del
repository per pubblicare il contenuto su CalcioMetro.

In particolare, [Fixture Download](https://fixturedownload.com/terms), una delle fonti
elencate, consente download personale e non commerciale ma pone restrizioni esplicite su
ripubblicazione e memorizzazione su altri siti senza permesso scritto. Ciò è un ostacolo
concreto, non una prova che ogni singola riga del compilato provenga da quel fornitore.
[football-data.co.uk](https://football-data.co.uk/contact.php), altra fonte elencata,
limita l'uso a privati per scommesse personali e/o ricerca accademica; ammette download
manuali o automazione leggera al massimo due volte a settimana. Non è chiaro che
pubblicare un sito pubblico con quei dati rientri nel permesso. Niente raccolta né
ripubblicazione del compilato finché origine delle righe e diritti non siano chiariti.

## TheSportsDB

La [documentazione](https://www.thesportsdb.com/documentation) descrive una chiave
pubblica gratuita condivisa (nessun account), limite generale 30 richieste/minuto ed
endpoint stagionale limitato a 15 eventi nel piano gratuito. Il tetto di risultati rende
quell'endpoint insufficiente da solo per un calendario completo. I
[termini del 4 dicembre](https://www.thesportsdb.com/docs_terms_of_use.php) descrivono
il piano gratuito per sviluppo e test, con restrizioni per app pubblicate su store; non
chiariscono in modo sufficiente la pubblicazione gratuita di questo sito web e richiedono
rispetto dei diritti di terzi. Le immagini con licenza non verificata non vanno
pubblicate. Non abbiamo provato la copertura dell'API, né l'abbiamo attivata; non si
suppone che la presenza di una lega sul sito equivalga a disponibilità completa gratuita.

## Conclusione e prossimo passo

Non è emersa una fonte **dimostrata** gratuita, senza account, aggiornata, con diritti
chiari e sufficiente per tutte e sette le leghe e per i dati approfonditi. OpenLigaDB è
la candidata più chiara sul piano della licenza, ma per qualità e copertura richiede
una prova mirata; fonti con restrizioni di pubblicazione non vanno usate come scorciatoia.
Si può continuare un audit locale di OpenLigaDB con pochissime richieste rispettose,
senza impegnarsi a un'integrazione parziale o a una pubblicazione. Le modifiche al sito
in lavorazione e i 1.078 test verdi restano offline; browser e sito pubblico non sono
stati verificati in questa indagine.
