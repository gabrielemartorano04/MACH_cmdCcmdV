"""Da indirizzo a coordinate con OpenStreetMap (Nominatim).

Serve solo quando un indirizzo non ha già le coordinate. Le strutture le hanno già:
``peer.address.lat`` / ``peer.address.lon`` dall'Index della città (vedi ``api.strutture``).

Regole d'uso di Nominatim: al massimo 1 richiesta al secondo, User-Agent riconoscibile, cache.
PRIVACY: non mandare mai a Nominatim l'indirizzo di un cittadino senza il suo consenso
(``data.request purpose=... fields=address``): sarebbe un dato inviato a un servizio esterno.

Uso nell'agente::

    from api import osm
    punto = await osm.coordinate("Corso di Porta Nuova 23, Milano")   # (lat, lon) oppure None
"""

from __future__ import annotations

import asyncio
import time

from . import _http

URL = "https://nominatim.openstreetmap.org/search"
CACHE_SECONDS = 24 * 3600
_LOCK = asyncio.Lock()
_LAST_CALL = 0.0
# Riquadro di Milano: risultati fuori città vengono scartati.
MILANO_BOX = (45.38, 45.54, 9.04, 9.28)  # lat_min, lat_max, lon_min, lon_max


async def coordinate(indirizzo: str) -> tuple[float, float] | None:
    global _LAST_CALL
    query = " ".join(indirizzo.split())
    if not query:
        return None
    if "milano" not in query.lower():
        query += ", Milano"
    url = _http.with_query(URL, q=query, format="json", limit=1, countrycodes="it")
    async with _LOCK:  # rispetta 1 richiesta al secondo
        wait = 1.0 - (time.monotonic() - _LAST_CALL)
        if wait > 0:
            await asyncio.sleep(wait)
        data = await _http.get_json(url, ttl=CACHE_SECONDS)
        _LAST_CALL = time.monotonic()
    try:
        lat, lon = float(data[0]["lat"]), float(data[0]["lon"])
    except (TypeError, KeyError, IndexError, ValueError):
        return None
    lat_min, lat_max, lon_min, lon_max = MILANO_BOX
    if not (lat_min <= lat <= lat_max and lon_min <= lon <= lon_max):
        return None
    return lat, lon
