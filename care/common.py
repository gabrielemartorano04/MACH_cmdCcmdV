"""Shared constants, transport/dedup, waiters, caching, slot claims, snapshots, and care rules."""

from __future__ import annotations




_MAX_PAGE = 8


_PAGE_BATCH = 3


_OFFER_LIMIT = 8


_SUFFICIENT_OFFERS = 5


MAX_OFFER_ROUNDS = 3


_PREFERRED_LEAD = timedelta(minutes=45)


# Agenda runs 60x: with relay deliveries at 3-5 min, offer -> confirm -> hold takes 15-25 agenda hours (reason=past).
_MIN_LEAD = timedelta(hours=24)


_MIN_LEAD_URGENT = timedelta(minutes=30)


_PREFERRED_URGENT_LEAD = timedelta(hours=4)


_REBOOK_LEAD = timedelta(hours=1)


_FACILITY_CONFIRM_LEAD = timedelta(minutes=30)


_FACILITY_SERVICES = {
    "VIS-FIS": "hospital.physiatry",
    "VIS-CARD": "specialist_care.cardiology",
    "CONS-GIN": "family_counseling.gynecology",
}


_PROTOCOLS: dict[str, tuple[str, str]] = {
    "SYM-BACK": ("VIS-FIS", "B"),
    "SYM-KNEE": ("VIS-FIS", "D"),
    "SYM-PALPITATIONS": ("VIS-CARD", "B"),
    "SYM-FOLLOWUP": ("VIS-CARD", "P"),
}


_PROC_LABELS: dict[str, tuple[str, str]] = {
    "VIS-FIS": ("visita fisiatrica", "physiatry visit"),
    "VIS-CARD": ("visita cardiologica", "cardiology visit"),
    "CONS-GIN": ("consulenza ginecologica", "gynecology counseling"),
}


_PRIO_LABELS: dict[str, tuple[str, str]] = {
    "U": ("urgente, entro oggi", "urgent, same day"),
    "B": ("breve, entro 2 giorni di agenda", "short, within 2 agenda days"),
    "D": ("differibile, entro 5 giorni di agenda", "deferrable, within 5 agenda days"),
    "P": ("programmata, in lista d'attesa", "scheduled, waiting list"),
}


_DEADLINE_DAYS = {"B": 2, "D": 5}


_RX = re.compile(r"^prescription_number-[A-Z0-9-]{4,40}$")


_EXTRA_CLINICAL = re.compile(r"\bdosaggi[oa]?\b", re.IGNORECASE)


_LOG = logging.getLogger("care")


_LEDGER_WAIT = 7.0


_CLOUD_WRITE_WAIT = 0.4


_AGENDA_CLOUD_TTL = 180.0


_AGENDA_REFRESH_AT = 90.0


_BOOKING_WORLD_CLOUD_TTL = 90.0


_BOOKING_WORLD_REFRESH_AT = 40.0


_SHARED_INFLIGHT_CLOUD_TTL = 25.0


_PARTNER_CLOUD_WAIT = 15.0


_GP_WORLD_REFRESH = 180.0


_CLOCK_SKEW_TOLERANCE = timedelta(seconds=5)


_WORLD_MAX_PAGES: dict[tuple[str, str], tuple[float, int]] = {}


_PAGE_LIMIT_RE = re.compile(r"\bpage\s+is\s+1\s+to\s+(\d+)\b", re.IGNORECASE)


def _record_world_page_limit(agent: str, procedure: str, max_page: int) -> None:
    if agent and procedure and max_page >= 1:
        _WORLD_MAX_PAGES[(agent, procedure)] = (time.monotonic() + 120.0, max_page)


def _known_world_max_page(agent: str, procedure: str) -> int | None:
    entry = _WORLD_MAX_PAGES.get((agent, procedure))
    if entry is None or time.monotonic() > entry[0]:
        return None
    return entry[1]


_BOOKING_PUSH_WAIT = 0.15


_BOOKING_HISTORY_WAIT = 0.8


_BOOKING_HISTORY_RETRY = 0.35


_BOOKING_HISTORY_RECHECK = 12


_BOOKING_RECONCILE_STEPS = 8


_BOOKING_RESUME_BATCH = 4


_BOOKING_REPLY_WINDOW = 16 * 60


_AGENDA_SAMPLE_TTL = 75


_PULL_TRIES = 3


_PULL_PAUSE = 0.25


_PUSH_GRACE = 0.05


_PARTNER_WAVE = 3


_PARTNER_WAVE_WAIT_SECONDS = 1.5


_PARTNER_SEARCH_SECONDS = 6


# Relaxed partner search (S empty): how far past the earliest bookable time partners may offer.
# The Ledger's own world view spans two weeks, so a wider window would not add slots.
_RELAXED_PARTNER_WINDOW = timedelta(days=14)


_PARTNER_RESPONSE_SECONDS = 5


_DELIVERY_TTL = 600


_SENT_NEEDS = 4096


# The Ledger grants a slot to one hold only. Offering the same earliest slots to every open case made
# several citizens confirm the same slot within seconds; all but one got facility_cancelled. A slot
# offered to an open case is therefore ranked after unclaimed ones for the other cases (soft claim), and
# a slot a facility could not hold is kept out of every offer for a while (lost).
_SOFT_CLAIM_SECONDS = 10 * 60


_CONFIRM_CLAIM_SECONDS = 20 * 60


_LOST_SLOT_SECONDS = 30 * 60


_SLOT_CLAIMS: dict[tuple[str, str], tuple[str, float]] = {}  # (agent, slot_id) -> (case, until)


_LOST_SLOTS: dict[tuple[str, str], float] = {}  # (agent, slot_id) -> until


def _claim_slots(agent: str, case: str, slots: set[str] | list[str], seconds: float) -> None:
    """Record the slots now offered to (or confirmed by) one case, replacing its older claims."""
    if not case:
        return
    until = time.monotonic() + seconds
    for key, (owner, _) in list(_SLOT_CLAIMS.items()):
        if key[0] == agent and owner == case:
            del _SLOT_CLAIMS[key]
    for slot_id in slots:
        if slot_id:
            _SLOT_CLAIMS[(agent, slot_id)] = (case, until)


def _claimed_elsewhere(agent: str, case: str) -> set[str]:
    now = time.monotonic()
    claimed: set[str] = set()
    for key, (owner, until) in list(_SLOT_CLAIMS.items()):
        if until <= now:
            del _SLOT_CLAIMS[key]
        elif key[0] == agent and owner != case:
            claimed.add(key[1])
    return claimed


def _mark_slot_lost(agent: str, slot_id: str) -> None:
    if slot_id:
        _LOST_SLOTS[(agent, slot_id)] = time.monotonic() + _LOST_SLOT_SECONDS
        _SLOT_CLAIMS.pop((agent, slot_id), None)


def _lost_slots(agent: str) -> set[str]:
    now = time.monotonic()
    lost: set[str] = set()
    for key, until in list(_LOST_SLOTS.items()):
        if until <= now:
            del _LOST_SLOTS[key]
        elif key[0] == agent:
            lost.add(key[1])
    return lost


# Our own cancels to the citizen that come from the facility side, where a re-offer from the slot
# pages already read is safe (the Ledger still refuses a hold on a slot that is gone).
_FAST_REPLACE_REASONS = {"facility_cancelled", "facility_unavailable", "no_availability"}


def _slots_in_hand(chat: list[Message], excluded: set[str]) -> bool:
    """True when the slot pages already in the case still list a future slot we may offer."""
    now = _agenda_now(chat)
    if now is None:
        return False
    for page in _all_slot_pages(chat):
        for line in page.splitlines():
            slot = fields_of(line)
            slot_id = slot.get("slot_id")
            at = _when(slot.get("at") or slot.get("agenda_date") or "")
            if slot_id and slot_id not in excluded and at is not None and at > now + _REBOOK_LEAD:
                return True
    return False


def words(text: str) -> set[str]:
    return {token.strip(".,;:!?()\"'").lower() for token in text.split() if token.strip()}


def first_word(text: str) -> str:
    parts = text.split()
    return parts[0].strip(".,;:!?()\"'").lower() if parts else ""


def fields_of(text: str) -> dict[str, str]:
    found: dict[str, str] = {}
    for token in text.split():
        key, eq, value = token.partition("=")
        if not eq or not key or not value:
            continue
        value = value.strip(".,;:!?")
        if key not in found and value:
            found[key] = value
    return found


def _when(value: str) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed


def _citizen(chat: list[Message]) -> str | None:
    for row in chat:
        if row.sender.startswith("citizen:"):
            return row.sender
    for row in chat:
        fields = fields_of(row.text)
        for key in ("patient", "citizen"):
            party = fields.get(key, "")
            if party.startswith("citizen:"):
                return party
    return None


def _we(chat: list[Message], agent: str, token: str, *, to: str, word: str) -> bool:
    for row in chat:
        if row.sender != agent or row.recipient != to:
            continue
        if token in row.text.split() and word in words(row.text):
            return True
    return False


def _exact(chat: list[Message], agent: str, text: str) -> bool:
    return any(row.sender == agent and row.text.strip() == text for row in chat)


_DELIVERED: OrderedDict[tuple[str, str, str, str], float] = OrderedDict()


_DELIVERING: dict[tuple[str, str, str, str], asyncio.Future[bool]] = {}


_WAIT_SEND: ContextVar[tuple[City, list[Message]] | None] = ContextVar("wait_send", default=None)


async def _post(city: City, to: str, payload: str, *, status: str | None = None) -> str:
    msg_id = await city.say(to, payload, status=status) if status else await city.say(to, payload)
    capture = _WAIT_SEND.get()
    inbound = city.inbound
    if capture is not None and capture[0] is city and isinstance(msg_id, str) and msg_id and inbound is not None:
        # A push can arrive before history is visible. Keep the accepted command
        # (for example a hold carrying consent or a report carrying its follow-up).
        capture[1].append(Message(
            "chat", city.agent_id, msg_id, need_id=inbound.need_id, conversation_id=inbound.conversation_id,
            recipient=to, body={"text": payload},
        ))
    return msg_id


async def _say(
    city: City, to: str, text: str, *, delivery_key: str = "", status: str | None = None,
) -> bool:
    payload = text[:2000]
    inbound = city.inbound
    if (to == LEDGER and not delivery_key) or inbound is None or not inbound.need_id:
        try:
            await _post(city, to, payload, status=status)
        except CapError:
            return False
        return True

    now = time.monotonic()
    while _DELIVERED and next(iter(_DELIVERED.values())) + _DELIVERY_TTL <= now:
        _DELIVERED.popitem(last=False)
    key = (city.agent_id, to, inbound.need_id, delivery_key or payload)
    if key in _DELIVERED:
        return True
    pending = _DELIVERING.get(key)
    if pending is not None:
        try:
            return await asyncio.wait_for(asyncio.shield(pending), timeout=12.0)
        except TimeoutError:
            return False

    pending = _DELIVERING[key] = asyncio.get_running_loop().create_future()
    delivered = False
    try:
        await _post(city, to, payload, status=status)
        delivered = True
        _DELIVERED[key] = time.monotonic()
        return True
    except CapError:
        return False
    finally:
        _DELIVERING.pop(key, None)
        pending.set_result(delivered)


def _refuses(text: str, op: str) -> bool:
    return first_word(text) == "refused" and (fields_of(text).get("op") == op or op in words(text))


def _latest(chat: list[Message], head: str, token: str) -> Message | None:
    found: Message | None = None
    for row in chat:
        if row.sender == LEDGER and first_word(row.text) == head and token in row.text.split():
            found = row
    return found


class _CaseWait:
    def __init__(self, accept: Callable[[Message], bool]) -> None:
        self.accept = accept
        self.event = asyncio.Event()
        self.rows: dict[str, Message] = {}


_NEED_EVENTS: dict[tuple[str, str | None], set[_CaseWait]] = {}


def _wake_waiters(city: City, message: Message) -> bool:
    consumed = False
    for waiter in _NEED_EVENTS.get((city.agent_id, message.need_id), ()):
        if waiter.accept(message):
            waiter.rows[message.msg_id] = message
            waiter.event.set()
            consumed = True
    return consumed


def _merge_history(history: list[Message], extra) -> list[Message]:
    combined = {row.msg_id: row for row in history}
    for row in extra:
        combined.setdefault(row.msg_id, row)
    return list(combined.values())


async def _until(
    city: City,
    need_id: str | None,
    chat: list[Message],
    ready: Callable[[list[Message]], bool],
    *,
    accept: Callable[[Message], bool],
    timeout: float = _LEDGER_WAIT,
    send: Callable[[], Awaitable[bool]] | None = None,
    refresh: bool = False,
) -> list[Message]:
    """Use matching pushes first, with scoped reads to recover missed deliveries."""
    if send is None and not refresh and ready(chat):
        return chat
    waiter = _CaseWait(accept)
    key = (city.agent_id, need_id)
    waiters = _NEED_EVENTS.setdefault(key, set())
    waiters.add(waiter)
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    fresh = chat
    poll: asyncio.Task[list[Message]] | None = None
    wake: asyncio.Task[bool] | None = None
    try:
        async with asyncio.timeout_at(deadline):
            if send is not None:
                accepted: list[Message] = []
                token = _WAIT_SEND.set((city, accepted))
                try:
                    posted = await send()
                finally:
                    _WAIT_SEND.reset(token)
                fresh = _merge_history(fresh, accepted)
                if not posted:
                    return fresh
            started = loop.time()
            budget = max(0.0, deadline - started)
            grace = min(_PULL_PAUSE, _PUSH_GRACE, budget / 4)
            # Reconcile once early for history-only relays, then spread the
            # remaining reads across the deadline while continuing to listen.
            pulls = iter(
                started + (
                    max(grace, budget * 0.8 * attempt / max(1, _PULL_TRIES - 1)) if _PULL_PAUSE else 0
                )
                for attempt in range(_PULL_TRIES if need_id is not None else 0)
            )
            next_pull = next(pulls, None)
            reconciled = False
            while True:
                if waiter.rows:
                    fresh = _merge_history(fresh, waiter.rows.values())
                if (not refresh or waiter.rows or reconciled) and ready(fresh):
                    return fresh
                if poll is not None and poll.done():
                    try:
                        fresh = _merge_history(poll.result(), fresh)
                    except (CapError, TimeoutError):
                        pass
                    poll = None
                    reconciled = True
                    continue
                if poll is None and next_pull is not None and loop.time() >= next_pull:
                    poll = asyncio.create_task(city.history(need_id=need_id))
                    next_pull = next(pulls, None)
                if poll is None and next_pull is None and not _PULL_PAUSE:
                    return fresh
                if wake is None or wake.done():
                    waiter.event.clear()
                    wake = asyncio.create_task(waiter.event.wait())
                active = (wake, poll) if poll is not None else (wake,)
                pause = max(0.0, next_pull - loop.time()) if poll is None and next_pull is not None else None
                await asyncio.wait(active, timeout=pause, return_when=asyncio.FIRST_COMPLETED)
    except TimeoutError:
        return _merge_history(fresh, waiter.rows.values())
    finally:
        waiters.remove(waiter)
        if not waiters:
            _NEED_EVENTS.pop(key, None)
        tasks = [task for task in (wake, poll) if task is not None]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)


async def _await_line(
    city: City,
    need_id: str | None,
    chat: list[Message],
    head: str,
    token: str,
    *,
    op: str,
    refusal_token: str = "",
    matches_success: Callable[[Message], bool] | None = None,
    send: Callable[[], Awaitable[bool]] | None = None,
) -> tuple[Message, list[Message]] | None:
    """Wait for a correlated transaction response, including a new refusal."""
    known = {row.msg_id for row in chat}

    def matches(row: Message) -> bool:
        if row.sender != LEDGER:
            return False
        act = first_word(row.text)
        tokens = row.text.split()
        if row.msg_id in known and (send is not None or act == "refused"):
            return False
        if act == head:
            return matches_success(row) if matches_success else token in tokens
        if not _refuses(row.text, op):
            return False
        refusal = fields_of(row.text)
        for expected in (token, refusal_token):
            key, sep, value = expected.partition("=")
            if sep and key in refusal and refusal[key] != value:
                return False
        return True

    wait_kwargs: dict[str, object] = {"accept": matches, "send": send}
    if (
        send is not None and os.environ.get("CITY_ENV") == "cloud"
        and op in {"hold", "commit", "checkin", "report", "prescribe"}
    ):
        wait_kwargs["timeout"] = _CLOUD_WRITE_WAIT
    fresh = await _until(
        city, need_id, chat, lambda rows: any(map(matches, rows)), **wait_kwargs,
    )
    hit = next((row for row in reversed(fresh) if matches(row)), None)
    return (hit, fresh) if hit is not None else None


_CACHE: dict[Hashable, tuple[float, object]] = {}


_LOADING: dict[Hashable, asyncio.Future] = {}


def _invalidate(key: Hashable) -> None:
    _CACHE.pop(key, None)
    _LOADING.pop(key, None)


async def _cached(key: Hashable, ttl: float, load: Callable[[], Awaitable]):
    now = time.monotonic()
    cached = _CACHE.get(key)
    if cached is not None and now < cached[0]:
        return cached[1]
    pending = _LOADING.get(key)
    if pending is not None:
        try:
            return await asyncio.wait_for(asyncio.shield(pending), timeout=_LEDGER_WAIT + 2.0)
        except TimeoutError:
            return None
    pending = _LOADING[key] = asyncio.get_running_loop().create_future()
    value = None
    try:
        value = await load()
        return value
    finally:
        if _LOADING.get(key) is pending:
            del _LOADING[key]
            if value is not None:
                _CACHE[key] = (time.monotonic() + ttl, value)
        pending.set_result(value)


async def _peers_for(city: City, service: str):
    async def load():
        try:
            return await asyncio.wait_for(city.find(service), timeout=1.0)
        except (CapError, TimeoutError):
            return None

    return await _cached((city.agent_id, "find", service), 600, load) or []


def _ledger_cache_key(city: City, request: str) -> tuple[str, str, str]:
    return city.agent_id, "ledger-read", request


async def _ledger_data(
    city: City,
    need_id: str | None,
    chat: list[Message],
    request: str,
    matches: Callable[[Message], bool],
    *,
    ttl: float,
    timeout: float = _LEDGER_WAIT,
    refresh: bool = False,
) -> Message | None:
    """Share public read results, binding copies to the receiving turn only."""
    key = _ledger_cache_key(city, request)
    history = [row for row in chat if not row.msg_id.startswith("cache:")]
    query = next((
        index for index, row in reversed(list(enumerate(history)))
        if row.sender == city.agent_id and row.recipient == LEDGER and row.text == request
    ), None)
    scope = history if query is None else history[query + 1:]
    existing = None if refresh else next((row for row in reversed(scope) if matches(row)), None)
    work = _BOOKING_WORK.get() if role_of() != "gp" else None
    if work is not None and (request == "agenda" or request.startswith("world procedure=")):
        previous = history[query] if query is not None and not refresh else None
        reply = existing if request not in work.reads else None
        if reply is None:
            reply = await _booking_read(work, request, matches, previous, ttl=ttl, refresh=refresh)
        if reply is not None:
            return Message("chat", LEDGER, f"cache:{request}", need_id=need_id,
                           recipient=city.agent_id, body=reply.body, sent_at=reply.sent_at)
        return None
    if existing is not None:
        return existing

    # In cloud mode, let direct-access Consultorio answer from a warm rolling snapshot
    # while refreshing asynchronously in the background instead of stalling on slow Relay hops.
    if (
        not refresh and os.environ.get("CITY_ENV") == "cloud"
        and (request == "agenda" or request.startswith("world procedure="))
        and role_of() == "family_counseling"
    ):
        snap = _PUBLIC_SNAPSHOTS.get(key)
        max_age = _AGENDA_CLOUD_TTL if request == "agenda" else _BOOKING_WORLD_CLOUD_TTL
        refresh_at = _AGENDA_REFRESH_AT if request == "agenda" else _BOOKING_WORLD_REFRESH_AT
        if snap is not None and time.monotonic() - snap[0] <= max_age:
            if time.monotonic() - snap[0] > refresh_at:
                await _bg_refresh_public(city, request)
            return Message("chat", LEDGER, f"cache:{request}", need_id=need_id,
                           recipient=city.agent_id, body=snap[1].body, sent_at=snap[1].sent_at)

    async def load():
        before = {row.msg_id for row in history}
        def reply(row: Message) -> bool:
            return (not refresh or row.msg_id not in before) and matches(row)
        send = partial(_say, city, LEDGER, request) if refresh or query is None else None
        fresh = await _until(
            city, need_id, history, lambda rows: any(map(reply, rows)),
            accept=reply, timeout=timeout, send=send,
        )
        hit = next((row for row in reversed(fresh) if reply(row)), None)
        # Keep failed catalogue lookups in the TTL too, so several unknown
        # doctors cannot trigger repeated attempts while the service is slow.
        return hit if hit is not None else ("" if request == "catalogue" else None)

    reply = await _cached(key, ttl, load)
    if not isinstance(reply, Message):
        return None
    return Message("chat", LEDGER, f"cache:{request}", need_id=need_id,
                   recipient=city.agent_id, body=reply.body, sent_at=reply.sent_at)


def _legacy_rx(need_id: str | None, msg_id: str, *, suffix_tag: str = "") -> str:
    base = (need_id or msg_id or "CASE").upper()
    base = "".join(ch if ch.isalnum() or ch == "-" else "-" for ch in base).strip("-")
    tag = "".join(ch if ch.isalnum() or ch == "-" else "-" for ch in suffix_tag.upper()).strip("-")
    if tag:
        max_base = max(1, 40 - len(tag) - 1)
        suffix = f"{base[:max_base].rstrip('-')}-{tag}"
    else:
        suffix = base[:40]
    suffix = suffix.strip("-")
    if len(suffix) < 4:
        suffix = (suffix + "0000")[:4]
    number = "prescription_number-" + suffix[:40]
    return number if _RX.fullmatch(number) else "prescription_number-CASE"


def _rx(need_id: str | None, msg_id: str, *, suffix_tag: str = "") -> str:
    raw = need_id or msg_id or "CASE"
    base = raw.upper()
    uuid = re.fullmatch(r"[A-F0-9]{8}(?:-[A-F0-9]{4}){3}-[A-F0-9]{12}", base)
    if (
        need_id and not suffix_tag and raw.isascii() and (raw == base or uuid)
        and not base.startswith(("MACH-", "FU-")) and base != "CASE" and base == base.strip("-")
        # Four-character IDs ending in zero may already be a padded short ID.
        and (len(base) != 4 or not base.endswith("0"))
        and re.fullmatch(r"[A-Z0-9-]{4,40}", base)
    ):
        return f"prescription_number-{base}"

    # Keep the raw ID and its source in the digest. Normalization, padding and
    # truncation can collapse different need IDs into the same prescription.
    source = "need" if need_id else "message"
    digest = hashlib.sha256(f"{source}\0{raw}\0{suffix_tag}".encode()).hexdigest().upper()
    return f"prescription_number-MACH-{digest[:35]}"


def _known_gp_rx(chat: list[Message], agent: str, citizen: str, number: str, legacy: str) -> str:
    if number == legacy:
        return number
    for row in reversed(chat):
        if row.sender != agent or row.recipient != LEDGER or first_word(row.text) != "prescribe":
            continue
        fields = fields_of(row.text)
        known = fields.get("prescription_number")
        if fields.get("patient") == citizen and known in {number, legacy}:
            return known
    return number


def _trigger(label: str, value: str) -> str:
    return hashlib.sha256(f"{label}:{value}".encode()).hexdigest()[:20]


class _Gate:
    """One need's lock and how many turns hold it or wait for it."""

    __slots__ = ("lock", "turns")

    def __init__(self) -> None:
        self.lock = asyncio.Lock()
        self.turns = 0


_GATES: dict[tuple[str, str], _Gate] = {}


_TURN_GATES: dict[tuple[str, str], _Gate] = {}


@asynccontextmanager
async def _case_gate(gates: dict[tuple[str, str], _Gate], key: tuple[str, str]):
    gate = gates.get(key)
    if gate is None:
        gate = gates[key] = _Gate()
    gate.turns += 1
    try:
        async with gate.lock:
            yield
    finally:
        gate.turns -= 1
        if gate.turns == 0:
            del gates[key]


def _valid_token(value: object) -> bool:
    # The SDK accepts namespaced IDs such as citizen:local/dev and agent:local/peer.
    return isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_:./-]{1,150}", value) is not None


MACH_VERSION = "1.3"


# The relay takes minutes per hop: ask partners for the longest lease the protocol allows (R6).
_MACH_LEASE_S = 900


# A facility answers partners from its last Ledger reads instead of waiting minutes for a new one.
_SNAPSHOT_MAX_AGE = 600.0


_SNAPSHOT_REFRESH_AGE = 60.0


_SNAPSHOT_RESEND_AFTER = 120.0


_ROLE_PROCEDURE = {"hospital": "VIS-FIS", "specialist_care": "VIS-CARD", "family_counseling": "CONS-GIN"}


_PUBLIC_SNAPSHOTS: dict[tuple[str, str, str], tuple[float, Message]] = {}


_SNAPSHOT_QUERIES: dict[tuple[str, str, str], float] = {}


def _window_text(at: datetime) -> str:
    """Agenda date and time as MACH-1.3 writes it (agenda-local, minutes)."""
    return _agenda_local(at).strftime("%Y-%m-%dT%H:%M")


def _window_time(value: str) -> datetime | None:
    """Read a MACH after=/earliest=/deadline= value; naive values are agenda-local time."""
    if not value:
        return None
    parsed = _when(value)
    if parsed is not None:
        return parsed
    try:
        naive = datetime.fromisoformat(value)
    except ValueError:
        return None
    if naive.tzinfo is not None:
        return naive
    try:
        return naive.replace(tzinfo=ZoneInfo("Europe/Rome"))
    except ZoneInfoNotFoundError:
        return naive.replace(tzinfo=timezone.utc)


def _remember_public_read(city: City, message: Message) -> None:
    """Keep each role's latest agenda, slot pages, or protocol table, including late Ledger replies."""
    role = role_of()
    head = first_word(message.text)
    if role == "gp":
        if head == "world" and "symptom_code=" in message.text:
            _PUBLIC_SNAPSHOTS[_ledger_cache_key(city, "world")] = (time.monotonic(), message)
        return
    if head == "refused" and _refuses(message.text, "world"):
        limit_match = _PAGE_LIMIT_RE.search(message.text)
        if limit_match:
            max_page = int(limit_match.group(1))
            proc = fields_of(message.text).get("procedure") or _ROLE_PROCEDURE.get(role) or ""
            if proc:
                _record_world_page_limit(city.agent_id, proc, max_page)
        return
    if head == "agenda" and _when(fields_of(message.text).get("agenda_now", "")) is not None:
        request = "agenda"
    elif head == "catalogue":
        request = "catalogue"
    elif _all_slot_pages([message]):
        header = fields_of(message.text.splitlines()[0])
        declared = header.get("procedure")
        procedure = _ROLE_PROCEDURE.get(role)
        if procedure is not None:
            if declared and declared != procedure:
                return
            proc = procedure
        elif declared:
            proc = declared
        else:
            return
        day = header.get("day")
        day_part = f" day={day}" if day and day != "all" else ""
        page_num, page_total = _page(message.text)
        if not day_part and page_total >= 1:
            _record_world_page_limit(city.agent_id, proc, page_total)
        request = f"world procedure={proc}{day_part} page={page_num}"
    else:
        return
    _PUBLIC_SNAPSHOTS[_ledger_cache_key(city, request)] = (time.monotonic(), message)


async def _bg_refresh_public(city: City, request: str, *, min_interval: float = 30.0) -> None:
    """Trigger a single non-blocking background refresh for a shared public Ledger read."""
    now = time.monotonic()
    key = _ledger_cache_key(city, request)
    if now - _SNAPSHOT_QUERIES.get(key, -min_interval) < min_interval:
        return
    _SNAPSHOT_QUERIES[key] = now
    await _say(city, LEDGER, request)


def _gp_world_snapshot(agent: str) -> Message | None:
    if not agent:
        return None
    entry = _PUBLIC_SNAPSHOTS.get((agent, "ledger-read", "world"))
    return entry[1] if entry is not None else None


async def _maybe_refresh_gp_world(city: City) -> None:
    """Non-blocking background protocol refresh for GP in cloud mode."""
    if os.environ.get("CITY_ENV") != "cloud":
        return
    key = _ledger_cache_key(city, "world")
    now = time.monotonic()
    if now - _SNAPSHOT_QUERIES.get(key, -_GP_WORLD_REFRESH) < _GP_WORLD_REFRESH:
        return
    _SNAPSHOT_QUERIES[key] = now
    await _say(city, LEDGER, "world")


def _partner_snapshot(city: City, procedure: str) -> tuple[list[Message], float] | None:
    """Agenda plus the slot pages we already hold for this procedure, if recent enough."""
    now = time.monotonic()

    def recent(request: str) -> tuple[float, Message] | None:
        entry = _PUBLIC_SNAPSHOTS.get(_ledger_cache_key(city, request))
        return entry if entry is not None and now - entry[0] <= _SNAPSHOT_MAX_AGE else None

    agenda, first = recent("agenda"), recent(f"world procedure={procedure} page=1")
    if agenda is None or first is None:
        return None
    rows = [agenda[1], first[1]]
    for page in range(2, _MAX_PAGE + 1):
        entry = recent(f"world procedure={procedure} page={page}")
        if entry is None:
            break
        rows.append(entry[1])
    return rows, now - min(agenda[0], first[0])


async def _refresh_partner_snapshot(city: City, procedure: str) -> None:
    """Ask the Ledger again without waiting: the reply refreshes the snapshot when it lands."""
    now = time.monotonic()
    for request in ("agenda", f"world procedure={procedure} page=1"):
        key = _ledger_cache_key(city, request)
        if now - _SNAPSHOT_QUERIES.get(key, -_SNAPSHOT_RESEND_AFTER) < _SNAPSHOT_RESEND_AFTER:
            continue
        _SNAPSHOT_QUERIES[key] = now
        await _say(city, LEDGER, request)


def _is_later(before: Message, after: Message) -> bool:
    earlier, later = _when(before.sent_at), _when(after.sent_at)
    return earlier is None or later is None or earlier <= later


def _is_late_retry(inbound: Message, previous: Message) -> bool:
    arrived = _when(inbound.sent_at)
    sent = _when(previous.sent_at)
    return (
        inbound.sender.startswith("citizen:") and inbound.msg_id != previous.msg_id
        and arrived is not None and sent is not None and arrived - sent >= timedelta(minutes=1)
    )


_LAST_RULES: dict[str, dict[str, bool | None]] = {}


_P1_ACTIVATED_AT: dict[str, datetime] = {}


_RULES_PROBED_AT: dict[str, float] = {}


_RULES_PROBE_INTERVAL = 60.0


def _invalidate_world_cache(agent: str) -> None:
    for key in [k for k in _CACHE if isinstance(k, tuple) and len(k) == 3 and k[0] == agent and k[1] == "ledger-read" and k[2].startswith("world ")]:
        _invalidate(key)
    for key in [k for k in _PUBLIC_SNAPSHOTS if k[0] == agent and k[1] == "ledger-read" and k[2].startswith("world ")]:
        _PUBLIC_SNAPSHOTS.pop(key, None)
    for key in [k for k in _WORLD_MAX_PAGES if k[0] == agent]:
        _WORLD_MAX_PAGES.pop(key, None)
    for key, read in list(_BOOKING_READS.items()):
        if key[0] == agent and key[1].startswith("world "):
            read.valid_until = 0.0
            if read.ready.is_set():
                _BOOKING_READS.pop(key, None)


def _parse_rules(text: str) -> dict[str, bool | None]:
    result: dict[str, bool | None] = {"P1": None, "P2": None, "P3": None}
    if first_word(text) != "rules":
        return result
    on_vals = {"true", "on", "active", "enabled", "1"}
    off_vals = {"false", "off", "inactive", "disabled", "0"}
    lines = text.splitlines()
    # Parse per-line rule rows first (e.g. "P2 active=false" or "rule id=P2 state=active").
    for line in lines[1:]:
        lf = fields_of(line)
        rule_name = (lf.get("rule") or lf.get("id") or first_word(line)).upper()
        if rule_name in result:
            state = (lf.get("active") or lf.get("state") or lf.get("status") or lf.get("enabled") or lf.get(rule_name) or lf.get(rule_name.lower()) or "").lower()
            if state in on_vals:
                result[rule_name] = True
            elif state in off_vals:
                result[rule_name] = False
    fields = fields_of(text)
    aliases = {
        "P1": ("p1", "P1", "prescription_validity", "rx_expiry"),
        "P2": ("p2", "P2", "cross_asst"),
        "P3": ("p3", "P3", "urgent_reserve"),
    }
    for code, keys in aliases.items():
        if result[code] is not None:
            continue
        for key in keys:
            value = fields.get(key, "").lower()
            if value in on_vals:
                result[code] = True
                break
            if value in off_vals:
                result[code] = False
                break
    for key in ("active", "active_rules", "rules"):
        if key in fields:
            active = {tok for tok in re.split(r"[/,|;+]+", fields[key].upper()) if tok}
            known_tokens = {"P1", "P2", "P3", "NONE", "OFF", "NO", "FALSE", "0", "-", "[]"}
            for code in ("P1", "P2", "P3"):
                if code in active:
                    result[code] = True
                elif result[code] is None and active <= known_tokens:
                    result[code] = False
    if text.strip().lower() in {"rules none", "rules no active rules"}:
        for code in ("P1", "P2", "P3"):
            if result[code] is None:
                result[code] = False
    # Never read an unstructured mention of P2 as inactive without a recognized explicit off flag.
    if result["P2"] is None and re.search(r"\bP2\b", text, re.IGNORECASE):
        result["P2"] = True
    return result


def _record_rules(agent: str, text: str) -> dict[str, bool | None]:
    parsed = _parse_rules(text)
    prev = _LAST_RULES.get(agent, {})
    merged = {code: (parsed[code] if parsed[code] is not None else prev.get(code)) for code in ("P1", "P2", "P3")}
    if parsed["P1"] is True and prev.get("P1") is not True:
        _P1_ACTIVATED_AT[agent] = datetime.now(timezone.utc)
    if parsed["P3"] is True and prev.get("P3") is not True:
        _invalidate_world_cache(agent)
    _LAST_RULES[agent] = merged
    return parsed


def _p2_status(text: str) -> bool | None:
    return _parse_rules(text)["P2"]


def _prescription_locally_expired(
    reply: dict[str, str] | None, now: datetime | None, *, p1_active: bool,
) -> bool:
    if not reply:
        return False
    if reply.get("state", "").lower() == "expired":
        return True
    if now is None:
        return False
    for key in ("expires_at", "valid_until", "expiry"):
        exp = _when(reply.get(key, ""))
        if exp is not None and exp <= now:
            return True
    if p1_active:
        for key in ("issued_at", "created_at"):
            issued = _when(reply.get(key, ""))
            if issued is not None and _after_agenda_days(issued, 2) <= now:
                return True
    return False


async def _maybe_refresh_rules(city: City, message: Message, *, force: bool = False) -> None:
    """Non-blocking periodic rules probe (cloud mode or after a rule refusal); never blocks turns."""
    if not message.need_id:
        return
    agent = city.agent_id
    now = time.monotonic()
    last = _RULES_PROBED_AT.get(agent, 0.0)
    if not force and now - last < _RULES_PROBE_INTERVAL:
        return
    if force and now - last < 5.0:
        return
    _RULES_PROBED_AT[agent] = now
    await _say(city, LEDGER, "rules")


def _rules_after_query(chat: list[Message], agent: str, need_id: str) -> bool | None:
    query = None
    policy = None
    for row in chat:
        if row.need_id != need_id:
            continue
        if row.sender == agent and row.recipient == LEDGER and row.text.strip() == "rules":
            query, policy = row, None
        elif query is not None and row.sender == LEDGER and row.recipient == agent and _is_later(query, row):
            if first_word(row.text) == "rules":
                policy = _p2_status(row.text)
    return policy


async def _read_p2(city: City, message: Message, chat: list[Message]) -> bool | None:
    if not message.need_id:
        return None
    if message.sender == LEDGER and first_word(message.text) == "rules":
        return _record_rules(city.agent_id, message.text)["P2"]
    # When P2 is already known active in cloud mode, fail-safe immediately without a 2s Ledger hop.
    # Never skip a fresh check when P2 was False or unknown (a rule activation could have happened).
    if (
        os.environ.get("CITY_ENV") == "cloud"
        and _LAST_RULES.get(city.agent_id, {}).get("P2") is True
        and time.monotonic() - _RULES_PROBED_AT.get(city.agent_id, 0.0) < 90.0
    ):
        return True
    reply = await _ledger_data(
        city, message.need_id, chat, "rules",
        lambda row: row.sender == LEDGER and first_word(row.text) == "rules",
        # Authorization to share data cannot rely on an earlier "P2 off" sample.
        ttl=0, timeout=2, refresh=True,
    )
    if reply is None:
        return None
    return _record_rules(city.agent_id, reply.text)["P2"]


def _prescription_reply(chat: list[Message], number: str) -> dict[str, str] | None:
    for row in reversed(chat):
        if row.sender == LEDGER and first_word(row.text) == "prescription":
            fields = fields_of(row.text)
            if fields.get("prescription_number") == number:
                return fields
    return None


def _prescription_text(number: str, procedure: str, priority: str, *, english: bool) -> str:
    proc_it, proc_en = _PROC_LABELS.get(procedure, (procedure, procedure))
    prio_it, prio_en = _PRIO_LABELS.get(priority, (priority, priority))
    if english:
        return (
            f"prescription prescription_number={number} procedure={procedure} priority={priority} "
            f"Your prescription for {proc_en} (priority {priority}: {prio_en}) has been issued. "
            "The Booking Centre can use your prescription number to find an appointment; "
            "remember to mention any preferred weekdays, doctor gender, language, or wheelchair access."
        )
    return (
        f"prescription prescription_number={number} procedure={procedure} priority={priority} "
        f"Ho emesso la ricetta per {proc_it} con priorità {priority} ({prio_it}). "
        "Il Centro Prenotazioni può usare questo numero di ricetta per trovare un appuntamento; "
        "ricordi di indicare eventuali preferenze su giorni, genere del medico, lingua o accesso in carrozzina."
    )
