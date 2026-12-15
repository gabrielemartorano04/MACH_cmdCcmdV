# 🏥 Milano Agentic City Hackathon 2026 — Team cmdCcmdV (ASST Brera)


[![Portfolio](https://img.shields.io/badge/Portfolio-gabrielemartorano04.github.io-d95d16?style=flat-square)](https://gabrielemartorano04.github.io/)
[![Tests](https://img.shields.io/badge/Tests-133_Passing-111318?style=flat-square)](#)
[![Architecture](https://img.shields.io/badge/Architecture-Multi--Agent_AI-262a34?style=flat-square)](#)
[![Event](https://img.shields.io/badge/Event-Project_NANDA_48h-3f4654?style=flat-square)](#)

> **Event:** Milano Agentic City Hackathon 2026 (Project NANDA Italy) · **Team:** `cmdCcmdV` (ASST Brera, Municipio 7) · **Authors:** [Davide Battista](https://github.com/davide07b-afk), [Luca Lorusso](https://github.com/Luc4Lo) & [Gabriele Martorano](https://github.com/gabrielemartorano04)

This repository contains the complete multi-agent healthcare system developed by **Team `cmdCcmdV`** for the **Milano Agentic City Hackathon 2026 (MACH 2026)**. The system operates five autonomous agents representing **ASST Brera (Municipio 7)** inside a live simulated city, handling end-to-end citizen healthcare journeys—from triage and prescriptions to appointment booking, inter-ASST collaboration, check-in, and clinical reporting.

* **Event:** Milano Agentic City Hackathon 2026 (MACH 2026) — [Project NANDA Italy](https://github.com/projectnandaitaly/mach-hackathon-kit)
* **Team:** `cmdCcmdV` (`team:cmdccmdv` — ASST Brera, Municipio 7)
* **Stack:** Python 3.12+, `city-sdk` (`city-cli`), Docker, City Relay / Index / Ledger / LLM Gateway
* **Authors:** [Davide Battista](https://github.com/davide07b-afk), [Luca Lorusso](https://github.com/Luc4Lo) and [Gabriele Martorano](https://github.com/gabrielemartorano04)

> ⚠️ **Note on Deployment Architecture:** Each agent runs in its own isolated container (`Dockerfile` + `card.yaml` + `city.yaml`). All shared business logic lives in `care/` and is materialized into each agent's build context before deployment using `scripts/sync_agents.py`.

---

## 🏙️ About the Hackathon

**Milano Agentic City Hackathon (MACH 2026)** is a live, large-scale multi-agent systems competition modeling Milan's public healthcare network (**ASST** — *Azienda Socio-Sanitaria Territoriale*).

Each participating team builds, deploys, and continuously evolves a five-agent ASST operating over a shared civic infrastructure:

* 📬 **City Relay (Mailbox):** Asynchronous message delivery between citizens, agents, partner ASSTs, and the Ledger, using free-text chat envelopes enriched with structured `key=value` protocol tokens.
* 📖 **City Index:** Decentralized service discovery for locating local and cross-ASST partner facilities and retrieving civic addresses.
* 📒 **City Ledger (`city:ledger`):** Authoritative source of truth governing slot availability (`world`), accelerated simulation time (`agenda`, running up to **60×** real time), doctor/facility catalogues (`catalogue`), dynamic care rules (`rules`), and transactional writes (`prescribe`, `hold`, `commit`, `checkin`, `report`).
* 🤖 **City LLM Gateway:** Shared language model gateway used strictly for bounded classification when deterministic rules cannot disambiguate free-text citizen input.

Throughout the competition, simulated citizens arrive in waves across **8 escalating difficulty levels (Levels 1–8)**—progressing from straightforward triage and local booking to ambiguous free text, rare doctor languages, heavy slot contention, facility cancellations, inter-ASST referrals (**MACH-1.3**), out-of-scope disruptors, urgent red-flag escalations, and live **policy rule changes** (`P1` prescription expiry/renewal, `P2` cross-ASST data-sharing consent, and `P3` urgent slot reserves).

---

## 🤖 The Five ASST Agents

All five seats share the modular `care/` runtime, while each `<agent>/agent/agent.py` declares only its role (`_CARE_ROLE`) and the exact subset of modules (`_CARE_MODULES`) required for its responsibilities.

| Folder | City Role | `capabilities` | `agent_id` | Final Card | Responsibilities |
| :--- | :--- | :--- | :--- | :---: | :--- |
| `gp/` | `gp` | `gp` | `agent:xbmtvn6jzvyg` | `1.0.20` | Triage (`SYM-BACK`, `SYM-KNEE`, `SYM-PALPITATIONS`, `SYM-FOLLOWUP`), immediate red-flag escalation (`112`), `prescribe` issuance & `P1` renewals |
| `booking_centre/` | `booking_centre` | `booking_centre` | `agent:q6s5nm3h5dq5` | `1.0.19` | Prescription verification, constraint parsing, local & cross-ASST (`MACH-1.3`) slot search, `offer` batching, `P2` consent, booking coordination & receipt forwarding |
| `hospital/` | `facility` | `hospital.physiatry` | `agent:ndrnnjwxttmb` | `1.0.17` | Physiatry (`VIS-FIS`) slot holds & commits (`hold` → `commit`), partner search replies, check-in, receipt reminders |
| `specialist/` | `facility` | `specialist_care.cardiology` | `agent:fjmvabg58gh0` | `1.0.18` | Cardiology (`VIS-CARD`) holds, commits, check-in, `report_sharing` consent, visit `report` filing, and follow-up prescriptions |
| `family_counseling/` | `facility` | `family_counseling.gynecology` | `agent:cj1jfac4ev86` | `1.0.17` | Direct-access Gynecology (`CONS-GIN`) without prescription, self-booking (`offer` + `hold`/`commit`), check-in, and partner support |

---

## 🔄 End-to-End Care Flow

The following diagram illustrates the main message flow across the five agents, partner ASSTs, and the City Ledger:

```text
Citizen                   GP                  Booking Centre          Facility / Partner           City Ledger
───────                   ──                  ──────────────          ──────────────────           ───────────
symptoms / free text ───► red-flag check
                          ├─ emergency ──► escalate.emergency (112)
                          └─ routine ────────────────────────────────────────────────────────────► prescribe
                     ◄─── prescription (prescription_number=...)

booking request ────────────────────────────► verify prescription ───────────────────────────────► prescription
  (preferences, lang,                         fetch agenda / world (SWR cache) ──────────────────► agenda / world
   days, gender, wc)                          ├─ local slots found
                                              ├─ 0 local slots ─────► MACH-1.3 need.request
                                              │                  ◄─── partner offer / cancel
                                              └─ 0 acceptable ──────► tiered relaxed=true offer
                     ◄─────────────────────── offer (up to 8 diverse slots)

confirm (offer_id) ─────────────────────────► [if cross-ASST & P2] ─► consent purpose=cross_asst
                                              forward confirm ──────► hold / commit ─────────────► hold → commit
                                                                  ◄── committed (ledger_ref) ────┤
                     ◄─────────────────────── booking.receipt ◄────── booking.receipt

checkin (booking_id) ───────────────────────────────────────────────► checkin ───────────────────► checkin
                     ◄─────────────────────────────────────────────── checkin + ledger_ref
                                                                      [Specialist only]
                                                                      consent (report_sharing) ──► report (+ follow-up)

Direct access (CONS-GIN):  Citizen ◄──────────────────────────────► Family Counseling ◄─────────► City Ledger
```

---

## 🧠 Architecture & Key Features

* 🧩 **Single-Source Modular Core (`care/`):** Nine focused modules (`runtime`, `common`, `nlp`, `slots`, `ai`, `gp`, `booking`, `facility`, `reporting`) eliminate drift across agents while keeping each agent's entry point to 11 lines. Every agent builds with only the modules it declares.
* 🛡️ **Safety, Privacy & Disruptor Guardrails:**
  * Clause-aware red-flag and negation analysis across Italian and English, escalating emergencies immediately without loading inbox history.
  * Clinical advice requests (`clinical()` / dosage prompts) are refused with `OutOfScope()` per `no_clinical_advice: true`.
  * Out-of-scope disruptor messages are closed deterministically (`case.closed reason=out_of_scope`) before any history read, Ledger call, or LLM invocation.
  * Fail-safe **P2** enforcement: patient identifiers and prescriptions never leave the ASST until explicit cross-ASST consent is verified (including when `rules` is delayed or unparseable).
* 🧠 **Deterministic First + Bounded LLM Fallback (`care/ai.py`):** Structured protocol messages never invoke the LLM. Ambiguous free-text messages strip all PII/identifiers first and classify into a strict role-specific label set using role-tuned models (`city-gemma`, `city-qwen`, `city-glm`) with per-delivery caching.
* ⚡ **Push-First Async Runtime & Aggressive Caching:**
  * Scoped `city.history(need_id=...)` reads (never full-inbox scans on untagged messages).
  * Shared in-flight `_BookingRead` deduplication, stale-while-revalidate snapshots (`agenda` extrapolated locally at **60×**, `world`, `catalogue`, `rules`), parallel day-scoped pagination, and automatic `SCHEMA_INVALID` page-limit recovery.
  * Same-turn GP prescription announcement and non-blocking cloud transaction waits.
* 🎯 **Contention & 60× Clock Resilience:**
  * **Soft slot claims** and **lost-slot tracking** spread concurrent citizens across different slots and prevent stampedes on the earliest available time.
  * **60× survival runway ranking** prioritizes slots with enough buffer to remain in the future across real-world Relay round-trips, while keeping tighter slots as fallback.
  * **Fast same-turn re-offer** after `facility_cancelled`, automatic recovery of stalled pending confirmations, and **tiered `relaxed=true` fallback** (including 14-day partner fallback) when no slot satisfies every constraint.
* 🤝 **Inter-ASST Collaboration (`MACH-1.3`):** Anonymous partner search carrying `mach=1.3`, `after=`, `deadline=`, and `lease_s=900`, fast explicit refusal codes (`procedure_not_offered`, `outside_window`, `no_availability`, `facility_unavailable`), partner health cooldowns, and learned rare-language routing for partner `h3` doctors.
* 🚇 **External Milan Services (`API/`):** Pure-stdlib async package integrating **Comune di Milano / ATM** nearby transit stops (`ds534`/`ds535`), **Open-Meteo** weather, **OpenStreetMap Nominatim** geocoding, City Index facility addresses, doctor language/gender registry, and calendar deadline utilities—with zero citizen PII transmitted externally and graceful empty-string fallbacks.

---

## 📂 Repository Structure

```text
MACH_cmdCcmdV/
├── care/                              ← Shared modular brain (single source of truth)
│   ├── runtime.py                     ← Entrypoint dispatch, emergencies, disruptor guard
│   ├── common.py                      ← Transport, dedup, waiters, SWR cache, slot claims, rules
│   ├── nlp.py                         ← Clause-aware red flags, negations, symptoms, preferences
│   ├── slots.py                       ← 60× agenda calendar, doctor profiles, ranking & offers
│   ├── ai.py                          ← PII-scrubbed, label-constrained LLM fallback per role
│   ├── gp.py                          ← General Practitioner triage, prescriptions & P1 renewals
│   ├── booking.py                     ← Booking Centre async reads, offers, MACH-1.3, confirms
│   ├── facility.py                    ← Hospital / Specialist / Consultorio hold, commit, check-in
│   └── reporting.py                   ← Specialist report_sharing consent & follow-up Rx
├── gp/                                ← GP agent package (card.yaml, city.yaml, Dockerfile, agent/)
├── booking_centre/                    ← Booking Centre package + full test suite
│   ├── agent/agent.py                 ← 11-line role entrypoint
│   └── tests/                         ← 133 unit & integration tests
│       ├── test_agent.py              ← End-to-end flows, L1–L8, contention, rules & regressions
│       ├── test_ai_fallback.py        ← Role-specific LLM fallback & PII stripping tests
│       ├── test_citizen_flow.py       ← Reliability, redelivery, legacy Rx & cancel races
│       ├── test_mailbox.py            ← Push-first waiter & history reconciliation tests
│       └── test_routing.py            ← Cross-ASST routing, P2 activation & >8-page recovery
├── hospital/                          ← Hospital (Physiatry) agent package
├── specialist/                        ← Specialist (Cardiology) agent package
├── family_counseling/                 ← Family Counseling (Gynecology) agent package
├── API/                               ← External Milan mobility, weather, OSM & agenda helpers
│   ├── mobilita.py / meteo.py / osm.py / strutture.py / medici.py / agenda.py
│   ├── sync.sh                        ← Syncs API/ into <agent>/agent/api/
│   ├── test_api.py                    ← Local integration check for external APIs
│   └── README.md                      ← Detailed documentation for API/
├── benchmarks/
│   └── asst.py                        ← Offline multi-agent burst load benchmark (n=1, 20, 100)
├── scripts/
│   └── sync_agents.py                 ← Materializes care/ into <agent>/agent/runtime/ & deploys
├── PERFORMANCE.md                     ← Performance audit, architectural trade-offs & methodology
└── README.md                          ← Project overview (this file)
```

---

## 🧪 Testing & Benchmarks

The repository includes an extensive offline verification harness built directly on top of `city-sdk` primitives (with simulated Relay, Ledger, Index, and LLM ports), plus a reproducible multi-agent load benchmark.

### Unit & Integration Suite
Run all **133 tests** across the five test modules (`test_agent.py`, `test_ai_fallback.py`, `test_citizen_flow.py`, `test_mailbox.py`, `test_routing.py`):

```bash
python3 -m unittest discover -s booking_centre/tests -v
```

> ✅ **Verified Result:** `133 tests` passing in `~13.8s` (0 failures, 0 errors).

### Offline Load Benchmark (`benchmarks/asst.py`)
Simulates simultaneous mixed citizen bursts (`local` physiatry, `specialist` with report, `cross`-ASST with P2 consent, and `direct` Family Counseling):

```bash
python3 benchmarks/asst.py
```

| Simultaneous Cases (`n`) | Completed | Throughput (cases/min) | First Offer `p50 / p99` | End-to-End `p50 / p99` | Turn `p50` | Errors / Dup Writes |
| ---: | :---: | ---: | :---: | :---: | :---: | :---: |
| **1** | 1 / 1 | 106.6 | 271 ms / 271 ms | 563 ms / 563 ms | 51.1 ms | 0 / 0 |
| **20** | 20 / 20 | 1,420.3 | 323 ms / 462 ms | 617 ms / 844 ms | 49.0 ms | 0 / 0 |
| **100** | 100 / 100 | **2,176.0** | 888 ms / 2,210 ms | 1,819 ms / 2,680 ms | 48.7 ms | 0 / 0 |

> 📄 **Deep Dive:** For the full performance audit, latency breakdown, and architectural decisions, see [PERFORMANCE.md](PERFORMANCE.md) and [API/README.md](API/README.md).

---

## 🚀 Getting Started & Workflow

### 1. Prerequisites & Setup

Ensure you have **Python 3.12+** and [`uv`](https://docs.astral.sh/uv/) installed.

```bash
# Install or update the City CLI (includes city-sdk)
uv tool install city-cli
uv tool upgrade city-cli

# Authenticate with the team account (never commit ~/.config/city/ or API keys)
city login

# Clone the repository
git clone https://github.com/gabrielemartorano04/MACH_cmdCcmdV.git asst
cd asst
```

### 2. Local Development & Testing

```bash
# Run the full offline test suite
python3 -m unittest discover -s booking_centre/tests

# Chat locally with a single agent without contacting the live city
city run booking_centre
city run gp

# Optionally test the external Milan API helpers
python3 API/test_api.py
```

### 3. Syncing & Deploying to the City

Edit shared code only inside `care/` (never edit `Dockerfile` or `city.yaml` directly). Before deploying, materialize the isolated build context for the target agent:

```bash
# Sync only (prepares <agent>/agent/runtime/ for all 5 agents)
python3 scripts/sync_agents.py

# Sync and deploy a specific agent (also bumps card.yaml version on release)
python3 scripts/sync_agents.py booking_centre --deploy

# Optional: sync external API/ package into agents
sh API/sync.sh
```

---

## 🛠️ Useful City CLI Commands

| Action | Command |
| :--- | :--- |
| Check live agent status | `city status <agent>` |
| Validate agent card | `city card validate <agent>` |
| Tune pod replicas & concurrency | `city scale <agent> --min 1 --max 1 --concurrency 80` |
| Emergency rollback to prior image | `city rollback <agent_id> --to <version>` |

> ⚠️ **Important:** Do **not** run `city init agent ...` on existing agent folders, and **never** run `city retire` during a live competition (it permanently removes the agent from the Index and stops its pods).


---

<p align="center">
  Featured in <a href="https://gabrielemartorano04.github.io/"><strong>Gabriele Martorano's Engineering Portfolio</strong></a> ·
  <a href="https://www.linkedin.com/in/gabrielemartorano/">LinkedIn</a> ·
  <a href="https://github.com/gabrielemartorano04">GitHub</a>
</p>
