"""Regole di tempo dell'agenda di gara (dal kit, e19-rules).

- Nell'agenda non esistono sabato e domenica: dopo il venerdì viene il lunedì.
- Scadenze di priorità: U stesso giorno, B entro 2 giorni di agenda, D entro 5, P lista d'attesa.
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
    """Ultimo istante utile per la priorità; ``None`` per P (lista d'attesa) o priorità sconosciuta."""
    if priorita == "U":
        return now.replace(hour=23, minute=59, second=59, microsecond=0)
    if priorita in GIORNI:
        return piu_giorni(now, GIORNI[priorita])
    return None


def finestra_checkin(at: datetime) -> str:
    if 8 <= at.hour < 13:
        return "08:00–13:00"
    if 13 <= at.hour < 18:
        return "13:00–18:00"
    return ""
