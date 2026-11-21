# Prestazioni e correttezza dell’ASST MACH

Baseline `0b23d7a289fa5d20dedda0da86724c9c5d98e09d`. Verifica locale con City SDK 0.9.202. Ho ricostruito i flussi dal codice, dalle cinque schede di ruolo, dalla guida dell’hackathon e dalle [regole e19 del kit MACH](https://github.com/projectnandaitaly/mach-hackathon-kit/blob/main/docs/kit/e19-rules.md). I 16 export forniti coprono 13 `need_id` distinti. La versione più completa di ciascun export mostra sei pratiche aperte con un solo messaggio cittadino e sette fallite. Il pannello e gli export riportano il lato cittadino. Le tracce tra agenti, i tempi di Relay e il piano puntuale degli arrivi servono ancora per attribuire le cause sul live.

## Architettura e percorso critico

| Passaggio | Comportamento osservato |
| --- | --- |
| Medico di base | Triage deterministico, LLM per sintomi ancora ambigui, scrittura `prescribe`. Il push `prescribed` autorizza l’invio della ricetta. Il rinnovo resta condizionato dalle regole P1. |
| Centro prenotazioni | Ricostruisce la pratica, verifica ricetta e disponibilità, propone un gruppo di opzioni. Condivide le letture di agenda e disponibilità e riprende le pratiche sospese al push del Ledger. Ricerche per giorno, riprenotazioni, lingua del medico separata dalla conversazione e alternative fuori finestra a titolo informativo erano già nella baseline. |
| Inter-ASST | Se la disponibilità locale è insufficiente, individua i partner dall’Indice e dal Ledger, interroga piccoli gruppi di strutture e usa gli identificatori di richiesta e offerta per correlare i ritorni. Con P2 attiva o incerta rimane anonimo nella ricerca e richiede il consenso prima della conferma con dati. |
| Strutture | Ospedale, Specialista e Consultorio eseguono `hold` → `held` → `commit` → `committed` → ricevuta. Il Ledger governa disponibilità, contesa e fence. Dopo il check-in lo Specialista gestisce consenso, referto ed eventuale ricetta di controllo. Il Consultorio può partire senza ricetta. |

I cinque pacchetti contengono lo stesso sorgente perché i Dockerfile li pubblicano separatamente. Il City SDK usa già un client HTTP condiviso. Distingue il 202 di ricezione dall’ACK finale del turno. Ledger e Relay sono la fonte delle transizioni e del recupero, mentre i lock per pratica e le cache sono locali al processo.

Nella versione ottimizzata, un turno che aspetta il Ledger registra prima il waiter e completa la transizione dal push correlato. Conserva il comando accettato con l’ID restituito dal City SDK per poter leggere la risposta anche se lo storico è in ritardo. Una riconciliazione circoscritta al `need_id` parte dopo 50 ms quando serve, con al massimo tre letture distribuite entro il budget. Se il push precede il risultato della lettura, il turno può completarsi subito. Il fallback delle transazioni resta nel turno SDK. La validazione indipendente ha riprodotto la perdita della ricevuta con una versione sperimentale che affidava ogni passaggio al solo push. Il test definitivo copre entrambe le risposte visibili soltanto nello storico.

## Problemi verificati e interventi

I riferimenti di riga della baseline corrispondono a `0b23d7a`. I quattro audit iniziali si sono svolti in sola lettura.

| Priorità | Evidenza nell’audit | Intervento e rischio residuo |
| --- | --- | --- |
| P1 | Internal. Il recupero di un `held` senza contesto poteva prendere il consenso dall’ultimo hold di uno slot diverso. Inoltre una ricevuta può riportare un `booking_id` distinto da `hold_id`. `agent.py:4666–4770`. | Correlazione con slot, conferma, hold e commit precedenti del caso. Il messaggio privo di `hold_id` si associa solo se i riferimenti identificano un commit univoco. Deduplica di hold, commit e ricevute, con verifica del consenso e del fence. |
| P1 | Citizen. Il padding e il troncamento facevano collidere numeri di ricetta. Un `confirm` tardivo poteva ancora usare un’offerta rifiutata. Un messaggio intermedio poteva nascondere il consenso già espresso al referto. `agent.py:966`, `:3872`, `:4940`. | ID stabili anche per input che si normalizzano allo stesso valore, compatibilità con ricette storiche del caso, verifica temporale dei rifiuti e recupero della decisione di consenso anteriore alla scrittura. |
| P1 | Inter-ASST. Un catalogo remoto ampio poteva nascondere gli slot oltre pagina 8 e una precedente lettura P2 negativa poteva superare un cambio di regola. `agent.py:3180`, `:3849`. | Se la paginazione globale supera il limite, ricerca anche per `day=` nei feriali della finestra di priorità. La ricerca giornaliera ha un budget e conserva il fallback globale. Per autorizzare dati si chiede lo stato P2 aggiornato e si condividono solo letture contemporanee. Lo stato incerto richiede consenso. |
| P2 | Mailbox. Il giro di attesa apriva letture ripetute anche mentre il push era in consegna. Un timeout dello storico poteva fare perdere una ripresa del desk. `agent.py:768`, `:2627`. | Attesa del push con recupero limitato. Il desk rimette in attesa solo il lavoro la cui rilettura fallisce temporaneamente. L’attesa breve aggiunge fino a circa 50 ms al primo recupero quando la risposta è disponibile esclusivamente nello storico. |
| P2 | Inter-ASST. La scoperta leggeva il perimetro del Ledger prima di interrogare l’Indice, sebbene le richieste fossero indipendenti. `agent.py:2890`. | Letture in parallelo e intersezione prima dell’invio ai partner. Restano esclusioni locali, filtro distrettuale, ranking e gruppi di tre. |
| P3 | Internal e Citizen. Una riconsegna identica poteva ripetere la classificazione LLM. `agent.py:1592`. | Riutilizzo temporaneo del risultato già validato per lo stesso ID messaggio e caso. Un nuovo messaggio può cambiare esito. Il carico standard non genera riconsegne del testo ambiguo, quindi misura lo stesso numero di chiamate LLM. |

Le modifiche runtime sono in `booking_centre/agent/agent.py`, `gp/agent/agent.py`, `hospital/agent/agent.py`, `specialist/agent/agent.py` e `family_counseling/agent/agent.py`. Le regressioni sono in `booking_centre/tests/test_agent.py`, `test_mailbox.py`, `test_citizen_flow.py` e `test_routing.py` della stessa cartella.

## Scelte architetturali

| Opzione | Decisione |
| --- | --- |
| Migliorare i soli timeout sull’architettura precedente | Impatto limitato. Ridurre i timeout lascia scoperti i casi in cui lo storico è più lento del push o perde una lettura temporanea. |
| Push con riconciliazione circoscritta nel turno | Scelta adottata. Usa le callback esistenti, limita le richieste allo storico, mantiene il recupero dalla mailbox e lascia al Ledger la serializzazione degli slot. I turni facility possono rimanere occupati durante un ritardo del Ledger. |
| Coda durevole ed elaborazione asincrona per ogni transizione | Richiederebbe ownership dei casi fra repliche, una gestione esplicita di replay e operazioni con esito incerto, più backpressure e telemetria. È prematuro introdurla finché il costo dominante resta nelle letture esterne. |
| Priorità rigida esterno/interno o fan-out anticipato | Scala il costo sulla rete e può affamare il traffico interno. Il percorso esterno riduce le attese seriali e conserva il fan-out limitato. Una coda con quote e capacità riservata richiede misure di domanda e starvation per classe. |
| Cache, batching e delega | Si condividono letture e risposte scope-safe e si raggruppano le opzioni. Si delega la ricerca anonima quando emergono i vincoli locali, con consenso prima delle scritture inter-ASST. Un P2 negativo scaduto o una pagina ambigua non bastano come prova. |

## Benchmark riproducibile

`benchmarks/asst.py` usa oggetti reali del City SDK con porte simulate per Relay, Ledger, Indice e LLM. Ogni burst misto contiene fisiatria locale, specialistica con referto, inter-ASST con P2 e accesso diretto al Consultorio. I casi partono simultaneamente. Il simulatore limita i turni a otto per agente e le operazioni Ledger a sedici. Latenze configurate in ms per storico 45, POST 3, Ledger 20, cittadino 5, Indice 45 e LLM 75. Il tempo end-to-end va dalla prima richiesta al check-in o al referto. La coda misura l’attesa di un turno nel simulatore. Ogni sequenza `1, 20, 100` è stata eseguita tre volte per revisione. Le tabelle riportano la mediana dei risultati delle ripetizioni.

| Pratiche simultanee | Completate prima → dopo | Pratiche/min prima → dopo | End-to-end p50 / p95 / p99 prima → dopo, ms | Letture SDK `history()` prima → dopo |
| ---: | ---: | ---: | --- | ---: |
| 1 | 1 → 1 | 86,69 → 96,52 (+11,3%) | 692 / 692 / 692 → 622 / 622 / 622 | 10 → 7 |
| 20 | 20 → 20 | 891,90 → 942,66 (+5,7%) | 1.225 / 1.344 / 1.345 → 1.084 / 1.229 / 1.273 | 220 → 161 |
| 100 | 100 → 100 | 885,41 → 981,57 (+10,9%) | 5.288 / 6.584 / 6.775 → 4.519 / 5.887 / 6.076 | 1.341 → 1.162 (−13,3%) |

| Dettaglio del burst da 100 | Prima | Dopo |
| --- | ---: | ---: |
| Prima offerta, p50 / p95 / p99 | 3.044 / 4.312 / 4.818 ms | 2.884 / 3.474 / 3.560 ms |
| Ricevuta, p50 / p95 / p99 | 5.177 / 6.024 / 6.443 ms | 4.380 / 5.250 / 5.543 ms |
| Coda dei turni, p50 / p95 / p99 | 301 / 1.550 / 1.757 ms | 357 / 1.217 / 1.569 ms |
| Turni attivi al picco | 30 | 30 |
| Latenza del partner per ricerca, p50 / p95 / p99 | 51 / 75 / 75 ms | 50 / 74 / 74 ms |
| Messaggi City per pratica, inclusi cittadino e Ledger | 20,99 | 21,09 |
| Chiamate LLM per pratica | 0,07 | 0,07 |
| Errori, scritture duplicate, esiti duplicati o incompleti | 0 | 0 |

Il p95 della prima offerta scende del 19,4%, quello della coda del 21,5%. La coda mediana cresce del 18,6%. I messaggi salgono dello 0,5%, compatibile con la rivalidazione P2. Con 20 pratiche il p95 della prima offerta scende da 868 a 782 ms e il p50 passa da 611 a 620 ms. Il p95 di risposta del partner con 20 pratiche passa da 75 a 81 ms, su appena cinque ricerche per ripetizione. Il simulatore contabilizza sette chiamate LLM su 100 pratiche, con 840 token di input e 28 di output fittizi per run. Per misurare il costo monetario servono utilizzo effettivo e tariffa del Gateway.

### Prove mirate

| Scenario | Prima | Dopo |
| --- | --- | --- |
| Desk isolato, 100 pratiche e Ledger a 12 ms | 100/100, una prima offerta ciascuna, p50 543 ms, 275 letture | 100/100, una prima offerta ciascuna, p50 540 ms, 268 letture |
| Desk isolato, 20 pratiche, agenda e prima pagina a 7,2 s | 20/20, una prima offerta ciascuna, p50 7,393 s, 40 letture | 20/20, una prima offerta ciascuna, p50 7,390 s, 40 letture |
| 100 pratiche miste con ID brevi | 97/100, 7 scritture di ricette con identificatore duplicato | 100/100, 0 scritture duplicate |
| Catalogo partner, caso urgente compatibile a pagina 9 | 8 letture di disponibilità, 0 offerte | 2 letture di disponibilità, 1 offerta |
| Due cittadini confermano lo stesso slot | — | Relay/Ledger simulati, un commit e una ricevuta, un rifiuto `SLOT_TAKEN` |

La baseline `0b23d7a` riprendeva già le 20 pratiche al push tardivo. Il risultato storico di 1/20 si riferiva alla card 1.0.9. Nel microbenchmark routing con due I/O da 80 ms la mediana passa da 162 a 81 ms. Nel microbenchmark mailbox con 12 attese concorrenti, push a 20 ms e storico a 80 ms, la mediana passa da 81 a 21 ms e le letture da 12 a 0. In assenza di push lo stesso recupero passa da 81 a 132 ms. La riconsegna dello stesso testo ambiguo fa scendere le chiamate LLM da due a una nella prova dedicata.

### Comandi

Dalla root del repository, con Python 3.12+ e City SDK installato.

```sh
baseline_dir=$(mktemp -d)
git archive 0b23d7a | tar -x -C "$baseline_dir"
python -m unittest discover -s booking_centre/tests
for repetition in 1 2 3; do
  python benchmarks/asst.py --root "$baseline_dir"
  python benchmarks/asst.py
done

python benchmarks/asst.py --root "$baseline_dir" --sizes 100 --short-ids
python benchmarks/asst.py --sizes 100 --short-ids
for checkout in "$baseline_dir" .; do
  python benchmarks/asst.py --root "$checkout" --sizes 100 --desk-only --workers 100 --ledger-ms 12
  python benchmarks/asst.py --root "$checkout" --sizes 20 --desk-only --workers 100 --ledger-ms 12 --availability-ms 7200
done
```

## Verifica, limiti e prossime misure

- 78 test offline. Coprono push e duplicati, conferme fuori ordine, cache e restart del desk, timeout delle letture, quattro rifiuti e risposta tardiva, contesa, consenso P2, ricevute con ID distinti, ricerca oltre pagina 8 su tutti i 50 giorni feriali, passaggio venerdì–lunedì, fallback se il giorno preferito è vuoto e offerte fuori finestra solo informative.
- Il throughput misurato è quello del simulatore con slot indipendenti per caso. La contesa è una regressione dedicata. La capacità massima sostenuta, le quote Relay, i tempi dell’ACK definitivo, le interruzioni fra accettazione e persistenza e i retry tra repliche richiedono test d’integrazione autenticati. La riconciliazione è soggetta al limite di storico e al tempo del turno.
- I 1.200 minuti descrivono la durata della curva. Il piano effettivo dei picchi non era fra i materiali disponibili. Sul live restano da misurare tasso di arrivo, backlog per ruolo e classe, età del lavoro, p99 del Ledger, rapporto push/storico, risposte P2 e retry, esiti per livello e uso del Gateway. Queste misure servono per decidere limiti per classe, quote di coda o batching ulteriore.
- Le prove usano messaggi e ricette sintetici. Nessun test ha chiamato l’Arena, scritto dati ufficiali o eseguito il test API che effettua richieste esterne.
