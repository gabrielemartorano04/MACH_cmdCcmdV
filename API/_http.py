"""Chiamate HTTP verso fonti esterne: timeout corti, cache in memoria, nessuna eccezione verso l'agente.

Solo libreria standard. Ogni funzione pubblica restituisce ``None`` se la fonte non risponde:
l'agente deve sempre poter continuare senza questi dati.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
import urllib.parse
import urllib.request
from typing import Any

LOG = logging.getLogger("api")
USER_AGENT = "mach-asst-agent/1.0 (hackathon MACH 2026)"
DEFAULT_TIMEOUT = 4.0
MAX_BYTES = 3_000_000

_CACHE: dict[str, tuple[float, Any]] = {}


def _fetch(url: str, timeout: float) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read(MAX_BYTES)


async def get_bytes(url: str, *, ttl: float, timeout: float = DEFAULT_TIMEOUT) -> bytes | None:
    """Scarica ``url`` (in un thread, senza bloccare l'agente). Cache per ``ttl`` secondi."""
    now = time.monotonic()
    cached = _CACHE.get(url)
    if cached and now - cached[0] < ttl:
        return cached[1]
    try:
        raw = await asyncio.wait_for(asyncio.to_thread(_fetch, url, timeout), timeout + 1)
    except Exception as error:  # noqa: BLE001 - fonte facoltativa
        LOG.info("api.http.unavailable", extra={"url": url[:120], "error": type(error).__name__})
        return cached[1] if cached else None  # meglio un dato vecchio che niente
    _CACHE[url] = (now, raw)
    return raw


async def get_json(url: str, *, ttl: float, timeout: float = DEFAULT_TIMEOUT) -> Any | None:
    raw = await get_bytes(url, ttl=ttl, timeout=timeout)
    if raw is None:
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return None


def with_query(base: str, **params: object) -> str:
    return f"{base}?{urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})}"
