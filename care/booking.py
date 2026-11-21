"""Booking Centre (CUP) brain: async reads, offers, cross-ASST search, confirmations, cancels."""

from __future__ import annotations


def _declined_offer_ids(message: Message, options: list[dict[str, str]]) -> set[str]:
    fields = _citizen_fields(message)
    if fields.get("booking_id") or _withdraws_booking(message):
        return set()
    offer_id, slot_id = fields.get("offer_id"), fields.get("slot_id")
    entire_group = (
        fields.get("scope") == "all" or str(fields.get("all", "")).lower() == "true"
        or fields.get("reason") in {"all", "declined_all", "reject_all", "no_options"}
    )
    return {
        option["offer_id"] for option in options
        if entire_group or (
            (not offer_id or option["offer_id"] == offer_id)
            and (not slot_id or option.get("slot_id") == slot_id)
        )
    }


def _asks_alternative(chat: list[Message], message: Message) -> bool:
    if not message.sender.startswith("citizen:"):
        return False
    index = next((i for i, row in enumerate(chat) if row.msg_id == message.msg_id), len(chat))
    act = understood(message).type
    if act == "cancel":
        if _citizen_fields(message).get("reason") != "lang":
            return False
    elif act not in {"need.request", "data.response"}:
        return False
    if _doctor_language(chat[:index] + [message]) != _doctor_language(chat[:index]):
        return True
    if act == "cancel":
        return False
    number = _number([message])
    earlier_number = _number(chat[:index])
    if number and earlier_number and number != earlier_number:
        return True
    if re.search(r"\b(?:altr[ei]|altro|alternativ\w*|divers\w*|other|different|later|earlier)\b", message.text, re.I):
        return True
    return any(_booking_preference([message], key) for key in ("gender", "days")) and not any(
        row.msg_id != message.msg_id and row.sender == message.sender and row.text == message.text
        for row in chat
    )


def _rejected_slots(chat: list[Message], agent: str, citizen: str) -> set[str]:
    """Slots cancelled by us/facility or explicitly cancelled by the citizen."""
    by_offer = {
        option["offer_id"]: option["slot_id"]
        for row in chat if row.sender == agent and row.recipient == citizen
        for option in _offer_options(row.text) if option.get("slot_id") and option.get("offer_id")
    }
    rejected: set[str] = set()
    current: list[dict[str, str]] = []
    for row in chat:
        if row.sender == agent and row.recipient == citizen and first_word(row.text) == "offer":
            current = _offer_options(row.text)
        if row.sender == agent and row.recipient == citizen and first_word(row.text) == "cancel":
            slot_id = by_offer.get(fields_of(row.text).get("offer_id", ""))
            if slot_id:
                rejected.add(slot_id)
        elif row.sender == citizen and row.recipient == agent and understood(row).type == "cancel":
            fields = _citizen_fields(row)
            declined = _declined_offer_ids(row, current)
            offer_id = fields.get("offer_id")
            if not declined and isinstance(offer_id, str) and offer_id in by_offer:
                declined = _declined_offer_ids(row, [{"offer_id": offer_id, "slot_id": by_offer[offer_id]}])
            rejected.update(by_offer[offer_id] for offer_id in declined if offer_id in by_offer)
    return rejected


def _pending_alternative(
    chat: list[Message], agent: str, citizen: str, groups: list[Message], served: set[str],
    *, keep_other_offers: bool = False,
) -> tuple[str, int, bool]:
    """Find an unserved alternative request, citizen cancel, or accepted facility cancellation.

    Returns ``(trigger, trigger_index, is_facility_cancel)``.
    """
    if not groups:
        return "", -1, False
    last_group = groups[-1]
    last_offer = next(i for i, row in enumerate(chat) if row.msg_id == last_group.msg_id)
    options = _offer_options(last_group.text)
    now = _agenda_now(chat)
    open_offers = {
        option["offer_id"] for option in options
        if now is None or (expiry := _when(option.get("expiry") or option.get("agenda_date", ""))) is None or expiry > now
    }
    declined: set[str] = set()
    first_citizen_cancel_idx = -1
    for index in range(len(chat) - 1, last_offer, -1):
        row = chat[index]
        if row.sender == agent and row.recipient == citizen and first_word(row.text) == "cancel":
            offer_id = fields_of(row.text).get("offer_id")
            if offer_id and _trigger("cancel", offer_id) not in served:
                return _trigger("cancel", offer_id), index, True
        if understood(row).type != "cancel" and _asks_alternative(chat, row) and _trigger("citizen", row.msg_id) not in served:
            return _trigger("citizen", row.msg_id), index, False
        if row.sender == citizen and row.recipient == agent and understood(row).type == "cancel":
            if not _is_later(last_group, row):
                continue
            targets = _declined_offer_ids(row, options)
            if not targets:
                trig = _trigger("citizen", row.msg_id)
                if not keep_other_offers and _asks_alternative(chat, row) and trig not in served:
                    return trig, index, False
                continue
            declined.update(targets)
            first_citizen_cancel_idx = index
    if first_citizen_cancel_idx != -1 and (not keep_other_offers or not open_offers - declined):
        # Coalesce multiple citizen cancels for the same offer group into one replacement batch.
        trig = _trigger("group_cancel", last_group.msg_id)
        if trig not in served:
            return trig, first_citizen_cancel_idx, False
    return "", last_offer, False


def _partner_confirmations(chat: list[Message], agent: str, peer: str) -> list[dict[str, str]]:
    return [
        fields_of(row.text) for row in chat
        if row.sender == agent and row.recipient == peer and first_word(row.text) == "confirm"
    ]


async def _booking_prescription(
    city: City, message: Message, chat: list[Message], number: str, refresh_after: int,
) -> dict[str, str] | None:
    request = f"prescription prescription_number={number}"
    scope = chat[refresh_after + 1:]
    existing = _prescription_reply(scope, number)
    if existing is not None:
        return existing
    older = {row.msg_id for row in chat[:refresh_after + 1]}

    def matches(row: Message) -> bool:
        return row.msg_id not in older and _prescription_reply([row], number) is not None

    previous = next((
        row for row in reversed(scope)
        if row.sender == city.agent_id and row.recipient == LEDGER and row.text == request
    ), None)
    work = _BOOKING_WORK.get()
    if work is not None:
        row = await _booking_read(work, request, matches, previous, ttl=0, refresh=refresh_after >= 0)
        return _prescription_reply([row], number) if row is not None else None
    send = None
    if previous is None or _is_late_retry(message, previous):
        send = partial(_say, city, LEDGER, request)
    fresh = await _until(
        city, message.need_id, chat, lambda rows: any(map(matches, rows)),
        accept=matches, send=send,
    )
    return _prescription_reply([row for row in fresh if matches(row)], number)


async def _ask_booking_data(
    city: City,
    message: Message,
    chat: list[Message],
    citizen: str,
    fields: str,
    note: str,
) -> bool:
    """Return true while waiting for the first reply to this particular question."""
    token = f"fields={fields}"
    for index in range(len(chat) - 1, -1, -1):
        row = chat[index]
        if row.sender != city.agent_id or row.recipient != citizen:
            continue
        if first_word(row.text) != "data.request" or token not in row.text.split():
            continue
        return message.sender != citizen and not any(
            later.sender == citizen and later.recipient == city.agent_id for later in chat[index + 1:]
        )
    return await _say(city, citizen, f"data.request purpose=booking {token} {note}")


class _Sent:
    """Bridge the window between delivery and visibility in history."""

    def __init__(self) -> None:
        self.groups: dict[str, set[str]] = {}
        self.refreshing = ""
        self.withdrawn = False


async def _send_offer_group(
    city: City, citizen: str, text: str, sent: _Sent, trigger: str, *, case: str = "",
) -> bool:
    slots = {option["slot_id"] for option in _offer_options(text) if option.get("slot_id")}
    if sent.withdrawn or not slots or not await _say(city, citizen, text):
        return False
    sent.groups[trigger] = slots
    if "relaxed=true" not in text.splitlines()[0].split():
        _claim_slots(city.agent_id, case, slots, _SOFT_CLAIM_SECONDS)
    work = _BOOKING_WORK.get()
    if work is not None:
        work.waiting.clear()
    return True


async def _recheck_replacement(
    city: City, message: Message, chat: list[Message], citizen: str,
    slots: list[dict[str, str]], lang: str, lead: timedelta,
) -> list[dict[str, str]] | None:
    """Check all refusals received while the replacement search was in progress."""
    fresh = await _case_history(city, message)
    agent = city.agent_id
    groups = _offer_groups(chat, agent, citizen)
    current = _offer_groups(fresh, agent, citizen)
    need = (message.need_id or "")[:48]
    if current and (not groups or current[-1].msg_id != groups[-1].msg_id):
        _LOG.info("care.replace.dropped", extra={"need_id": need, "why": "newer_group"})
        return None
    if _doctor_language(fresh) != (lang, False):
        _LOG.info("care.replace.dropped", extra={"need_id": need, "why": "doctor_language_changed"})
        return None
    now = max((at for at in (_agenda_now(chat), _agenda_now(fresh)) if at is not None), default=None)
    if now is None:
        _LOG.info("care.replace.dropped", extra={"need_id": need, "why": "no_agenda"})
        return None
    rejected = _rejected_slots(fresh, agent, citizen)
    return [
        slot for slot in slots
        if slot["slot_id"] not in rejected
        and (at := _when(slot.get("at") or slot.get("agenda_date", ""))) is not None
        and min(at, _when(slot.get("expiry", "")) or at) > now + lead
    ]


_SENT: OrderedDict[str, _Sent] = OrderedDict()


def _sent(key: str) -> _Sent:
    entry = _SENT.get(key)
    if entry is None:
        entry = _SENT[key] = _Sent()
        while len(_SENT) > _SENT_NEEDS:
            _SENT.popitem(last=False)
    else:
        _SENT.move_to_end(key)
    return entry


class _BookingRead:
    def __init__(
        self, need_id: str | None, matches: Callable[[Message], bool], *, ttl: float, request: str = "",
    ) -> None:
        self.need_id = need_id
        self.matches = matches
        self.request = request
        self.started = time.monotonic()
        self.checked_at: float | None = None
        now = datetime.now(timezone.utc)
        self.sent_at = now.replace(microsecond=now.microsecond // 1000 * 1000)
        self.local_clock = True
        self.query_id: str | None = None
        self.ready = asyncio.Event()
        self.reply: Message | None = None
        self.ttl = ttl
        self.valid_until = 0.0


class _BookingWork:
    def __init__(self, city: City, message: Message) -> None:
        self.city = city
        self.message = message
        self.reads: dict[str, _BookingRead] = {}
        self.waiting: set[_BookingRead] = set()
        self.accepted: list[Message] = []
        self.snapshot: list[Message] | None = None
        self.started = time.monotonic()


_BOOKING_TURN: ContextVar[bool] = ContextVar("booking_turn", default=False)


_BOOKING_WORK: ContextVar[_BookingWork | None] = ContextVar("booking_work", default=None)


_BOOKING_READS: OrderedDict[tuple[str, str, str | None], _BookingRead] = OrderedDict()


_BOOKING_INFLIGHT: dict[tuple[str, str | None], set[_BookingRead]] = {}


_BOOKING_RECONCILING: set[str] = set()


_BOOKING_RESUMING: set[str] = set()


_BOOKING_DEFERRED: dict[tuple[str, str], _BookingWork] = {}


_PENDING_PARTNER_SEARCHES: dict[tuple[str, str], tuple[City, Message, float]] = {}


_BOOKING_WATCHDOGS: set[str] = set()


_PARTNER_COOLDOWN: dict[tuple[str, str], float] = {}


def _mark_partner_unhealthy(agent: str, peer: str, seconds: float = 180.0) -> None:
    if agent and peer:
        _PARTNER_COOLDOWN[(agent, peer)] = time.monotonic() + seconds


def _partner_cooled_down(agent: str, peer: str) -> bool:
    until = _PARTNER_COOLDOWN.get((agent, peer))
    if until is None:
        return False
    if time.monotonic() >= until:
        _PARTNER_COOLDOWN.pop((agent, peer), None)
        return False
    return True


def _ensure_reconcile_watchdog(city: City) -> None:
    """Keep deferred cloud cases moving even during quiet intervals or cross-replica pushes."""
    if os.environ.get("CITY_ENV") != "cloud":
        return
    agent = city.agent_id
    if agent in _BOOKING_WATCHDOGS:
        return
    _BOOKING_WATCHDOGS.add(agent)

    async def _loop() -> None:
        try:
            while any(owner == agent for owner, _ in _BOOKING_DEFERRED):
                await asyncio.sleep(3.0)
                if not any(owner == agent for owner, _ in _BOOKING_DEFERRED):
                    break
                try:
                    await _continue_bookings(city)
                except Exception:
                    _LOG.debug("care.reconcile_watchdog.failed", exc_info=True)
        finally:
            _BOOKING_WATCHDOGS.discard(agent)

    try:
        asyncio.get_running_loop().create_task(_loop())
    except RuntimeError:
        _BOOKING_WATCHDOGS.discard(agent)


def _schedule_partner_wake(
    key: tuple[str, str], entry: tuple[City, Message, float], delay: float,
) -> None:
    async def _wake() -> None:
        try:
            await asyncio.sleep(max(0.5, delay))
            if _PENDING_PARTNER_SEARCHES.get(key) is not entry:
                return
            _PENDING_PARTNER_SEARCHES.pop(key, None)
            p_city, p_msg, _ = entry
            async with _case_gate(_TURN_GATES, key):
                await _advance(p_city, p_msg, fixed=None)
        except Exception:
            _LOG.debug("care.partner_wake.failed", exc_info=True)

    try:
        asyncio.get_running_loop().create_task(_wake())
    except RuntimeError:
        pass


_BOOKING_PUSH_IDS: OrderedDict[tuple[str, str], None] = OrderedDict()


_BOOKING_RECOVERED: set[str] = set()


def _booking_read_key(agent: str, request: str, need_id: str | None) -> tuple[str, str, str | None]:
    # Prescription verification is private and never shared across cases.
    return agent, request, need_id if request.startswith("prescription ") else None


def _clear_booking_read(agent: str, read: _BookingRead) -> None:
    origin = (agent, read.need_id)
    pending = _BOOKING_INFLIGHT.get(origin)
    if pending is not None:
        pending.discard(read)
        if not pending:
            del _BOOKING_INFLIGHT[origin]


def _register_booking_read(key: tuple[str, str, str | None], read: _BookingRead) -> None:
    old = _BOOKING_READS.get(key)
    if old is not None:
        _clear_booking_read(key[0], old)
        old.ready.set()
    _BOOKING_READS[key] = read
    _BOOKING_READS.move_to_end(key)
    if not read.ready.is_set():
        _BOOKING_INFLIGHT.setdefault((key[0], read.need_id), set()).add(read)
    if len(_BOOKING_READS) > _SENT_NEEDS:
        discarded_key, discarded = _BOOKING_READS.popitem(last=False)
        _clear_booking_read(discarded_key[0], discarded)
        discarded.ready.set()


async def _booking_read(
    work: _BookingWork, request: str, matches: Callable[[Message], bool],
    previous: Message | None, *, ttl: float, refresh: bool = False,
) -> Message | None:
    city, need_id = work.city, work.message.need_id
    key = _booking_read_key(city.agent_id, request, need_id)
    now = time.monotonic()
    cloud = os.environ.get("CITY_ENV") == "cloud"
    if not refresh and request.startswith("world procedure=") and " day=" not in request:
        spec = fields_of(request)
        proc = spec.get("procedure", "")
        page_str = spec.get("page", "")
        max_page = _known_world_max_page(city.agent_id, proc)
        if proc and page_str.isdecimal() and max_page is not None and int(page_str) > max_page:
            return Message(
                "chat", LEDGER, f"empty:{request}", need_id=need_id, recipient=city.agent_id,
                body={"text": f"world procedure={proc} page={page_str}/{max_page}"},
            )
    read = work.reads.get(request)
    if read is None:
        read = _BOOKING_READS.get(key)
        inflight_window = (
            _SHARED_INFLIGHT_CLOUD_TTL if (cloud and key[2] is None) else _BOOKING_REPLY_WINDOW
        )
        reuse = read is not None and (
            (not read.ready.is_set() and now - read.started < inflight_window)
            or (not refresh and now < read.valid_until)
        )
        if not reuse:
            if (
                not refresh and cloud
                and (request == "agenda" or request.startswith("world procedure="))
            ):
                snap = _PUBLIC_SNAPSHOTS.get(_ledger_cache_key(city, request))
                max_age = _AGENDA_CLOUD_TTL if request == "agenda" else _BOOKING_WORLD_CLOUD_TTL
                refresh_at = _AGENDA_REFRESH_AT if request == "agenda" else _BOOKING_WORLD_REFRESH_AT
                if snap is not None and now - snap[0] <= max_age:
                    if now - snap[0] > refresh_at:
                        await _bg_refresh_public(city, request)
                    read = _BookingRead(need_id, matches, ttl=ttl, request=request)
                    read.reply = snap[1]
                    read.valid_until = snap[0] + max_age
                    read.ready.set()
                    _register_booking_read(key, read)
                    work.reads[request] = read
                    return read.reply
            read = _BookingRead(need_id, matches, ttl=ttl, request=request)
            if previous is not None:
                sent_at = _when(previous.sent_at)
                if sent_at is not None and (read.sent_at - sent_at).total_seconds() >= _BOOKING_REPLY_WINDOW:
                    previous = None
                elif sent_at is not None:
                    read.sent_at = sent_at
                    read.local_clock = False
            _register_booking_read(key, read)
            work.reads[request] = read
            if previous is not None:
                read.query_id = previous.msg_id
            else:
                try:
                    read.query_id = await _post(city, LEDGER, request)
                except CapError:
                    read.ready.set()
                    _clear_booking_read(city.agent_id, read)
        work.reads[request] = read
    if not read.ready.is_set():
        work.waiting.add(read)
    return read.reply


async def _reconcile_booking_reads(city: City, read: _BookingRead) -> bool:
    """Recover history-only replies in one turn per agent, with a bounded grace period."""
    origin = (city.agent_id, read.need_id)
    first_check = read.checked_at is None
    grace = read.started + _BOOKING_PUSH_WAIT - time.monotonic()
    if first_check and grace > 0:
        reading = tuple(_BOOKING_INFLIGHT.get(origin, ()))
        try:
            async with asyncio.timeout(grace):
                await asyncio.gather(*(item.ready.wait() for item in reading))
        except TimeoutError:
            pass
    if read.ready.is_set():
        return True

    try:
        async with asyncio.timeout(_BOOKING_HISTORY_WAIT):
            for delay in ((0, _BOOKING_HISTORY_RETRY) if first_check else (0,)):
                if delay:
                    await asyncio.sleep(delay)
                reads = _BOOKING_INFLIGHT.get(origin)
                if not reads or read.ready.is_set():
                    break
                now = time.monotonic()
                for pending in reads:
                    pending.checked_at = now
                try:
                    rows = await city.history(need_id=read.need_id)
                except Exception as exc:
                    _LOG.debug("care.booking.history_unavailable: %s", type(exc).__name__)
                    continue
                seen_queries: set[str] = set()
                for row in rows:
                    if row.sender == city.agent_id and row.recipient == LEDGER:
                        seen_queries.add(row.msg_id)
                    elif row.sender == LEDGER:
                        _publish_booking_reply(city.agent_id, row, after_queries=seen_queries)
    except TimeoutError:
        pass
    return read.ready.is_set()


async def _continue_bookings(city: City) -> None:
    """Drive ready work and give history-only deliveries a separate recovery budget."""
    agent = city.agent_id
    await _resume_bookings(agent)
    now = time.monotonic()
    expired_partners = [
        (key, entry) for key, entry in list(_PENDING_PARTNER_SEARCHES.items())
        if key[0] == agent and now >= entry[2]
    ]
    for key, (p_city, p_msg, _) in expired_partners[:_BOOKING_RESUME_BATCH]:
        _PENDING_PARTNER_SEARCHES.pop(key, None)
        async with _case_gate(_TURN_GATES, key):
            await _advance(p_city, p_msg, fixed=None)
    if agent in _BOOKING_RECONCILING or not _BOOKING_DEFERRED:
        return
    _BOOKING_RECONCILING.add(agent)
    try:
        for _ in range(_BOOKING_RECONCILE_STEPS):
            now = time.monotonic()
            read = min((
                read
                for (owner, _), work in _BOOKING_DEFERRED.items()
                if owner == agent
                for read in work.waiting
                if read.need_id is not None and not read.ready.is_set()
                and now - read.started < _BOOKING_REPLY_WINDOW
                and (read.checked_at is None or now - read.checked_at >= _BOOKING_HISTORY_RECHECK)
            ), key=lambda read: read.checked_at or read.started, default=None)
            if read is None:
                break
            resumed = await _reconcile_booking_reads(city, read)
            await _resume_bookings(agent)
            if not resumed and os.environ.get("CITY_ENV") != "cloud":
                break
    finally:
        _BOOKING_RECONCILING.remove(agent)
        if any(owner == agent for owner, _ in _BOOKING_DEFERRED):
            _ensure_reconcile_watchdog(city)


def _publish_booking_reply(
    agent: str, message: Message, *, after_queries: set[str] | None = None,
) -> bool:
    identity = (agent, message.msg_id)
    if identity in _BOOKING_PUSH_IDS:
        return True
    sent = _when(message.sent_at)
    # Never let a Ledger refusal (e.g. "refused world code=SCHEMA_INVALID detail=page is 1 to 3"
    # or "refused op=prescription") poison a pending _BookingRead for 16 minutes!
    if first_word(message.text) == "refused":
        resolved_any = False
        if _refuses(message.text, "world"):
            limit_match = _PAGE_LIMIT_RE.search(message.text)
            max_page = int(limit_match.group(1)) if limit_match else None
            ref_proc = fields_of(message.text).get("procedure", "")
            inflight_here = list(_BOOKING_INFLIGHT.get((agent, message.need_id), ()))
            world_reads = [r for r in inflight_here if r.request.startswith("world ")]
            if max_page is not None:
                procs = {ref_proc} if ref_proc else {
                    fields_of(r.request).get("procedure", "") for r in world_reads
                }
                for proc in procs:
                    if proc:
                        _record_world_page_limit(agent, proc, max_page)
                # Unblock EVERY open case across the pod waiting on a page beyond max_page!
                for r_key, r_item in list(_BOOKING_READS.items()):
                    if r_key[0] != agent or r_item.ready.is_set() or not r_item.request.startswith("world "):
                        continue
                    spec = fields_of(r_item.request)
                    r_proc = spec.get("procedure", "")
                    r_page = spec.get("page", "")
                    if (
                        (not procs or r_proc in procs)
                        and " day=" not in r_item.request
                        and r_page.isdecimal() and int(r_page) > max_page
                    ):
                        r_item.reply = Message(
                            "chat", LEDGER, f"refused:{message.msg_id}:{r_page}",
                            need_id=r_item.need_id, recipient=agent,
                            body={"text": f"world procedure={r_proc} page={r_page}/{max_page}"},
                            sent_at=message.sent_at,
                        )
                        r_item.valid_until = time.monotonic() + 60.0
                        r_item.ready.set()
                        _clear_booking_read(agent, r_item)
                        resolved_any = True
            for r_item in world_reads:
                if r_item.ready.is_set():
                    continue
                if ref_proc and fields_of(r_item.request).get("procedure") != ref_proc:
                    continue
                spec = fields_of(r_item.request)
                r_proc = spec.get("procedure", ref_proc or "VIS-FIS")
                r_page = spec.get("page", "1")
                cap = max_page or (int(r_page) if r_page.isdecimal() else 1)
                r_item.reply = Message(
                    "chat", LEDGER, f"refused:{message.msg_id}:{r_page}",
                    need_id=r_item.need_id, recipient=agent,
                    body={"text": f"world procedure={r_proc} page={r_page}/{cap}"},
                    sent_at=message.sent_at,
                )
                r_item.valid_until = time.monotonic() + 30.0
                r_item.ready.set()
                _clear_booking_read(agent, r_item)
                resolved_any = True
        elif _refuses(message.text, "prescription"):
            ref_rx = fields_of(message.text).get("prescription_number", "")
            for r_item in list(_BOOKING_INFLIGHT.get((agent, message.need_id), ())):
                if r_item.ready.is_set() or not r_item.request.startswith("prescription "):
                    continue
                if ref_rx and fields_of(r_item.request).get("prescription_number") != ref_rx:
                    continue
                r_item.reply = message
                r_item.ready.set()
                _clear_booking_read(agent, r_item)
                resolved_any = True
        if resolved_any:
            _remember_booking_reply(identity)
            return True
        return False
    candidates = [
        read for read in _BOOKING_INFLIGHT.get((agent, message.need_id), ())
        if not read.ready.is_set() and message.recipient in {"", agent}
        and (after_queries is None or read.query_id in after_queries)
        and (
            sent is None
            or (after_queries is not None and read.query_id in after_queries)
            or sent >= (read.sent_at - _CLOCK_SKEW_TOLERANCE if read.local_clock else read.sent_at)
        )
        and read.matches(message)
    ]
    if len(candidates) == 1:
        read = candidates[0]
    elif (
        len(candidates) > 1
        and "slot_id=" not in message.text
        and all(" day=" in read.request for read in candidates)
    ):
        # Parallel day-scoped queries can receive empty replies without an echoed day= header:
        # correlate FIFO to the oldest still-open day query for this case.
        read = min(candidates, key=lambda item: item.started)
    else:
        return False
    read.reply = message
    read.valid_until = time.monotonic() + read.ttl
    read.ready.set()
    _clear_booking_read(agent, read)
    _remember_booking_reply(identity)
    return True


def _remember_booking_reply(identity: tuple[str, str]) -> None:
    _BOOKING_PUSH_IDS[identity] = None
    if len(_BOOKING_PUSH_IDS) > _SENT_NEEDS:
        _BOOKING_PUSH_IDS.popitem(last=False)


async def _resume_booking(key: tuple[str, str], work: _BookingWork) -> None:
    async with _case_gate(_TURN_GATES, key):
        # A newer citizen turn can replace or withdraw the work while a callback is queued.
        if _BOOKING_DEFERRED.get(key) is work and all(read.ready.is_set() for read in work.waiting):
            await _advance(work.city, work.message, fixed=None, chat=work.snapshot, work=work)


async def _resume_bookings(agent: str) -> None:
    if agent in _BOOKING_RESUMING:
        return
    _BOOKING_RESUMING.add(agent)
    try:
        while True:
            ready = []
            now = time.monotonic()
            for key, work in list(_BOOKING_DEFERRED.items()):
                if key[0] != agent:
                    continue
                if now - work.started >= _BOOKING_REPLY_WINDOW:
                    del _BOOKING_DEFERRED[key]
                elif all(read.ready.is_set() for read in work.waiting):
                    ready.append(_resume_booking(key, work))
                    if len(ready) == _BOOKING_RESUME_BATCH:
                        break
            if not ready:
                return
            results = await asyncio.gather(*ready, return_exceptions=True)
            for result in results:
                if isinstance(result, BaseException):
                    raise result
    finally:
        _BOOKING_RESUMING.remove(agent)


async def _booking_turn(city: City, message: Message) -> None:
    token = _BOOKING_TURN.set(True)
    try:
        if message.sender == LEDGER:
            if message.need_id and first_word(message.text) in {"prescription", "agenda", "world", "slots", "refused"}:
                key = (city.agent_id, message.need_id)
                if os.environ.get("CITY_ENV") != "cloud" and city.agent_id not in _BOOKING_RECOVERED:
                    await _recover_bookings(city, message)
                else:
                    async with _case_gate(_TURN_GATES, key):
                        saved = _BOOKING_DEFERRED.get(key)
                        if saved is not None:
                            # Never drop an unmatched Ledger push on a deferred case (multi-replica
                            # or out-of-order delivery): clear stale snapshot and advance now.
                            saved.snapshot = None
                            _BOOKING_DEFERRED.pop(key, None)
                        await _advance(city, message, fixed=None)
            return
        if os.environ.get("CITY_ENV") == "cloud" and message.sender.startswith("citizen:"):
            await _maybe_refresh_rules(city, message)
        key = (city.agent_id, message.need_id or message.msg_id)
        async with _case_gate(_TURN_GATES, key):
            chat = await _case_history(city, message)
            saved = _BOOKING_DEFERRED.get(key)
            if saved is not None:
                # Later phases can write to the same case. Read their results before resuming.
                saved.snapshot = None
            await _desk(city, message, chat, hold_self=False, fixed=None)
    finally:
        _BOOKING_TURN.reset(token)


async def _recover_bookings(city: City, message: Message) -> None:
    """Use the SDK's recent mailbox after replacement of the booking worker."""
    agent = city.agent_id

    async def recover_case(context: City, inbound: Message) -> None:
        key = (agent, inbound.need_id or inbound.msg_id)
        async with _case_gate(_TURN_GATES, key):
            if key not in _BOOKING_DEFERRED:
                await _advance(context, inbound, fixed=None)

    async with _case_gate(_TURN_GATES, (agent, "booking-recovery")):
        if agent in _BOOKING_RECOVERED:
            await recover_case(city, message)
            return
        try:
            inbox = await city.history()
        except CapError:
            await recover_case(city, message)
            return
        cases: dict[str, list[Message]] = {}
        for row in _merge_history(inbox, [message]):
            if row.need_id:
                cases.setdefault(row.need_id, []).append(row)
        now = datetime.now(timezone.utc)
        resumable = []
        for need_id, chat in cases.items():
            if (agent, need_id) in _BOOKING_DEFERRED:
                continue
            inbound = next((
                row for row in reversed(chat)
                if row.sender.startswith("citizen:") and row.recipient == agent
                and understood(row).type in {"need.request", "data.response"}
            ), None)
            if inbound is None or not _number(chat) or _offer_groups(chat, agent, inbound.sender):
                continue
            received = _when(inbound.sent_at)
            if received is not None and (now - received).total_seconds() >= _BOOKING_REPLY_WINDOW:
                continue
            if not any(
                row.sender == agent and row.recipient == LEDGER and first_word(row.text) in {"prescription", "agenda"}
                for row in chat
            ):
                continue
            # City.say binds its outgoing envelope to the SDK's inbound context.
            # Reuse the authenticated City while keeping each recovered need separate.
            rebound = copy(city)
            rebound.inbound = inbound
            resumable.append((rebound, inbound, chat))
        for _, _, chat in resumable:
            _restore_shared_reads(agent, chat)
        # Work on the case that triggered recovery first, then bound the catch-up.
        resumable.sort(key=lambda entry: entry[1].need_id != message.need_id)
        if not resumable or resumable[0][1].need_id != message.need_id:
            await recover_case(city, message)
        for start in range(0, len(resumable), _BOOKING_RESUME_BATCH):
            await asyncio.gather(*(
                recover_case(context, inbound)
                for context, inbound, _ in resumable[start:start + _BOOKING_RESUME_BATCH]
            ))
        _BOOKING_RECOVERED.add(agent)


def _restore_shared_reads(agent: str, chat: list[Message]) -> None:
    """Reconstruct public queries and completed replies from their original envelopes."""
    seen: set[str] = set()
    for index in range(len(chat) - 1, -1, -1):
        query = chat[index]
        if query.sender != agent or query.recipient != LEDGER or query.text in seen:
            continue
        request = query.text
        seen.add(request)
        key = _booking_read_key(agent, request, query.need_id)
        if key in _BOOKING_READS:
            continue
        spec = fields_of(request)
        page = spec.get("page", "")
        if request == "agenda":
            def matches(row: Message) -> bool:
                return row.sender == LEDGER and first_word(row.text) == "agenda"
        elif request.startswith("world procedure=") and page.isdecimal():
            matches = partial(_world_page_reply, procedure=spec["procedure"], page=int(page), day=spec.get("day"))
        else:
            continue
        ttl = _AGENDA_SAMPLE_TTL if request == "agenda" else 3
        read = _BookingRead(query.need_id, matches, ttl=ttl, request=request)
        read.query_id = query.msg_id
        sent_at = _when(query.sent_at)
        if sent_at is not None:
            read.sent_at = sent_at
            read.local_clock = False
        read.reply = next((row for row in chat[index + 1:] if matches(row) and _is_later(query, row)), None)
        if read.reply is not None:
            read.valid_until = time.monotonic() + ttl
            read.ready.set()
            _remember_booking_reply((agent, read.reply.msg_id))
        _register_booking_read(key, read)


def _remote_searches(chat: list[Message], agent: str, request_id: str) -> set[str]:
    return {
        row.recipient for row in chat
        if row.sender == agent and row.recipient.startswith("agent:")
        and first_word(row.text) == "need.request"
        and fields_of(row.text).get("request_id") == request_id
    }


def _search_for_response(
    chat: list[Message], agent: str, response: Message
) -> str | None:
    """Correlate a reply with the latest search to this peer in this case."""
    if not response.need_id or response.recipient != agent:
        return None
    searches: list[str] = []
    response_ids = {
        fields_of(line)["request_id"] for line in response.text.splitlines()
        if "request_id" in fields_of(line)
    }
    if len(response_ids) > 1:
        return None
    for row in chat:
        if row.msg_id == response.msg_id:
            break
        if (
            row.need_id == response.need_id and row.sender == agent
            and row.recipient == response.sender and first_word(row.text) == "need.request"
            and _is_later(row, response)
        ):
            identifier = fields_of(row.text).get("request_id")
            if identifier and identifier not in searches:
                searches.append(identifier)
    else:
        return None
    if not searches:
        return None
    if response_ids:
        return searches[-1] if searches[-1] in response_ids else None
    # The documented offer/cancel payload permits omitting the search ID.
    # Only one search in this peer's conversation can supply that missing ID.
    return searches[0] if len(searches) == 1 else None


def _remote_responses(
    chat: list[Message], agent: str, request_id: str, peers: set[str]
) -> list[Message]:
    replies: list[Message] = []
    terminal: set[str] = set()
    for row in chat:
        act = first_word(row.text)
        if row.sender not in peers or row.sender in terminal or act not in {"offer", "cancel"}:
            continue
        if _search_for_response(chat, agent, row) != request_id:
            continue
        replies.append(row)
        if act == "cancel" and not fields_of(row.text).get("offer_id"):
            terminal.add(row.sender)
    return replies


def _world_route(chat: list[Message]) -> tuple[set[str], str, int | None]:
    local: set[str] = set()
    partner = ""
    district = None
    for row in chat:
        if row.sender != LEDGER or first_word(row.text) not in {"world", "slots", "catalogue", "rules"}:
            continue
        for line in row.text.splitlines():
            fields = fields_of(line)
            facility = fields.get("facility") or (
                fields.get("agent_id") if first_word(line) == "facility" else None
            )
            if facility and facility.startswith("agent:"):
                local.add(facility)
            partner = (fields.get("partner_agent_id") or fields.get("partner_asst")
                       or fields.get("ring_partner") or fields.get("partner") or partner)
            value = fields.get("partner_district", "")
            if value.isdecimal():
                district = int(value)
    return local, partner, district


def _remote_slot_lines(
    responses: list[Message], request_id: str, procedure: str
) -> list[str]:
    slots: dict[tuple[str, str], str] = {}
    withdrawn: set[tuple[str, str]] = set()
    for row in responses:
        if first_word(row.text) == "cancel":
            target = fields_of(row.text).get("offer_id")
            if target:
                withdrawn.add((row.sender, target))
            for key in list(slots):
                if key[0] == row.sender and (not target or target == key[1]):
                    del slots[key]
            continue
        for line in row.text.splitlines():
            fields = fields_of(line)
            if (
                fields.get("request_id", request_id) == request_id and fields.get("facility") == row.sender
                and fields.get("procedure") == procedure and _valid_token(fields.get("slot_id"))
                and _valid_token(fields.get("offer_id"))
            ):
                metadata = "" if "request_id" in fields else f" request_id={request_id}"
                key = (row.sender, fields["offer_id"])
                if key not in withdrawn:
                    slots.setdefault(key, line + metadata + f" partner_offer_id={fields['offer_id']}")
    return list(slots.values())


def _remote_offer_active(chat: list[Message], agent: str, need_id: str | None, offer: dict[str, str]) -> bool:
    peer, request_id = offer["facility"], offer["request_id"]
    active = [
        fields_of(row.text).get("request_id") for row in chat
        if row.need_id == need_id and row.sender == agent and row.recipient == peer
        and first_word(row.text) == "need.request" and fields_of(row.text).get("request_id")
    ]
    if not need_id or not active or active[-1] != request_id:
        return False
    replies = _remote_responses(chat, agent, request_id, {peer})
    return any(
        fields_of(line).get("slot_id") == offer.get("slot_id")
        and fields_of(line).get("partner_offer_id") == offer.get("partner_offer_id")
        for line in _remote_slot_lines(replies, request_id, offer.get("procedure", ""))
    )


async def _partners(
    city: City, chat: list[Message], need_id: str | None, procedure: str,
    lang: str = "", wheelchair: bool = False,
) -> list[str]:
    service = _FACILITY_SERVICES.get(procedure)
    if not service:
        return []
    local, partner, district = _world_route(chat)
    if not (partner or district is not None):
        world_route_ttl = 600 if os.environ.get("CITY_ENV") == "cloud" else 3
        routing, peers = await asyncio.gather(
            _ledger_data(
                city, need_id, chat, "world",
                lambda row: row.sender == LEDGER and first_word(row.text) == "world"
                and not _all_slot_pages([row]),
                ttl=world_route_ttl, timeout=1,
            ),
            _peers_for(city, service),
        )
        if routing is not None:
            chat = _merge_history(chat, [routing])
            local, partner, district = _world_route(chat)
    else:
        peers = await _peers_for(city, service)
    eligible = [
        peer for peer in peers if peer.agent_id not in local | {city.agent_id}
        and (district is None or peer.district == district)
        and (not partner.startswith("agent:") or peer.agent_id == partner)
    ]
    profiles = _world_facilities(chat)
    wanted = _service_language(lang) if lang else ""
    learned_peers = {
        peer_id for peer_id, docs in _PARTNER_DOCTORS.items()
        if wanted and any(_LEARNED_LANGUAGES.get(doc_id, {}).get(wanted) is True for doc_id in docs)
    }

    def rank(peer) -> tuple[bool, bool, bool, bool, bool]:
        profile = profiles.get(peer.agent_id, {})
        languages = _languages(profile, {}) or set().union(*(
            _normalize_languages(getattr(peer, key, None)) for key in _LANGUAGE_KEYS
        ))
        access = _accessibility(profile.get("wheelchair"))
        if access is None:
            access = _accessibility(getattr(peer, "wheelchair", None))
        named = bool(partner and partner in {peer.agent_id, getattr(peer, "asst", ""), profile.get("asst")})
        known_lang = bool(wanted and (wanted in languages or peer.agent_id in learned_peers))
        cooled = _partner_cooled_down(city.agent_id, peer.agent_id)
        return (cooled, not known_lang, not named, bool(wanted and wanted not in languages),
                bool(wheelchair and access is not True))

    return list(dict.fromkeys(peer.agent_id for peer in sorted(eligible, key=rank)))


async def _cross_asst_search(
    city: City, message: Message, chat: list[Message], *, procedure: str, priority: str,
    number: str | None, now: datetime, taken: set[str], citizen: str, sent: "_Sent",
    search_cycle: str = "",
    offer_trigger: str = "",
    priority_deadline: datetime | None = None,
    unavailable: set[str] | None = None,
    available_days: set[str] | None = None,
    time_windows: list[tuple[set[str] | None, int, int]] | None = None,
    relaxed: bool = False,
) -> bool:
    """Ask partner ASSTs for slots and offer the usable ones to the citizen.

    ``relaxed`` drops the priority deadline: the partners' first free slots become the declared
    ``relaxed=true`` alternative (0 points) instead of a refusal that leaves the citizen with nothing (-1).
    """
    agent = city.agent_id
    if not message.need_id:
        return False
    lead = _REBOOK_LEAD if search_cycle and priority != "U" else _FACILITY_CONFIRM_LEAD
    # MACH-1.3 R4: the asker sets the window. Slots closer than our own margin die before the hold.
    window_end = priority_deadline or _priority_deadline(now, priority)
    window_start = now + (_MIN_LEAD_URGENT if priority == "U" else _MIN_LEAD)
    if window_end is not None and window_start >= window_end:
        window_start = now + max(lead, timedelta(hours=1))
    if relaxed:
        # Without a deadline partners fall back to their own priority horizon, so state a wide one.
        window_end = window_start + _RELAXED_PARTNER_WINDOW
    elif window_end is not None and window_start >= window_end:
        # The deadline is already behind the earliest bookable time, so S is empty: an "after > deadline"
        # window only collects refusals. The caller's relaxed tier tries local slots first, then partners.
        return False
    digest = hashlib.sha256(
        f"{agent}:{message.need_id}:{procedure}:{priority}:{search_cycle}{':relaxed' if relaxed else ''}".encode()
    )
    request_id = f"search-{digest.hexdigest()[:20]}"
    lang, _ = _doctor_language(chat)
    wheelchair = _wheelchair_requested(chat)
    gender, days = _gender(chat), _days(chat)
    service = _FACILITY_SERVICES[procedure]
    request = f"need.request service_type={service} procedure={procedure} priority={priority} request_id={request_id}"
    if lang:
        request += f" lang={lang}"
    if wheelchair:
        request += " wheelchair=true"
    request += f" mach={MACH_VERSION} after={_window_text(window_start)}"
    if window_end is not None:
        request += f" deadline={_window_text(window_end)}"
    request += f" lease_s={_MACH_LEASE_S}"
    deadline = time.monotonic() + _PARTNER_SEARCH_SECONDS
    peers = _remote_searches(chat, agent, request_id)
    candidates: list[str] = []
    if not peers:
        try:
            async with asyncio.timeout_at(asyncio.get_running_loop().time() + _PARTNER_SEARCH_SECONDS):
                candidates = await _partners(city, chat, message.need_id, procedure, lang, wheelchair)
        except TimeoutError:
            return False
    attempted = peers | (unavailable or set())
    batch: list[dict[str, str]] = []

    def usable_slots(rows: list[Message], responses: list[Message]) -> list[dict[str, str]]:
        return [
            slot for slot in fitting(
                _remote_slot_lines(responses, request_id, procedure), now=_agenda_now(rows) or now,
                # Relaxed: no priority horizon (priority=None also keeps U-reserved slots out).
                priority=None if relaxed else priority,
                lang=lang, gender=gender, days=days, procedure=procedure, doctors=_world_doctors(rows),
                facilities=_world_facilities(rows), wheelchair=wheelchair,
                deadline=None if relaxed else priority_deadline, min_lead=lead,
            )
            if slot["slot_id"] not in taken and slot["facility"] not in (unavailable or ())
            and _within_booking_schedule(slot, available_days, time_windows or [])
        ]

    cloud = os.environ.get("CITY_ENV") == "cloud"
    responses: list[Message] = []
    if cloud:
        # Non-blocking cloud cross-ASST search: fire one smart wave of up to 4 ranked peers,
        # wait only 0.5s for immediate push replies, then park with an auto-waking fallback timer
        # instead of blocking the worker turn for 6s + 9 history polls.
        wave = [peer for peer in candidates if peer not in attempted][:4]
        if wave:
            attempted.update(wave)
            delivered = await asyncio.gather(*(_say(city, peer, request) for peer in wave))
            peers.update(peer for peer, ok in zip(wave, delivered) if ok)
        if peers:
            def partner_reply_cloud(row: Message) -> bool:
                if row.sender not in peers or first_word(row.text) not in {"offer", "cancel"}:
                    return False
                fields = fields_of(row.text)
                if first_word(row.text) == "cancel" and fields.get("offer_id"):
                    return False
                return fields.get("request_id") in {request_id, None}

            def complete_cloud(rows: list[Message]) -> bool:
                replies = _remote_responses(rows, agent, request_id, peers)
                if {row.sender for row in replies} >= peers:
                    return True
                return any(
                    slot.get("language_unverified") != "true"
                    for slot in usable_slots(rows, replies)
                )

            if not complete_cloud(chat):
                chat = await _until(
                    city, message.need_id, chat, complete_cloud,
                    accept=partner_reply_cloud, timeout=0.5 if wave else 0.05,
                )
        responses = _remote_responses(chat, agent, request_id, peers)
        for row in responses:
            if first_word(row.text) == "cancel" and fields_of(row.text).get("reason") in {
                "facility_unavailable", "procedure_not_offered",
            }:
                _mark_partner_unhealthy(agent, row.sender)
        remote_lines = _remote_slot_lines(responses, request_id, procedure)
        for line in remote_lines:
            rf = fields_of(line)
            if rf.get("facility") and rf.get("doctor_id"):
                _PARTNER_DOCTORS.setdefault(rf["facility"], set()).add(rf["doctor_id"])
        doctors = _world_doctors(chat)
        usable = usable_slots(chat, responses)
        verified = [slot for slot in usable if slot.get("language_unverified") != "true"]
        batch = _diverse_offers(verified if lang else usable, gender=gender, days=days, doctors=doctors, for_citizen=True)
    else:
        while time.monotonic() < deadline:
            wave = [peer for peer in candidates if peer not in attempted][:_PARTNER_WAVE]
            attempted.update(wave)

            async def send_wave() -> bool:
                delivered = await asyncio.gather(*(_say(city, peer, request) for peer in wave))
                peers.update(peer for peer, ok in zip(wave, delivered) if ok)
                return True

            def complete(rows: list[Message]) -> bool:
                replies = _remote_responses(rows, agent, request_id, peers)
                if {row.sender for row in replies} >= peers:
                    return True
                return any(
                    slot.get("language_unverified") != "true"
                    and not _preference_penalty(slot, _slot_day(slot), gender, days, {})
                    for slot in usable_slots(rows, replies)
                )

            def partner_reply(row: Message) -> bool:
                if row.sender not in attempted or first_word(row.text) not in {"offer", "cancel"}:
                    return False
                fields = fields_of(row.text)
                if first_word(row.text) == "cancel" and fields.get("offer_id"):
                    return False
                return fields.get("request_id") in {request_id, None}

            remaining = deadline - time.monotonic()
            more = any(peer not in attempted for peer in candidates)
            chat = await _until(
                city, message.need_id, chat, complete,
                accept=partner_reply, timeout=min(remaining, _PARTNER_WAVE_WAIT_SECONDS) if more else remaining,
                send=send_wave if wave else None, refresh=bool(wave),
            )
            responses = _remote_responses(chat, agent, request_id, peers)
            remote_lines = _remote_slot_lines(responses, request_id, procedure)
            for line in remote_lines:
                rf = fields_of(line)
                if rf.get("facility") and rf.get("doctor_id"):
                    _PARTNER_DOCTORS.setdefault(rf["facility"], set()).add(rf["doctor_id"])
            doctors = _world_doctors(chat)
            usable = usable_slots(chat, responses)
            verified = [slot for slot in usable if slot.get("language_unverified") != "true"]
            batch = _diverse_offers(verified if lang else usable, gender=gender, days=days, doctors=doctors, for_citizen=True)
            if verified or not more:
                break
    if not batch:
        if os.environ.get("CITY_ENV") == "cloud" and peers:
            replied_peers = {row.sender for row in responses}
            if peers - replied_peers:
                first_sent = next((
                    at for row in chat
                    if row.sender == agent and row.recipient in peers
                    and first_word(row.text) == "need.request"
                    and fields_of(row.text).get("request_id") == request_id
                    and (at := _when(row.sent_at)) is not None
                ), None)
                age = (datetime.now(timezone.utc) - first_sent).total_seconds() if first_sent is not None else 0.0
                if age < _PARTNER_CLOUD_WAIT and message.need_id:
                    delay = max(1.0, _PARTNER_CLOUD_WAIT - age)
                    key = (agent, message.need_id)
                    entry = (city, message, time.monotonic() + delay)
                    _PENDING_PARTNER_SEARCHES[key] = entry
                    _schedule_partner_wake(key, entry, delay)
                    return True
            _PENDING_PARTNER_SEARCHES.pop((agent, message.need_id), None)
        return False
    _PENDING_PARTNER_SEARCHES.pop((agent, message.need_id), None)
    addresses = await _facility_addresses(city, {slot["facility"] for slot in batch}, procedure)
    if search_cycle:
        batch = await _recheck_replacement(city, message, chat, citizen, batch, lang, lead)
        if batch is None:
            return True
        if not batch:
            return False
    text = _combined_offer_message(
        batch, number, priority, english=_reply_english(chat),
        addresses=addresses,
        trigger=offer_trigger, relaxed=relaxed, deadline=priority_deadline,
    )
    return await _send_offer_group(city, citizen, text, sent, offer_trigger)


async def _availability(
    city: City, message: Message, chat: list[Message], procedure: str, *, refresh: bool = False,
) -> list[Message]:
    if refresh:
        for request in ("agenda", f"world procedure={procedure} page=1", f"world procedure={procedure} page=2"):
            _invalidate(_ledger_cache_key(city, request))
    agenda, first_page = await asyncio.gather(
        _ledger_data(
            city, message.need_id, chat, "agenda",
            lambda row: row.sender == LEDGER and first_word(row.text) == "agenda",
            ttl=_AGENDA_SAMPLE_TTL if _BOOKING_WORK.get() is not None else 3,
            refresh=refresh,
        ),
        _availability_page(city, message, chat, procedure, 1, refresh=refresh),
    )
    if refresh:
        chat = [
            row for row in chat if row.sender != LEDGER
            or first_word(row.text) not in {"agenda", "slots", "world"}
            or (first_word(row.text) == "world" and not _all_slot_pages([row]))
        ]
    return _merge_history(chat, (row for row in (agenda, first_page) if row is not None))


def _world_page_reply(row: Message, procedure: str, page: int, day: str | None = None) -> bool:
    if row.sender != LEDGER or not _all_slot_pages([row]) or _page(row.text)[0] != page:
        return False
    header = fields_of(row.text.splitlines()[0])
    if header.get("procedure", procedure) != procedure:
        return False
    declared_day = header.get("day")
    if day is None:
        return declared_day in {None, "all"} and " day=" not in row.msg_id
    if declared_day is not None and declared_day != day:
        try:
            weekday = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")[date.fromisoformat(day).weekday()]
        except ValueError:
            return False
        if declared_day.lower() != weekday:
            return False
    dates = {
        _agenda_local(at).date().isoformat()
        for line in row.text.splitlines()
        if (at := _when(fields_of(line).get("at") or fields_of(line).get("agenda_date", ""))) is not None
    }
    return dates == {day} or (not dates and "slot_id=" not in row.text)


async def _availability_page(
    city: City, message: Message, chat: list[Message], procedure: str, page: int,
    *, refresh: bool = False, day: str | None = None,
) -> Message | None:
    if day is None and not refresh and page > 1:
        max_page = _known_world_max_page(city.agent_id, procedure)
        if max_page is not None and page > max_page:
            return None
    scope = chat if page == 1 else _slot_search_history(chat)
    request = f"world procedure={procedure}"
    if day is not None:
        request += f" day={day}"
        if not _exact(scope, city.agent_id, f"{request} page={page}"):
            # An empty unfiltered page supplies no evidence about a particular day.
            scope = []

    world_ttl = (
        _BOOKING_WORLD_CLOUD_TTL
        if os.environ.get("CITY_ENV") == "cloud" and (page <= 3 or day is not None)
        else (3 if page <= 2 else 0)
    )
    return await _ledger_data(
        city, message.need_id, scope, f"{request} page={page}",
        lambda row: _world_page_reply(row, procedure, page, day),
        ttl=world_ttl, timeout=_LEDGER_WAIT if page == 1 else 1.5,
        refresh=refresh,
    )


async def _next_slot_pages(
    city: City, message: Message, chat: list[Message], procedure: str,
    attempted: set[int], total: int, *, refresh: bool = False,
) -> list[Message]:
    pages = [page for page in range(2, min(total, _MAX_PAGE) + 1) if page not in attempted][:_PAGE_BATCH]
    attempted.update(pages)
    replies = await asyncio.gather(*(
        _availability_page(city, message, chat, procedure, page, refresh=refresh) for page in pages
    ))
    return [row for row in replies if row is not None]


async def _world_days(
    city: City, message: Message, chat: list[Message], procedure: str,
    days: list[str], *, refresh: bool,
) -> list[Message] | None:
    """Read all window days in parallel (one Relay round-trip instead of N sequential hops)."""
    if not days:
        return []
    first_pages = await asyncio.gather(*(
        _availability_page(city, message, chat, procedure, 1, refresh=refresh, day=day)
        for day in days
    ))
    if any(first is None for first in first_pages):
        return None
    replies: list[Message] = [first for first in first_pages if first is not None]
    extra_tasks = [
        _availability_page(city, message, chat, procedure, page, refresh=refresh, day=day)
        for day, first in zip(days, replies)
        for page in range(2, _page(first.text)[1] + 1)
    ]
    if extra_tasks:
        extra_replies = await asyncio.gather(*extra_tasks)
        if any(page is None for page in extra_replies):
            return None
        replies.extend(page for page in extra_replies if page is not None)
    return replies


async def _booking_metadata(
    city: City, message: Message, chat: list[Message], lines: list[str], procedure: str,
    *, lang: str, gender: str | None, facility: str | None, wheelchair: bool = False,
) -> list[Message]:
    doctors, facilities = _world_doctors(chat), _world_facilities(chat)
    for line in lines:
        slot = fields_of(line)
        doctor_id, site = slot.get("doctor_id"), slot.get("facility")
        if not doctor_id or slot.get("procedure") != procedure or (facility and site != facility):
            continue
        doctor = doctors.get(doctor_id, {})
        languages, complete = _language_profile(slot, doctor)
        language_missing = lang and _language_match(lang, languages, complete) is LanguageMatch.UNKNOWN
        gender_missing = gender is not None and not _doctor_gender(slot, doctor)
        access_missing = (
            wheelchair and _accessibility(slot.get("wheelchair")) is None
            and _accessibility(facilities.get(site, {}).get("wheelchair")) is None
            and site not in _BRERA_ACCESSIBILITY
        )
        if language_missing or gender_missing or access_missing:
            if os.environ.get("CITY_ENV") == "cloud":
                snap = _PUBLIC_SNAPSHOTS.get(_ledger_cache_key(city, "catalogue"))
                if snap is not None and time.monotonic() - snap[0] <= 1800.0:
                    return _merge_history(chat, [snap[1]])
            catalogue = await _ledger_data(
                city, message.need_id, chat, "catalogue",
                lambda row: row.sender == LEDGER and first_word(row.text) == "catalogue",
                ttl=1800, timeout=2,
            )
            if catalogue is not None:
                return _merge_history(chat, [catalogue])
            break
    return chat


async def _desk(
    city: City,
    message: Message,
    chat: list[Message],
    *,
    hold_self: bool,
    fixed: str | None,
) -> None:
    if message.sender == city.agent_id or await _confirmed_red_flag(city, message, chat):
        return
    act = understood(message).type
    if fixed is None:
        if _withdraws_booking(message):
            await _withdraw_booking(city, message, chat)
            return
        if _booking_withdrawn(city, chat) and not (
            act == "booking.receipt" and message.sender.startswith("agent:")
        ):
            return
    if act == "confirm" and message.sender.startswith("citizen:"):
        await _on_confirm(city, message, chat, hold_self=hold_self, fixed=fixed)
        return
    if act == "booking.receipt" and message.sender.startswith("agent:"):
        await _forward_receipt(city, message, chat)
        return
    if act in {"offer", "cancel"} and message.sender.startswith("agent:"):
        details = fields_of(message.text)
        if act == "cancel" and (details.get("offer_id") or details.get("booking_id")):
            await _partner_cancel(city, message, chat, fixed=fixed)
        elif _search_for_response(chat, city.agent_id, message):
            if message.need_id:
                _PENDING_PARTNER_SEARCHES.pop((city.agent_id, message.need_id), None)
            await _advance(city, message, fixed=fixed, chat=chat)
        return
    if message.sender.startswith("citizen:") and await _resolve_cross_consent(city, message, chat):
        return
    if message.sender == LEDGER and first_word(message.text) == "rules":
        return
    if message.sender == LEDGER or message.sender.startswith("citizen:"):
        await _advance(city, message, fixed=fixed, chat=chat)


async def _advance(
    city: City,
    message: Message,
    *,
    fixed: str | None,
    chat: list[Message] | None = None,
    work: _BookingWork | None = None,
    accepted: tuple[Message, ...] = (),
) -> None:
    need_key = message.need_id or message.msg_id
    key = (city.agent_id, need_key)
    async with _case_gate(_GATES, key):
        saved = _BOOKING_DEFERRED.pop(key, None)
        if saved is not None and time.monotonic() - saved.started >= _BOOKING_REPLY_WINDOW:
            saved = None
        if work is None and _BOOKING_TURN.get() and message.need_id:
            work = saved or _BookingWork(city, message)
            work.city, work.message = city, message
        if work is not None and accepted:
            work.accepted = _merge_history(work.accepted, accepted)
        try:
            fresh = await _case_history(city, message) if chat is None else chat
            fresh = _merge_history(fresh, work.accepted if work is not None else accepted)
        except Exception:
            if work is not None and work.waiting:
                # A redelivered push can retry the scoped read without losing
                # the completed lookups or replaying a booking already resumed.
                _BOOKING_DEFERRED[key] = work
            raise
        token = _BOOKING_WORK.set(work)
        try:
            while True:
                if work is not None:
                    work.waiting.clear()
                await _advance_alone(city, message, fresh, need_key, fixed=fixed)
                if work is None or not work.waiting:
                    return
                if not all(read.ready.is_set() for read in work.waiting):
                    # No other turn touched the case under this gate. The read objects carry
                    # correlated replies, so a push can resume without fetching the same history.
                    work.snapshot = fresh
                    _BOOKING_DEFERRED[key] = work
                    return
        except Exception:
            if work is not None and (saved is not None or work.waiting):
                # A failed send may already be in the mailbox. Reread it on retry.
                work.snapshot = None
                _BOOKING_DEFERRED[key] = work
            raise
        finally:
            _BOOKING_WORK.reset(token)


async def _advance_alone(
    city: City,
    message: Message,
    chat: list[Message],
    key: str,
    *,
    fixed: str | None,
) -> None:
    agent = city.agent_id
    citizen = _citizen(chat)
    if citizen is None:
        return
    if _closed_as_disruptor(chat, agent, citizen):
        if message.sender == citizen:
            await _close_disruptor(city, message)
        return
    english = _reply_english(chat)
    doctor_language, ambiguous_language = _doctor_language(chat)
    _learn_language_refusals(chat, agent, citizen, doctor_language)
    sent = _sent(key)
    if fixed is None and _booking_withdrawn(city, chat):
        return
    groups = _offer_groups(chat, agent, citizen)
    visible_triggers = {trigger for row in groups if (trigger := fields_of(row.text).get("offer_trigger"))}
    offered_before = _offered(chat, agent)
    for trigger in list(sent.groups):
        if trigger in visible_triggers or (not trigger and sent.groups[trigger] <= offered_before):
            del sent.groups[trigger]
    in_flight_slots = {slot for slots in sent.groups.values() for slot in slots}
    rounds = len(groups) + len(sent.groups)
    alternative, trigger_index, is_facility_cancel = _pending_alternative(
        chat, agent, citizen, groups, visible_triggers | sent.groups.keys(), keep_other_offers=True,
    )
    if is_facility_cancel:
        taken = _rejected_slots(chat, agent, citizen) | in_flight_slots
    else:
        taken = offered_before | in_flight_slots
    unavailable: set[str] = set()
    for row in chat:
        if row.sender != agent or row.recipient != citizen or first_word(row.text) != "cancel":
            continue
        fields = fields_of(row.text)
        rejected_at = _when(row.sent_at)
        if fields.get("reason") == "facility_unavailable" and (
            rejected_at is None or datetime.now(timezone.utc) - rejected_at < timedelta(minutes=24)
        ):
            facility = _our_offer(chat, agent, fields.get("offer_id", "")).get("facility")
            if facility:
                unavailable.add(facility)
    confirmed, cancelled = _booking_slots(chat, agent, citizen)
    intent = await _citizen_intent(city, message) if message.sender == citizen else None
    if await _reply_to_common_intent(city, message, chat, intent):
        return
    if intent in {"RECEIPT", "CHECKIN"}:
        receipt = _current_citizen_receipt(city, message, chat)
        if receipt is not None:
            await _say(city, citizen, receipt.text, delivery_key=f"receipt-reminder:{message.msg_id}")
        else:
            note = (
                "I don't have a confirmed receipt for this request yet."
                if english else "Per questa richiesta non ho ancora una ricevuta di prenotazione confermata."
            )
            await _booking_notice(city, chat, citizen, note)
        return
    if confirmed - cancelled:
        if intent in {"NONE", "ALTERNATIVE", "BOOKING"}:
            note = (
                "There is already a booking for this request. Do you need its receipt or help with the appointment?"
                if english else "C'è già una prenotazione per questa richiesta. Le serve la ricevuta o assistenza con l'appuntamento?"
            )
            await _booking_notice(city, chat, citizen, note)
        return
    replay = False
    if groups and not alternative and message.sender == citizen and understood(message).type == "need.request":
        last_group = groups[-1]
        is_repeat = any(
            row.sender == citizen and row.msg_id != message.msg_id and row.text == message.text
            for row in chat[:chat.index(last_group)]
        )
        if is_repeat and message in chat and _is_late_retry(message, last_group):
            trigger_index = chat.index(message)
            alternative = _trigger("replay", message.msg_id)
            replay = True
            taken = _rejected_slots(chat, agent, citizen) | in_flight_slots
        elif (
            intent == "ALTERNATIVE" and message in chat
            and chat.index(message) > chat.index(last_group)
            and (trigger := _trigger("citizen", message.msg_id)) not in visible_triggers
            and trigger not in sent.groups
        ):
            alternative, trigger_index = trigger, chat.index(message)
    if rounds and not alternative:
        if (
            groups and message.sender == citizen and understood(message).type == "cancel"
            and _declined_offer_ids(message, _offer_options(groups[-1].text))
        ):
            note = (
                "I’ve set that time aside. You can still choose any of the other available options."
                if english else "Ho scartato quell’orario. Può ancora scegliere una delle altre proposte disponibili."
            )
            await _booking_notice(city, chat, citizen, note)
        elif intent in {"NONE", "BOOKING"}:
            note = (
                "Would you like more appointment options or help with one of the times I offered?"
                if english else "Vuole vedere altri appuntamenti o le serve aiuto con uno degli orari proposti?"
            )
            await _booking_notice(city, chat, citizen, note)
        return
    if alternative in visible_triggers or alternative in sent.groups:
        return
    number = None if fixed else _number(chat)
    earlier_numbers = {
        option.get("prescription_number")
        for group in groups
        for option in _offer_options(group.text)
        if option.get("prescription_number")
    }
    is_renewal = bool(number and earlier_numbers and number not in earlier_numbers)
    if is_renewal:
        taken = _rejected_slots(chat, agent, citizen) | in_flight_slots
    all_declined = bool(
        fixed is None and groups and alternative == _trigger("group_cancel", groups[-1].msg_id)
    )
    if rounds >= MAX_OFFER_ROUNDS and not (is_facility_cancel or replay or is_renewal or all_declined):
        await _offer_outcome(city, chat, citizen, limit=True)
        return
    offer_trigger = alternative or _trigger("initial", key)
    replacing = bool(alternative)
    pref_days = _days(chat)
    time_windows = _booking_windows(chat) if fixed is None else []
    pressed_for_time = fixed is None and any(
        row.sender == citizen and row.recipient == agent and _LIMITED_TIME.search(row.text) for row in chat
    )
    question = next((
        row for row in reversed(chat)
        if row.sender == agent and row.recipient == citizen and first_word(row.text) == "data.request"
        and "time_windows" in fields_of(row.text).get("fields", "").split(",")
    ), None)
    available_days = pref_days if (time_windows or pressed_for_time or question is not None or all_declined) else None
    if (all_declined or (not rounds and pressed_for_time)) and not (pref_days or time_windows):
        if question is None:
            note = (
                "Which days and time windows work best for your visit?"
                if english else "Quali giorni e fasce orarie le sono più comodi per la visita?"
            )
            fields = "days,time_windows"
            if number is None:
                fields += ",prescription_number"
                note += " Please also include your prescription number." if english else " Mi indica anche il numero della ricetta?"
            await _say(city, citizen, f"data.request purpose=booking fields={fields} {note}",
                       delivery_key="booking.availability")
            return
        before_question = chat[:chat.index(question)]
        previous = {row.text for row in before_question if row.sender == citizen}
        if not any(
            row.sender == citizen and row.recipient == agent and row.text not in previous
            and understood(row).type in {"need.request", "data.response"}
            for row in chat[chat.index(question) + 1:]
        ):
            return
    # After one of our cancels the citizen gives up about five minutes later, while each Ledger read
    # costs a delivery round of minutes: re-verifying the prescription and re-reading the slots made the
    # replacement arrive after the verdict. Re-offer in the same turn from what is already in the case.
    # The Ledger still refuses a bad hold; an expired prescription keeps the full re-verification.
    # Only for facility-side cancels, only while the slot pages in hand still hold a future slot, and not
    # under the prescription-validity rule (P1), where the prescription is re-verified as before.
    fast_replace = (
        is_facility_cancel and 0 <= trigger_index < len(chat)
        and fields_of(chat[trigger_index].text).get("reason") in _FAST_REPLACE_REASONS
        and _LAST_RULES.get(agent, {}).get("P1") is not True
        and _slots_in_hand(chat, taken | _lost_slots(agent))
    )
    if fast_replace:
        _LOG.info("care.replace.fast", extra={"need_id": (message.need_id or "")[:48]})
    if ambiguous_language:
        if not _we(chat, agent, "purpose=doctor_language", to=citizen, word="data.request"):
            fields = "doctor_lang"
            note = "Which language should your doctor speak?" if english else "Quale lingua deve parlare il medico?"
            if fixed is None and number is None:
                fields += ",prescription_number"
                note += " Please also include your prescription number." if english else " Mi indica anche il numero della ricetta?"
            await _say(city, citizen, f"data.request purpose=doctor_language fields={fields} {note}")
        return
    if fixed is None and number is None:
        note = (
            "Please share your prescription number. In the same reply, you may mention preferred days, "
            "doctor's language or gender, or wheelchair access. These details are optional."
            if english else "Mi indica il numero della ricetta? Nella stessa risposta può aggiungere giorni, "
            "lingua o genere del medico preferiti, oppure se le serve accesso in sedia a rotelle. Sono facoltativi."
        )
        if not await _ask_booking_data(city, message, chat, citizen, "prescription_number", note):
            await _booking_notice(
                city, chat, citizen, "I can resume the search as soon as I have your prescription number."
                if english else "Potrò riprendere la ricerca appena avrò il numero della ricetta."
            )
        return

    refresh = replacing and not fast_replace and sent.refreshing != alternative and not any(
        row.sender == agent and row.recipient == LEDGER
        and first_word(row.text) == "world" and fields_of(row.text).get("page") == "1"
        for row in chat[trigger_index + 1:]
    )
    procedure = fixed
    priority = None
    schedule_procedure = None
    schedule = chat
    if number is not None:
        original = _prescription_reply(chat, number) or {}
        if refresh and original.get("state", "") in {"issued", ""} and original.get("priority") in {"U", "B", "D"}:
            schedule_procedure = original.get("procedure")
        elif not original and _preference(chat, "priority") != "P":
            service = _preference(chat, "service_type")
            schedule_procedure = next((code for code, name in _FACILITY_SERVICES.items() if name == service), None)
        verification = _booking_prescription(
            city, message, chat, number, trigger_index if replacing and not fast_replace else -1,
        )
        if schedule_procedure:
            if refresh:
                sent.refreshing = alternative
            reply, schedule = await asyncio.gather(
                verification, _availability(city, message, chat, schedule_procedure, refresh=refresh),
            )
        elif (
            _BOOKING_WORK.get() is not None
            and not original
            and _preference(chat, "priority") != "P"
            and _agenda_now(chat) is None
        ):
            # Overlap the shared agenda lookup with prescription verification so free-text
            # booking requests without service_type save a full Ledger round-trip.
            reply, agenda_row = await asyncio.gather(
                verification,
                _ledger_data(
                    city, message.need_id, chat, "agenda",
                    lambda row: row.sender == LEDGER and first_word(row.text) == "agenda",
                    ttl=_AGENDA_SAMPLE_TTL, refresh=refresh,
                ),
            )
            if agenda_row is not None:
                chat = _merge_history(chat, [agenda_row])
        else:
            reply = await verification
        # An explicit expiry for this prescription is enough to ask for its renewal if
        # the new lookup times out. Do not reuse the pre-cancellation verification.
        expired_cancel = any(
            row.sender == agent and row.recipient == citizen and first_word(row.text) == "cancel"
            and fields_of(row.text).get("reason") == "prescription_expired"
            and _our_offer(chat, agent, fields_of(row.text).get("offer_id", "")).get("prescription_number") == number
            for row in chat
        )
        p1_active = _LAST_RULES.get(agent, {}).get("P1") is True
        if _prescription_locally_expired(reply, _agenda_now(chat), p1_active=p1_active) or (expired_cancel and reply is None):
            if not _we(chat, agent, "purpose=prescription_renewal", to=citizen, word="data.request"):
                note = (
                    "The prescription has expired. I can resume your search as soon as your GP renews it."
                    if english else "La ricetta è scaduta. Riprenderò la ricerca appena il medico di base la rinnova."
                )
                await _say(city, citizen, f"data.request purpose=prescription_renewal fields=prescription_number {note}")
            return
        if reply is None:
            work = _BOOKING_WORK.get()
            if work is not None:
                prescription = work.reads.get(f"prescription prescription_number={number}")
                if prescription in work.waiting:
                    # Availability was speculative. A refusal or priority P can be
                    # answered as soon as the prescription arrives.
                    work.waiting.intersection_update({prescription})
                    return
            await _booking_notice(
                city, chat, citizen, "I could not verify the prescription in time. I will resume when the Ledger replies; you can also check the number."
                if english else "Non ho ricevuto la verifica della ricetta in tempo. Riprendo alla risposta del registro; può anche controllare il numero."
            )
            return
        state = reply.get("state", "")
        procedure = reply.get("procedure")
        priority = reply.get("priority")
        if not procedure or priority not in {"U", "B", "D", "P"} or state not in {"", "issued"}:
            await _booking_notice(
                city, chat, citizen, "I could not verify a usable prescription. Could you check the number?"
                if english else "Non risulta una ricetta utilizzabile. Può controllare il numero che mi ha inviato?"
            )
            return

    if priority == "P":
        await _offer_waiting_list(city, message, chat, citizen, procedure, number)
        return
    if procedure is None:
        return

    if schedule_procedure == procedure:
        chat = schedule
    else:
        if refresh:
            sent.refreshing = alternative
        chat = await _availability(city, message, chat, procedure, refresh=refresh)
    now = _agenda_now(chat)
    if now is None or _latest_slots(chat) is None:
        work = _BOOKING_WORK.get()
        if work is not None and work.waiting:
            return
        await _booking_notice(
            city, chat, citizen, "I could not confirm availability. I will resume if the schedule arrives."
            if english else "Non ho potuto confermare la disponibilità. Riprendo appena arriva l’agenda."
        )
        return

    # Keep the priority window from the first offer for the SAME prescription (renewals get a fresh window).
    same_rx_groups = [
        group for group in groups
        if not number or any(option.get("prescription_number") == number for option in _offer_options(group.text))
    ]
    deadline = next((
        at for group in same_rx_groups
        if (at := _when(fields_of(group.text.splitlines()[0]).get("booking_deadline", ""))) is not None
    ), None)
    if deadline is None:
        anchor = _booking_window_start(chat, agent, citizen, now, renewed_number=number if is_renewal else None)
        deadline = _priority_deadline(anchor, priority)

    gender = _gender(chat)
    lead = _REBOOK_LEAD if replacing and priority != "U" else _FACILITY_CONFIRM_LEAD
    own_facility = agent if fixed == "CONS-GIN" else None

    chosen: list[dict[str, str]] = []
    fully_matched: list[dict[str, str]] = []
    batch: list[dict[str, str]] = []
    fetched_pages: set[int] = set()
    world_lines: list[str] = []
    doctors: dict[str, dict[str, str]] = {}
    lost = _lost_slots(agent)
    contended = _claimed_elsewhere(agent, key)
    slot_pages = _all_slot_pages(chat)
    scoped = deadline is not None and any(_page(page)[1] > _MAX_PAGE for page in slot_pages)
    if scoped:
        first_day, last_day = _agenda_local(now).date(), _agenda_local(deadline).date()
        dates = [first_day + timedelta(days=i) for i in range((last_day - first_day).days + 1)]
        days = [date.isoformat() for date in dates if date.weekday() < 5]
        scoped_pages = await _world_days(city, message, chat, procedure, days, refresh=refresh)
        if scoped_pages is None:
            work = _BOOKING_WORK.get()
            if work is None or not work.waiting:
                note = (
                    "I could not verify all the dates in your booking window."
                    if english else "Non ho potuto verificare tutte le date nella finestra di prenotazione."
                )
                await _booking_notice(city, chat, citizen, note)
            return
        chat = _merge_history(chat, scoped_pages)
        scoped_lines = [line for page in scoped_pages for line in page.text.splitlines()]
    for _ in range(_MAX_PAGE):
        slot_pages = _all_slot_pages(chat)
        page_nums = [_page(p) for p in slot_pages]
        fetched_pages.update(p for p, _ in page_nums)
        # Use the latest page-1 total (capped by any Ledger SCHEMA_INVALID limit) instead of
        # max() over stale history, so shrinking worlds never request an out-of-range page.
        latest_totals = [t for p, t in page_nums if p == 1]
        pages = latest_totals[-1] if latest_totals else max((t for _, t in page_nums), default=1)
        known_max = _known_world_max_page(agent, procedure)
        if known_max is not None:
            pages = min(pages, known_max)
        world_lines = scoped_lines if scoped else [line for page_text in slot_pages for line in page_text.splitlines()]
        chat = await _booking_metadata(
            city, message, chat, world_lines, procedure, lang=doctor_language,
            gender=gender, facility=own_facility, wheelchair=_wheelchair_requested(chat),
        )
        now = _agenda_now(chat) or now
        doctors = _world_doctors(chat)
        chosen = [
            slot for slot in fitting(
                world_lines, now=now, priority=priority, lang=doctor_language, gender=gender,
                days=pref_days, facility=own_facility, procedure=procedure, doctors=doctors,
                facilities=_world_facilities(chat), wheelchair=_wheelchair_requested(chat),
                deadline=deadline, min_lead=lead,
            )
            if slot["slot_id"] not in taken and slot["facility"] not in unavailable
            and _within_booking_schedule(slot, available_days, time_windows)
            and slot["slot_id"] not in lost
        ]
        if is_facility_cancel:
            # Prefer brand-new slots first, keeping still-free slots from the disrupted group as backup.
            chosen.sort(key=lambda slot: slot["slot_id"] in offered_before)
        fully_matched = [
            slot for slot in chosen
            if slot.get("language_unverified") != "true" and not _preference_penalty(
                slot, _slot_day(slot), gender, pref_days, doctors.get(slot["doctor_id"], {})
            )
        ]
        verified = [slot for slot in chosen if slot.get("language_unverified") != "true"]
        batch = _diverse_offers(
            fully_matched or (verified if doctor_language else chosen),
            gender=gender, days=pref_days, doctors=doctors, for_citizen=True, contended=contended,
        )
        has_days = len({_slot_day(slot) for slot in batch}) >= 2 or (pref_days and len(pref_days) == 1)
        has_doctors = len({slot["doctor_id"] for slot in batch}) >= 2
        comfortable = [slot for slot in fully_matched if slot.get("near_lead") != "true"]
        if scoped or (
            len(comfortable) >= min(_SUFFICIENT_OFFERS, _OFFER_LIMIT) and has_days and has_doctors
        ) or (os.environ.get("CITY_ENV") == "cloud" and len(comfortable) >= 4):
            break
        if fast_replace and batch:
            break  # more pages would cost another Ledger round before the citizen hears back
        replies = await _next_slot_pages(city, message, chat, procedure, fetched_pages, pages, refresh=refresh)
        if not replies:
            break
        chat = _merge_history(chat, replies)

    work = _BOOKING_WORK.get()
    if work is not None and work.waiting and not any(slot.get("near_lead") != "true" for slot in fully_matched):
        return
    local_compatible = any(slot.get("language_unverified") != "true" for slot in chosen)
    declined_cross_asst = _we(chat, agent, "reason=consent_declined", to=citizen, word="cancel")
    can_ask_partners = fixed is None and bool(number) and bool(priority) and not declined_cross_asst
    search_partners = partial(
        _cross_asst_search, city, message, procedure=procedure, priority=priority, number=number,
        now=now, taken=taken, citizen=citizen, sent=sent,
        search_cycle=alternative,
        offer_trigger=offer_trigger, priority_deadline=deadline,
        unavailable=unavailable, available_days=available_days, time_windows=time_windows,
    )
    if can_ask_partners and not local_compatible and await search_partners(chat):
        return
    if batch:
        addresses = await _facility_addresses(city, {slot["facility"] for slot in batch}, procedure)
        if replacing:
            batch = await _recheck_replacement(city, message, chat, citizen, batch, doctor_language, lead)
            if batch is None:
                return
        else:
            now = _agenda_now(chat) or now
            batch = [
                slot for slot in batch
                if (at := _when(slot.get("at") or slot["agenda_date"])) is not None
                and min(at, _when(slot.get("expiry", "")) or at) > now
            ]
        text_out = _combined_offer_message(
            batch, number, priority, english=english, alternate_days_or_doctor=not fully_matched,
            addresses=addresses,
            trigger=offer_trigger, deadline=deadline,
        )
        if await _send_offer_group(city, citizen, text_out, sent, offer_trigger, case=key):
            return

    already_relaxed = any(
        row.sender == agent and row.recipient == citizen and first_word(row.text) == "offer"
        and "relaxed=true" in row.text.split()
        for row in chat
    )
    if fixed is None and priority in {"U", "B", "D"} and not already_relaxed:
        if scoped and deadline is not None:
            after_window = _after_agenda_days(_agenda_local(max(now, deadline)), 1).date().isoformat()
            later = await _world_days(city, message, chat, procedure, [after_window], refresh=refresh)
            if later is None and work is not None and work.waiting:
                return
            if later:
                chat = _merge_history(chat, later)
                doctors = _world_doctors(chat)
                world_lines.extend(line for page in later for line in page.text.splitlines())
        facilities_map = _world_facilities(chat)
        wc_req = _wheelchair_requested(chat)
        # Tiered constraint relaxation so 0-acceptable-slot journeys (e.g. rare languages like ar/tr/en
        # with no matching doctor) ALWAYS receive a real relaxed=true alternative (0 pts) instead of
        # penalized silence (-1 pt). Each tier gives up one more constraint; the first non-empty wins.
        def beyond_deadline(lang: str, wheelchair: bool) -> list[dict[str, str]]:
            return [
                slot for slot in fitting(
                    world_lines, now=now, priority=None, lang=lang, gender=None, days=None,
                    facility=own_facility, procedure=procedure, doctors=doctors,
                    facilities=facilities_map, wheelchair=wheelchair,
                )
                if slot["facility"] not in unavailable
            ]

        def fresh(slot: dict[str, str]) -> bool:
            return slot["slot_id"] not in taken and slot["slot_id"] not in lost

        same_needs = [
            slot for slot in beyond_deadline(doctor_language, wc_req)
            if fresh(slot) and slot.get("language_unverified") != "true"
        ]
        relaxed = (
            [slot for slot in same_needs if _within_booking_schedule(slot, available_days, time_windows)][:2]
            or same_needs[:2]
        )
        # Nothing local keeps the citizen's language: a partner's first free slot does, so ask before
        # giving up the language too (the partner reply comes back through the usual wake-up).
        if not relaxed and can_ask_partners and await search_partners(chat, relaxed=True):
            return
        if not relaxed:
            any_doctor = beyond_deadline("", False)
            relaxed = [slot for slot in any_doctor if fresh(slot)][:2] or any_doctor[:2]
        if relaxed:
            addresses = await _facility_addresses(city, {slot["facility"] for slot in relaxed}, procedure)
            if replacing:
                relaxed = await _recheck_replacement(city, message, chat, citizen, relaxed, doctor_language, lead)
                if relaxed is None:
                    return
            text_out = _combined_offer_message(
                relaxed, number, priority, english=english,
                addresses=addresses,
                trigger=offer_trigger, relaxed=True, deadline=deadline,
            )
            if await _send_offer_group(city, citizen, text_out, sent, offer_trigger):
                return

    if not sent.withdrawn:
        await _offer_outcome(city, chat, citizen, limit=False)


def _current_citizen_receipt(city: City, message: Message, chat: list[Message]) -> Message | None:
    """Use a receipt already sent to this citizen, unless its booking was then cancelled."""
    agent, citizen = city.agent_id, message.sender
    for index in range(len(chat) - 1, -1, -1):
        row = chat[index]
        if (
            row.sender != agent or row.recipient != citizen or row.need_id != message.need_id
            or first_word(row.text) != "booking.receipt"
        ):
            continue
        fields = fields_of(row.text)
        if not fields.get("booking_id") or not fields.get("ledger_ref"):
            return None
        for later in chat[index + 1:]:
            if later.need_id != row.need_id or first_word(later.text) != "cancel":
                continue
            if (later.sender == agent and later.recipient == citizen) or (
                later.sender.startswith("agent:") and later.recipient == agent
            ):
                cancelled = fields_of(later.text).get("booking_id")
                if cancelled is None or cancelled == fields["booking_id"]:
                    return None
        return row
    return None


async def _booking_notice(
    city: City, chat: list[Message], citizen: str, note: str, *, status: str | None = None,
) -> None:
    previous = next((
        row for row in reversed(chat)
        if row.sender == city.agent_id and row.recipient == citizen and row.text == note
    ), None)
    if previous is None:
        await _say(city, citizen, note, status=status)
    elif city.inbound is not None and city.inbound.sender == citizen and _is_late_retry(city.inbound, previous):
        await _say(city, citizen, note, delivery_key=f"booking.notice:{city.inbound.msg_id}", status=status)


async def _offer_outcome(
    city: City, chat: list[Message], citizen: str, *, limit: bool,
) -> None:
    if limit:
        # Valid offers are still open: the citizen can confirm one of the latest group.
        note = (
            "I understand how important this visit is. I have already sent three groups of options; "
            "you can still confirm any valid offer from the latest group."
            if _reply_english(chat) else
            "Capisco l’importanza della visita. Ho già inviato tre gruppi di proposte: "
            "può ancora confermare un’offerta valida dell’ultimo gruppo."
        )
        await _booking_notice(city, chat, citizen, note)
        return
    # Every available slot has been proposed: close now so the journey ends instead of waiting for retries.
    note = (
        "I checked availability across facilities and no further appointment is available, so I am closing this request."
        if _reply_english(chat) else
        "Ho verificato la disponibilità in tutte le strutture e non ci sono altri appuntamenti: chiudo la richiesta."
    )
    await _booking_notice(city, chat, citizen, f"case.closed reason=no_availability {note}", status="closed")


async def _offer_waiting_list(
    city: City,
    message: Message,
    chat: list[Message],
    citizen: str,
    procedure: str | None,
    number: str | None,
) -> None:
    offer_id = f"wl-{message.need_id or message.msg_id}"
    token = f"offer_id={offer_id}"
    if _we(chat, city.agent_id, token, to=citizen, word="offer"):
        return
    parts = ["offer", token, "waiting_list=true", "priority=P"]
    if procedure:
        parts.append(f"procedure={procedure}")
    if number:
        parts.append(f"prescription_number={number}")
    note = (
        "Your prescription is planned care. The protocol offers a waiting list for this priority."
        if _reply_english(chat)
        else "Per questa ricetta programmata il protocollo prevede la lista d’attesa."
    )
    await _say(city, citizen, " ".join(parts) + " " + note)


def _latest_cross_question(chat: list[Message], agent: str, citizen: str, need_id: str) -> Message | None:
    return next((
        row for row in reversed(chat)
        if row.need_id == need_id and row.sender == agent and row.recipient == citizen
        and first_word(row.text) == "consent" and fields_of(row.text).get("purpose") == "cross_asst"
    ), None)


def _offer_in_group(
    chat: list[Message], agent: str, citizen: str, batch: Message, offer_id: str,
) -> dict[str, str]:
    index = chat.index(batch)
    options = _offer_options(batch.text)
    if not any(option["offer_id"] == offer_id for option in options):
        return {}
    for row in chat[index + 1:]:
        if not _is_later(batch, row):
            continue
        if row.sender == agent and row.recipient == citizen and first_word(row.text) == "cancel":
            if fields_of(row.text).get("offer_id") == offer_id:
                return {}
        elif row.sender == citizen and row.recipient == agent and understood(row).type == "cancel":
            if offer_id in _declined_offer_ids(row, options):
                return {}
    return next((option for option in options if option["offer_id"] == offer_id), {})


def _current_offer(chat: list[Message], agent: str, citizen: str, offer_id: str) -> dict[str, str]:
    groups = _offer_groups(chat, agent, citizen)
    batch = groups[-1] if groups else None
    index = chat.index(batch) if batch is not None else -1
    seen_waiting: set[str] = set()
    for position, row in enumerate(chat):
        if row.sender != agent or row.recipient != citizen:
            continue
        for option in _offer_options(row.text):
            if option.get("waiting_list") != "true" or option["offer_id"] in seen_waiting:
                continue
            seen_waiting.add(option["offer_id"])
            if position > index:
                batch, index = row, position
    if batch is None:
        return {}
    hit = _offer_in_group(chat, agent, citizen, batch, offer_id)
    if hit:
        return hit
    # If the citizen confirmed a still-valid, uncancelled offer from an earlier batch
    # (for instance while a replacement batch was in flight), honor it instead of looping.
    for earlier in reversed(groups[:-1]):
        if fields_of(earlier.text.splitlines()[0]).get("relaxed") == "true":
            continue
        hit = _offer_in_group(chat, agent, citizen, earlier, offer_id)
        if hit:
            return hit
    return {}


_CROSS_REFS: OrderedDict[tuple[str, str], tuple[str, str]] = OrderedDict()


async def _fresh_cross_ref(
    city: City, message: Message, question: Message, chat: list[Message], offer_id: str,
) -> bool:
    fields = _citizen_fields(message)
    ref = fields.get("consent_ref")
    if (
        not message.need_id or message.need_id != question.need_id
        or message.sender != question.recipient or message.recipient != city.agent_id
        or understood(message).type != "consent" or fields.get("purpose") != "cross_asst"
        or fields.get("offer_id") != offer_id or not _valid_token(ref) or not _is_later(question, message)
    ):
        return False
    ids = [row.msg_id for row in chat]
    if question.msg_id not in ids or message.msg_id not in ids or ids.index(question.msg_id) >= ids.index(message.msg_id):
        return False
    for row in chat:
        if row.msg_id != message.msg_id and _citizen_fields(row).get("consent_ref") == ref:
            return False
    key = (city.agent_id, hashlib.sha256(ref.encode()).hexdigest())
    binding = (message.need_id, offer_id)
    if key in _CROSS_REFS:
        return False
    _CROSS_REFS[key] = binding
    if len(_CROSS_REFS) > _SENT_NEEDS:
        _CROSS_REFS.popitem(last=False)
    return True


async def _resolve_cross_consent(
    city: City, message: Message, chat: list[Message],
) -> bool:
    if not message.need_id:
        return False
    question = _latest_cross_question(chat, city.agent_id, message.sender, message.need_id)
    if question is None:
        return understood(message).type == "consent"
    offer_id = fields_of(question.text).get("offer_id", "")
    offer = _current_offer(chat, city.agent_id, message.sender, offer_id)
    if not offer.get("request_id"):
        return understood(message).type == "consent"
    act = understood(message).type
    fields = _citizen_fields(message)
    if any(
        (sent.get("local_offer_id") or sent.get("offer_id")) == offer_id
        for sent in _partner_confirmations(chat, city.agent_id, offer["facility"])
    ):
        return act == "consent"
    if act == "consent" and _valid_token(fields.get("consent_ref")):
        if await _fresh_cross_ref(city, message, question, chat, offer_id):
            await _on_confirm(city, message, chat, hold_self=False, authorized_offer_id=offer_id)
        return True
    if act == "consent" and fields.get("purpose") not in (None, "cross_asst"):
        return True
    if act not in {"consent", "need.request", "data.response"}:
        return False
    note = (
        "I have not sent your details. If you want, I can look for another local option."
        if _reply_english(chat)
        else "Non ho trasmesso i suoi dati. Se vuole, posso cercare un’altra opzione nella nostra ASST."
    )
    await _say(city, message.sender, f"cancel offer_id={offer_id} reason=consent_declined {note}")
    return True


def _inbound_partner_offer(
    chat: list[Message], agent: str, confirm: Message, offer_id: object, slot_id: object,
) -> dict[str, str]:
    if not confirm.need_id or confirm.recipient != agent:
        return {}
    request_id = fields_of(confirm.text).get("request_id")
    candidates: dict[str, dict[str, str]] = {}
    active_requests: set[str] = set()
    latest_request = ""
    for row in chat:
        if row.msg_id == confirm.msg_id:
            break
        if row.need_id != confirm.need_id or not _is_later(row, confirm):
            continue
        if row.sender == confirm.sender and row.recipient == agent and first_word(row.text) == "need.request":
            identifier = fields_of(row.text).get("request_id")
            if identifier:
                active_requests.add(identifier)
                latest_request = identifier
        if row.sender != agent or row.recipient != confirm.sender:
            continue
        if first_word(row.text) == "offer":
            for line in row.text.splitlines():
                slot = fields_of(line)
                identifier = slot.get("request_id")
                if (
                    identifier in active_requests and (request_id is None or identifier == request_id)
                    and slot.get("offer_id") == offer_id and slot.get("slot_id") == slot_id
                    and slot.get("facility") == agent
                ):
                    candidates[identifier] = slot
        elif first_word(row.text) == "cancel":
            fields = fields_of(row.text)
            identifier = fields.get("request_id")
            if identifier and fields.get("offer_id") in (None, offer_id):
                candidates.pop(identifier, None)
    else:
        return {}
    if len(candidates) != 1:
        return {}
    return candidates.get(latest_request, {})


def _pending_facility_consent(chat: list[Message], agent: str, message: Message) -> Message | None:
    if not message.need_id:
        return None
    question = _latest_cross_question(chat, agent, message.sender, message.need_id)
    if question is None:
        return None
    fields = fields_of(question.text)
    request_id = fields.get("request_id")
    offer_id = fields.get("offer_id")
    if not request_id or not offer_id:
        return None
    if any(
        row.sender == agent and row.need_id == message.need_id
        and row.recipient == LEDGER and first_word(row.text) == "hold"
        and fields_of(row.text).get("offer_id") == offer_id
        for row in chat[chat.index(question) + 1:]
    ):
        return None
    return question


async def _ask_facility_consent(
    city: City, chat: list[Message], citizen: str, need_id: str | None, offer_id: str, request_id: str,
) -> None:
    if need_id is None:
        return
    question = _latest_cross_question(chat, city.agent_id, citizen, need_id)
    if question is not None and fields_of(question.text).get("offer_id") == offer_id:
        return
    note = (
        "May I use the details needed to confirm this appointment at our facility?"
        if _reply_english(chat)
        else "Posso usare i dati necessari per confermare questo appuntamento presso la nostra struttura?"
    )
    await _say(
        city, citizen,
        f"consent purpose=cross_asst offer_id={offer_id} request_id={request_id} {note}",
    )


async def _facility_consent(city: City, message: Message, chat: list[Message], hold_self: bool) -> bool:
    question = _pending_facility_consent(chat, city.agent_id, message)
    if question is None:
        return False
    question_fields = fields_of(question.text)
    offer_id = question_fields["offer_id"]
    request_id = question_fields["request_id"]
    for row in reversed(chat[:chat.index(question)]):
        if row.recipient != city.agent_id or not row.sender.startswith("agent:") or row.need_id != message.need_id:
            continue
        if understood(row).type != "confirm":
            continue
        fields = _citizen_fields(row)
        if fields.get("citizen") != message.sender or fields.get("offer_id") != offer_id:
            continue
        offered = _inbound_partner_offer(chat, city.agent_id, row, offer_id, fields.get("slot_id"))
        if offered.get("request_id") != request_id:
            continue
        if await _fresh_cross_ref(city, message, question, chat, offer_id):
            await _on_confirm(
                city, row, chat, hold_self=hold_self, facility_consent_ref=str(_citizen_fields(message)["consent_ref"]),
            )
        elif understood(message).type in {"consent", "need.request", "data.response"}:
            cancelled = _citizen_fields(message)
            if not cancelled.get("consent_ref") and (
                understood(message).type != "consent" or cancelled.get("purpose") == "cross_asst"
            ):
                policy = await _read_p2(city, message, chat)
                reason = "rule_p2_no_consent" if policy is True else "facility_unavailable"
                await _say(city, row.sender, f"cancel reason={reason} request_id={request_id} offer_id={offer_id}")
        return True
    return True


async def _partner_offer_current(city: City, message: Message, offer: dict[str, str], chat: list[Message]) -> bool:
    limit = _when(offer.get("expiry") or offer.get("agenda_date") or "")
    if limit is None or not _weekday_slot(offer):
        return False
    for row in chat:
        if row.sender != city.agent_id or row.recipient != message.sender or first_word(row.text) != "cancel":
            continue
        fields = fields_of(row.text)
        if fields.get("offer_id") == offer.get("offer_id") and fields.get("request_id") == offer.get("request_id"):
            return False
    if os.environ.get("CITY_ENV") == "cloud":
        snap = _PUBLIC_SNAPSHOTS.get(_ledger_cache_key(city, "agenda"))
        now = _agenda_now([snap[1]]) if snap is not None else _agenda_now(chat)
        if now is not None:
            return now < limit
        # Do not spuriously reject a partner's booking when agenda snapshot is cold:
        # let the Ledger's hold be the authoritative expiry check.
        return True
    previous = {row.msg_id for row in chat}

    def current_agenda(row: Message) -> bool:
        return row.msg_id not in previous and row.sender == LEDGER and first_word(row.text) == "agenda"

    fresh = await _until(
        city, message.need_id, chat, lambda rows: any(map(current_agenda, rows)),
        accept=current_agenda, timeout=2, send=partial(_say, city, LEDGER, "agenda"),
    )
    now = _agenda_now([row for row in fresh if current_agenda(row)])
    if now is None or now >= limit:
        return False
    for row in fresh:
        if row.sender != city.agent_id or row.recipient != message.sender or first_word(row.text) != "cancel":
            continue
        fields = fields_of(row.text)
        if fields.get("offer_id") == offer.get("offer_id") and fields.get("request_id") == offer.get("request_id"):
            return False
    return True


async def _on_confirm(
    city: City,
    message: Message,
    chat: list[Message],
    *,
    hold_self: bool,
    fixed: str | None = None,
    authorized_offer_id: str = "",
    facility_consent_ref: str = "",
) -> None:
    agent = city.agent_id
    fields = _citizen_fields(message)
    offer_id = authorized_offer_id or fields.get("offer_id")
    request_id = None
    partner_offer_id = None
    consent = fields.get("consent_ref")
    from_citizen = message.sender.startswith("citizen:")
    if from_citizen:
        offered_before_selection = [
            row for row in chat if not (
                row.sender == agent and row.recipient == message.sender
                and first_word(row.text) == "offer" and not _is_later(row, message)
            )
        ]
        offer = (
            _current_offer(offered_before_selection, agent, message.sender, offer_id)
            if isinstance(offer_id, str) else {}
        )
        english = _reply_english(chat, message.text)
        if offer.get("waiting_list") == "true":
            note = (
                "Thank you. This is a waiting-list option; there is no confirmed appointment yet."
                if english else "Grazie. Ha scelto la lista d’attesa. Per ora non c’è un appuntamento confermato."
            )
            await _booking_notice(city, chat, message.sender, note)
            return
        slot = offer.get("slot_id")
        if not slot or (fields.get("slot_id") and fields["slot_id"] != slot):
            note = (
                "Please send the offer_id of an appointment I proposed so I can confirm the right slot."
                if english else "Mi indica l’offer_id di una delle proposte, così posso confermare lo slot corretto?"
            )
            await _booking_notice(city, chat, message.sender, note)
            return
        citizen = message.sender
        groups = _offer_groups(offered_before_selection, agent, citizen)
        source_group = next((
            group for group in reversed(groups)
            if any(option["offer_id"] == offer_id for option in _offer_options(group.text))
        ), groups[-1] if groups else None)
        header = fields_of(source_group.text.splitlines()[0]) if source_group is not None else {}
        if header.get("relaxed") == "true":
            note = (
                "This option was informational. Your appointment is not booked. "
                "I have no bookable slot with the current requirements."
                if english else "La proposta era indicativa. L’appuntamento non è prenotato. "
                "Con i requisiti attuali non risulta uno slot prenotabile."
            )
            await _booking_notice(city, chat, citizen, note)
            return
        limit = _when(header.get("booking_deadline", ""))
        appointment = _when(offer.get("agenda_date", ""))
        if limit is not None and appointment is not None and appointment > limit:
            note = (
                "This appointment is after your prescription's priority deadline. I am checking if an earlier slot has opened."
                if english else "Questo appuntamento è oltre la scadenza della ricetta. Verifico se si è liberato un posto prima."
            )
            if not _we(chat, agent, f"offer_id={offer_id}", to=citizen, word="cancel"):
                await _say(city, citizen, f"cancel offer_id={offer_id} reason=deadline {note}")
            await _advance(city, message, fixed=fixed)
            return
        confirmed, cancelled = _booking_slots(chat, agent, citizen)
        pending_slots = confirmed - cancelled
        if pending_slots:
            has_receipt = any(
                row.sender == agent and row.recipient == citizen and first_word(row.text) == "booking.receipt"
                for row in chat
            )
            if not has_receipt:
                if os.environ.get("CITY_ENV") == "cloud":
                    read_ag = _BOOKING_READS.get(_booking_read_key(agent, "agenda", message.need_id))
                    snap_ag = _PUBLIC_SNAPSHOTS.get(_ledger_cache_key(city, "agenda"))
                    now_check = max((
                        at for at in (
                            _agenda_now(chat),
                            _agenda_now([read_ag.reply]) if read_ag and read_ag.reply else None,
                            _agenda_now([snap_ag[1]]) if snap_ag else None,
                        ) if at is not None
                    ), default=None)
                    last_fwd = next((
                        row for row in reversed(chat)
                        if row.sender == agent and row.recipient.startswith("agent:")
                        and first_word(row.text) == "confirm"
                        and fields_of(row.text).get("slot_id") in pending_slots
                    ), None)
                    fwd_fields = fields_of(last_fwd.text) if last_fwd is not None else {}
                    fwd_offer_id = fwd_fields.get("local_offer_id") or fwd_fields.get("offer_id") or offer_id
                    fwd_slot = fwd_fields.get("slot_id", "")
                    fwd_at = _when(fwd_fields.get("agenda_date", ""))
                    fwd_sent = _when(last_fwd.sent_at) if last_fwd is not None else None
                    slot_expired = now_check is not None and fwd_at is not None and fwd_at <= now_check
                    facility_stalled = (
                        fwd_sent is not None
                        and (datetime.now(timezone.utc) - fwd_sent) >= timedelta(seconds=180)
                    )
                    if last_fwd is not None and (slot_expired or facility_stalled):
                        if fwd_slot:
                            _mark_slot_lost(agent, fwd_slot)
                        reason = "past" if slot_expired else "facility_unavailable"
                        note = (
                            "The facility did not confirm that slot in time; I am finding an alternative right away."
                            if english else "La struttura non ha confermato quello slot in tempo; le propongo subito un'alternativa."
                        )
                        if fwd_offer_id and not _we(chat, agent, f"offer_id={fwd_offer_id}", to=citizen, word="cancel"):
                            await _say(city, citizen, f"cancel offer_id={fwd_offer_id} reason={reason} {note}")
                        await _advance(city, message, fixed=fixed)
                        return
                await _booking_notice(
                    city, chat, citizen,
                    "I have already sent your request to the facility. I will send the receipt when it is confirmed."
                    if english else "Ho già inoltrato la richiesta alla struttura. Le invierò la ricevuta dopo la conferma.",
                )
            return
        read = _BOOKING_READS.get(_booking_read_key(agent, "agenda", message.need_id))
        snap_ag = _PUBLIC_SNAPSHOTS.get(_ledger_cache_key(city, "agenda"))
        shared_now = _agenda_now([read.reply]) if read is not None and read.reply is not None else None
        snap_now = _agenda_now([snap_ag[1]]) if snap_ag is not None else None
        now = max((at for at in (_agenda_now(chat), shared_now, snap_now) if at is not None), default=None)
        expiry = min((at for at in (_when(offer.get("expiry", "")), appointment) if at is not None), default=None)
        if now is not None and expiry is not None and expiry <= now + _FACILITY_CONFIRM_LEAD:
            reason = "past" if expiry <= now else "insufficient_time"
            note = (
                "There is no longer enough time to confirm that slot. I am checking for another option."
                if english else "Non c’è più tempo per confermare quello slot. Cerco subito un’altra opzione."
            )
            await _say(city, citizen, f"cancel offer_id={offer_id} reason={reason} {note}")
            await _advance(city, message, fixed=fixed)
            return
        if not _weekday_slot(offer):
            note = (
                "Appointments are available Monday through Friday. I will look for a weekday slot."
                if english else "Gli appuntamenti sono disponibili dal lunedì al venerdì. Cerco uno slot feriale."
            )
            if not _we(chat, agent, f"offer_id={offer_id}", to=citizen, word="cancel"):
                await _say(city, citizen, f"cancel offer_id={offer_id} reason=facility_unavailable {note}")
            await _advance(city, message, fixed=fixed)
            return
        facility = offer.get("facility")
        number = offer.get("prescription_number")
        request_id = offer.get("request_id")
        partner_offer_id = offer.get("partner_offer_id")
        if _is_urgent_reserve(offer) and offer.get("priority") != "U":
            note = (
                "That slot is reserved for urgent cases. I am checking for another appointment."
                if english else "Quello slot è riservato alle urgenze. Cerco subito un’altra opzione."
            )
            if not _we(chat, agent, f"offer_id={offer_id}", to=citizen, word="cancel"):
                await _say(city, citizen, f"cancel offer_id={offer_id} reason=no_availability {note}")
            _invalidate_world_cache(agent)
            await _advance(city, message, fixed=fixed)
            return
        if number:
            p1_active = _LAST_RULES.get(agent, {}).get("P1") is True
            rx_row = next((
                row for row in reversed(chat)
                if row.sender == LEDGER and first_word(row.text) == "prescription"
                and fields_of(row.text).get("prescription_number") == number
            ), None)
            rx_reply = fields_of(rx_row.text) if rx_row is not None else None
            rx_expired = _prescription_locally_expired(rx_reply, now, p1_active=p1_active)
            if not rx_expired and p1_active:
                rx_at = _when(rx_row.sent_at) if rx_row is not None else None
                p1_at = _P1_ACTIVATED_AT.get(agent)
                stale_under_p1 = (
                    rx_row is None
                    or (p1_at is not None and (rx_at is None or rx_at < p1_at))
                    or (rx_at is not None and datetime.now(timezone.utc) - rx_at > timedelta(seconds=120))
                )
                if stale_under_p1:
                    req = f"prescription prescription_number={number}"
                    before_rx = {row.msg_id for row in chat}

                    def _fresh_rx(row: Message) -> bool:
                        return row.msg_id not in before_rx and _prescription_reply([row], number) is not None

                    fresh_chat = await _until(
                        city, message.need_id, chat, lambda rows: any(map(_fresh_rx, rows)),
                        accept=_fresh_rx, timeout=1.5, send=partial(_say, city, LEDGER, req),
                    )
                    fresh_reply = next((fields_of(row.text) for row in reversed(fresh_chat) if _fresh_rx(row)), None)
                    rx_expired = _prescription_locally_expired(fresh_reply, now, p1_active=True)
            if rx_expired:
                if not _we(chat, agent, f"offer_id={offer_id}", to=citizen, word="cancel"):
                    note = (
                        "Your prescription has expired. Please ask your GP to renew it."
                        if english else "La ricetta è scaduta. Può chiederne il rinnovo al medico di base."
                    )
                    await _say(city, citizen, f"cancel offer_id={offer_id} reason=prescription_expired {note}")
                if not _we(chat, agent, "purpose=prescription_renewal", to=citizen, word="data.request"):
                    note = (
                        "The prescription has expired. I can resume your search as soon as your GP renews it."
                        if english else "La ricetta è scaduta. Riprenderò la ricerca appena il medico di base la rinnova."
                    )
                    await _say(city, citizen, f"data.request purpose=prescription_renewal fields=prescription_number {note}")
                return
        if request_id and not _remote_offer_active(chat, agent, message.need_id, offer):
            if not _we(chat, agent, f"offer_id={offer_id}", to=citizen, word="cancel"):
                note = (
                    "That option is no longer available. I will look for another."
                    if english else "Questa proposta non è più disponibile. Cerco un’alternativa."
                )
                await _say(city, citizen, f"cancel offer_id={offer_id} reason=facility_unavailable {note}")
            await _advance(city, message, fixed=fixed)
            return
        if request_id and not authorized_offer_id and await _read_p2(city, message, chat) is not False:
            token = f"offer_id={offer_id}"
            question = _latest_cross_question(chat, agent, citizen, message.need_id)
            if question is None or fields_of(question.text).get("offer_id") != offer_id:
                note = (
                    "To reserve this slot at another facility, may I share the details needed to book it?"
                    if english else "Per riservare lo slot presso un’altra ASST, posso condividere i dati necessari alla prenotazione?"
                )
                await _say(city, citizen, f"consent purpose=cross_asst {token} {note}")
            return
        if not consent:
            note = (
                "Please confirm this offer with its consent reference so I can reserve it for you."
                if english else "Per riservare questo appuntamento, confermi la proposta con il riferimento di consenso."
            )
            await _booking_notice(city, chat, citizen, note)
            return
    else:
        slot = fields.get("slot_id")
        facility = fields.get("facility") or agent
        citizen = fields.get("citizen")
        number = fields.get("prescription_number")
        if facility != agent or not _valid_token(citizen) or not citizen.startswith("citizen:"):
            return
        if isinstance(fields.get("agenda_date"), str) and not _weekday_slot({"agenda_date": fields["agenda_date"]}):
            return
        peer_offer = _inbound_partner_offer(chat, agent, message, offer_id, slot)
        searched = any(
            row.sender == message.sender and row.recipient == agent
            and row.need_id == message.need_id and first_word(row.text) == "need.request"
            for row in chat
        )
        external = bool(fields.get("request_id") or not fields.get("facility") or searched)
        if external:
            if not peer_offer:
                return
            request_id = peer_offer["request_id"]
            if not await _partner_offer_current(city, message, peer_offer, chat):
                await _say(city, message.sender, f"cancel reason=facility_unavailable request_id={request_id} offer_id={offer_id}")
                return
            consent = facility_consent_ref or consent
            if not _valid_token(consent):
                await _ask_facility_consent(city, chat, citizen, message.need_id, offer_id, request_id)
                return

    if not all(_valid_token(v) for v in (offer_id, slot, consent, facility, citizen)):
        return
    if not citizen.startswith("citizen:") or not facility.startswith("agent:"):
        return

    book_here = hold_self or facility == agent
    if book_here:
        if role_of() == "booking_centre":
            return
        already_held = any(
            row.sender == agent and row.recipient == LEDGER and first_word(row.text) == "hold"
            and f"slot_id={slot}" in row.text.split()
            and (not request_id or f"consent_ref={consent}" in row.text.split())
            for row in chat
        )
        if already_held:
            await _finish_hold(city, message, chat, slot, hold_self=hold_self)
            return
        parts = ["hold", f"slot_id={slot}", f"citizen={citizen}"]
        if number:
            parts.append(f"prescription_number={number}")
        parts.extend((f"consent_ref={consent}", f"offer_id={offer_id}"))
        if request_id:
            parts.append(f"request_id={request_id}")
        command = " ".join(parts)
        await _finish_hold(city, message, chat, slot, hold_self=hold_self,
                           send=partial(_say, city, LEDGER, command, delivery_key=command))
        return
    if not facility or not citizen:
        return
    if _we(chat, agent, f"slot_id={slot}", to=facility, word="confirm"):
        return
    parts = [
        "confirm",
        f"offer_id={offer_id}",
        f"slot_id={slot}",
        f"citizen={citizen}",
        f"consent_ref={consent}",
        f"facility={facility}",
    ]
    if number:
        parts.append(f"prescription_number={number}")
    appointment = offer.get("agenda_date") if from_citizen else None
    if isinstance(appointment, str) and _when(appointment) is not None:
        parts.append(f"agenda_date={appointment}")
    if request_id:
        parts.extend((f"request_id={request_id}", "purpose=cross_asst"))
        if _valid_token(partner_offer_id) and partner_offer_id != offer_id:
            parts[1] = f"offer_id={partner_offer_id}"
            parts.append(f"local_offer_id={offer_id}")
    sent_ok = await _say(city, facility, " ".join(parts))
    if sent_ok and from_citizen:
        # Keep the chosen slot away from other cases while the facility holds it; free the rest of the group.
        _claim_slots(agent, message.need_id or message.msg_id, [slot], _CONFIRM_CLAIM_SECONDS)
    if not sent_ok:
        # Facility unreachable (e.g. TARGET_NOT_VISIBLE): do not retry 4xx; cancel & re-offer.
        service = _FACILITY_SERVICES.get(offer.get("procedure", ""))
        if service:
            _invalidate((agent, "find", service))
        if offer_id and not _we(chat, agent, f"offer_id={offer_id}", to=citizen, word="cancel"):
            note = (
                "The selected facility is currently unavailable; I am checking alternatives right away."
                if _reply_english(chat)
                else "La struttura scelta non è al momento raggiungibile; cerco subito un'alternativa."
            )
            await _say(city, citizen, f"cancel offer_id={offer_id} reason=facility_unavailable {note}")
        await _advance(city, message, fixed=fixed)


def _receipt_confirmation(
    chat: list[Message], agent: str, receipt: Message, fields: dict[str, str],
) -> dict[str, str]:
    matching = []
    for row in chat:
        if row.msg_id == receipt.msg_id:
            break
        if (
            row.sender == agent and row.recipient == receipt.sender
            and row.need_id == receipt.need_id and first_word(row.text) == "confirm"
            and _is_later(row, receipt)
        ):
            sent = fields_of(row.text)
            if (not fields.get("offer_id") or fields["offer_id"] == sent.get("offer_id")) and (
                not fields.get("slot_id") or fields["slot_id"] == sent.get("slot_id")
            ):
                matching.append(sent)
    return matching[-1] if len({sent.get("offer_id") for sent in matching}) == 1 else {}


def _booking_withdrawn(city: City, chat: list[Message]) -> bool:
    inbound = city.inbound
    if inbound is not None and _sent(inbound.need_id or inbound.msg_id).withdrawn:
        return True
    return any(
        (row.recipient == city.agent_id and _withdraws_booking(row))
        or (
            row.sender == city.agent_id and row.recipient.startswith("citizen:")
            and first_word(row.text) == "case.closed" and fields_of(row.text).get("reason") == "patient_withdrawal"
        )
        for row in chat
    )


async def _ask_facility_to_cancel(
    city: City, chat: list[Message], receipt: Message, match: dict[str, str],
) -> bool:
    booking_id = fields_of(receipt.text).get("booking_id")
    if not _valid_token(booking_id):
        return False
    token = f"booking_id={booking_id}"
    if _we(chat, city.agent_id, token, to=receipt.sender, word="cancel"):
        return True
    offer_id = match.get("offer_id")
    link = f" offer_id={offer_id}" if _valid_token(offer_id) else ""
    return await _say(
        city, receipt.sender, f"cancel {token}{link} reason=patient_withdrawal",
        delivery_key=f"withdraw-booking:{booking_id}",
    )


async def _withdraw_booking(city: City, message: Message, chat: list[Message]) -> None:
    citizen, agent = message.sender, city.agent_id
    key = message.need_id or message.msg_id
    _sent(key).withdrawn = True
    _BOOKING_DEFERRED.pop((agent, key), None)
    _PENDING_PARTNER_SEARCHES.pop((agent, key), None)
    if _we(chat, agent, "reason=patient_withdrawal", to=citizen, word="case.closed"):
        return
    english = _reply_english(chat, message.text)
    note = "I have closed your request." if english else "Ho chiuso la sua richiesta."
    requested_booking = _citizen_fields(message).get("booking_id")
    for receipt in reversed(chat):
        if (
            receipt.recipient != agent or not receipt.sender.startswith("agent:")
            or receipt.need_id != message.need_id or first_word(receipt.text) != "booking.receipt"
        ):
            continue
        fields = fields_of(receipt.text)
        booking_id = fields.get("booking_id")
        match = _receipt_confirmation(chat, agent, receipt, fields)
        if (
            not booking_id or (requested_booking and booking_id != requested_booking)
            or not fields.get("ledger_ref") or match.get("citizen") != citizen
        ):
            continue
        if _we(chat, receipt.sender, f"booking_id={booking_id}", to=agent, word="cancel"):
            continue
        if await _ask_facility_to_cancel(city, chat, receipt, match):
            note += (
                " I’ve asked the facility to cancel the appointment."
                if english else " Ho chiesto alla struttura di annullare l’appuntamento."
            )
        else:
            note += (
                " I couldn’t send the cancellation to the facility."
                if english else " Non ho potuto inoltrare l’annullamento alla struttura."
            )
        break
    await _say(city, citizen, f"case.closed reason=patient_withdrawal {note}", status="closed")


async def _forward_receipt(city: City, message: Message, chat: list[Message]) -> None:
    fields = fields_of(message.text)
    booking_id = fields.get("booking_id", "")
    ledger_ref = fields.get("ledger_ref", "")
    if not booking_id or not ledger_ref or not message.need_id:
        return
    agent = city.agent_id
    match = _receipt_confirmation(chat, agent, message, fields)
    if not match:
        chat = await _until(
            city, message.need_id, chat, lambda rows: bool(_receipt_confirmation(rows, agent, message, fields)),
            accept=lambda row: row.sender == agent and row.recipient == message.sender
            and first_word(row.text) == "confirm",
            timeout=_BOOKING_HISTORY_WAIT,
        )
        match = _receipt_confirmation(chat, agent, message, fields)
    citizen = _citizen(chat)
    if not match or not citizen:
        return
    if _booking_withdrawn(city, chat):
        if match.get("citizen") == citizen:
            await _ask_facility_to_cancel(city, chat, message, match)
        return
    local_offer_id = match.get("local_offer_id") or match.get("offer_id", "")
    if local_offer_id and _we(chat, city.agent_id, f"offer_id={local_offer_id}", to=citizen, word="cancel"):
        # Stale receipt for an offer we already cancelled and replaced: never forward it.
        return
    token = f"booking_id={booking_id}"
    if _we(chat, city.agent_id, token, to=citizen, word="booking.receipt"):
        return
    offer = _our_offer(chat, city.agent_id, local_offer_id)
    offer.setdefault("facility", message.sender)
    text = await _receipt_text(city, booking_id, ledger_ref, offer, english=_reply_english(chat))
    await _say(city, citizen, text, delivery_key=f"booking.receipt:{booking_id}")


async def _partner_cancel(
    city: City, message: Message, chat: list[Message], *, fixed: str | None
) -> None:
    fields = fields_of(message.text)
    offer_id = fields.get("offer_id", "")
    booking_id = fields.get("booking_id")
    citizen = _citizen(chat)
    confirmations = []
    receipt: dict[str, str] = {}
    for row in chat:
        if row.msg_id == message.msg_id:
            break
        if (
            booking_id and row.sender == message.sender and row.recipient == city.agent_id
            and row.need_id == message.need_id and first_word(row.text) == "booking.receipt"
        ):
            candidate = fields_of(row.text)
            if candidate.get("booking_id") == booking_id and candidate.get("ledger_ref"):
                receipt = candidate
        if (
            row.sender == city.agent_id and row.recipient == message.sender
            and row.need_id == message.need_id and message.need_id and first_word(row.text) == "confirm"
            and _is_later(row, message)
        ):
            confirmations.append(fields_of(row.text))
    if booking_id and (not receipt or offer_id and receipt.get("offer_id", offer_id) != offer_id):
        return
    offer_id = offer_id or receipt.get("offer_id", "")
    booked_slot = receipt.get("slot_id")
    request_id = fields.get("request_id")
    matching = [
        sent for sent in confirmations
        if (not offer_id or sent.get("offer_id") == offer_id)
        and (not booked_slot or sent.get("slot_id") == booked_slot)
        and (not request_id or sent.get("request_id") == request_id)
    ]
    if not (offer_id or booked_slot) or not matching or matching[-1] != confirmations[-1] or len({
        (sent.get("request_id"), sent.get("slot_id")) for sent in matching
    }) != 1:
        return
    confirmed = matching[-1]
    offer_id = confirmed.get("local_offer_id") or confirmed.get("offer_id", "")
    facility_reason = str(fields.get("reason", ""))
    _LOG.info("care.facility_cancel", extra={
        "need_id": (message.need_id or "")[:48], "reason": facility_reason[:40],
    })
    if facility_reason not in {"prescription_expired", "rule_p2_no_consent", "consent_declined"}:
        # The facility could not hold it: keep it out of every case's next offers, not only this one.
        _mark_slot_lost(city.agent_id, confirmed.get("slot_id", ""))
    if fields.get("reason") in {"prescription_expired", "rule_p2_no_consent"}:
        _invalidate(_ledger_cache_key(city, "rules"))
        if os.environ.get("CITY_ENV") == "cloud":
            await _maybe_refresh_rules(city, message, force=True)
    elif fields.get("reason") == "no_availability" and os.environ.get("CITY_ENV") != "cloud":
        _invalidate_world_cache(city.agent_id)
    accepted: list[Message] = []
    if (
        offer_id
        and citizen
        and not _we(chat, city.agent_id, f"offer_id={offer_id}", to=citizen, word="cancel")
    ):
        cancel_reason = (
            "prescription_expired"
            if fields.get("reason") == "prescription_expired"
            else "facility_cancelled"
        )
        if cancel_reason == "prescription_expired":
            note = (
                "The prescription has expired; verifying its status now."
                if _reply_english(chat)
                else "La ricetta risulta scaduta; verifico subito lo stato."
            )
        else:
            note = (
                "The selected slot is no longer available; checking alternatives for you."
                if _reply_english(chat)
                else "Lo slot selezionato non è più disponibile; le propongo subito un'alternativa."
            )
        booking = f" booking_id={booking_id}" if booking_id else ""
        token = _WAIT_SEND.set((city, accepted))
        try:
            await _say(city, citizen, f"cancel offer_id={offer_id}{booking} reason={cancel_reason} {note}")
        finally:
            _WAIT_SEND.reset(token)
    # Relay can acknowledge the cancellation before it is present in history.
    await _advance(city, message, fixed=fixed, accepted=tuple(accepted))
