# Data della pagina, dati e tentativi di aggiornamento

La pianificazione del workflow non dimostra che un aggiornamento sia riuscito. Se un
run fallisce prima del deploy, la pagina Stato fonti resta la fotografia dell'ultima
versione pubblicata: non è un monitor live e non può raccontare il successivo guasto.
Il timestamp nell'intestazione è l'ora di generazione della pagina, non l'ora di
raccolta di ogni dato. La nuova descrizione e la pagina metodologia spiegano queste
distinzioni senza promettere cinque aggiornamenti riusciti al giorno; gli orari locali
precedentemente indicati erano inoltre approssimazioni della programmazione UTC.

Nell'hero delle schede con riepilogo della previsione è riportata subito la data della stima salvata,
con l'avviso che non è live. Rimangono invariati i dati, la grafica e l'archivio.
L'avviso sul calendario resta visibile senza JavaScript anche se il timestamp di
controllo risulta nel futuro; il controllo nel browser già rifiutava questo caso.
Una data recente non certifica la qualità né la completezza dei dati sottostanti.

Queste modifiche sono sul branch: **non ripristinano FotMob, non aggiornano il modello
e non pubblicano il sito**. Il gate delle previsioni resta obbligatorio; la vista
sperimentale non ha probabilità e non verifica indipendentemente SportScore. Non è
stata aggiunta una lettura automatica periodica verso SportScore: il limite globale tra
client e i diritti d'uso per un deploy pubblico non sono stati chiariti. Non sono state
fatte nuove richieste ai provider, modifiche ai Parquet o deploy.
