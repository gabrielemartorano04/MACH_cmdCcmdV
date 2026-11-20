"""Booking Centre regressions. Run with unittest using the City SDK interpreter."""
import importlib.util
import unittest
from itertools import count
from pathlib import Path
from types import SimpleNamespace

from city_sdk.city import LEDGER, Message

BRAIN = Path(__file__).resolve().parents[1] / "agent" / "agent.py"
DESK = "agent:booking"
FACILITY = "agent:local"
CITIZEN = "citizen:example"
SEQUENCE = count(1)


def load_brain():
    spec = importlib.util.spec_from_file_location("booking_brain", BRAIN)
    brain = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(brain)
    return brain


def slot(slot_id, doctor_id="doctor-opaque", date="2026-11-23T11:00:00Z", extra=""):
    return (
        f"slot_id={slot_id} doctor_id={doctor_id} facility={FACILITY} "
        f"procedure=VIS-FIS agenda_date={date} {extra}"
    )


class MatchingTests(unittest.TestCase):
    def setUp(self):
        self.brain = load_brain()

    def fit(self, rows, **kwargs):
        defaults = {
            "now": self.brain._when("2026-11-20T09:00:00Z"),
            "priority": "B",
            "lang": "",
        }
        return self.brain.fitting(rows, **(defaults | kwargs))

    def test_slot_language_and_gender_take_precedence(self):
        rows = [slot("A", "doc", extra="doctor_lang=IT/en doctor_gender=F")]
        registry = {"doc": {"languages": "it", "gender": "male"}}
        result = self.fit(rows, doctors=registry, lang="en", gender="f")
        self.assertEqual(result[0]["languages"], "it/en")
        self.assertEqual(result[0]["doctor_gender"], "f")
        self.assertEqual(self.fit(rows, doctors=registry, lang="ka"), [])

    def test_registry_language_and_gender(self):
        profile = Message(
            "chat", LEDGER, "doctor", need_id="N", recipient=DESK,
            body={"text": "doctor doctor_id=doc languages=it/ka doctor_gender=Male"},
        )
        registry = self.brain._world_doctors([profile])
        result = self.fit([slot("A", "doc")], doctors=registry, lang="ka", gender="m")
        self.assertEqual(result[0]["doctor_lang"], "it/ka")
        self.assertEqual(result[0]["doctor_gender"], "m")

    def test_absent_metadata_is_eligible_but_unverified(self):
        result = self.fit([slot("A")], lang="ka", gender="f")
        self.assertEqual(result[0]["language_unverified"], "true")
        self.assertEqual(result[0]["gender_unverified"], "true")
        self.assertNotIn("doctor_lang", result[0])
        self.assertNotIn("doctor_gender", result[0])

    def test_exact_brera_snapshot_and_unverified_suffix(self):
        local, other = self.fit(
            [slot("other", "asst-other-h1"), slot("local", "asst-brera-h1")],
            lang="en", gender="f",
        )
        self.assertEqual(local["slot_id"], "local")
        self.assertEqual(local["doctor_gender"], "f")
        self.assertEqual(other["language_unverified"], "true")
        self.assertEqual(other["gender_unverified"], "true")
        self.assertEqual(self.fit([slot("A", "asst-brera-h2")], lang="en"), [])

    def test_only_exact_doctor_gets_rare_language(self):
        rows = [
            slot("h3", "asst-brera-h3"),
            slot("rare", "known-ka", extra="doctor_lang=it/ka"),
            slot("unrelated", "different", extra="doctor_lang=it/fr"),
        ]
        result = self.fit(rows, lang="ka")
        self.assertEqual([option["slot_id"] for option in result], ["rare", "h3"])
        self.assertNotIn("language_unverified", result[0])
        self.assertEqual(result[1]["language_unverified"], "true")
        self.assertEqual(result[1]["doctor_lang"], "it")
        self.assertNotIn("*", result[1]["languages"])

    def test_partial_languages_are_not_a_wildcard(self):
        rows = [slot("A", extra="doctor_lang=it/*")]
        result = self.fit(rows, lang="ka")
        self.assertEqual(result[0]["language_unverified"], "true")
        self.assertEqual(result[0]["doctor_lang"], "it")
        self.assertEqual(self.brain._language_match("ka", {"it"}, True).name, "INCOMPATIBLE")

    def test_preferred_set_and_valid_fallback(self):
        rows = [
            slot("wrong-language", extra="doctor_lang=it doctor_gender=f"),
            slot("other-eligible", extra="doctor_lang=en doctor_gender=m"),
            slot("preferred", extra="doctor_lang=en doctor_gender=f"),
        ]
        ranked = self.fit(rows, lang="en", gender="f", days={"mon"})
        self.assertEqual([item["slot_id"] for item in ranked], ["preferred", "other-eligible"])
        self.assertEqual(self.fit(rows[:2], lang="en", gender="f")[0]["slot_id"], "other-eligible")

    def test_business_day_deadlines_and_other_rules(self):
        dates = {
            "fri": "2026-11-20T12:00:00Z",
            "sat": "2026-11-21T12:00:00Z",
            "sun": "2026-11-22T12:00:00Z",
            "mon": "2026-11-23T12:00:00Z",
            "tue": "2026-11-24T09:00:00Z",
            "too-late-b": "2026-11-24T09:01:00Z",
            "next-fri": "2026-11-27T09:00:00Z",
            "too-late-d": "2026-11-27T09:01:00Z",
            "reserved": "2026-11-20T11:00:00Z",
        }
        rows = [
            slot(slot_id, date=date, extra="urgent_reserve=true" if slot_id == "reserved" else "")
            for slot_id, date in dates.items()
        ]

        def ids(priority):
            return {option["slot_id"] for option in self.fit(rows, priority=priority)}

        self.assertEqual(ids("B"), {"fri", "mon", "tue"})
        self.assertEqual(ids("D"), {"fri", "mon", "tue", "too-late-b", "next-fri"})
        self.assertEqual(ids("U"), {"fri", "reserved"})


class Mailbox:
    def __init__(self, priority="B", slots=8):
        self.need_id = f"need:{next(SEQUENCE)}"
        self.priority = priority
        self.rows = []
        self.slots = slots
        self.remote = False
        self.pause_world = False
        self.restart()

    def restart(self):
        self.brain = load_brain()
        self.brain._OFFER_LIMIT = 2
        self.brain._PULL_TRIES = 3
        self.brain._PULL_PAUSE = 0

    def add(self, sender, recipient, text):
        message = Message(
            "chat", sender, f"msg-{next(SEQUENCE)}", need_id=self.need_id,
            recipient=recipient, body={"text": text},
        )
        self.rows.append(message)
        return message

    async def deliver(self, message):
        async def history(peer=None, *, need_id=None):
            return [
                row for row in self.rows if DESK in (row.sender, row.recipient)
                and (peer is None or peer in (row.sender, row.recipient))
                and (need_id is None or row.need_id == need_id)
            ]

        async def say(recipient, text):
            self.add(DESK, recipient, text)
            if recipient == "agent:partner" and self.brain.first_word(text) == "need.request":
                req = self.brain.fields_of(text)["request_id"]
                self.add(recipient, DESK,
                    "offer offer_id=R1 slot_id=RS doctor_id=remote-ka facility=agent:partner "
                    f"procedure=VIS-FIS agenda_date=2026-11-23T13:00:00Z doctor_lang=it/ka request_id={req}")
            if recipient != LEDGER:
                return
            act = self.brain.first_word(text)
            if act == "prescription":
                reply = f"prescription prescription_number=RX-1 procedure=VIS-FIS priority={self.priority} state=issued"
            elif act == "agenda":
                reply = "agenda agenda_now=2026-11-23T09:00:00Z"
            elif act == "world":
                if self.pause_world:
                    return
                reply = "\n".join(
                    ["world page=1/1"]
                    + [
                        slot(f"S{i}", extra="doctor_lang=it doctor_gender=f")
                        for i in range(1, self.slots + 1)
                    ]
                )
            else:
                raise AssertionError(text)
            self.add(LEDGER, DESK, reply)

        async def find(query):
            return [SimpleNamespace(agent_id="agent:partner", district=7, address=None)] if self.remote else []

        city = SimpleNamespace(agent_id=DESK, inbound=message, history=history, say=say, find=find)
        await self.brain._desk(city, message, await history(need_id=self.need_id), hold_self=False, fixed=None)

    async def citizen(self, text):
        message = self.add(CITIZEN, DESK, text)
        await self.deliver(message)
        return message

    async def start(self):
        await self.citizen("need.request prescription_number=RX-1 lang=it days=mon gender=f")

    def groups(self):
        return self.brain._offer_groups(self.rows, DESK, CITIZEN)

    def options(self):
        return [self.brain._offer_options(row.text) for row in self.groups()]

    async def confirm_latest(self):
        option = self.options()[-1][0]
        await self.citizen(f"confirm offer_id={option['offer_id']} consent_ref=C1")
        return option

    async def cancel(self, option):
        cancellation = self.add(FACILITY, DESK, f"cancel offer_id={option['offer_id']} reason=no_availability")
        await self.deliver(cancellation)
        return cancellation


class BookingTests(unittest.IsolatedAsyncioTestCase):
    async def test_three_rounds_and_confirmation_after_limit(self):
        mailbox = Mailbox()
        await mailbox.start()
        await mailbox.citizen("Altre opzioni, per favore?")
        await mailbox.citizen("Mi propone altri orari?")
        await mailbox.citizen("Ci sono altre alternative?")
        self.assertEqual(len(mailbox.groups()), 3)
        taken = [option["slot_id"] for group in mailbox.options() for option in group]
        self.assertEqual(len(taken), len(set(taken)))
        self.assertTrue(any("tre gruppi" in row.text for row in mailbox.rows if row.recipient == CITIZEN))
        option = await mailbox.confirm_latest()
        receipt = mailbox.add(
            FACILITY, DESK,
            f"booking.receipt booking_id=B1 ledger_ref=L1 offer_id={option['offer_id']} slot_id={option['slot_id']}",
        )
        await mailbox.deliver(receipt)
        self.assertTrue(any(row.recipient == CITIZEN and row.text.startswith("booking.receipt ") for row in mailbox.rows))

    async def test_cancel_in_first_and_second_round(self):
        mailbox = Mailbox()
        await mailbox.start()
        first = await mailbox.confirm_latest()
        duplicate = await mailbox.cancel(first)
        mailbox.restart()
        await mailbox.deliver(duplicate)
        second = await mailbox.confirm_latest()
        await mailbox.cancel(second)
        self.assertEqual(len(mailbox.groups()), 3)
        self.assertEqual([{o["slot_id"] for o in group} for group in mailbox.options()], [
            {"S1", "S2"}, {"S3", "S4"}, {"S5", "S6"},
        ])
        confirmed, cancelled = mailbox.brain._booking_slots(mailbox.rows, DESK, CITIZEN)
        self.assertEqual(confirmed, {first["slot_id"], second["slot_id"]})
        self.assertEqual(cancelled, confirmed)

    async def test_replays_and_restart_do_not_create_new_groups(self):
        mailbox = Mailbox()
        await mailbox.start()
        old_offer = mailbox.groups()[0]
        reply = await mailbox.citizen("Mi propone altre opzioni?")
        mailbox.restart()
        await mailbox.deliver(reply)
        mailbox.add(DESK, CITIZEN, old_offer.text)
        self.assertEqual(len(mailbox.groups()), 2)
        await mailbox.confirm_latest()
        self.assertTrue(any(
            row.recipient == FACILITY and row.text.startswith("confirm ")
            for row in mailbox.rows
        ))

    async def test_cancelled_offer_cannot_be_restored_by_retransmission(self):
        mailbox = Mailbox(slots=2)
        await mailbox.start()
        option = await mailbox.confirm_latest()
        original = mailbox.groups()[0]
        await mailbox.cancel(option)
        mailbox.rows.append(original)
        self.assertEqual(len(mailbox.groups()), 1)
        self.assertEqual(mailbox.brain._current_offer(mailbox.rows, DESK, CITIZEN, option["offer_id"]), {})

    async def test_late_world_reply_resumes_an_alternative_after_restart(self):
        mailbox = Mailbox()
        await mailbox.start()
        mailbox.pause_world = True
        await mailbox.citizen("Avete altre disponibilità?")
        self.assertEqual(len(mailbox.groups()), 1)
        outbound = [r for r in mailbox.rows if r.sender == DESK and r.text.startswith("world procedure=")]
        mailbox.restart()
        reply = mailbox.add(LEDGER, DESK, "\n".join([
            "world page=1/1",
            slot("S3", extra="doctor_lang=it doctor_gender=f"),
            slot("S4", extra="doctor_lang=it doctor_gender=f"),
        ]))
        await mailbox.deliver(reply)
        self.assertEqual({option["slot_id"] for option in mailbox.options()[-1]}, {"S3", "S4"})
        self.assertEqual(len([r for r in mailbox.rows if r.sender == DESK and r.text.startswith("world procedure=")]), len(outbound))

    async def test_remote_requires_consent_and_refusal_allows_a_local_alternative(self):
        mailbox = Mailbox(slots=0)
        mailbox.remote = True
        await mailbox.start()
        option = await mailbox.confirm_latest()
        self.assertEqual(option["facility"], "agent:partner")
        self.assertFalse(any(row.recipient == "agent:partner" and row.text.startswith("confirm ") for row in mailbox.rows))
        await mailbox.citizen("Preferisco non condividere i dati.")
        self.assertTrue(any("reason=consent_declined" in row.text for row in mailbox.rows))
        self.assertFalse(any("waiting_list=true" in row.text for row in mailbox.rows))
        mailbox.slots = 2
        await mailbox.citizen("Mi può dare altre opzioni locali?")
        self.assertEqual(len(mailbox.groups()), 2)
        self.assertEqual({opt["facility"] for opt in mailbox.options()[-1]}, {FACILITY})

    async def test_remote_consent_and_receipt(self):
        mailbox = Mailbox(slots=0)
        mailbox.remote = True
        await mailbox.start()
        option = await mailbox.confirm_latest()
        await mailbox.citizen(f"consent purpose=cross_asst offer_id={option['offer_id']} consent_ref=CROSS-1")
        forwarded = [row for row in mailbox.rows if row.recipient == "agent:partner" and row.text.startswith("confirm ")]
        self.assertEqual(len(forwarded), 1)
        self.assertIn("consent_ref=CROSS-1", forwarded[0].text)
        receipt = mailbox.add(
            "agent:partner", DESK,
            "booking.receipt booking_id=BR ledger_ref=LR offer_id=R1 slot_id=RS",
        )
        await mailbox.deliver(receipt)
        self.assertTrue(any(row.recipient == CITIZEN and row.text.startswith("booking.receipt ") for row in mailbox.rows))

    async def test_no_waiting_list_outside_p(self):
        ordinary = Mailbox(priority="B", slots=0)
        await ordinary.start()
        self.assertFalse(any("waiting_list=true" in row.text for row in ordinary.rows))
        self.assertTrue(any("Non ho trovato" in row.text for row in ordinary.rows))
        planned = Mailbox(priority="P", slots=0)
        await planned.start()
        self.assertTrue(any("waiting_list=true" in row.text and "priority=P" in row.text for row in planned.rows))


if __name__ == "__main__":
    unittest.main()
