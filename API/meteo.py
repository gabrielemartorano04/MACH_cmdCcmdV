"""Meteo di oggi a Milano da Open-Meteo (gratuito, senza chiave).

Le date dell'agenda di gara sono simulate: questo modulo dà il meteo reale di OGGI,
quindi il testo dice sempre "oggi", mai la data dell'appuntamento.

Uso nell'agente::

    from api import meteo
    oggi = await meteo.oggi(45.4642, 9.19)
    testo = meteo.testo(oggi, english=False)   # "" se il tempo è normale o la fonte non risponde
"""

from __future__ import annotations

from dataclasses import dataclass

from . import _http

URL = "https://api.open-meteo.com/v1/forecast"
CACHE_SECONDS = 3600
MILANO = (45.4642, 9.1900)

_SNOW = {71, 73, 75, 77, 85, 86}
_RAIN = {51, 53, 55, 61, 63, 65, 66, 67, 80, 81, 82, 95, 96, 99}
_FOG = {45, 48}


@dataclass(frozen=True)
class MeteoOggi:
    codice: int
    pioggia_pct: int
    t_min: float
    t_max: float

    @property
    def neve(self) -> bool:
        return self.codice in _SNOW

    @property
    def pioggia(self) -> bool:
        return self.pioggia_pct >= 50 or self.codice in _RAIN

    @property
    def nebbia(self) -> bool:
        return self.codice in _FOG


async def oggi(lat: float = MILANO[0], lon: float = MILANO[1]) -> MeteoOggi | None:
    url = _http.with_query(
        URL,
        latitude=f"{lat:.2f}",
        longitude=f"{lon:.2f}",
        daily="weather_code,precipitation_probability_max,temperature_2m_max,temperature_2m_min",
        forecast_days=1,
        timezone="Europe/Rome",
    )
    data = await _http.get_json(url, ttl=CACHE_SECONDS)
    try:
        daily = data["daily"]
        return MeteoOggi(
            codice=int(daily["weather_code"][0]),
            pioggia_pct=int(daily["precipitation_probability_max"][0] or 0),
            t_min=float(daily["temperature_2m_min"][0]),
            t_max=float(daily["temperature_2m_max"][0]),
        )
    except (TypeError, KeyError, IndexError, ValueError):
        return None


def testo(info: MeteoOggi | None, *, english: bool = False) -> str:
    """Una frase solo se serve un consiglio (neve, pioggia, nebbia); altrimenti ``""``."""
    if info is None:
        return ""
    if info.neve:
        words = ("snow is expected, allow extra travel time", "è prevista neve, si tenga un po' di margine per il viaggio")
    elif info.pioggia:
        words = ("rain is likely, an umbrella may help", "è probabile pioggia, meglio portare un ombrello")
    elif info.nebbia:
        words = ("fog is expected", "è prevista nebbia")
    else:
        return ""
    return ("Today in Milan " + words[0] if english else "Oggi a Milano " + words[1]) + "."
