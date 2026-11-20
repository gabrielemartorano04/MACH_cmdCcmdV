"""Mezzi pubblici vicino a un punto di Milano: fermate ATM dagli open data del Comune di Milano.

Fonti (CSV ``;``, coordinate WGS84, colonna ``linee``):
- ATM - Fermate linee di superficie urbane (dataset ds534)
- ATM - Fermate linee metropolitane (dataset ds535)
Scaricate una volta e tenute in cache 6 ore (circa 590 KB in tutto).

Uso nell'agente::

    from api import mobilita
    info = await mobilita.linee_vicine(45.4776, 9.1903)
    testo = mobilita.testo(info, english=False)   # "" se non c'è niente da dire
"""

from __future__ import annotations

import csv
import io
import math
from dataclasses import dataclass, field

from . import _http

SURFACE_CSV = (
    "https://dati.comune.milano.it/dataset/ac494f5d-acd3-4fd3-8cfc-ed24f5c3d923/resource/"
    "2a52d51d-66fe-480b-a101-983aa2f6cbc3/download/tpl_fermate.csv"
)
METRO_CSV = (
    "https://dati.comune.milano.it/dataset/b7344a8f-0ef5-424b-a902-f7f06e32dd67/resource/"
    "0f4d4d05-b379-45a4-9a10-412a34708484/download/tpl_metrofermate.csv"
)
CACHE_SECONDS = 6 * 3600
METRO_RADIUS_M = 700
SURFACE_RADIUS_M = 350
# Linee tranviarie urbane di Milano: le altre linee di superficie sono trattate come bus.
TRAM_LINES = frozenset({"1", "2", "3", "4", "5", "7", "9", "10", "12", "14", "15", "16", "19", "24", "27", "31", "33"})


@dataclass(frozen=True)
class Stazione:
    nome: str
    linee: tuple[str, ...]
    distanza_m: int


@dataclass
class LineeVicine:
    metro: list[Stazione] = field(default_factory=list)
    tram: list[str] = field(default_factory=list)
    bus: list[str] = field(default_factory=list)

    @property
    def vuoto(self) -> bool:
        return not (self.metro or self.tram or self.bus)


def distanza_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    rad = math.radians
    dlat, dlon = rad(lat2 - lat1), rad(lon2 - lon1)
    a = math.sin(dlat / 2) ** 2 + math.cos(rad(lat1)) * math.cos(rad(lat2)) * math.sin(dlon / 2) ** 2
    return 6_371_000 * 2 * math.asin(math.sqrt(a))


def _parse(raw: bytes, name_field: str) -> list[tuple[float, float, str, tuple[str, ...]]]:
    rows = []
    for row in csv.DictReader(io.StringIO(raw.decode("utf-8-sig", "replace")), delimiter=";"):
        try:
            lat, lon = float(row["LAT_Y_4326"]), float(row["LONG_X_4326"])
        except (KeyError, TypeError, ValueError):
            continue
        lines = tuple(part.strip() for part in (row.get("linee") or "").split(",") if part.strip())
        rows.append((lat, lon, (row.get(name_field) or "").strip(), lines))
    return rows


def _order(values: set[str]) -> list[str]:
    return sorted(values, key=lambda v: (not v.isdigit(), int(v) if v.isdigit() else 0, v))


async def linee_vicine(lat: float, lon: float, *, max_linee: int = 5) -> LineeVicine | None:
    """Metro entro 700 m e linee di superficie entro 350 m. ``None`` se i dati non sono raggiungibili."""
    surface_raw = await _http.get_bytes(SURFACE_CSV, ttl=CACHE_SECONDS)
    metro_raw = await _http.get_bytes(METRO_CSV, ttl=CACHE_SECONDS)
    if surface_raw is None and metro_raw is None:
        return None
    result = LineeVicine()
    if metro_raw is not None:
        stations = sorted(
            (distanza_m(lat, lon, s_lat, s_lon), name, lines)
            for s_lat, s_lon, name, lines in _parse(metro_raw, "nome")
        )
        result.metro = [
            Stazione(name.title(), lines, int(round(dist, -1)))
            for dist, name, lines in stations if dist <= METRO_RADIUS_M
        ][:2]
    if surface_raw is not None:
        trams: set[str] = set()
        buses: set[str] = set()
        for s_lat, s_lon, _name, lines in _parse(surface_raw, "ubicazione"):
            if distanza_m(lat, lon, s_lat, s_lon) <= SURFACE_RADIUS_M:
                for line in lines:
                    (trams if line in TRAM_LINES else buses).add(line)
        result.tram = _order(trams)[:max_linee]
        result.bus = _order(buses)[:max_linee]
    return result


def testo(info: LineeVicine | None, *, english: bool = False) -> str:
    """Una frase pronta per il cittadino, o ``""``."""
    if info is None or info.vuoto:
        return ""
    parts = [
        f"{'/'.join('M' + line for line in s.linee) or 'M'} {s.nome} ({s.distanza_m} m)" for s in info.metro
    ]
    if info.tram:
        parts.append("tram " + ", ".join(info.tram))
    if info.bus:
        parts.append("bus " + ", ".join(info.bus))
    head = "Getting there with ATM: " if english else "Come arrivare con ATM: "
    return head + " · ".join(parts) + "."
