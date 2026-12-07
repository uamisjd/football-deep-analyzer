# Indagine delle corrispondenze — prova in sola lettura

## Scopo e metodo

Il run precedente si era fermato in cinque leghe su almeno una coppia non riconosciuta; il log anonimo non conservava gli eventi esatti. Perciò non si può attribuire a posteriori ogni arresto a un nome specifico. Sono state invece confrontate alcune risposte giornaliere SportScore del 5–6 dicembre con le fixture locali e con resoconti indipendenti. È un campione manuale, non un controllo sistematico e non una certificazione di identità o completezza.

Le varianti osservate sono state aggiunte **solo** agli alias candidati del prototipo, distinti per lega. Non cambiano i nomi o i dati del modello di produzione. Restano obbligatori unicità di squadra e coppia, orario UTC esatto, corrispondenza di stato, controlli di finestra e duplicati. Nomi simili non vengono associati automaticamente con fuzzy matching; anche gli alias verificati sono ipotesi tecniche, non identificatori cross-provider certificati.

| Lega | Varianti osservate SportScore → denominazione archivio/canonica | Riscontro indipendente a campione |
| --- | --- | --- |
| Premier | Brighton Hove Albion → Brighton & Hove Albion | [Premier League: Nottingham Forest–Brighton 0-0](https://www.premierleague.com/en/match/2645333/nottingham-forest-vs-brighton-and-hove-albion) |
| LaLiga | CA Osasuna → Osasuna | [Mundo Deportivo: Osasuna–Elche 2-0](https://www.mundodeportivo.com/futbol/laliga/20261206/1004257952/osasuna-elche-directo-sigue-partido-laliga-ea-sports-vivo.html) |
| Bundesliga | SV Werder Bremen → Werder Bremen | [Bundesliga: Frankfurt–Werder 2-1](https://www.bundesliga.com/en/bundesliga/news/eintracht-frankfurt-werder-bremen-match-report-highlights-matchday-12-40307) |
| Eredivisie | SC Cambuur Leeuwarden → Cambuur; FC Twente Enschede → FC Twente | [Heerenveen–Cambuur 2-1](https://www.cambuur.nl/live-blog/sc-heerenveen-sc-cambuur-06-12-2026-1215/); [Go Ahead Eagles–Twente 3-2](https://www.vi.nl/wedstrijden/2026-12-06/go-ahead-eagles-vs-fc-twente) |
| Portogallo | Nacional da Madeira → Nacional; Sporting Braga → SC Braga; CF Estrela Amadora SAD → Estrela da Amadora; Viseu → Académico Viseu | [Benfica: Nacional–Benfica 0-4](https://www.slbenfica.pt/en-us/); [Lusa: Braga–Arouca 3-2](https://www.correiodamanhacanada.com/i-liga-sporting-de-braga-recebe-vence-e-iguala-com-arouca/); [Estrela–Gil Vicente 1-0](https://www.zerozero.pt/noticias/2026-12-06-est-amadora-gil-vicente-cronica/1280048); [Lusa: Famalicão–Académico 3-1](https://www.correiodamanhacanada.com/i-liga-famalicao-impoe-se-ao-academico-de-viseu-que-soma-terceira-derrota-consecutiva/) |

Le osservazioni della fonte si riferiscono alle sue risposte [5 dicembre](https://sportscore.com/api/v1/fixtures/?sport=football&date=2026-12-05&competition=english-premier-league&limit=100) e [6 dicembre](https://sportscore.com/api/v1/fixtures/?sport=football&date=2026-12-06&competition=portuguese-primeria-liga&limit=100), interrogate separatamente per ogni lega del campione; non sono state memorizzate risposte grezze o quote.

## Anomalie che non vanno corrette con un alias

- Manchester United–Coventry: archivio alle 15:00 UTC, SportScore alle 16:35 UTC. [Reuters](https://www.reuters.com/sports/soccer/man-uniteds-season-hits-new-low-protest-delays-kickoff-2026-12-05/) conferma il ritardo e l'inizio effettivo alle 16:35: la differenza è reale. La prova continua a fermarsi anziché cambiare l'archivio o scegliere un orario automaticamente.
- AZ–PSV: archivio alle 19:00 UTC, SportScore alle 19:10 UTC. [FCUpdate](https://www.fcupdate.nl/voetbalnieuws/2026/12/az-psv-wedstrijdverslag-mijnans-meerdink-puntenverlies) riporta una partenza ritardata di dieci minuti. Anche questa differenza rimane bloccante: non tutte le fonti distinguono inizio programmato e reale allo stesso modo.
- ADO Den Haag–Excelsior: SportScore indicava `upcoming` con `status_text` «Delayed» e l'ora vecchia; [Eredivisie](https://eredivisie.nl/nieuws/ado-den-haag-excelsior-afgelast-vanwege-ziektegevallen/) e [ADO](https://adodenhaag.nl/nl/nieuws/laatste-nieuws/1e-elftal/19555-ado-den-haag-excelsior-rotterdam-afgelast) confermano il rinvio senza una nuova data all'annuncio. Non è una gara valida da usare come futura solo perché l'API dice `upcoming`. La prova ora si arresta esplicitamente anche per stati testuali di rinvio, ritardo, cancellazione, sospensione o abbandono, inclusa la gara target. Il controllo sui testi noti non garantisce di riconoscere ogni variante futura.

## Verifica indipendente limitata Ligue 1

Successivamente alla sonda precedente, le cinque partite SportScore del 5 dicembre — Lille–Auxerre 1-1, Strasbourg–Lorient 0-2, Paris FC–Le Mans 0-0, Lens–Le Havre 0-1 e Monaco–Angers 2-1 — coincidono con il resoconto [Reuters](https://www.reuters.com/sports/soccer/psgs-title-rivals-drop-points-paris-fc-lille-held-ligue-1-2026-12-05/). Anche qui si tratta di confronto manuale, non di una seconda fonte automatica, né si può ricostruire esattamente l'elenco di candidati del run precedente, che salvava solo conteggi.

## Garanzie e limiti

La suite sintetica controlla ogni nuova variante, il confinamento per lega, la mancata accettazione di due nomi per una stessa gara, i conflitti d'orario e gli stati non giocabili. Nessun risultato viene inserito nei parquet e nessuna probabilità viene esposta. La sonda ripetuta è solo un test d'integrazione in memoria, non un via libera al sito. Prima di pubblicare servono una provenienza sostenibile con diritti chiari, verifica indipendente ripetibile e una politica esplicita per gestire ritardi e rinvii; altrimenti resta attivo il blocco delle stime non aggiornate.
