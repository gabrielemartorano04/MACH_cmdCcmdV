"""Regole di tempo dell'agenda di gara (dal kit, e19-rules).

- Nell'agenda non esistono sabato e domenica: dopo il venerdì viene il lunedì (niente slot nel weekend).
- Scadenze di priorità: U stesso giorno, B entro 2 giorni, D entro 5, P lista d'attesa.
  Le scadenze si contano in giorni di CALENDARIO (vedi ``scadenza``), non saltando il weekend.
- Ambulatori 08:00-18:00; check-in nella mezza giornata dello slot (08-13 o 13-18).

Uso nell'agente::

    from api import agenda
    fine = agenda.scadenza(now, "B")            # datetime, oppure None per P
    agenda.finestra_checkin(slot_datetime)      # "08:00–13:00" / "13:00–18:00" / ""
"""

from __future__ import annotations

from datetime import datetime, timedelta

GIORNI = {"B": 2, "D": 5}


def piu_giorni(now: datetime, giorni: int) -> datetime:
    """Aggiunge giorni di agenda saltando sabato e domenica."""
    at = now
    left = giorni
    while left > 0:
        at += timedelta(days=1)
        if at.weekday() < 5:
            left -= 1
    return at


def scadenza(now: datetime, priorita: str | None) -> datetime | None:
    """Ultimo istante utile per la priorità; ``None`` per P (lista d'attesa) o priorità sconosciuta.

    ATTENZIONE: la scadenza si conta in giorni di CALENDARIO (sabato e domenica inclusi), come
    l'esempio ufficiale del kit e come la controlla il cittadino. Verificato in gara il 20/11:
    una ricetta B di venerdì sera, con offerte per lunedì, è stata rifiutata con reason=deadline.
    Quindi una B emessa giovedì o venerdì dopo l'orario degli ambulatori spesso NON ha slot validi:
    va offerta UNA alternativa rilassata (vale 0) e, se il cittadino rifiuta, ci si ferma.
    """
    if priorita == "U":
        return now.replace(hour=23, minute=59, second=59, microsecond=0)
    if priorita in GIORNI:
        return now + timedelta(days=GIORNI[priorita])
    return None


def finestra_checkin(at: datetime) -> str:
    if 8 <= at.hour < 13:
        return "08:00–13:00"
    if 13 <= at.hour < 18:
        return "13:00–18:00"
    return ""
