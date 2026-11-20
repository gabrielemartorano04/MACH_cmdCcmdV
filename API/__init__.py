"""API condivise dagli agenti della squadra cmdccmdv.

Una sola cartella da modificare (``API/`` nella radice del repository); prima del deploy
``API/sync.sh`` la copia in ogni agente come ``<agente>/agent/api/``, perché il Dockerfile
porta sulla città solo la cartella ``agent/``.

Moduli:
- ``api.mobilita``  fermate ATM vicine (open data Comune di Milano)
- ``api.meteo``     meteo di oggi a Milano (Open-Meteo)
- ``api.osm``       indirizzo -> coordinate (OpenStreetMap Nominatim)
- ``api.strutture`` indirizzo e coordinate di una struttura dall'Index
- ``api.medici``    lingue e genere dei medici quando il Ledger non li manda
- ``api.agenda``    scadenze di priorità senza weekend, finestra di check-in

Scorciatoia per il messaggio al cittadino::

    from api import come_arrivare
    frase = await come_arrivare(city, facility_id, procedura, english=False)   # "" se niente
"""

from __future__ import annotations

import asyncio

from . import agenda, medici, meteo, mobilita, osm, strutture

__all__ = ["agenda", "come_arrivare", "medici", "meteo", "mobilita", "osm", "strutture"]


async def come_arrivare(city, facility_id: str, procedura: str, *, english: bool = False, timeout: float = 6.0) -> str:
    """Mezzi ATM vicino alla struttura e, se serve, un consiglio sul meteo di oggi.

    Non usa nessun dato del cittadino. Restituisce sempre una stringa (vuota se le fonti non rispondono).
    """
    try:
        struttura = await strutture.trova(city, facility_id, strutture.servizio_di(procedura))
        if struttura is None or not struttura.ha_coordinate:
            return ""
        linee, tempo = await asyncio.wait_for(
            asyncio.gather(
                mobilita.linee_vicine(struttura.lat, struttura.lon),
                meteo.oggi(struttura.lat, struttura.lon),
            ),
            timeout=timeout,
        )
    except Exception:  # noqa: BLE001 - mai bloccare l'agente per un'informazione facoltativa
        return ""
    return " ".join(part for part in (mobilita.testo(linee, english=english), meteo.testo(tempo, english=english)) if part)
