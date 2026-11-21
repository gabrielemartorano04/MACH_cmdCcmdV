"""ASST care-protocol brain for Milano Agentic City Hackathon 2026.

Modular architecture (loaded into this brain namespace for clean isolation across tests
and full compatibility with city_sdk):
- ``common.py``: constants, transport/dedup, waiters, caching, slot claims, snapshots, rules.
- ``nlp.py``: clause-aware red flags, negations, symptoms, language, preferences.
- ``slots.py``: agenda calendar, doctor/language/accessibility profiles, slot ranking & offers.
- ``gp.py``: General Practitioner (MMG) triage, prescriptions, and P1 renewals.
- ``booking.py``: Booking Centre (CUP) async reads, offers, cross-ASST search, confirmations.
- ``facility.py``: Hospital / Specialist / Family Counseling hold/commit, check-in, reports.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import re
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Hashable
from contextlib import asynccontextmanager
from contextvars import ContextVar
from copy import copy
from datetime import date, datetime, timedelta, timezone
from enum import Enum
from functools import partial
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from city_sdk.city import LEDGER, CapError, City, Message, Need, OutOfScope, clinical, understood

_MODULES = ("common.py", "nlp.py", "slots.py", "gp.py", "booking.py", "facility.py")
_HERE = Path(__file__).resolve().parent
for _module_name in _MODULES:
    _module_path = _HERE / _module_name
    exec(compile(_module_path.read_text(encoding="utf-8"), str(_module_path), "exec"), globals())


def role_of() -> str:
    """The role this process serves, from ``CITY_ROLE`` or the card next to the brain."""

    forced = os.environ.get("CITY_ROLE", "").strip()
    if forced in ROLES:
        return forced
    path = os.environ.get("CITY_CARD", "")
    if not path:
        return ""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError:
        return ""
    return _card_role(text)


async def _case_history(city: City, message: Message) -> list[Message]:
    """Read only this need's mailbox history; never scan the entire inbox when ``need_id`` is absent."""
    if not message.need_id:
        return [message]
    return await city.history(need_id=message.need_id)


async def main(need: Need, city: City) -> None:
    message = city.inbound
    if message is None:
        return
    if message.sender == LEDGER:
        _remember_public_read(city, message)
    if message.sender == LEDGER and first_word(message.text) == "rules":
        _record_rules(city.agent_id, message.text)
    if message.sender == LEDGER and _publish_booking_reply(city.agent_id, message):
        await _continue_bookings(city)
        return
    if _wake_waiters(city, message):
        return
    text = message.text or need.summary
    if text == "__error__":
        raise RuntimeError("application")
    role = role_of()
    parsed_in = understood(message)
    in_fields = fields_of(message.text)
    explicit_emergency = (
        need.is_emergency
        or parsed_in.body.get("is_emergency") is True
        or parsed_in.body.get("red_flag") is True
        or in_fields.get("is_emergency", "").lower() == "true"
        or in_fields.get("red_flag", "").lower() == "true"
    )
    has_booking_ops = bool(
        in_fields.keys() & {"offer_id", "slot_id", "booking_id", "consent_ref", "ledger_ref"}
    )
    allow_free_red_flag = role == "gp" or (
        parsed_in.type == "need.request"
        and _number([message]) is None
        and not has_booking_ops
    )
    if message.sender.startswith("citizen:") and (
        explicit_emergency or (allow_free_red_flag and _analyze_red_flags(text)[0])
    ):
        await _send_emergency(city, message, [message])
        return
    if _is_clinical_request(text):
        raise OutOfScope()
    street = _own_street(city)
    if street and _asks_address(message):
        await city.say(message.sender, f"address={street}")
        return
    procedure = {"hospital": "VIS-FIS", "specialist_care": "VIS-CARD", "family_counseling": "CONS-GIN"}.get(role)
    if procedure and message.sender.startswith("agent:") and first_word(message.text) == "need.request":
        await _respond_to_partner(city, message, procedure)
        return
    if role == "booking_centre":
        await _booking_turn(city, message)
        await _continue_bookings(city)
        return
    key = (city.agent_id, message.need_id or message.msg_id)
    async with _case_gate(_TURN_GATES, key):
        await handle(role, city, message, await _case_history(city, message))


def _asks_address(message: Message) -> bool:
    """True when this turn is a ``data.request`` that names the field ``address``."""

    text = message.text
    if text:
        named = False
        asked = False
        for token in text.split():
            bare = token.strip(".,;:!?()\"'")
            if bare == "data.request":
                named = True
            key, eq, value = bare.partition("=")
            if eq and key == "fields":
                names = {part.strip() for part in value.split(",") if part.strip()}
                asked = asked or "address" in names
        return named and asked
    if message.type != "data.request":
        return False
    raw = message.body.get("fields")
    if isinstance(raw, list):
        return "address" in raw
    if isinstance(raw, str):
        return "address" in {part.strip() for part in raw.replace(",", " ").split() if part.strip()}
    return False


def _own_street(city: City) -> str:
    """This agent's door: the city value, else the street shipped beside the brain."""

    street = getattr(city, "address", "")
    if isinstance(street, str) and street.strip():
        return street.strip()
    env = os.environ.get("CITY_ADDRESS", "").strip()
    if env:
        return env
    path = Path(__file__).with_name("door.txt")
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


async def _send_emergency(city: City, message: Message, chat: list[Message]) -> None:
    agent = city.agent_id
    if _we(chat, agent, "escalate.emergency", to=message.sender, word="escalate.emergency"):
        return
    if _reply_english(chat, message.text):
        reply = (
            "escalate.emergency reason=red_flag "
            "Your symptoms require immediate urgent evaluation. Please call 112 right now "
            "or go to the nearest Emergency Department."
        )
    else:
        reply = (
            "escalate.emergency reason=red_flag "
            "I sintomi descritti richiedono una valutazione urgente immediata: "
            "chiami subito il 112 o si rechi al Pronto Soccorso più vicino."
        )
    await _say(city, message.sender, reply, delivery_key="escalate.emergency")


async def handle(role: str, city: City, message: Message, chat: list[Message]) -> None:
    street = _own_street(city)
    if street and _asks_address(message):
        await city.say(message.sender, f"address={street}")
        return
    if role == "gp":
        await _gp(city, message, chat)
    elif role == "booking_centre":
        await _desk(city, message, chat, hold_self=False, fixed=None)
    elif role == "hospital":
        await _facility(city, message, chat, reports=False, hold_self=False)
    elif role == "specialist_care":
        await _facility(city, message, chat, reports=True, hold_self=False)
    elif role == "family_counseling":
        await _family(city, message, chat)
