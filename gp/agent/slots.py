"""Agenda calendar, doctor/language/accessibility profiles, slot ranking, and offer formatting."""

from __future__ import annotations


def _service_language(value: str) -> str:
    return value.lower().replace("_", "-").split("-", 1)[0]


_LANGUAGE_KEYS = ("doctor_lang", "languages", "langs", "lang")


def _normalize_languages(raw: object) -> set[str]:
    if isinstance(raw, str):
        entries = re.split(r"[/,|;]+", raw)
    elif isinstance(raw, (list, tuple, set, frozenset)):
        entries = raw
    else:
        return set()
    return {
        _service_language(item.strip()) for item in entries
        if isinstance(item, str) and re.fullmatch(r"[a-zA-Z]{2,3}(?:[-_][a-zA-Z0-9]+)*", item.strip())
    }


# Team snapshot documented in API/medici.py (Brera, 2026-11-20).
# The deployed image only contains this agent directory. Never match by suffix.
_BRERA_DOCTORS = {
    "asst-brera-h1": (frozenset({"it", "en"}), True, "f"),
    "asst-brera-h2": (frozenset({"it"}), True, "m"),
    "asst-brera-h3": (frozenset({"it", "fa"}), True, "m"),
    "asst-brera-s1": (frozenset({"it", "en"}), True, "m"),
    "asst-brera-s2": (frozenset({"it"}), True, "f"),
    "asst-brera-c1": (frozenset({"it", "en"}), True, "f"),
}


_BRERA_ACCESSIBILITY = {"agent:ndrnnjwxttmb": True}


# Every ASST has the same doctors (kit, Quickstart): h1/h2/s1/s2/c1 speak the same languages everywhere
# (verified in race: partner h1 accepted for English). Only h3 speaks the ASST's rare language, which
# changes per ASST: h3 stays "incomplete" (unknown) unless the Ledger, a partner offer or a refusal tells us.
_STANDARD_DOCTOR_LANGUAGES = {
    "h1": frozenset({"it", "en"}),
    "h2": frozenset({"it"}),
    "s1": frozenset({"it", "en"}),
    "s2": frozenset({"it"}),
    "c1": frozenset({"it", "en"}),
}


# doctor_id -> {language: speaks?}, learnt only for unknown h3 doctors; never overrides explicit Ledger/slot data.
_LEARNED_LANGUAGES: dict[str, dict[str, bool]] = {}


_PARTNER_DOCTORS: dict[str, set[str]] = {}


def _doctor_key(doctor_id: str) -> str:
    return (doctor_id or "").rsplit("-", 1)[-1].lower()


def _learn_language_refusals(chat: list[Message], agent: str, citizen: str, lang: str) -> None:
    """Learn rare-language support only for unknown partner h3 doctors; never override declared profiles."""
    wanted = _service_language(lang) if lang else ""
    if not wanted:
        return
    offers: dict[str, tuple[dict[str, str], bool, str]] = {}
    for index, row in enumerate(chat):
        if row.sender != agent or row.recipient != citizen:
            continue
        is_relaxed = "relaxed=true" in row.text.split()
        options = _offer_options(row.text)
        if options:
            offered_for = _doctor_language(chat[:index])[0] or wanted
            for option in options:
                offers[option["offer_id"]] = (option, is_relaxed, offered_for)
    for row in chat:
        if row.sender != citizen:
            continue
        fields = fields_of(row.text)
        entry = offers.get(fields.get("offer_id", ""))
        if entry is None:
            continue
        option, is_relaxed, offered_for = entry
        doctor_id = option.get("doctor_id", "")
        if not doctor_id or doctor_id in _BRERA_DOCTORS or _doctor_key(doctor_id) in _STANDARD_DOCTOR_LANGUAGES:
            continue
        declared = _declared_languages(option)
        if fields.get("reason") == "lang":
            if declared is not None and offered_for in declared[0]:
                continue
            _LEARNED_LANGUAGES.setdefault(doctor_id, {})[offered_for] = False
        elif (
            first_word(row.text) == "confirm"
            and not is_relaxed
            and offered_for not in {"it", "en"}
            and _doctor_key(doctor_id) == "h3"
        ):
            # Non-relaxed confirm of a partner h3 on a rare language: remember as priority hint for next citizens.
            _LEARNED_LANGUAGES.setdefault(doctor_id, {}).setdefault(offered_for, True)


class LanguageMatch(Enum):
    COMPATIBLE = 1
    UNKNOWN = 2
    INCOMPATIBLE = 3


def _declared_languages(source: dict[str, str]) -> tuple[set[str], bool] | None:
    for key in _LANGUAGE_KEYS:
        raw = source.get(key)
        languages = _normalize_languages(raw) - {"und", "unk", "xxx"}
        if languages:
            tokens = re.split(r"[/,|;]+", raw) if isinstance(raw, str) else raw
            complete = not any(
                isinstance(token, str) and token.strip().lower() in {"*", "?", "unknown", "und", "unk", "xxx"}
                for token in tokens
            )
            return languages, complete
    return None


def _language_profile(slot: dict[str, str], doctor: dict[str, str]) -> tuple[set[str], bool]:
    declared = _declared_languages(slot) or _declared_languages(doctor)
    if declared is not None:
        return declared
    doctor_id = slot.get("doctor_id", "")
    if doctor_id in _BRERA_DOCTORS:
        languages, complete, _ = _BRERA_DOCTORS[doctor_id]
        return set(languages), complete
    learned = {code for code, speaks in _LEARNED_LANGUAGES.get(doctor_id, {}).items() if speaks}
    standard = _STANDARD_DOCTOR_LANGUAGES.get(_doctor_key(doctor_id))
    if standard is not None:
        return set(standard) | learned, True
    if _doctor_key(doctor_id) == "h3":
        return {"it"} | learned, False
    return learned, False


def _languages(slot: dict[str, str], doctor: dict[str, str]) -> set[str]:
    return _language_profile(slot, doctor)[0]


def _language_match(lang: str, languages: set[str], complete: bool) -> LanguageMatch:
    if not lang or _service_language(lang) in languages:
        return LanguageMatch.COMPATIBLE
    return LanguageMatch.INCOMPATIBLE if complete else LanguageMatch.UNKNOWN


def _accessibility(value: object) -> bool | None:
    if value is True or isinstance(value, str) and value.lower() in {"true", "yes", "1"}:
        return True
    if value is False or isinstance(value, str) and value.lower() in {"false", "no", "0"}:
        return False
    return None


def _world_facilities(chat: list[Message]) -> dict[str, dict[str, str]]:
    profiles: dict[str, dict[str, str]] = {}
    for row in chat:
        if row.sender != LEDGER or first_word(row.text) not in {"world", "slots", "catalogue", "facility"}:
            continue
        for line in row.text.splitlines():
            fields = fields_of(line)
            if fields.get("slot_id") or first_word(line) != "facility":
                continue
            identifier = fields.get("agent_id") or fields.get("facility") or fields.get("id")
            if identifier:
                profiles.setdefault(identifier, {}).update(fields)
    return profiles


def _wheelchair_requested(chat: list[Message]) -> bool:
    value = _preference(chat, "wheelchair")
    if _accessibility(value) is not None:
        return _accessibility(value) is True
    return any(
        re.search(r"\b(?:wheelchair|sedia a rotelle|carrozzina)\b", clause, re.IGNORECASE)
        and not _NEGATION_RE.search(clause)
        for row in chat if row.sender.startswith("citizen:")
        for clause in _subclauses(row.text)
    )


def _normalize_gender(raw: str) -> str:
    value = raw.strip().lower()
    if value in {"f", "female", "woman", "donna", "femmina", "femminile"}:
        return "f"
    if value in {"m", "male", "man", "uomo", "maschio", "maschile"}:
        return "m"
    return ""


def _declared_gender(source: dict[str, str]) -> str:
    return _normalize_gender(source.get("doctor_gender", "")) or _normalize_gender(source.get("gender", ""))


def _doctor_gender(slot: dict[str, str], doctor: dict[str, str]) -> str:
    fallback = _BRERA_DOCTORS.get(slot.get("doctor_id", ""))
    return _declared_gender(slot) or _declared_gender(doctor) or (fallback[2] if fallback else "")


def _world_doctors(chat: list[Message]) -> dict[str, dict[str, str]]:
    doctors: dict[str, dict[str, str]] = {}
    for row in chat:
        if row.sender != LEDGER or first_word(row.text) not in {"world", "slots", "catalogue", "doctor", "medico"}:
            continue
        for line in row.text.splitlines():
            fields = fields_of(line)
            is_profile = first_word(line) in {"doctor", "medico"} or (
                "doctor_id" in fields and "slot_id" not in fields
                and bool(fields.keys() & {"gender", "doctor_gender", "doctor_lang", "languages", "langs", "lang", "wheelchair"})
            )
            if is_profile:
                doctor_id = fields.get("doctor_id") or fields.get("id")
                if doctor_id:
                    doctors.setdefault(doctor_id, {}).update(fields)
    return doctors


def _agenda_local(at: datetime) -> datetime:
    try:
        return at.astimezone(ZoneInfo("Europe/Rome"))
    except ZoneInfoNotFoundError:
        return at


def _agenda_now(chat: list[Message]) -> datetime | None:
    """Advance the Ledger's clock sample at 60x, skipping agenda weekends."""
    for row in reversed(chat):
        if row.sender != LEDGER or first_word(row.text) != "agenda":
            continue
        sample = _when(fields_of(row.text).get("agenda_now", ""))
        if sample is None:
            continue
        sampled_at = _when(row.sent_at)
        if sampled_at is None:
            return sample
        elapsed = max(timedelta(), datetime.now(timezone.utc) - sampled_at) * 60
        return _shift_agenda(sample, elapsed)
    return None


def _shift_agenda(sample: datetime, offset: timedelta) -> datetime:
    local = _agenda_local(sample)
    day_start = local.replace(hour=0, minute=0, second=0, microsecond=0)
    days, time_of_day = divmod(local - day_start + offset, timedelta(days=1))
    return _after_agenda_days(day_start, days) + time_of_day


def _booking_window_start(
    chat: list[Message], agent: str, citizen: str, now: datetime, *, renewed_number: str | None,
) -> datetime:
    received = next((
        at for row in chat
        if row.sender == citizen and row.recipient == agent
        and understood(row).type in {"need.request", "data.response"}
        and (renewed_number is None or _number([row]) == renewed_number)
        and (at := _when(row.sent_at)) is not None
    ), None)
    initial_sample = None
    for row in chat:
        if row.sender != LEDGER or first_word(row.text) != "agenda":
            continue
        sample = _when(fields_of(row.text).get("agenda_now", ""))
        if sample is None:
            continue
        initial_sample = initial_sample or sample
        sampled_at = _when(row.sent_at)
        if received is not None and sampled_at is not None:
            return _shift_agenda(sample, (received - sampled_at) * 60)
    return now if renewed_number is not None else initial_sample or now


def _weekday_slot(slot: dict[str, str], at: datetime | None = None) -> bool:
    if at is None:
        at = _when(slot.get("at") or slot.get("agenda_date") or "")
    if at is None or _agenda_local(at).weekday() >= 5:
        return False
    weekend = {"sat", "sun", "sab", "dom"}
    return not any(slot.get(key, "").strip().lower()[:3] in weekend for key in ("day", "agenda_day"))


def _after_agenda_days(now: datetime, days: int) -> datetime:
    deadline = _agenda_local(now)
    step = 1 if days >= 0 else -1
    while days:
        deadline += timedelta(days=step)
        if deadline.weekday() < 5:
            days -= step
    return deadline


def _slot_day(slot: dict[str, str], at: datetime | None = None) -> str:
    if at is None:
        at = _when(slot.get("at") or slot.get("agenda_date") or "")
    if at is not None:
        return ("mon", "tue", "wed", "thu", "fri", "sat", "sun")[_agenda_local(at).weekday()]
    return (slot.get("agenda_day") or slot.get("day") or "").lower()[:3]


def _preference_penalty(
    slot: dict[str, str],
    day: str,
    gender: str | None,
    days: set[str] | None,
    doctor: dict[str, str],
) -> int:
    actual_gender = _doctor_gender(slot, doctor)
    return int(bool(gender and gender != actual_gender)) + int(bool(days and day not in days))


def _priority_deadline(now: datetime, priority: str | None) -> datetime | None:
    if priority == "U":
        end_of_day = _agenda_local(now).replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
        return end_of_day - timedelta(microseconds=1)
    if priority in _DEADLINE_DAYS:
        return now + timedelta(days=_DEADLINE_DAYS[priority])
    return None


def _is_urgent_reserve(slot: dict[str, str]) -> bool:
    return (
        slot.get("urgent_reserve", "").lower() in {"true", "1", "yes"}
        or slot.get("urgent_only", "").lower() in {"true", "1", "yes"}
        or slot.get("reserved", "").lower() in {"true", "1", "yes", "u", "urgent"}
        or slot.get("reserve", "").lower() in {"true", "1", "yes", "u", "urgent"}
    )


def fitting(
    lines: list[str],
    *,
    now: datetime,
    priority: str | None,
    lang: str,
    gender: str | None = None,
    days: set[str] | None = None,
    facility: str | None = None,
    procedure: str | None = None,
    doctors: dict[str, dict[str, str]] | None = None,
    facilities: dict[str, dict[str, str]] | None = None,
    wheelchair: bool = False,
    deadline: datetime | None = None,
    min_lead: timedelta = timedelta(),
) -> list[dict[str, str]]:
    """Rank known eligible slots before presenting them to the citizen."""
    horizon = deadline or _priority_deadline(now, priority)

    chosen: list[tuple[bool, bool, int, bool, bool, datetime, str, dict[str, str]]] = []
    slots: dict[str, dict[str, str]] = {}
    for line in lines:
        slot = fields_of(line)
        if slot.get("slot_id"):
            slots[slot["slot_id"]] = slot
    for slot_id, slot in slots.items():
        doctor_id = slot.get("doctor_id")
        at = _when(slot.get("at") or slot.get("agenda_date") or "")
        if not doctor_id or not slot.get("facility") or not slot.get("procedure") or at is None:
            continue
        if procedure and slot["procedure"] != procedure:
            continue
        if facility and slot["facility"] != facility:
            continue
        free = slot.get("free")
        if free is not None and (free.lower() == "false" or free.lstrip("-").isdigit() and int(free) <= 0):
            continue
        reserved_u = _is_urgent_reserve(slot)
        if reserved_u and priority != "U":
            continue
        lead = _PREFERRED_URGENT_LEAD if priority == "U" else _MIN_LEAD
        expiry = _when(slot.get("expiry", "")) or at
        if not _weekday_slot(slot, at) or min(at, expiry) <= now + min_lead or (horizon is not None and at > horizon):
            continue
        doctor = (doctors or {}).get(doctor_id, {})
        languages, complete = _language_profile(slot, doctor)
        language_match = _language_match(lang, languages, complete)
        if (
            language_match is LanguageMatch.UNKNOWN
            and lang
            and _LEARNED_LANGUAGES.get(doctor_id, {}).get(_service_language(lang)) is False
        ):
            continue  # only filter unknown h3 doctors already refused with reason=lang; never override declared profiles
        if language_match is LanguageMatch.INCOMPATIBLE:
            continue
        facility_profile = (facilities or {}).get(slot["facility"], {})
        access = _accessibility(slot.get("wheelchair"))
        if access is None:
            access = _accessibility(facility_profile.get("wheelchair"))
        if access is None:
            access = _BRERA_ACCESSIBILITY.get(slot["facility"])
        if wheelchair and access is not True:
            continue
        if access is True:
            slot["wheelchair"] = "true"
        if languages:
            slot["doctor_lang"] = slot["languages"] = "/".join(sorted(languages, key=lambda code: (code != "it", code)))
        actual_gender = _doctor_gender(slot, doctor)
        if actual_gender:
            slot["doctor_gender"] = actual_gender
        elif gender:
            slot["gender_unverified"] = "true"
        if language_match is LanguageMatch.UNKNOWN:
            slot["language_unverified"] = "true"
        near_lead = min(at, expiry) <= now + lead
        if near_lead:
            slot["near_lead"] = "true"
        penalty = _preference_penalty(slot, _slot_day(slot, at), gender, days, doctor)
        # In cloud mode (agenda rate=60x -> 10 real min = 10 agenda hours), prefer slots with enough
        # survival runway to still be in the future when the citizen confirms and the facility holds.
        if os.environ.get("CITY_ENV") == "cloud":
            safe_runway = (
                timedelta(hours=2) if priority == "U"
                else timedelta(hours=8) if priority == "B"
                else timedelta(hours=12)
            )
            short_runway = (at - now) < safe_runway
        else:
            short_runway = (at - now) < _PREFERRED_LEAD
        # For U priority, prefer urgent-reserved slots first to preserve ordinary capacity for B/D.
        prefer_reserve = not (priority == "U" and reserved_u)
        chosen.append((
            language_match is LanguageMatch.UNKNOWN, near_lead, penalty,
            short_runway, prefer_reserve, at, slot_id, slot,
        ))
    chosen.sort(key=lambda item: item[:7])
    return [slot for _, _, _, _, _, _, _, slot in chosen]


def _diverse_offers(
    slots: list[dict[str, str]],
    *,
    gender: str | None,
    days: set[str] | None,
    doctors: dict[str, dict[str, str]],
    for_citizen: bool = False,
    contended: set[str] | frozenset[str] = frozenset(),
) -> list[dict[str, str]]:
    """Prefer the best matches, then slots no other open case holds, then different days and doctors."""
    remaining = list(slots)
    if for_citizen:
        # The citizen can choose the earliest slot regardless of the order of our lines.
        remaining = [
            slot for slot in slots if slot.get("near_lead") != "true" and slot.get("language_unverified") != "true"
        ] or remaining
    selected: list[dict[str, str]] = []
    seen_days: set[str] = set()
    seen_doctors: set[str] = set()
    seen_genders: set[str] = set()
    seen_pairs: set[tuple[str, str]] = set()
    while remaining and len(selected) < _OFFER_LIMIT:
        def rank(slot: dict[str, str]) -> tuple[bool, bool, int, bool, int]:
            day = _slot_day(slot)
            doctor_id = slot["doctor_id"]
            doctor = doctors.get(doctor_id, {})
            actual = _doctor_gender(slot, doctor)
            pair = (day, actual) if day and actual else None
            diversity = (
                (2 if pair is not None and pair not in seen_pairs else 0)
                + int(day not in seen_days)
                + int(doctor_id not in seen_doctors)
                + int(bool(actual and actual not in seen_genders))
            )
            return (
                slot.get("language_unverified") == "true",
                slot.get("near_lead") == "true",
                _preference_penalty(slot, day, gender, days, doctor),
                slot["slot_id"] in contended,
                -diversity,
            )

        slot = min(remaining, key=rank)
        remaining.remove(slot)
        selected.append(slot)
        day = _slot_day(slot)
        actual = _doctor_gender(slot, doctors.get(slot["doctor_id"], {}))
        seen_days.add(day)
        seen_doctors.add(slot["doctor_id"])
        seen_genders.add(actual)
        if day and actual:
            seen_pairs.add((day, actual))
    return selected


def _slot_search_history(chat: list[Message]) -> list[Message]:
    for index in range(len(chat) - 1, -1, -1):
        row = chat[index]
        fields = fields_of(row.text) if row.recipient == LEDGER and first_word(row.text) == "world" else {}
        if fields.get("page") == "1" and "day" not in fields:
            return chat[index:]
    return chat


def _all_slot_pages(chat: list[Message]) -> list[str]:
    return [
        row.text
        for row in _slot_search_history(chat)
        if row.sender == LEDGER and first_word(row.text) in {"slots", "world"}
        and (fields_of(row.text.splitlines()[0]).get("page")
             or "slot_id=" in row.text or "slots=" in row.text)
    ]


def _latest_slots(chat: list[Message]) -> str | None:
    pages = _all_slot_pages(chat)
    return pages[-1] if pages else None


def _page(text: str) -> tuple[int, int]:
    raw = fields_of(text.splitlines()[0] if text else "").get("page", "")
    left, _, right = raw.partition("/")
    if left.isdigit() and right.isdigit():
        return int(left), int(right)
    return 1, 1


def _offer_options(text: str) -> list[dict[str, str]]:
    if first_word(text) != "offer":
        return []
    return [fields for line in text.splitlines() if (fields := fields_of(line)).get("offer_id")]


def _offer_groups(chat: list[Message], agent: str, citizen: str) -> list[Message]:
    """Keep one history entry per genuinely new batch, in mailbox order."""
    groups = []
    seen_slots: set[str] = set()
    seen_triggers: set[str] = set()
    for row in chat:
        if row.sender != agent or row.recipient != citizen:
            continue
        slots = {option["slot_id"] for option in _offer_options(row.text) if option.get("slot_id")}
        if not slots:
            continue
        trigger = fields_of(row.text).get("offer_trigger") or ""
        if (slots - seen_slots) or (trigger and trigger not in seen_triggers):
            groups.append(row)
            seen_slots.update(slots)
            if trigger:
                seen_triggers.add(trigger)
    return groups


def _offered(chat: list[Message], agent: str) -> set[str]:
    return {
        option["slot_id"]
        for row in chat if row.sender == agent and row.recipient.startswith("citizen:")
        for option in _offer_options(row.text) if option.get("slot_id")
    }


def _booking_slots(chat: list[Message], agent: str, citizen: str) -> tuple[set[str], set[str]]:
    by_offer = {
        option["offer_id"]: option["slot_id"]
        for row in chat if row.sender == agent and row.recipient == citizen
        for option in _offer_options(row.text) if option.get("slot_id")
    }
    confirmed: set[str] = set()
    cancelled: set[str] = set()
    for row in chat:
        if row.sender != agent:
            continue
        fields = fields_of(row.text)
        kind = first_word(row.text)
        if (kind == "confirm" and row.recipient.startswith("agent:")) or (kind == "hold" and row.recipient == LEDGER):
            offer_id = fields.get("local_offer_id") or fields.get("offer_id")
            slot_id = by_offer.get(offer_id)
            if slot_id and fields.get("slot_id") == slot_id:
                confirmed.add(slot_id)
        elif kind == "cancel" and row.recipient == citizen:
            slot_id = by_offer.get(fields.get("offer_id"))
            if slot_id:
                cancelled.add(slot_id)
    return confirmed, cancelled


async def _facility_addresses(
    city: City, facility_ids: set[str], procedure: str
) -> dict[str, str]:
    addresses: dict[str, str] = {}
    if city.agent_id in facility_ids:
        street = _own_street(city)
        if street:
            addresses[city.agent_id] = street
    other_ids = facility_ids - {city.agent_id}
    service = _FACILITY_SERVICES.get(procedure)
    if not service or not other_ids:
        return addresses
    for peer in await _peers_for(city, service):
        if peer.agent_id in other_ids and peer.address and peer.address.label:
            addresses[peer.agent_id] = " ".join(peer.address.label.split())[:100]
    return addresses


def _appointment_note(
    slot: dict[str, str], street: str, *, english: bool, include_checkin: bool = True,
) -> str:
    at = _when(slot.get("at") or slot.get("agenda_date") or "")
    if at is None:
        return street
    try:
        local = at.astimezone(ZoneInfo("Europe/Rome"))
    except ZoneInfoNotFoundError:
        base = f"{at:%d/%m %H:%M %z}"
        return f"{base} · {street}" if street else base
    weekdays = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun") if english else (
        "lun", "mar", "mer", "gio", "ven", "sab", "dom"
    )
    day = f"{weekdays[local.weekday()]} {local:%d/%m}"
    note = f"{day} {'at' if english else 'alle'} {local:%H:%M}"
    if street:
        note += f" · {street}"
    if include_checkin and 8 <= local.hour < 18:
        window = "08:00–13:00" if local.hour < 13 else "13:00–18:00"
        note += f" · check-in {window}"
    return note


async def _receipt_text(
    city: City,
    booking_id: str,
    ledger_ref: str,
    slot: dict[str, str],
    *,
    english: bool,
) -> str:
    facility_id = slot.get("facility", "")
    addresses = await _facility_addresses(city, {facility_id}, slot.get("procedure", ""))
    appointment = _appointment_note(slot, addresses.get(facility_id, ""), english=english)
    note = "Your appointment is confirmed." if english else "Il suo appuntamento è confermato."
    if appointment:
        note += f" {appointment}."
    note += " Keep this receipt for check-in." if english else " Conservi questa ricevuta per il check-in."
    return f"booking.receipt booking_id={booking_id} ledger_ref={ledger_ref} {note}"


def _offer_line(slot: dict[str, str], number: str | None, priority: str | None) -> str:
    at = slot.get("at") or slot.get("agenda_date") or ""
    day = _slot_day(slot)
    parts = [
        f"offer_id=of-{slot['slot_id']}",
        f"slot_id={slot['slot_id']}",
        f"doctor_id={slot['doctor_id']}",
        f"facility={slot['facility']}",
        f"procedure={slot['procedure']}",
        f"agenda_date={at}",
        f"expiry={slot['expiry'] if _when(slot.get('expiry', '')) is not None else at}",
    ]
    if day:
        parts.append(f"agenda_day={day}")
    if priority:
        parts.append(f"priority={priority}")
    if number:
        parts.append(f"prescription_number={number}")
    if slot.get("request_id"):
        parts.append(f"request_id={slot['request_id']}")
    if slot.get("partner_offer_id"):
        parts.append(f"partner_offer_id={slot['partner_offer_id']}")
    languages = slot.get("doctor_lang")
    if languages:
        parts.append(f"doctor_lang={languages}")
    if slot.get("wheelchair") == "true":
        parts.append("wheelchair=true")
    if _is_urgent_reserve(slot):
        parts.append("urgent_reserve=true")
    return " ".join(parts)


def _combined_offer_message(
    slots: list[dict[str, str]],
    number: str | None,
    priority: str | None,
    *,
    english: bool,
    alternate_days_or_doctor: bool = False,
    addresses: dict[str, str] | None = None,
    trigger: str = "",
    relaxed: bool = False,
    deadline: datetime | None = None,
) -> str:
    """Put all proposed slots in ONE message so the citizen chooses in the same turn (e19)."""

    unique_streets = {
        street for slot in slots if (street := (addresses or {}).get(slot["facility"], ""))
    }
    shared_street = next(iter(unique_streets)) if len(unique_streets) == 1 and len(slots) > 1 else ""
    lines = []
    for slot in slots:
        tokens = _offer_line(slot, number, priority)
        street = "" if shared_street else (addresses or {}).get(slot["facility"], "")
        details = _appointment_note(slot, street, english=english, include_checkin=len(slots) <= 2)
        if slot.get("language_unverified") == "true":
            details += " · lang?" if english else " · lingua?"
        if slot.get("gender_unverified") == "true":
            details += " · gender?" if english else " · genere?"
        lines.append(f"{tokens} · {details}" if details else tokens)
    act = f"offer offer_trigger={trigger}" if trigger else "offer"
    if deadline is not None:
        act += f" booking_deadline={deadline.isoformat()}"
    if relaxed:
        if alternate_days_or_doctor:
            header = (
                "I could not find an appointment that meets your requirements. "
                "These are times to consider if your requirements change."
                if english else
                "Non ho trovato un appuntamento compatibile con i requisiti. "
                "Può valutare questi orari se i requisiti cambiano."
            )
        else:
            header = (
                "No appointment is free within your priority deadline. This is the closest alternative, after the deadline."
                if english else
                "Non ci sono appuntamenti liberi entro la scadenza della sua priorità. Questa è l’alternativa più vicina, oltre la scadenza."
            )
        footer = (
            "This is for information only. I cannot book it with the current requirements."
            if english else "La proposta è indicativa. Con i requisiti attuali non posso prenotarla."
        )
        act += " relaxed=true bookable=false"
        while lines and len("\n".join([act, *lines, header, footer])) > 2000:
            lines.pop()
        return "\n".join([act, *lines, header, footer]) if lines else ""
    place = f" ({shared_street})" if shared_street else ""
    if english:
        header = (
            f"Available options{place} (some preferences unconfirmed)."
            if alternate_days_or_doctor else f"Available appointments selected for you{place}."
        )
        footer = "Choose the slot you prefer; I will confirm it with the facility."
    else:
        header = (
            f"Proposte disponibili{place} (alcune preferenze non confermate)."
            if alternate_days_or_doctor else f"Ho selezionato questi appuntamenti per lei{place}."
        )
        footer = "Scelga l’orario preferito: mi occupo io della conferma con la struttura."
    # Keep every field group together and within the City message limit.
    while lines and len("\n".join([act, *lines, header, footer])) > 2000:
        lines.pop()
    return "\n".join([act, *lines, header, footer]) if lines else ""


def _our_offer(chat: list[Message], agent: str, offer_id: str) -> dict[str, str]:
    token = f"offer_id={offer_id}"
    for row in chat:
        if row.sender != agent or "offer" not in words(row.text):
            continue
        for line in row.text.splitlines():
            if token in line.split():
                return fields_of(line)
    return {}
