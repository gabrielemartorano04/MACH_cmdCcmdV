"""Offline City SDK benchmark. Run with Python 3.12+ and city-sdk installed."""

from __future__ import annotations

import argparse
import asyncio
from collections import Counter, defaultdict
from dataclasses import dataclass
from importlib.util import module_from_spec, spec_from_file_location
import json
from math import ceil
from pathlib import Path
from time import perf_counter
from types import SimpleNamespace

from city_sdk.city import LEDGER, City, Message


DESK = "agent:desk"
GP = "agent:gp"
HOSPITAL = "agent:hospital"
SPECIALIST = "agent:specialist"
CONSULTORIO = "agent:consultorio"
PARTNER = "agent:partner"
AGENTS = {
    DESK: ("booking_centre", "booking_centre"),
    GP: ("gp", "gp"),
    HOSPITAL: ("hospital", "hospital"),
    SPECIALIST: ("specialist", "specialist_care"),
    CONSULTORIO: ("family_counseling", "family_counseling"),
    PARTNER: ("hospital", "hospital"),
}
SLOTS = {
    HOSPITAL: ("VIS-FIS", "it/en"),
    SPECIALIST: ("VIS-CARD", "it/en"),
    CONSULTORIO: ("CONS-GIN", "it"),
    PARTNER: ("VIS-FIS", "it/fr"),
}


@dataclass
class Case:
    citizen: str
    route: str
    started: float
    vague: bool = False
    first_offer_at: float | None = None
    receipt_at: float | None = None
    completed_at: float | None = None


def quantiles(values):
    ordered = sorted(values)
    return {
        f"p{int(p * 100)}": round(1000 * ordered[max(0, ceil(p * len(ordered)) - 1)], 2) if ordered else None
        for p in (0.50, 0.95, 0.99)
    }


class Arena:
    def __init__(self, args):
        self.args = args
        self.cases = {}
        self.rows = defaultdict(list)
        self.pending = set()
        self.seq = 0
        self.count = Counter()
        self.writes = Counter()
        self.holds = {}
        self.bookings = {}
        self.checked_in = set()
        self.rx = {}
        self.queue = []
        self.turns = []
        self.outside_started = {}
        self.outside_rtt = []
        self.active = 0
        self.peak_active = 0
        self.workers = {agent: asyncio.Semaphore(args.workers) for agent in AGENTS}
        self.ledger_workers = asyncio.Semaphore(args.ledger_workers)
        self.brains = {}
        for agent, (folder, role) in AGENTS.items():
            spec = spec_from_file_location(f"brain_{folder}", args.root / folder / "agent" / "agent.py")
            brain = module_from_spec(spec)
            spec.loader.exec_module(brain)
            brain.role_of = lambda role=role: role
            self.brains[agent] = brain
        self.fields = self.brains[DESK].fields_of

    def send(self, sender, recipient, need_id, text):
        self.seq += 1
        row = Message("chat", sender, f"m{self.seq}", need_id=need_id, recipient=recipient, body={"text": text})
        self.count["messages"] += 1
        self.rows[need_id].append(row)
        if sender == DESK and recipient == PARTNER and text.startswith("need.request "):
            self.outside_started[(need_id, self.fields(text)["request_id"])] = perf_counter()
        if sender == PARTNER and recipient == DESK and text.startswith(("offer ", "cancel ")):
            start = self.outside_started.pop((need_id, self.fields(text).get("request_id")), None)
            if start is not None:
                self.outside_rtt.append(perf_counter() - start)
        self.pending.add(asyncio.create_task(self.deliver(row, perf_counter())))
        return row.msg_id

    async def deliver(self, row, queued_at):
        if row.recipient == LEDGER:
            async with self.ledger_workers:
                fields = self.fields(row.text)
                shared_search = row.sender == DESK and (
                    row.text == "agenda" or row.text.startswith("world procedure=") and fields.get("page") == "1"
                )
                delay = self.args.availability_ms if shared_search and self.args.availability_ms is not None else self.args.ledger_ms
                await asyncio.sleep(delay / 1000)
                self.ledger(row)
            return
        if row.recipient.startswith("citizen:"):
            await asyncio.sleep(self.args.citizen_ms / 1000)
            self.citizen(row)
            return
        agent = row.recipient
        async with self.workers[agent]:
            started = perf_counter()
            self.queue.append(started - queued_at)
            self.active += 1
            self.peak_active = max(self.peak_active, self.active)
            try:
                await self.dispatch(agent, row)
            finally:
                self.active -= 1
                self.turns.append(perf_counter() - started)

    async def dispatch(self, agent, row):
        async def post(*, to, body, need_id, **kwargs):
            await asyncio.sleep(self.args.post_ms / 1000)
            return self.send(agent, to, need_id, body["text"])

        async def history(*, peer, need_id):
            self.count["history"] += 1
            await asyncio.sleep(self.args.history_ms / 1000)
            rows = self.rows[need_id] if need_id else (m for case in self.rows.values() for m in case)
            return [m for m in rows if agent in (m.sender, m.recipient)
                    and (peer is None or peer in (m.sender, m.recipient))]

        async def find(service):
            self.count["index"] += 1
            await asyncio.sleep(self.args.index_ms / 1000)
            return [SimpleNamespace(agent_id=target, district=(2 if target == PARTNER else 1), address=None)
                    for target, (code, _) in SLOTS.items()
                    if service == self.brains[agent]._FACILITY_SERVICES[code]]

        async def llm(messages, **kwargs):
            self.count["llm"] += 1
            self.count["llm_input_tokens"] += 120
            self.count["llm_output_tokens"] += 4
            await asyncio.sleep(self.args.llm_ms / 1000)
            return {"content": "SYM-BACK"}

        city = City(index=SimpleNamespace(search=find), messages=SimpleNamespace(post=post),
                    history=SimpleNamespace(history=history), agent_id=agent, inbound=row)
        city.llm = llm
        await self.brains[agent].main(SimpleNamespace(summary="", is_emergency=False), city)

    def ledger(self, row):
        f = self.fields(row.text)
        act = row.text.split()[0]
        case, agent = row.need_id, row.sender
        self.count[f"ledger_{act}"] += 1
        if act == "rules":
            result = "rules active_rules=P2" if self.cases[case].route == "cross" else "rules none"
        elif act == "agenda":
            result = "agenda agenda_now=2026-11-23T09:00:00Z"
        elif act == "world":
            result = self.world(agent, f)
        elif act == "catalogue":
            result = "catalogue"
        elif act == "prescribe":
            number, code, priority, patient = (f[k] for k in ("prescription_number", "procedure", "priority", "patient"))
            self.writes[("rx", number)] += 1
            self.rx[number] = (code, priority, patient)
            result = f"prescribed prescription_number={number} procedure={code} priority={priority} patient={patient}"
        elif act == "prescription":
            number = f["prescription_number"]
            code, priority, _ = self.rx[number]
            result = f"prescription prescription_number={number} procedure={code} priority={priority} state=issued"
        elif act == "hold":
            slot, consent, citizen = (f[k] for k in ("slot_id", "consent_ref", "citizen"))
            assert slot.startswith(agent.removeprefix("agent:") + "-"), (agent, slot)
            if agent == PARTNER:
                assert consent.startswith("cross-"), "external hold without the P2 consent"
            self.writes[("hold", (case, slot))] += 1
            hold = f"hold-{case}-{slot}"
            self.holds[hold] = (agent, slot, consent, citizen)
            result = f"held slot_id={slot} hold_id={hold} fence=1"
        elif act == "commit":
            hold = f["hold_id"]
            owner, slot, consent, citizen = self.holds[hold]
            assert (agent, f["consent_ref"], f["fence"]) == (owner, consent, "1")
            self.writes[("commit", hold)] += 1
            booking = f"bk-{case}"
            self.bookings[booking] = (agent, citizen)
            result = f"committed hold_id={hold} slot_id={slot} booking_id={booking} ledger_ref=ref-{booking}"
        elif act == "checkin":
            booking = f["booking_id"]
            assert self.bookings[booking] == (agent, f["citizen"])
            self.writes[("checkin", booking)] += 1
            self.checked_in.add(booking)
            result = f"checked_in booking_id={booking} ledger_ref=ref-{booking}"
        elif act == "report":
            booking = f["booking_id"]
            assert booking in self.checked_in and self.bookings[booking][0] == agent
            assert f["consent_ref"] == f"report-{case}"
            self.writes[("report", booking)] += 1
            result = f"reported booking_id={booking}"
        else:
            raise AssertionError(f"Unsupported mock Ledger act: {act}")
        self.send(LEDGER, agent, case, result)

    def world(self, agent, fields):
        procedure = fields.get("procedure")
        if not procedure:
            return f"world partner_agent_id={PARTNER}\nfacility agent_id={HOSPITAL}"
        day = fields.get("day")
        heading = f"world page=1/1 procedure={procedure}" + (f" day={day}" if day else "")
        candidates = SLOTS.keys() if agent == DESK else (agent,)
        rows = [heading]
        for site in candidates:
            if agent == DESK and site == PARTNER:
                continue
            code, languages = SLOTS[site]
            if code != procedure or fields.get("facility", site) != site or day not in (None, "2026-11-24"):
                continue
            name = site.removeprefix("agent:")
            for hour in (12, 13, 14):
                rows.append(
                    f"slot slot_id={name}-{hour} facility={site} doctor_id={name}-doctor procedure={code} "
                    f"agenda_date=2026-11-24T{hour}:00:00Z doctor_lang={languages} doctor_gender=f"
                )
        return "\n".join(rows)

    def citizen(self, row):
        case_id = row.need_id
        case = self.cases[case_id]
        act = row.text.split()[0]
        f = self.fields(row.text)
        if act == "prescription" and row.sender == GP:
            service = "specialist_care.cardiology" if case.route == "specialist" else "hospital.physiatry"
            lang = "fr" if case.route == "cross" else "it"
            self.send(case.citizen, DESK, case_id,
                      f"need.request prescription_number={f['prescription_number']} service_type={service} doctor_lang={lang}")
        elif act == "offer":
            if case.first_offer_at is None:
                case.first_offer_at = perf_counter()
            if self.args.desk_only:
                if case.completed_at is None:
                    case.completed_at = case.first_offer_at
                else:
                    self.count["duplicate_completions"] += 1
                return
            option = self.brains[DESK]._offer_options(row.text)[0]
            self.send(case.citizen, row.sender, case_id,
                      f"confirm offer_id={option['offer_id']} consent_ref=booking-{case_id}")
        elif act == "booking.receipt" and case.receipt_at is None:
            booking = f["booking_id"]
            assert f["ledger_ref"] == f"ref-{booking}" and booking in self.bookings
            case.receipt_at = perf_counter()
            self.send(case.citizen, self.bookings[booking][0], case_id,
                      f"checkin booking_id={booking} ledger_ref={f['ledger_ref']}")
        elif act == "consent":
            if f["purpose"] == "cross_asst":
                self.send(case.citizen, row.sender, case_id,
                          f"consent purpose=cross_asst offer_id={f['offer_id']} consent_ref=cross-{case_id}")
            elif f["purpose"] == "report_sharing":
                self.send(case.citizen, row.sender, case_id,
                          f"consent purpose=report_sharing booking_id={f['booking_id']} consent_ref=report-{case_id}")
        elif act == "report" or (act == "checkin" and case.route != "specialist"):
            assert f["booking_id"] in self.checked_in
            if case.completed_at is None:
                case.completed_at = perf_counter()
            else:
                self.count["duplicate_completions"] += 1

    async def run(self, n):
        errors = 0
        while self.pending:
            batch, self.pending = self.pending, set()
            results = await asyncio.gather(*batch, return_exceptions=True)
            for failure in results:
                if isinstance(failure, BaseException):
                    errors += 1
                    if self.args.verbose:
                        print(repr(failure))
        finished = [c for c in self.cases.values() if c.completed_at is not None]
        by_route = Counter(c.route for c in finished)
        if self.args.verbose:
            for key, count in self.writes.items():
                if count > 1:
                    print("duplicate transaction", key, count)
            for need_id, case in self.cases.items():
                if case.completed_at is None:
                    print("incomplete", need_id, case.route, [
                        (row.sender, row.recipient, row.text.splitlines()[0])
                        for row in self.rows[need_id][-8:]
                    ])
        receipts = [c.receipt_at - c.started for c in self.cases.values() if c.receipt_at is not None]
        offers = [c.first_offer_at - c.started for c in self.cases.values() if c.first_offer_at is not None]
        wall = perf_counter() - min(c.started for c in self.cases.values())
        count = self.count
        return {
            "n": n, "complete": len(finished), "incomplete": n - len(finished), "errors": errors,
            "complete_by_route": dict(by_route),
            "duplicate_writes": sum(v - 1 for v in self.writes.values()),
            "duplicate_completions": count["duplicate_completions"], "concurrency": self.peak_active,
            "throughput_per_min": round(60 * len(finished) / wall, 2),
            "end_to_end_ms": quantiles([c.completed_at - c.started for c in finished]),
            "offered": len(offers), "first_offer_ms": quantiles(offers),
            "receipt_ms": quantiles(receipts), "queue_ms": quantiles(self.queue),
            "turn_ms": quantiles(self.turns), "partner_ms": quantiles(self.outside_rtt),
            "history": count["history"], "index": count["index"], "messages": count["messages"],
            "messages_per_case": round(count["messages"] / n, 3),
            "llm_calls": count["llm"], "llm_per_case": count["llm"] / n,
            "llm_input_tokens_mock": count["llm_input_tokens"], "llm_output_tokens_mock": count["llm_output_tokens"],
        }


async def main(args):
    for size in args.sizes:
        arena = Arena(args)
        for i in range(size):
            route = args.route
            if args.desk_only:
                route = "local"
            elif route == "mix":
                route = ("local", "specialist", "cross", "direct")[i % 4]
            need = f"N-{i}" if args.short_ids else f"N-MACH-{i:06d}"
            citizen = f"citizen:C{i}"
            case = arena.cases[need] = Case(citizen, route, perf_counter(), route == "local" and i % 16 == 0)
            if args.desk_only:
                number = f"RX-{i}"
                arena.rx[number] = ("VIS-FIS", "B", citizen)
                arena.send(citizen, DESK, need, f"need.request prescription_number={number} doctor_lang=it")
            elif route == "direct":
                arena.send(citizen, CONSULTORIO, need, "need.request doctor_lang=it")
            else:
                text = "Ho un fastidio poco chiaro" if case.vague else (
                    "Ho palpitazioni" if route == "specialist" else "Ho mal di schiena"
                )
                arena.send(citizen, GP, need, text)
        result = await asyncio.wait_for(arena.run(size), args.timeout)
        print(json.dumps(result, sort_keys=True), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--sizes", type=int, nargs="+", default=[1, 20, 100])
    parser.add_argument("--route", choices=["mix", "local", "specialist", "cross", "direct"], default="mix")
    for name, default in (("history", 45), ("post", 3), ("ledger", 20), ("citizen", 5), ("index", 45), ("llm", 75)):
        parser.add_argument(f"--{name}-ms", type=int, default=default)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--ledger-workers", type=int, default=16)
    parser.add_argument("--desk-only", action="store_true", help="Stop after the first citizen offer")
    parser.add_argument("--availability-ms", type=int, help="Override delay for desk agenda and first world page")
    parser.add_argument("--timeout", type=float, default=30)
    parser.add_argument("--short-ids", action="store_true", help="Exercise SDK need IDs such as N-1 and N-10")
    parser.add_argument("--verbose", action="store_true")
    asyncio.run(main(parser.parse_args()))
