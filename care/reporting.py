"""Specialist reporting and follow-up prescriptions."""

from __future__ import annotations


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
