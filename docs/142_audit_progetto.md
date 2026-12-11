# Audit progetto, GitHub e pubblicazione

## Sintesi e limiti

Audit del branch di lavoro a partire dal commit `59ac5a5`, con lettura di configurazione, workflow, pipeline, principali controlli di pubblicazione, dipendenze e dati versionati; verifica delle Actions e della pagina pubblica. Non è un penetration test, una revisione manuale di ogni riga o un controllo completo della storia dei segreti. I controlli verdi offline non dimostrano la qualità dei dati in tempo reale. L'orologio del runner e la data della sessione sono discordi: evitare di considerare le osservazioni con date successive al 5 dicembre come fotografie disponibili a quella data.

## Priorità e risultati

| Priorità | Rilievo | Stato |
| --- | --- | --- |
| Critica | Il [sito pubblico](https://uamisjd.github.io/football-deep-analyzer/) consultato mostra «Partite di oggi — 1 dicembre» e aggiornamento 01/12 11:10; il [daily](https://github.com/uamisjd/football-deep-analyzer/actions/runs/46760147736) fallisce per 401 FotMob e non pubblica. Il problema esterno e la diagnosi probabile sono descritti in [141](141_indagine_401_fotmob.md). | **Non risolto**. Sostituire la fonte o ottenere accesso autorizzato; non pubblicare previsioni vecchie come correnti. |
| Alta | JSON-LD delle schede inserito direttamente in `<script>`: una stringa controllata dalla fonte con `</script>` potrebbe uscire dal blocco. Non c'è evidenza di sfruttamento. | Corretto sul branch con escape JSON di `<`, `>` e `&`, mantenendo i valori originari; test offline con input malevolo. Non ancora distribuito. |
| Alta | Alcuni workflow a esecuzione manuale interpolavano input nel codice shell prima dell'esecuzione; chi può avviare il workflow poteva fornire caratteri di shell. I workflow coinvolti disponevano anche di permessi di scrittura. Non è stato dimostrato sfruttamento. | Corretto sul branch: input passati via ambiente, ID/anni validati e liste trattate come array; test di sintassi e input malevolo offline. Workflow reali non eseguiti per evitare modifiche alla produzione. |
| Alta | Lo scanner `pip-audit` ha segnalato nell'ambiente locale 28 record di advisory, alcuni duplicati, per `orjson 3.13.0`, `soupsieve 2.10`, `pip 23.0.1`, `setuptools 66.1.1`. Per `orjson` non riporta una versione risolutiva. `pip` e `setuptools` qui sono strumenti locali: non è accertato che il runner GitHub usi le stesse versioni. | **Da valutare** applicabilità, versioni realmente usate in CI e aggiornamenti compatibili; le segnalazioni non provano sfruttabilità del sito statico. `orjson` è dipendenza indiretta di `penaltyblog`; i selettori Soup Sieve nel codice esaminato sono costanti, non immessi dall'utente. Non aggiornare alla cieca. |
| Media | Il gate delle previsioni accettava una lega completamente assente dai fixture, confondendola con una stagione senza partite future. | Corretto sul branch: segnala la lega mancante; non certifica però completezza, stato o freschezza dei fixture presenti. |
| Media | L'archivio contiene 2.364 fixture e 2.153 righe previsione; l'ultimo `made_at` è 30/11 23:25 UTC. Al cutoff 05/12 23:59 UTC il gate segnala 222 previsioni non fresche. | Non forzare il deploy: i numeri sono uno snapshot versionato, non risultati o previsioni correnti. Lo storico non è stato alterato. |
| Media | Le PR Dependabot [#161](https://github.com/uamisjd/football-deep-analyzer/pull/161) e [#162](https://github.com/uamisjd/football-deep-analyzer/pull/162) risultano con job `site` falliti; i test Python sono passati e browser saltato. Il download dei log dettagliati ha restituito EOF. | Causa precisa del fallimento **non verificata**; non fare merge senza diagnosi e nuova CI. |
| Media | Il workflow diagnostico esistente copia log su un branch remoto pubblico e forza il push di quel branch. I log potrebbero contenere dati non destinati alla pubblicazione; non è stata verificata la presenza effettiva di segreti. | Non eseguito. Sostituire la pubblicazione di log grezzi con un meccanismo ad accesso ristretto e con sanitizzazione, prima di riutilizzarlo. |
| Media | Il mirror storico usa dati originariamente da football-data.co.uk. La disponibilità su GitHub non dimostra di per sé i diritti di riuso e training; analogamente la copertura alternativa senza account non è ancora certificata. | Verificare licenze e copertura lungo tutta la filiera prima di affidare a una fonte il ripristino. |
| Media | Le API GitHub per branch protection, permessi Actions e code scanning hanno risposto 403; gli alert Dependabot risultano disabilitati. | Non è possibile certificare protezioni, permessi o assenza di avvisi; la configurazione Dependabot per aggiornamenti è presente ma non equivale agli alert. |

## Prove e perimetro

- Suite locale: **1.309 test Python**, **13 test Node**, Ruff e `pip check` superati. Verificati YAML e sintassi shell dei quattro workflow modificati; non è stato eseguito un workflow con scritture di produzione.
- `npm audit`: zero vulnerabilità segnalate nel piccolo insieme di dipendenze Node dichiarate; non copre Python né il codice applicativo.
- Ricerca euristica di alcune forme note di chiavi nel contenuto Git corrente (esclusi test e documenti): nessuna corrispondenza. Non è uno scan della cronologia o di tutti i possibili segreti.
- Il test offline del gate sulle previsioni usa un istante esplicito; una build HTML o il superamento dei test non dimostrano che una previsione sia attuale o affidabile.
- La pagina pubblica è servita da GitHub Pages; le modifiche sono soltanto sul branch di lavoro. Non è stato effettuato alcun merge o deploy. Lo storico è rimasto invariato.
- I vecchi log Actions non sono leggibili dall'ambiente per errore EOF; non usare questa limitazione come prova di una causa specifica.

## Prossime azioni operative

1. Integrare e verificare una fonte gratuita e utilizzabile senza account, partendo da un campionato; controllare diritti, identità, risultati, orari, rinvii e freschezza, senza scrivere nello storico durante le prove.
2. Eseguire calcolo e verifica indipendente delle previsioni, poi build, gate e deploy end-to-end: solo questi possono dimostrare il ripristino.
3. Valutare e risolvere gli advisory applicabili e ripristinare gli alert; indagare i gate delle PR Dependabot senza copiare log sensibili in un branch pubblico.
