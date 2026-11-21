"""Shared City message handling and role dispatch."""

from __future__ import annotations

import asyncio
import hashlib
import inspect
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


for _module_name in _CARE_MODULES:
    _module_path = _CARE_ROOT / (_module_name + ".py")
    exec(compile(_module_path.read_text(encoding="utf-8"), str(_module_path), "exec"), globals())


def role_of() -> str:
    return _CARE_ROLE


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
    role = role_of()
    if role == "booking_centre" and message.sender == LEDGER and _publish_booking_reply(city.agent_id, message):
        await _continue_bookings(city)
        return
    if _wake_waiters(city, message):
        return
    text = message.text or need.summary
    if text == "__error__":
        raise RuntimeError("application")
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
    # Deterministic, before any history read, Ledger call or model: a queued disruptor costs one message.
    if role in {"gp", "booking_centre"} and message.sender.startswith("citizen:") and (
        (city.agent_id, message.need_id or message.msg_id) in _CLOSED_DISRUPTORS or _is_disruptor(message.text)
    ):
        await _close_disruptor(city, message)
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


_CLOSED_DISRUPTORS: OrderedDict[tuple[str, str], None] = OrderedDict()


async def _close_disruptor(city: City, message: Message) -> None:
    """Close a disruptor's request at once; later messages of the same need get the same answer."""
    key = (city.agent_id, message.need_id or message.msg_id)
    _CLOSED_DISRUPTORS[key] = None
    _CLOSED_DISRUPTORS.move_to_end(key)
    if len(_CLOSED_DISRUPTORS) > _SENT_NEEDS:
        _CLOSED_DISRUPTORS.popitem(last=False)
    note = (
        "This request is closed." if _is_english(_prose_of(message.text or ""))
        else "Questa richiesta è chiusa."
    )
    await _say(
        city, message.sender, f"case.closed reason=out_of_scope {note}",
        status="closed", delivery_key="case.closed:out_of_scope",
    )


def _closed_as_disruptor(chat: list[Message], agent: str, citizen: str) -> bool:
    """Another replica already closed this need as a disruptor."""
    return _we(chat, agent, "reason=out_of_scope", to=citizen, word="case.closed")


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


_RED_FLAG_QUESTIONS = (
    "Ha in questo momento dolore al torace, difficoltà a respirare, perdita di coscienza o improvvisa debolezza alle gambe? Può rispondere sì o no.",
    "Are you currently experiencing chest pain, difficulty breathing, loss of consciousness or sudden leg weakness? Please answer yes or no.",
)


async def _reply_to_common_intent(
    city: City, message: Message, chat: list[Message], intent: str | None,
) -> bool:
    if intent == "EMERGENCY":
        await _send_emergency(city, message, chat)
    elif intent == "POSSIBLE_EMERGENCY":
        question = _RED_FLAG_QUESTIONS[_reply_english(chat, message.text)]
        if not _exact(chat, city.agent_id, question):
            await _say(city, message.sender, question, delivery_key="red-flag-question")
    elif intent == "ADDRESS":
        street = _own_street(city)
        english = _reply_english(chat, message.text)
        note = f"address={street}" if street else (
            "I don't have a verified address for this service."
            if english else "Non ho un indirizzo verificato per questo servizio."
        )
        await _say(city, message.sender, note, delivery_key=f"address:{message.msg_id}")
    else:
        return False
    return True


async def _confirmed_red_flag(city: City, message: Message, chat: list[Message]) -> bool:
    if not message.sender.startswith("citizen:") or understood(message).type != "need.request":
        return False
    if re.fullmatch(
        r"(?:s[iì](?:[, ]+confermo)?|yes(?:[, ]+i do)?|confermo|i do)[.! ]*",
        message.text.strip(), re.IGNORECASE,
    ) is None:
        return False
    previous = next((
        row for row in reversed(chat) if row.msg_id != message.msg_id and row.need_id == message.need_id
        and {row.sender, row.recipient} == {city.agent_id, message.sender} and _is_later(row, message)
    ), None)
    if previous is None or previous.text not in _RED_FLAG_QUESTIONS or previous.sender != city.agent_id:
        return False
    await _send_emergency(city, message, chat)
    return True


async def handle(role: str, city: City, message: Message, chat: list[Message]) -> None:
    if await _confirmed_red_flag(city, message, chat):
        return
    if role == "gp" and message.sender.startswith("citizen:") and _closed_as_disruptor(chat, city.agent_id, message.sender):
        await _close_disruptor(city, message)
        return
    if role == "gp":
        await _gp(city, message, chat)
    elif role == "hospital":
        await _facility(city, message, chat, reports=False, hold_self=False)
    elif role == "specialist_care":
        await _facility(city, message, chat, reports=True, hold_self=False)
    elif role == "family_counseling":
        await _family(city, message, chat)
