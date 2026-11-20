"""Indirizzo e coordinate di una struttura, dall'Index della città (card ``address``, ADR-130).

Uso nell'agente::

    from api import strutture
    s = await strutture.trova(city, "agent:ndrnnjwxttmb", "hospital.physiatry")
    s.indirizzo, s.lat, s.lon     # oppure s is None
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

SERVIZI = {
    "VIS-FIS": "hospital.physiatry",
    "VIS-CARD": "specialist_care.cardiology",
    "CTRL-CARD": "specialist_care.cardiology",
    "CONS-GIN": "family_counseling.gynecology",
}


@dataclass(frozen=True)
class Struttura:
    agent_id: str
    indirizzo: str
    lat: float | None
    lon: float | None

    @property
    def ha_coordinate(self) -> bool:
        return self.lat is not None and self.lon is not None


async def trova(city, agent_id: str, servizio: str, *, timeout: float = 1.5) -> Struttura | None:
    """Cerca ``agent_id`` tra gli agenti che offrono ``servizio`` (es. ``hospital.physiatry``)."""
    if not agent_id or not servizio:
        return None
    try:
        peers = await asyncio.wait_for(city.find(servizio), timeout=timeout)
    except Exception:  # noqa: BLE001 - CapError, timeout
        return None
    for peer in peers:
        if peer.agent_id != agent_id:
            continue
        address = getattr(peer, "address", None)
        if address is None:
            return Struttura(agent_id, "", None, None)
        lat, lon = getattr(address, "lat", None), getattr(address, "lon", None)
        return Struttura(
            agent_id,
            " ".join(str(getattr(address, "label", "") or "").split())[:100],
            float(lat) if isinstance(lat, (int, float)) else None,
            float(lon) if isinstance(lon, (int, float)) else None,
        )
    return None


def servizio_di(procedura: str) -> str:
    """``VIS-FIS`` -> ``hospital.physiatry``."""
    return SERVIZI.get(procedura, "")
