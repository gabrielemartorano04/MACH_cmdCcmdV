"""Facility & Family Counseling brain: partner search, hold/commit, check-in, reports, follow-up."""

from __future__ import annotations


async def _answer_partner_search(
    city: City, message: Message, chat: list[Message], *, procedure_supported: str,
) -> str | None:
    criteria = fields_of(message.text)
    procedure, priority = criteria.get("procedure", ""), criteria.get("priority", "")
    request_id = criteria.get("request_id")
    supported = procedure_supported
    if (
        not message.need_id or message.recipient != city.agent_id
        or not _valid_token(request_id) or procedure != supported
        or criteria.get("service_type") != _FACILITY_SERVICES[supported] or priority not in {"U", "B", "D", "P"}
    ):
        return
    agent = city.agent_id
    request_token = f"request_id={request_id}"
    if any(_we(chat, agent, request_token, to=message.sender, word=act) for act in ("offer", "cancel")):
        return None
    mach = f"mach={MACH_VERSION}"
    if priority == "P":
        return f"cancel {mach} reason=no_availability {request_token}"
    # MACH-1.3 R4: the asker's window (after= or earliest=, deadline=), when it sends one.
    asked_after = _window_time(criteria.get("after") or criteria.get("earliest") or "")
    asked_deadline = _window_time(criteria.get("deadline", ""))
    # With the relay taking minutes, a fresh Ledger read would not land inside our reply budget:
    # answer from the last agenda and slot pages we hold, and refresh them in the background.
    snapshot = _partner_snapshot(city, procedure)
    stale = snapshot is not None
    if snapshot is not None:
        rows, age = snapshot
        chat = _merge_history(chat, rows)
        if age > _SNAPSHOT_REFRESH_AGE:
            await _refresh_partner_snapshot(city, procedure)
    else:
        chat = await _availability(city, message, chat, procedure)
    now = _agenda_now(chat)
    scoped_missing = False
    if now is not None:
        deadline = asked_deadline or _priority_deadline(now, priority)
        min_lead = max(timedelta(), asked_after - now) if asked_after is not None else timedelta()
        slot_pages = _all_slot_pages(chat)
        scoped = None
        if not stale and deadline is not None and any(_page(page)[1] > _MAX_PAGE for page in slot_pages):
            first_day, last_day = _agenda_local(now).date(), _agenda_local(deadline).date()
            dates = [first_day + timedelta(days=i) for i in range((last_day - first_day).days + 1)]
            days = [date.isoformat() for date in dates if date.weekday() < 5]
            # Reserve time for the unfiltered fallback if the Ledger cannot resolve the day filter.
            try:
                async with asyncio.timeout(_PARTNER_RESPONSE_SECONDS / 2):
                    scoped = await _world_days(city, message, chat, procedure, days, refresh=False)
            except TimeoutError:
                pass
            scoped_missing = scoped is None
        fetched_pages: set[int] = set()
        lost = _lost_slots(agent)
        for _ in range(_MAX_PAGE if scoped is None and not stale else 0):
            slot_pages = _all_slot_pages(chat)
            page_nums = [_page(p) for p in slot_pages]
            fetched_pages.update(p for p, _ in page_nums)
            latest_totals = [t for p, t in page_nums if p == 1]
            total = latest_totals[-1] if latest_totals else max((t for _, t in page_nums), default=1)
            known_max = _known_world_max_page(agent, procedure)
            if known_max is not None:
                total = min(total, known_max)
            lines = [line for page in slot_pages for line in page.splitlines()]
            slots = [
                slot for slot in fitting(
                    lines, now=now, priority=priority, lang=criteria.get("lang", ""),
                    procedure=procedure, facility=agent, doctors=_world_doctors(chat),
                    facilities=_world_facilities(chat), wheelchair=criteria.get("wheelchair") == "true",
                    deadline=deadline, min_lead=min_lead,
                )
                if slot["slot_id"] not in lost
            ]
            verified = [slot for slot in slots if slot.get("language_unverified") != "true"]
            if len(verified) >= _OFFER_LIMIT:
                break
            replies = await _next_slot_pages(city, message, chat, procedure, fetched_pages, total)
            if not replies:
                break
            chat = _merge_history(chat, replies)
        if scoped is not None:
            chat = _merge_history(chat, scoped)
            slot_pages = [row.text for row in scoped]
        else:
            slot_pages = _all_slot_pages(chat)
        lines = [line for page in slot_pages for line in page.splitlines()]
        chat = await _booking_metadata(
            city, message, chat, lines, procedure, lang=criteria.get("lang", ""),
            gender=None, facility=agent, wheelchair=criteria.get("wheelchair") == "true",
        )
        doctors = _world_doctors(chat)
        slots = [
            slot for slot in fitting(
                lines, now=_agenda_now(chat) or now, priority=priority, lang=criteria.get("lang", ""),
                procedure=procedure, facility=agent, doctors=doctors, facilities=_world_facilities(chat),
                wheelchair=criteria.get("wheelchair") == "true", deadline=deadline, min_lead=min_lead,
            )
            if slot["slot_id"] not in lost
        ]
        batch = _diverse_offers(slots, gender=None, days=None, doctors=doctors)
        offers: list[str] = []
        for slot in batch:
            gender = _doctor_gender(slot, doctors.get(slot["doctor_id"], {}))
            line = f"offer {_offer_line(slot, None, priority)} {mach} {request_token}"
            if gender:
                line += f" doctor_gender={gender}"
            if len("\n".join([*offers, line])) <= 2000:
                offers.append(line)
        if offers:
            return "\n".join(offers)
        if asked_after is not None or asked_deadline is not None:
            # Nothing inside the asker's window: say whether we have slots outside it (MACH-1.3 cancel codes).
            outside = fitting(
                lines, now=_agenda_now(chat) or now, priority=priority, lang=criteria.get("lang", ""),
                procedure=procedure, facility=agent, doctors=doctors, facilities=_world_facilities(chat),
                wheelchair=criteria.get("wheelchair") == "true", deadline=now + timedelta(days=30), min_lead=min_lead,
            )
            later = sorted(
                at for slot in outside
                if (at := _when(slot.get("at") or slot.get("agenda_date") or "")) is not None
                and (deadline is None or at > deadline)
            )
            if outside:
                next_free = f" next_free={_window_text(later[0])}" if later else ""
                return f"cancel {mach} reason=outside_window {request_token}{next_free}"
    reason = "no_availability" if not scoped_missing and now is not None and _latest_slots(chat) is not None else "facility_unavailable"
    return f"cancel {mach} reason={reason} {request_token}"


def _facility_turn(message: Message) -> bool:
    head = first_word(message.text)
    if message.sender == LEDGER and head in {"held", "committed", "checked_in", "reported"}:
        return True
    if message.sender == LEDGER and any(_refuses(message.text, op) for op in ("hold", "commit")):
        return True
    if understood(message).type == "checkin" and message.sender.startswith("citizen:"):
        return True
    if head == "cancel" and message.sender.startswith("agent:"):
        return fields_of(message.text).get("reason") == "patient_withdrawal"
    return understood(message).type == "confirm" and (
        message.sender.startswith("agent:") or message.sender.startswith("citizen:")
    )


async def _family(city: City, message: Message, chat: list[Message]) -> None:
    if _facility_turn(message) or (
        message.sender.startswith("agent:") and first_word(message.text) == "need.request"
    ) or (message.sender.startswith("citizen:") and _pending_facility_consent(chat, city.agent_id, message)):
        await _facility(city, message, chat, reports=False, hold_self=True)
        return
    await _desk(city, message, chat, hold_self=True, fixed="CONS-GIN")


_PARTNER_ANSWERS: set[tuple[str, str, str, str]] = set()


async def _respond_to_partner(city: City, message: Message, procedure: str) -> None:
    criteria = fields_of(message.text)
    request_id = criteria.get("request_id")
    if (
        not message.need_id or message.recipient != city.agent_id or not _valid_token(request_id)
        or criteria.get("priority") not in {"U", "B", "D", "P"}
    ):
        return
    # MACH-1.3 R1: a search we cannot serve still gets a fast, explicit "no", never silence.
    offered_here = (
        criteria.get("procedure") == procedure
        and criteria.get("service_type") == _FACILITY_SERVICES[procedure]
    )
    key = (city.agent_id, message.sender, message.need_id, request_id)
    if key in _PARTNER_ANSWERS:
        return
    _PARTNER_ANSWERS.add(key)
    try:
        try:
            async with asyncio.timeout(_PARTNER_RESPONSE_SECONDS):
                chat = await city.history(need_id=message.need_id)
                if offered_here:
                    answer = await _answer_partner_search(city, message, chat, procedure_supported=procedure)
                elif _we(chat, city.agent_id, f"request_id={request_id}", to=message.sender, word="cancel"):
                    answer = None
                else:
                    answer = f"cancel mach={MACH_VERSION} reason=procedure_not_offered request_id={request_id}"
        except (CapError, TimeoutError):
            answer = f"cancel mach={MACH_VERSION} reason=facility_unavailable request_id={request_id}"
        if answer:
            try:
                async with asyncio.timeout(1.5):
                    await _say(city, message.sender, answer)
            except TimeoutError:
                _LOG.info("care.partner.reply_timeout")
    finally:
        _PARTNER_ANSWERS.discard(key)


async def _cancel_facility_booking(city: City, message: Message, chat: list[Message]) -> None:
    booking_id = fields_of(message.text).get("booking_id")
    if not message.need_id or not _valid_token(booking_id):
        return
    agent = city.agent_id
    receipt = next((
        fields for row in reversed(chat)
        if row.need_id == message.need_id and row.sender == agent and row.recipient == message.sender
        and first_word(row.text) == "booking.receipt" and _is_later(row, message)
        and (fields := fields_of(row.text)).get("booking_id") == booking_id
        and fields.get("ledger_ref")
    ), None)
    if receipt is None:
        return
    committed = next((
        row for row in reversed(chat)
        if row.need_id == message.need_id and row.sender == LEDGER and first_word(row.text) == "committed"
        and (fields := fields_of(row.text)).get("booking_id") == booking_id
        and fields.get("ledger_ref") == receipt["ledger_ref"]
    ), None)
    hold_id = _committed_hold(chat, agent, committed) if committed is not None else ""
    if not _valid_token(hold_id):
        return
    token = f"hold_id={hold_id}"
    if not _we(chat, agent, token, to=LEDGER, word="cancel"):
        await _say(city, LEDGER, f"cancel {token}", delivery_key=f"cancel-hold:{hold_id}")


async def _facility(
    city: City,
    message: Message,
    chat: list[Message],
    *,
    reports: bool,
    hold_self: bool,
) -> None:
    head = first_word(message.text)
    if message.sender == LEDGER and head == "held":
        await _on_held(city, message, chat, hold_self=hold_self)
    elif message.sender == LEDGER and head == "committed":
        await _on_committed(city, message, chat)
    elif message.sender == LEDGER and any(_refuses(message.text, op) for op in ("hold", "commit")):
        await _on_refused(city, message, chat, hold_self=hold_self)
    elif message.sender == LEDGER and head == "checked_in":
        await _on_checked_in(city, message, chat, reports=reports)
    elif message.sender == LEDGER and head == "reported":
        await _on_reported(city, message, chat)
    elif reports and message.sender == LEDGER and head == "prescribed":
        await _resume_follow_up(city, message, chat)
    elif message.sender.startswith("agent:") and head == "need.request":
        procedure = "CONS-GIN" if hold_self else "VIS-CARD" if reports else "VIS-FIS"
        await _respond_to_partner(city, message, procedure)
    elif message.sender.startswith("agent:") and head == "cancel":
        if fields_of(message.text).get("reason") == "patient_withdrawal":
            await _cancel_facility_booking(city, message, chat)
    elif message.sender.startswith("citizen:") and await _facility_consent(city, message, chat, hold_self):
        return
    elif understood(message).type == "checkin" and message.sender.startswith("citizen:"):
        await _on_checkin(city, message, chat, reports=reports)
    elif understood(message).type == "confirm":
        await _on_confirm(city, message, chat, hold_self=hold_self)
    elif reports and message.sender.startswith("citizen:") and _has_pending_report_consent(chat, city.agent_id, message.sender):
        await _report_consent(city, message, chat)
    elif message.sender.startswith("citizen:") and await _facility_reminder(city, message, chat):
        return
    elif reports and message.sender.startswith("citizen:"):
        await _report_consent(city, message, chat)


def _has_pending_report_consent(chat: list[Message], agent: str, citizen: str) -> bool:
    for row in reversed(chat):
        if row.sender != agent or row.recipient != citizen:
            continue
        if first_word(row.text) == "consent" and fields_of(row.text).get("purpose") == "report_sharing":
            booking_id = fields_of(row.text).get("booking_id")
            if booking_id and not _we(chat, agent, f"booking_id={booking_id}", to=LEDGER, word="report"):
                return True
            return False
    return False


async def _facility_reminder(city: City, message: Message, chat: list[Message]) -> bool:
    """A citizen asks the facility for booking details (e.g. "Which ledger_ref?"): resend booking.receipt."""
    if understood(message).type in {"consent", "checkin", "confirm", "data.response"}:
        return False
    committed = next((
        fields_of(row.text) for row in reversed(chat)
        if row.sender == LEDGER and first_word(row.text) == "committed"
        and fields_of(row.text).get("booking_id") and fields_of(row.text).get("ledger_ref")
    ), None)
    if committed is None:
        return False
    already_checked_in = _we(chat, city.agent_id, f"booking_id={committed['booking_id']}", to=message.sender, word="checkin")
    asks_receipt = bool(re.search(r"\b(?:ledger_ref|booking_id|receipt|ricevuta|riferiment\w*|codice)\b", message.text, re.I))
    if already_checked_in and not asks_receipt:
        return False
    english = _reply_english(chat, message.text)
    note = (
        "Here are your booking details again: use them for the check-in when you arrive."
        if english else "Le riporto i dati della prenotazione: li usi per il check-in quando arriva in struttura."
    )
    await _say(
        city, message.sender,
        f"booking.receipt booking_id={committed['booking_id']} ledger_ref={committed['ledger_ref']} {note}",
        delivery_key=f"reminder:{message.msg_id}",
    )
    return True


def _booking_of(chat: list[Message], agent: str, slot_id: str) -> tuple[str, str, str | None]:
    """Who asked us to book this slot, the consent, and the prescription, if we have them."""

    token = f"slot_id={slot_id}"
    sender = ""
    consent = ""
    number: str | None = None
    for row in chat:
        if token not in row.text.split():
            continue
        fields = fields_of(row.text)
        if "confirm" in words(row.text) and row.sender not in (LEDGER, agent):
            sender = row.sender
            consent = fields.get("consent_ref", consent)
            number = fields.get("prescription_number") or number
        if row.sender == agent and "hold" in words(row.text):
            consent = fields.get("consent_ref", consent)
            number = fields.get("prescription_number") or number
            sender = sender or fields.get("citizen", "")
    return sender, consent, number


def _hold_slot(chat: list[Message], agent: str, hold_id: str) -> str:
    token = f"hold_id={hold_id}"
    for row in chat:
        if token in row.text.split() and (row.sender == agent or row.sender == LEDGER):
            slot = fields_of(row.text).get("slot_id", "")
            if slot:
                return slot
    return ""


def _our_commit(chat: list[Message], agent: str, hold_id: str) -> bool:
    """A commit we actually sent. The ledger's held line also contains the word commit."""

    token = f"hold_id={hold_id}"
    for row in chat:
        if row.sender != agent or row.recipient != LEDGER:
            continue
        if row.text.strip().startswith("commit ") and token in row.text.split():
            return True
    return False


async def _finish_hold(
    city: City, message: Message, chat: list[Message], slot: str, *, hold_self: bool,
    send: Callable[[], Awaitable[bool]] | None = None,
) -> None:
    found = await _await_line(city, message.need_id, chat, "held", f"slot_id={slot}", op="hold", send=send)
    if found is None:
        return
    reply, fresh = found
    if first_word(reply.text) == "refused":
        await _on_refused(city, reply, fresh, hold_self=hold_self)
    else:
        await _on_held(city, reply, fresh, hold_self=hold_self)


def _committed_hold(chat: list[Message], agent: str, reply: Message, *, pending: str = "") -> str:
    fields = fields_of(reply.text)
    explicit = fields.get("hold_id")
    booking_id = fields.get("booking_id", "")
    slot = fields.get("slot_id")
    commits = {
        hold_id for row in chat
        if row.sender == agent and row.recipient == LEDGER
        and first_word(row.text) == "commit" and _is_later(row, reply)
        and (hold_id := fields_of(row.text).get("hold_id"))
    }
    if pending:
        commits.add(pending)
    if explicit:
        return explicit if explicit in commits else ""
    if booking_id in commits:
        return booking_id
    candidates = []
    for hold_id in commits:
        held_slot = _hold_slot(chat, agent, hold_id)
        if held_slot and (not slot or held_slot == slot):
            candidates.append(hold_id)
    return candidates[0] if len(candidates) == 1 else ""


async def _on_held(
    city: City, message: Message, chat: list[Message], *, hold_self: bool,
) -> None:
    fields = fields_of(message.text)
    hold_id = fields.get("hold_id", "")
    slot = fields.get("slot_id", "")
    if not hold_id or not slot:
        return
    sent_hold = next((
        fields_of(row.text) for row in reversed(chat)
        if row.sender == city.agent_id and row.recipient == LEDGER
        and first_word(row.text) == "hold" and fields_of(row.text).get("slot_id") == slot
        and _is_later(row, message)
    ), {})
    consent = sent_hold.get("consent_ref")
    if not consent:
        return
    send = None
    if not _our_commit(chat, city.agent_id, hold_id):
        parts = ["commit", f"hold_id={hold_id}", f"consent_ref={consent}", f"fence={fields.get('fence', '1')}"]
        if sent_hold.get("prescription_number"):
            parts.append(f"prescription_number={sent_hold['prescription_number']}")
        send = partial(_say, city, LEDGER, " ".join(parts), delivery_key=f"commit:{hold_id}")

    def matches(row: Message) -> bool:
        reply_slot = fields_of(row.text).get("slot_id")
        return (
            (not reply_slot or reply_slot == slot) and _is_later(message, row)
            and _committed_hold(chat, city.agent_id, row, pending=hold_id) == hold_id
        )

    found = await _await_line(
        city, message.need_id, chat, "committed", f"hold_id={hold_id}", op="commit",
        refusal_token=f"slot_id={slot}", matches_success=matches, send=send,
    )
    if found is None:
        return
    reply, fresh = found
    if first_word(reply.text) == "refused":
        await _on_refused(city, reply, fresh, hold_self=hold_self)
    else:
        await _on_committed(city, reply, fresh)


async def _on_committed(city: City, message: Message, chat: list[Message]) -> None:
    fields = fields_of(message.text)
    booking_id = fields.get("booking_id", "")
    ledger_ref = fields.get("ledger_ref", "")
    hold_id = _committed_hold(chat, city.agent_id, message)
    if not booking_id or not ledger_ref or not hold_id:
        return
    held_slot = _hold_slot(chat, city.agent_id, hold_id)
    slot = fields.get("slot_id") or held_slot
    if held_slot and slot != held_slot:
        return
    sender, _, _ = _booking_of(chat, city.agent_id, slot) if slot else ("", "", None)
    target = sender or _citizen(chat)
    if not target:
        return
    token = f"booking_id={booking_id}"
    if _we(chat, city.agent_id, token, to=target, word="booking.receipt"):
        return
    if target.startswith("citizen:"):
        details = dict(fields)
        for row in reversed(chat):
            if row.sender != city.agent_id or first_word(row.text) != "offer":
                continue
            option = next(
                (fields_of(line) for line in row.text.splitlines() if f"slot_id={slot}" in line.split()),
                {},
            )
            if option:
                details.update(option)
                break
        details["facility"] = city.agent_id
        text = await _receipt_text(city, booking_id, ledger_ref, details, english=_reply_english(chat))
        await _say(city, target, text, delivery_key=f"booking.receipt:{booking_id}")
    else:
        confirmation = next(
            (fields_of(row.text) for row in reversed(chat)
             if row.sender == target and row.recipient == city.agent_id
             and first_word(row.text) == "confirm" and fields_of(row.text).get("slot_id") == slot),
            {},
        )
        details = f" slot_id={slot}" if slot else ""
        if confirmation.get("offer_id"):
            details += f" offer_id={confirmation['offer_id']}"
        await _say(
            city, target, f"booking.receipt booking_id={booking_id} ledger_ref={ledger_ref}{details}",
            delivery_key=f"booking.receipt:{booking_id}",
        )


async def _on_refused(
    city: City, message: Message, chat: list[Message], *, hold_self: bool
) -> None:
    agent = city.agent_id
    case = chat[:chat.index(message)] if message in chat else chat
    refused = fields_of(message.text)
    refused_slot = refused.get("slot_id") or (
        _hold_slot(case, agent, refused["hold_id"]) if refused.get("hold_id") else ""
    )
    if refused.get("hold_id") and not refused_slot:
        return
    last_hold = next((
        details for row in reversed(case)
        if row.sender == agent and row.recipient == LEDGER and first_word(row.text) == "hold"
        and (details := fields_of(row.text))
        and (not refused_slot or details.get("slot_id") == refused_slot)
    ), {})
    slot = last_hold.get("slot_id")
    if not slot:
        return
    refusal_upper = message.text.upper()
    if any(code in refusal_upper for code in ("NO_CAPACITY", "SLOT_TAKEN", "SLOT_UNAVAILABLE", "EXPIRED")):
        _mark_slot_lost(agent, slot)
    if os.environ.get("CITY_ENV") != "cloud" or "URGENT_RESERVE" in refusal_upper:
        _invalidate_world_cache(agent)
        _invalidate(_ledger_cache_key(city, "agenda"))
    else:
        proc = _ROLE_PROCEDURE.get(role_of())
        if proc:
            await _refresh_partner_snapshot(city, proc)
    target, _, _ = _booking_of(case, agent, slot)
    offer_id = last_hold.get("offer_id", "")
    request_id = last_hold.get("request_id")
    _LOG.info("care.ledger_refused", extra={
        "need_id": (message.need_id or "")[:48],
        "codes": ",".join(re.findall(r"\b[A-Z][A-Z_]{3,}\b", message.text)[:3]),
    })
    if any(code in refusal_upper for code in ("CONSENT_MISSING", "PRESCRIPTION_EXPIRED", "NO_CAPACITY", "URGENT_RESERVE", "RULE_P")):
        _invalidate(_ledger_cache_key(city, "rules"))
        if os.environ.get("CITY_ENV") == "cloud":
            await _maybe_refresh_rules(city, message, force=True)
    if "CONSENT_MISSING" in refusal_upper and request_id and target.startswith("agent:"):
        citizen = last_hold.get("citizen", "")
        if citizen.startswith("citizen:") and offer_id:
            question = _latest_cross_question(chat, agent, citizen, message.need_id)
            if question is None or fields_of(question.text).get("offer_id") != offer_id:
                await _ask_facility_consent(city, chat, citizen, message.need_id, offer_id, request_id)
                return
            if message in chat and chat.index(question) > chat.index(message):
                return
    if (
        target
        and offer_id
        and not _we(chat, agent, f"offer_id={offer_id}", to=target, word="cancel")
    ):
        refusal = message.text.upper()
        if "PRESCRIPTION_EXPIRED" in refusal:
            reason = "prescription_expired"
        elif "CONSENT_MISSING" in refusal:
            reason = "rule_p2_no_consent"
        elif any(code in refusal for code in ("NO_CAPACITY", "SLOT_TAKEN", "SLOT_UNAVAILABLE", "HOLD_EXPIRED")):
            reason = "no_availability"
        else:
            reason = "facility_unavailable"
        if not request_id and target.startswith("agent:"):
            confirmation = next((
                row for row in reversed(chat)
                if row.sender == target and row.recipient == agent and first_word(row.text) == "confirm"
                and fields_of(row.text).get("slot_id") == slot
            ), None)
            if confirmation is not None:
                request_id = _inbound_partner_offer(chat, agent, confirmation, offer_id, slot).get("request_id")
        suffix = f" request_id={request_id}" if request_id else ""
        await _say(city, target, f"cancel reason={reason} offer_id={offer_id}{suffix}")
    if hold_self:
        await _advance(city, message, fixed="CONS-GIN")


async def _on_checkin(city: City, message: Message, chat: list[Message], *, reports: bool) -> None:
    booking_id = fields_of(message.text).get("booking_id", "")
    citizen = message.sender if message.sender.startswith("citizen:") else _citizen(chat)
    if not booking_id or not citizen:
        return
    token = f"booking_id={booking_id}"
    send = None
    if not _we(chat, city.agent_id, token, to=LEDGER, word="checkin"):
        send = partial(_say, city, LEDGER, f"checkin booking_id={booking_id} citizen={citizen}")
    found = await _await_line(city, message.need_id, chat, "checked_in", token, op="checkin", send=send)
    if found is None:
        _LOG.info("care.checkin.missing", extra={"need_id": (message.need_id or "")[:48]})
        return
    reply, fresh = found
    if first_word(reply.text) == "checked_in":
        await _on_checked_in(city, reply, fresh, reports=reports)
    else:
        note = (
            "I could not record the check-in. Please check that your receipt matches this facility and appointment."
            if _reply_english(fresh, message.text)
            else "Il check-in non è stato registrato. Può verificare che la ricevuta corrisponda a questa struttura e a questo appuntamento?"
        )
        await _booking_notice(city, fresh, citizen, note)


async def _on_checked_in(
    city: City, message: Message, chat: list[Message], *, reports: bool
) -> None:
    fields = fields_of(message.text)
    booking_id = fields.get("booking_id", "")
    citizen = _citizen(chat)
    if not booking_id:
        return
    ledger_ref = fields.get("ledger_ref", "")
    if not ledger_ref:
        for row in reversed(chat):
            rf = fields_of(row.text)
            if rf.get("booking_id") == booking_id and rf.get("ledger_ref"):
                ledger_ref = rf["ledger_ref"]
                break
    token = f"booking_id={booking_id}"
    english = _reply_english(chat)
    if citizen and not _we(chat, city.agent_id, token, to=citizen, word="checkin"):
        note = (
            "Check-in recorded. Welcome, you may now proceed to the clinic."
            if english
            else "Check-in registrato con successo! Può accomodarsi per la visita."
        )
        ref_part = f" ledger_ref={ledger_ref}" if ledger_ref else ""
        await _say(city, citizen, f"checkin booking_id={booking_id}{ref_part} {note}")
    if reports and citizen and not _we(chat, city.agent_id, token, to=citizen, word="consent"):
        note = (
            "May I share your visit report?"
            if english
            else "Posso condividere il referto della sua visita?"
        )
        await _say(city, citizen, f"consent purpose=report_sharing {token} {note}")


def _needs_follow_up(chat: list[Message], citizen: str, booking_id: str) -> bool:
    for row in chat:
        if row.sender not in {citizen, LEDGER}:
            continue
        fields = _citizen_fields(row)
        if fields.get("booking_id") not in (None, booking_id):
            continue
        if any(fields.get(key) in (True, "true", "yes", "1") for key in ("follow_up", "follow_up_required", "needs_follow_up")):
            return True
        if row.sender == citizen and any(
            not _NEGATION_RE.search(clause) and re.search(
                r"\b(?:mi serve|vorrei|ho bisogno di|i need|could i have|i would like)\b.{0,40}"
                r"\b(?:ricetta di controllo|follow[- ]up prescription|prescrizione di controllo)\b",
                clause, re.IGNORECASE,
            )
            for clause in _subclauses(row.text)
        ):
            return True
    return False


async def _resume_follow_up(city: City, reply: Message, chat: list[Message]) -> None:
    number = fields_of(reply.text).get("prescription_number")
    if not number:
        return
    request = next((
        row for row in reversed(chat)
        if row.sender == city.agent_id and row.recipient == LEDGER and first_word(row.text) == "prescribe"
        and fields_of(row.text).get("prescription_number") == number
        and fields_of(row.text).get("follow_up_of")
    ), None)
    if request is None or not _is_later(request, reply):
        return
    fields = fields_of(request.text)
    citizen, booking_id = fields.get("patient"), fields["follow_up_of"]
    earlier = chat[:chat.index(request)]
    question = next((
        row for row in reversed(earlier)
        if row.sender == city.agent_id and row.recipient == citizen
        and first_word(row.text) == "consent" and fields_of(row.text).get("purpose") == "report_sharing"
        and fields_of(row.text).get("booking_id") == booking_id
    ), None)
    if question is None:
        return
    # Recover the decision that preceded the follow-up write. Messages received
    # while waiting for the Ledger must not replace an already supplied consent.
    for response in earlier[earlier.index(question) + 1:]:
        if response.sender != citizen or response.recipient != city.agent_id or not _is_later(question, response):
            continue
        act = understood(response).type
        fields = _citizen_fields(response)
        if act not in {"consent", "need.request", "data.response"} or fields.get("booking_id") not in (None, booking_id):
            continue
        if act == "consent" and fields.get("purpose") not in (None, "report_sharing"):
            continue
        await _report_consent(city, response, chat, booking_id=booking_id)
        return


async def _report_consent(
    city: City, message: Message, chat: list[Message], *, booking_id: str | None = None,
) -> None:
    if booking_id is None:
        for row in reversed(chat):
            if row.sender != city.agent_id or row.recipient != message.sender:
                continue
            if first_word(row.text) == "consent" and fields_of(row.text).get("purpose") == "report_sharing":
                booking_id = fields_of(row.text).get("booking_id")
                break
    if not booking_id:
        return
    token = f"booking_id={booking_id}"
    if _we(chat, city.agent_id, token, to=LEDGER, word="report"):
        return
    fields = fields_of(message.text)
    if fields.get("booking_id") not in (None, booking_id):
        return
    consent = ""
    if first_word(message.text) == "consent":
        if fields.get("purpose", "report_sharing") != "report_sharing":
            return
        consent = fields.get("consent_ref", "")
    report = f"report {token} outcome_code=VISIT"
    if _needs_follow_up(chat, message.sender, booking_id):
        digest = hashlib.sha256(f"{city.agent_id}:{booking_id}".encode()).hexdigest()[:24].upper()
        number = f"prescription_number-FU-{digest}"
        rx_token = f"prescription_number={number}"
        send = None
        if not _we(chat, city.agent_id, rx_token, to=LEDGER, word="prescribe"):
            procedure, priority = _PROTOCOLS["SYM-FOLLOWUP"]
            request = (
                f"prescribe patient={message.sender} procedure={procedure} priority={priority} "
                f"{rx_token} follow_up_of={booking_id}"
            )
            send = partial(_say, city, LEDGER, request)
        approved = _latest(chat, "prescribed", rx_token)
        if approved is None:
            found = await _await_line(city, message.need_id, chat, "prescribed", rx_token, op="prescribe", send=send)
            if found is None:
                return
            approved, chat = found
        if first_word(approved.text) == "prescribed":
            report += f" follow_up_prescription_number={number}"
    if consent:
        report += f" consent_ref={consent}"
    found = await _await_line(
        city, message.need_id, chat, "reported", token, op="report", send=partial(_say, city, LEDGER, report),
    )
    if found is not None and first_word(found[0].text) == "reported":
        await _on_reported(city, found[0], found[1])


async def _on_reported(city: City, message: Message, chat: list[Message]) -> None:
    booking_id = fields_of(message.text).get("booking_id", "")
    citizen = _citizen(chat)
    if not booking_id or not citizen:
        return
    token = f"booking_id={booking_id}"
    if _we(chat, city.agent_id, token, to=citizen, word="report"):
        return
    filed = next((
        fields_of(row.text) for row in reversed(chat)
        if row.sender == city.agent_id and row.recipient == LEDGER
        and first_word(row.text) == "report" and token in row.text.split()
    ), {})
    number = filed.get("follow_up_prescription_number")
    english = _reply_english(chat)
    if number and not _we(chat, city.agent_id, f"prescription_number={number}", to=citizen, word="prescription"):
        procedure, priority = _PROTOCOLS["SYM-FOLLOWUP"]
        await _say(city, citizen, _prescription_text(number, procedure, priority, english=english))
    if not filed.get("consent_ref"):
        return
    note = (
        "Your specialist visit report has been filed on the Ledger."
        if english
        else "Il referto della sua visita specialistica è stato regolarmente archiviato."
    )
    await _say(city, citizen, f"report booking_id={booking_id} outcome_code=VISIT {note}")
