"""Profilo dei medici quando il Ledger non lo manda: lingue e genere per chiave del medico.

Preso dal registro della nostra ASST nella console (``/v1/team/world``, asst-brera, 20/11/2026).
Ogni ASST ha gli stessi medici (h1, h2, h3, s1, s2, c1); cambia solo la "lingua rara" di h3,
indicata qui con ``"*"``.

Uso nell'agente::

    from api import medici
    medici.lingue("asst-forlanini-h2")          # {"it"}
    medici.parla("asst-brera-h1", "en")         # True
    medici.parla("asst-brera-h3", "fa")         # True (lingua rara dell'ASST)
    medici.genere("asst-brera-s2")              # "f"
"""

from __future__ import annotations

REGISTRO: dict[str, dict[str, object]] = {
    "h1": {"lingue": frozenset({"it", "en"}), "genere": "f", "giorni": ("mon", "tue", "wed"), "specialita": "physiatry"},
    "h2": {"lingue": frozenset({"it"}), "genere": "m", "giorni": ("wed", "thu", "fri"), "specialita": "physiatry"},
    "h3": {"lingue": frozenset({"it", "*"}), "genere": "m", "giorni": ("tue", "thu"), "specialita": "physiatry"},
    "s1": {"lingue": frozenset({"it", "en"}), "genere": "m", "giorni": ("mon", "wed", "fri"), "specialita": "cardiology"},
    "s2": {"lingue": frozenset({"it"}), "genere": "f", "giorni": ("tue", "thu"), "specialita": "cardiology"},
    "c1": {"lingue": frozenset({"it", "en"}), "genere": "f", "giorni": ("mon", "tue", "wed", "thu", "fri"), "specialita": "gynecology"},
}


def chiave(doctor_id: str) -> str:
    """``asst-forlanini-h2`` -> ``h2``."""
    return (doctor_id or "").rsplit("-", 1)[-1].lower()


def profilo(doctor_id: str) -> dict[str, object] | None:
    return REGISTRO.get(chiave(doctor_id))


def lingue(doctor_id: str) -> set[str]:
    """Lingue note (senza il segnaposto della lingua rara). Vuoto se il medico è sconosciuto."""
    info = profilo(doctor_id)
    return {code for code in info["lingue"] if code != "*"} if info else set()


def parla(doctor_id: str, lingua: str) -> bool | None:
    """True/False se lo sappiamo, ``None`` se il medico è sconosciuto (in quel caso non escluderlo)."""
    info = profilo(doctor_id)
    if info is None:
        return None
    code = (lingua or "it").lower().replace("_", "-").split("-", 1)[0]
    known = info["lingue"]
    return code in known or ("*" in known and code not in {"it", "en"})


def genere(doctor_id: str) -> str:
    info = profilo(doctor_id)
    return str(info["genere"]) if info else ""
