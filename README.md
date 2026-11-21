# MACH 2026 — Team `cmdccmdv` (ASST Agents)

Repository del team per i 5 agenti di **Milano Agentic City Hackathon 2026**.

| Cartella | Ruolo | `capabilities` | `agent_id` |
|---|---|---|---|
| `gp/` | `gp` (Medico di base) | `gp` | `agent:xbmtvn6jzvyg` |
| `booking_centre/` | `booking_centre` (Centro prenotazioni) | `booking_centre` | `agent:q6s5nm3h5dq5` |
| `hospital/` | `facility` (Ospedale) | `hospital.physiatry` | `agent:ndrnnjwxttmb` |
| `specialist/` | `facility` (Specialistica) | `specialist_care.cardiology` | `agent:fjmvabg58gh0` |
| `family_counseling/` | `facility` (Consultorio) | `family_counseling.gynecology` | `agent:cj1jfac4ev86` |

## Setup rapido per i membri del team

```bash
# 1. Installa/aggiorna la CLI della città
uv tool install city-cli
uv tool upgrade city-cli

# 2. Fai login con l'account della squadra
city login

# 3. Clona questa repo
git clone https://github.com/gabrielemartorano04/MACH_cmdCcmdV.git asst
cd asst
```

> **NON** eseguire `city init agent ...` su agenti già esistenti e **NON** committare mai `~/.config/city/` o chiavi API.

## Flusso di lavoro in team

1. **Sincronizza sempre prima di iniziare**:
   ```bash
   git pull --rebase
   ```
2. **Modifica i moduli comuni e di ruolo in `care/`**. Ogni `<agente>/agent/agent.py` dichiara il ruolo e i moduli che gli servono.
   - **Non modificare** `Dockerfile` né `city.yaml`.
   - Non aggiungere file di dati statici: usa API esterne (es. `httpx`, già incluso in `city-sdk`).
3. **Testa in locale** dalla root della repo (non tocca la città live):
   ```bash
   city run <agente>
   ```
4. **Coordina il deploy con il team** (evita deploy paralleli sullo stesso agente o overlap sul roster):
   ```bash
   python3 scripts/sync_agents.py <agente> --deploy
   ```
   Lo script prepara `<agente>/agent/runtime/` per il contesto di build isolato di City. Per preparare i file senza rilasciare, ometti `--deploy`.
5. **Subito dopo un deploy riuscito, committa e pusha** (include il bump automatico di `version` in `card.yaml`):
   ```bash
   git add -A
   git commit -m "Update <agente>: <breve descrizione>"
   git push
   ```

## Comandi utili

- Stato agente: `city status <agente>`
- Validare la card: `city card validate <agente>`
- Rollback emergenza: `city rollback <agent_id> --to <version>`
- ⚠️ **MAI** eseguire `city retire` durante la gara (rimuove definitivamente l'agente).
