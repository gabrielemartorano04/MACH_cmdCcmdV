# API condivise degli agenti

Qui stanno **tutte le informazioni esterne** che gli agenti possono chiedere: mezzi ATM, meteo, coordinate, profilo dei medici, regole di tempo dell'agenda. Ogni agente le chiede allo stesso modo, e si modificano in un solo posto.

## Come funziona

- **Si modifica solo `API/`** (questa cartella).
- Il Dockerfile porta sulla città solo `agent/`, quindi **prima di ogni deploy** si copia `API/` dentro gli agenti:
  ```bash
  sh API/sync.sh                 # tutti e cinque
  sh API/sync.sh booking_centre  # solo uno
  ```
  Lo script crea `<agente>/agent/api/`. Non tocca `agent.py`.
- Solo libreria standard di Python: niente pacchetti nuovi, niente file di dati (le regole lo vietano).
- **Ogni funzione restituisce `None` o `""` se una fonte non risponde**: l'agente deve sempre poter andare avanti.

## Come importarla in `agent.py` (una volta, in cima al file)

```python
import sys
from pathlib import Path

_HERE = str(Path(__file__).resolve().parent)  # la città carica agent.py da solo
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import api  # noqa: E402
```

## Cosa si può chiedere

| Chiamata | Restituisce | Fonte | Chi la usa |
|---|---|---|---|
| `await api.come_arrivare(city, facility_id, procedura, english=False)` | Una frase: «Come arrivare con ATM: M3 Turati (450 m) · tram 10, 33 · bus 43, 84. Oggi a Milano è prevista nebbia.» oppure `""` | tutte le seguenti | centro prenotazioni (ricevuta), strutture (check-in) |
| `await api.mobilita.linee_vicine(lat, lon)` | metro entro 700 m, tram e bus entro 350 m | Comune di Milano, dataset ATM ds534 e ds535 | chiunque abbia coordinate |
| `await api.meteo.oggi(lat, lon)` + `api.meteo.testo(...)` | meteo di oggi; frase solo con pioggia, neve o nebbia | Open-Meteo | chiunque |
| `await api.osm.coordinate("via …")` | `(lat, lon)` dentro Milano, oppure `None` | OpenStreetMap Nominatim | solo se mancano le coordinate |
| `await api.strutture.trova(city, agent_id, servizio)` | indirizzo, lat, lon della struttura | Index della città | centro prenotazioni |
| `api.medici.parla(doctor_id, "en")` | `True` / `False` / `None` (sconosciuto) | registro della nostra ASST | centro prenotazioni |
| `api.medici.lingue(doctor_id)`, `api.medici.genere(doctor_id)` | lingue e genere del medico | registro della nostra ASST | centro prenotazioni |
| `api.agenda.scadenza(now, "B")` | ultimo istante utile, in **giorni di calendario** (come il cittadino) | regole del kit | centro prenotazioni |
| `api.agenda.finestra_checkin(at)` | «08:00–13:00» o «13:00–18:00» | regole del kit | centro, strutture |

## Regole da rispettare

1. **Privacy.** Non mandare mai a un servizio esterno dati del cittadino (indirizzo, nome, profilo) senza il suo consenso con uno scopo (`data.request purpose=… fields=address`). `come_arrivare` usa solo la posizione della struttura. Dati di troppo valgono −2.
2. **Mai bloccare il percorso.** Le informazioni esterne sono un'aggiunta: si scrivono **dopo** i token `chiave=valore` e dopo aver scritto sul Ledger.
3. **Il meteo è quello di oggi**, perché le date dell'agenda sono simulate: la frase dice sempre «oggi».
4. **Tempi.** Timeout di 4 secondi per fonte e cache (fermate 6 ore, meteo 1 ora, OSM 24 ore). OSM: al massimo 1 richiesta al secondo.
5. **Da verificare in gara:** non sappiamo se gli agenti possono uscire su internet. Se non possono, tutte le funzioni restituiscono `""` / `None` e l'agente continua come prima.

## Provare in locale

```bash
python3 API/test_api.py
```
