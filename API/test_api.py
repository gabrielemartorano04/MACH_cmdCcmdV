"""Prova veloce delle API con le fonti vere: python3 API/test_api.py (dalla radice del repository)."""

from __future__ import annotations

import asyncio
import importlib.util
import sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("api", HERE / "__init__.py", submodule_search_locations=[str(HERE)])
api = importlib.util.module_from_spec(spec)
sys.modules["api"] = api
spec.loader.exec_module(api)


class FakeCity:
    """Come city.find: restituisce la struttura con le coordinate dell'Index."""

    async def find(self, service):
        address = SimpleNamespace(label="Corso di Porta Nuova 23", lat=45.4776, lon=9.1903)
        return [SimpleNamespace(agent_id="agent:ndrnnjwxttmb", address=address)]


async def main() -> None:
    ok = True

    def check(name: str, condition: bool, detail: object = "") -> None:
        nonlocal ok
        ok &= condition
        print(f"{'OK ' if condition else 'ERR'} {name}: {detail}")

    linee = await api.mobilita.linee_vicine(45.4776, 9.1903)
    check("mobilita", linee is not None and not linee.vuoto, api.mobilita.testo(linee))
    tempo = await api.meteo.oggi()
    check("meteo", tempo is not None, tempo)
    punto = await api.osm.coordinate("Piazza del Duomo")
    check("osm", punto is not None, punto)
    frase = await api.come_arrivare(FakeCity(), "agent:ndrnnjwxttmb", "VIS-FIS")
    check("come_arrivare", frase.startswith("Come arrivare"), frase)
    check("medici h1 en", api.medici.parla("asst-forlanini-h1", "en") is True)
    check("medici h2 en", api.medici.parla("asst-forlanini-h2", "en") is False)
    check("medici h3 lingua rara", api.medici.parla("asst-brera-h3", "fa") is True)
    check("medici sconosciuto", api.medici.parla("asst-x-z9", "en") is None)
    thursday = datetime(2026, 11, 12, 17, 34, tzinfo=timezone.utc)
    check("agenda B da giovedì -> sabato (calendario)", api.agenda.scadenza(thursday, "B").strftime("%a") == "Sat",
          api.agenda.scadenza(thursday, "B"))
    check("agenda P", api.agenda.scadenza(thursday, "P") is None)
    print("\nTUTTO OK" if ok else "\nQUALCOSA NON VA")


asyncio.run(main())
