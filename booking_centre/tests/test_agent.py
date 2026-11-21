"""Booking Centre regressions. Run with unittest using the City SDK interpreter."""
import asyncio
import importlib.util
import time
from collections import Counter
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import unittest
from itertools import count
from pathlib import Path
from types import SimpleNamespace

from city_sdk.city import LEDGER, CapError, City, Message

ROOT = Path(__file__).resolve().parents[2]
BRAIN = ROOT / "booking_centre" / "agent" / "agent.py"


def role_brain(role):
    folder = "specialist" if role == "specialist_care" else role
    return ROOT / folder / "agent" / "agent.py"
DESK = "agent:booking"
FACILITY = "agent:local"
CITIZEN = "citizen:example"
SEQUENCE = count(1)


def load_brain(path=BRAIN):
    spec = importlib.util.spec_from_file_location("booking_brain", path)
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
            "now": self.brain._when("2026-11-23T08:00:00Z"),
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
        # Same doctors in every ASST: a partner h1 speaks English (verified in race).
        self.assertNotIn("language_unverified", other)
        self.assertEqual(other["gender_unverified"], "true")
        self.assertEqual(self.fit([slot("A", "asst-brera-h2")], lang="en"), [])
        self.assertEqual(self.fit([slot("B", "asst-other-h2")], lang="en"), [])

    def test_rare_language_only_h3_and_learns_from_refusals(self):
        rows = [slot("h1", "asst-x-h1"), slot("h3x", "asst-x-h3"), slot("h3y", "asst-y-h3")]
        self.assertEqual([o["slot_id"] for o in self.fit(rows, lang="tr")], ["h3x", "h3y"])
        brain = self.brain
        agent, citizen = "agent:booking", "citizen:example"
        chat = [
            Message("chat", agent, "o1", need_id="n", recipient=citizen,
                    body={"text": "offer offer_id=of-1 slot_id=h3x doctor_id=asst-x-h3 facility=agent:x procedure=VIS-FIS"}),
            Message("chat", citizen, "c1", need_id="n", recipient=agent,
                    body={"text": "I need someone who speaks my language. cancel offer_id=of-1 reason=lang"}),
        ]
        brain._learn_language_refusals(chat, agent, citizen, "tr")
        self.assertEqual([o["slot_id"] for o in self.fit(rows, lang="tr")], ["h3y"])
        self.assertEqual(len(self.fit(rows, lang="it")), 3)
        chat.append(Message("chat", agent, "o2", need_id="n", recipient=citizen,
                            body={"text": "offer offer_id=of-2 slot_id=h3y doctor_id=asst-y-h3 facility=agent:y procedure=VIS-FIS"}))
        chat.append(Message("chat", citizen, "c2", need_id="n", recipient=agent,
                            body={"text": "confirm offer_id=of-2 consent_ref=C2"}))
        brain._learn_language_refusals(chat, agent, citizen, "tr")
        verified = self.fit(rows, lang="tr")
        self.assertEqual(verified[0]["slot_id"], "h3y")
        self.assertNotIn("language_unverified", verified[0])

    def test_only_exact_doctor_gets_rare_language(self):
        rows = [
            slot("h3", "asst-brera-h3"),
            slot("rare", "known-ka", extra="doctor_lang=it/ka"),
            slot("unrelated", "different", extra="doctor_lang=it/fr"),
        ]
        result = self.fit(rows, lang="ka")
        self.assertEqual([option["slot_id"] for option in result], ["rare"])
        self.assertNotIn("language_unverified", result[0])
        farsi = self.fit(rows, lang="fa")
        self.assertEqual([option["slot_id"] for option in farsi], ["h3"])
        self.assertEqual(farsi[0]["doctor_lang"], "it/fa")
        self.assertEqual(farsi[0]["doctor_gender"], "m")
        self.assertNotIn("language_unverified", farsi[0])

    def test_verified_brera_accessibility_and_ledger_override(self):
        row = slot("A", "asst-brera-h3").replace(FACILITY, "agent:ndrnnjwxttmb")
        result = self.fit([row], lang="fa", wheelchair=True)
        self.assertEqual(result[0]["wheelchair"], "true")
        ledger = {"agent:ndrnnjwxttmb": {"wheelchair": "false"}}
        self.assertEqual(self.fit([row], facilities=ledger, wheelchair=True), [])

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

        friday = self.brain._when("2026-11-20T09:00:00Z")

        def ids(priority):
            return {option["slot_id"] for option in self.fit(rows, priority=priority, now=friday)}

        # Calendar-day deadlines, as the citizen checks them (reason=deadline seen in race).
        self.assertEqual(ids("B"), {"fri"})
        self.assertEqual(ids("D"), {"fri", "mon", "tue", "too-late-b"})
        self.assertEqual(ids("U"), {"fri", "reserved"})


    def test_agenda_sample_ages_at_city_speed_and_skips_weekend(self):
        sample = Message(
            "chat", LEDGER, "agenda-old",
            body={"text": "agenda agenda_now=2026-11-20T22:00:00Z"},
            sent_at=(datetime.now(timezone.utc) - timedelta(minutes=2)).isoformat(),
        )
        now = self.brain._agenda_now([sample])
        now = self.brain._agenda_local(now)
        self.assertEqual((now.weekday(), now.hour), (0, 1))


class Mailbox:
    def __init__(self, priority="B", slots=8):
        self.need_id = f"need:{next(SEQUENCE)}"
        self.priority = priority
        self.rows = []
        self.slots = slots
        self.remote = False
        self.p2 = False
        self.slot_date = "2026-11-23T11:00:00Z"
        self.agenda_now = "2026-11-23T09:00:00Z"
        self.pause_prescription = False
        self.pause_world = False
        self.facility_unavailable = False
        self.slot_languages = {}
        self.slot_dates = {}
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

        async def say(recipient, text, *, status=None):
            if recipient == FACILITY and self.facility_unavailable:
                raise CapError("TARGET_NOT_VISIBLE", "facility down")
            row = self.add(DESK, recipient, text)
            if status is not None:
                self.rows[-1] = replace(row, body={"text": text, "status": status})
            if recipient == "agent:partner" and self.brain.first_word(text) == "need.request":
                req = self.brain.fields_of(text)["request_id"]
                self.add(recipient, DESK,
                    "offer offer_id=R1 slot_id=RS doctor_id=remote-ka facility=agent:partner "
                    f"procedure=VIS-FIS agenda_date=2026-11-23T13:00:00Z doctor_lang=it/ka request_id={req}")
            if recipient != LEDGER:
                return
            act = self.brain.first_word(text)
            if act == "prescription":
                if self.pause_prescription:
                    return
                reply = f"prescription prescription_number=RX-1 procedure=VIS-FIS priority={self.priority} state=issued"
            elif act == "agenda":
                reply = f"agenda agenda_now={self.agenda_now}"
            elif act == "rules":
                reply = "rules active_rules=P2" if self.p2 else "rules active_rules=none"
            elif act == "world":
                if self.pause_world:
                    return
                reply = "\n".join(
                    ["world page=1/1"]
                    + [
                        slot(f"S{i}", date=self.slot_dates.get(i, self.slot_date),
                             extra=f"doctor_lang={self.slot_languages.get(i, 'it')} doctor_gender=f")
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
    async def test_italian_followup_does_not_change_english_doctor_constraint(self):
        mailbox = Mailbox(slots=8)
        mailbox.slot_languages = {1: "it/en", 2: "it/en", 5: "it/en", 6: "it/en", 8: "it/fr"}
        await mailbox.citizen("need.request prescription_number=RX-1 lang=it I need a doctor who speaks English.")
        first = mailbox.options()[0][0]
        self.assertTrue(all("en" in option["doctor_lang"].split("/") for option in mailbox.options()[0]))
        await mailbox.citizen(
            f"Buongiorno, vorrei un altro orario. cancel reason=time offer_id={first['offer_id']} lang=it"
        )
        self.assertEqual(len(mailbox.groups()), 1)
        await mailbox.citizen("Buongiorno, ha altre proposte? lang=it")
        self.assertEqual(len(mailbox.groups()), 2)
        self.assertTrue(all("en" in option["doctor_lang"].split("/") for option in mailbox.options()[-1]))
        self.assertIn("Scelga l’orario", mailbox.groups()[-1].text)

        second = mailbox.options()[-1][0]
        await mailbox.citizen(f"cancel reason=lang offer_id={second['offer_id']} lang=it")
        self.assertEqual(len(mailbox.groups()), 2)
        await mailbox.citizen("data.response doctor_lang=fr Preferirei un medico che parli francese.")
        self.assertEqual(len(mailbox.groups()), 3)
        self.assertEqual([item["slot_id"] for item in mailbox.options()[-1]], ["S8"])

    async def test_my_language_requires_clarification_when_only_chat_locale_is_known(self):
        mailbox = Mailbox(slots=4)
        mailbox.slot_languages = {2: "it/en", 4: "it/en"}
        await mailbox.citizen("need.request prescription_number=RX-1 lang=it Mi serve un medico che parli la mia lingua.")
        self.assertEqual(mailbox.groups(), [])
        question = next(row for row in mailbox.rows if row.sender == DESK and row.text.startswith("data.request "))
        self.assertIn("purpose=doctor_language fields=doctor_lang", question.text)
        await mailbox.citizen("Inglese, grazie.")
        self.assertEqual(len(mailbox.groups()), 1)
        self.assertTrue(all("en" in option["doctor_lang"].split("/") for option in mailbox.options()[-1]))

    async def test_one_request_for_blocking_data_invites_optional_preferences(self):
        mailbox = Mailbox(slots=2)
        await mailbox.citizen("Vorrei prenotare una visita.")
        questions = [row for row in mailbox.rows if row.sender == DESK and row.text.startswith("data.request ")]
        self.assertEqual(len(questions), 1)
        self.assertIn("fields=prescription_number", questions[0].text.split())
        self.assertIn("Sono facoltativi", questions[0].text)

        await mailbox.citizen("data.response prescription_number=RX-1 days=mon lang=it gender=f")
        self.assertEqual(len(mailbox.groups()), 1)
        self.assertEqual(sum(row.sender == DESK and row.text.startswith("data.request ") for row in mailbox.rows), 1)

    async def test_confirmation_after_slot_passed_refreshes_and_reoffers(self):
        mailbox = Mailbox(slots=2)
        await mailbox.start()
        agenda_index = next(i for i, row in enumerate(mailbox.rows) if row.text.startswith("agenda agenda_now="))
        sampled_at = datetime.now(timezone.utc) - timedelta(minutes=3)
        mailbox.rows[agenda_index] = replace(mailbox.rows[agenda_index], sent_at=sampled_at.isoformat())
        mailbox.agenda_now = "2026-11-23T12:00:00Z"
        mailbox.slot_date = "2026-11-23T14:00:00Z"

        await mailbox.confirm_latest()

        self.assertFalse(any(row.recipient == FACILITY and row.text.startswith("confirm ") for row in mailbox.rows))
        self.assertTrue(any("reason=past" in row.text for row in mailbox.rows if row.recipient == CITIZEN))
        self.assertEqual(len(mailbox.groups()), 2)
        self.assertEqual(mailbox.options()[-1][0]["agenda_date"], mailbox.slot_date)

    async def test_unreachable_facility_replaced_by_partner(self):
        mailbox = Mailbox()
        await mailbox.start()
        mailbox.facility_unavailable = True
        mailbox.remote = True

        await mailbox.confirm_latest()

        self.assertEqual(len(mailbox.groups()), 2)
        self.assertEqual({slot["facility"] for slot in mailbox.options()[-1]}, {"agent:partner"})

    async def test_cancel_with_booking_id_is_correlated_to_facility_receipt(self):
        mailbox = Mailbox()
        await mailbox.start()
        option = await mailbox.confirm_latest()
        receipt = mailbox.add(
            FACILITY, DESK, f"booking.receipt booking_id=B1 ledger_ref=L1 slot_id={option['slot_id']}",
        )
        await mailbox.deliver(receipt)
        cancelled = mailbox.add(FACILITY, DESK, "cancel booking_id=B1 reason=facility_cancelled")
        await mailbox.deliver(cancelled)

        self.assertEqual(len(mailbox.groups()), 2)
        self.assertTrue(any(
            row.recipient == CITIZEN and row.text.startswith(f"cancel offer_id={option['offer_id']} booking_id=B1")
            for row in mailbox.rows
        ))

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
        mailbox = Mailbox(slots=1)
        await mailbox.start()
        option = await mailbox.confirm_latest()
        original = mailbox.groups()[0]
        await mailbox.cancel(option)
        mailbox.rows.append(original)
        self.assertEqual(len(mailbox.groups()), 1)
        self.assertEqual(mailbox.brain._current_offer(mailbox.rows, DESK, CITIZEN, option["offer_id"]), {})

    async def test_citizen_can_confirm_sibling_slot_before_replacement_was_sent(self):
        mailbox = Mailbox(slots=4)
        await mailbox.start()
        selected, declined = mailbox.options()[0]
        await mailbox.citizen(f"cancel offer_id={declined['offer_id']} reason=deadline")
        self.assertEqual(len(mailbox.groups()), 1)
        await mailbox.citizen("Mi propone altre opzioni?")
        first, newer = mailbox.groups()
        mailbox.rows[mailbox.rows.index(first)] = replace(first, sent_at="2026-11-21T08:55:56Z")
        mailbox.rows[mailbox.rows.index(newer)] = replace(newer, sent_at="2026-11-21T08:57:02Z")
        message = mailbox.add(CITIZEN, DESK, f"confirm offer_id={selected['offer_id']} consent_ref=C1")
        message = replace(message, sent_at="2026-11-21T08:57:01Z")
        mailbox.rows[-1] = message
        await mailbox.deliver(message)
        forwarded = [row for row in mailbox.rows if row.recipient == FACILITY and row.text.startswith("confirm ")]
        self.assertEqual(len(forwarded), 1)
        self.assertIn(f"slot_id={selected['slot_id']}", forwarded[0].text)

    async def test_all_offers_declined_asks_once_and_searches_the_answered_window(self):
        mailbox = Mailbox(slots=6)
        await mailbox.citizen("need.request prescription_number=RX-1 lang=it")
        options = mailbox.options()[0]
        await mailbox.citizen(f"cancel slot_id={options[0]['slot_id']} reason=time")
        self.assertEqual(len(mailbox.groups()), 1)
        self.assertFalse(any("time_windows" in row.text for row in mailbox.rows if row.sender == DESK))
        await mailbox.citizen(f"cancel offer_id={options[1]['offer_id']} reason=time")
        await mailbox.citizen("cancel scope=all")
        questions = [row for row in mailbox.rows if row.sender == DESK and "fields=days,time_windows" in row.text]
        self.assertEqual(len(questions), 1)
        self.assertIn("Quali giorni e fasce orarie le sono più comodi per la visita?", questions[0].text)
        self.assertEqual(len(mailbox.groups()), 1)

        mailbox.slot_dates = {5: "2026-11-24T13:30:00Z", 6: "2026-11-25T13:30:00Z"}
        await mailbox.citizen("Posso martedì dalle 14 alle 16.")
        self.assertEqual(len(mailbox.groups()), 2)
        self.assertEqual([option["slot_id"] for option in mailbox.options()[-1]], ["S5"])

    async def test_limited_time_asks_at_intake_only_if_availability_is_missing(self):
        for details in ("", " Sono libera martedì pomeriggio."):
            with self.subTest(details=details):
                mailbox = Mailbox(slots=3)
                mailbox.slot_dates = {2: "2026-11-24T13:30:00Z", 3: "2026-11-24T09:00:00Z"}
                await mailbox.citizen(f"need.request prescription_number=RX-1 Ho pochissimo tempo.{details}")
                if not details:
                    self.assertFalse(mailbox.groups())
                    self.assertTrue(any(
                        row.sender == DESK and "Quali giorni e fasce orarie" in row.text for row in mailbox.rows
                    ))
                    await mailbox.citizen("data.response days=tue time_windows=14:00-16:00")
                else:
                    self.assertFalse(any(row.sender == DESK and "fields=days,time_windows" in row.text for row in mailbox.rows))
                self.assertEqual([option["slot_id"] for option in mailbox.options()[0]], ["S2"])

    async def test_rejecting_entire_group_reuses_known_time_window_without_a_question(self):
        mailbox = Mailbox(slots=4)
        mailbox.slot_dates = {3: "2026-11-23T11:30:00Z", 4: "2026-11-23T14:00:00Z"}
        await mailbox.citizen("need.request prescription_number=RX-1 days=mon time_windows=11:00-13:00")
        rejected = {option["slot_id"] for option in mailbox.options()[0]}
        await mailbox.citizen("cancel scope=all")

        remaining = {option["slot_id"] for option in mailbox.options()[-1]}
        self.assertEqual(len(mailbox.groups()), 2)
        self.assertEqual(remaining, {"S1", "S2", "S3"} - rejected)
        self.assertFalse(any(
            row.sender == DESK and "fields=days,time_windows" in row.text for row in mailbox.rows
        ))

    async def test_explicit_withdrawal_closes_request_and_later_confirm_is_ignored(self):
        mailbox = Mailbox(slots=2)
        await mailbox.start()
        selected = mailbox.options()[0][0]
        await mailbox.citizen("Non voglio annullare la visita.")
        self.assertFalse(any(row.status == "closed" for row in mailbox.rows))
        await mailbox.citizen("Rinuncio alla visita.")
        mailbox.restart()
        await mailbox.citizen(f"confirm offer_id={selected['offer_id']} consent_ref=C1")
        self.assertEqual(sum(row.status == "closed" for row in mailbox.rows), 1)
        self.assertFalse(any(row.recipient == FACILITY and row.text.startswith("confirm ") for row in mailbox.rows))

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
        mailbox.p2 = True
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

    async def test_remote_without_p2_books_without_consent_question(self):
        mailbox = Mailbox(slots=0)
        mailbox.remote = True
        await mailbox.start()
        option = await mailbox.confirm_latest()
        self.assertEqual(option["facility"], "agent:partner")
        self.assertFalse(any(row.text.startswith("consent purpose=cross_asst") for row in mailbox.rows))
        forwarded = [row for row in mailbox.rows if row.recipient == "agent:partner" and row.text.startswith("confirm ")]
        self.assertEqual(len(forwarded), 1)

    async def test_remote_consent_and_receipt(self):
        mailbox = Mailbox(slots=0)
        mailbox.remote = True
        mailbox.p2 = True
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

    async def test_relaxed_alternative_once_when_nothing_within_deadline(self):
        mailbox = Mailbox(priority="B", slots=2)
        mailbox.slot_date = "2026-11-27T11:00:00Z"  # Friday: after the B deadline (Wednesday 09:00)
        await mailbox.start()
        relaxed = [row for row in mailbox.rows if row.recipient == CITIZEN and row.text.startswith("offer")]
        self.assertEqual(len(relaxed), 1)
        self.assertIn("relaxed=true", relaxed[0].text.split())
        self.assertFalse(any("Non ho trovato" in row.text for row in mailbox.rows))

    async def test_facility_resends_booking_data_to_a_citizen_question(self):
        brain = load_brain(role_brain("hospital"))
        rows = [
            Message("chat", LEDGER, "m1", need_id="n1", recipient=FACILITY,
                    body={"text": "committed booking_id=BK-1 ledger_ref=LR-1 hold_id=H1"}),
            Message("chat", CITIZEN, "m2", need_id="n1", recipient=FACILITY, body={"text": "Which ledger_ref?"}),
        ]
        sent = []

        async def say(recipient, text):
            sent.append((recipient, text))

        city = SimpleNamespace(agent_id=FACILITY, inbound=rows[1], say=say)
        self.assertTrue(await brain._facility_reminder(city, rows[1], rows))
        self.assertEqual(sent[0][0], CITIZEN)
        self.assertIn("ledger_ref=LR-1", sent[0][1].split())

    async def test_no_waiting_list_outside_p(self):
        ordinary = Mailbox(priority="B", slots=0)
        await ordinary.start()
        self.assertFalse(any("waiting_list=true" in row.text for row in ordinary.rows))
        # Every available slot proposed (none here): the request is closed at once.
        self.assertTrue(any(row.text.startswith("case.closed reason=no_availability") for row in ordinary.rows))
        planned = Mailbox(priority="P", slots=0)
        await planned.start()
        self.assertTrue(any("waiting_list=true" in row.text and "priority=P" in row.text for row in planned.rows))


BRERA_HOSPITAL = "agent:ndrnnjwxttmb"
PARTNER = "agent:red"


class PushCity:
    """In-memory Relay and Ledger. Delivery and scoped history are independent."""

    def __init__(self):
        self.agents = {}
        self.rows = []
        self.history_reads = Counter()
        self.writes = Counter()
        self.pending = set()
        self.ledger_latency = 0.012
        self.refused_consent = set()
        self.discoverable = []
        self.lang = "fa"
        self.auto_deliver_peers = False
        self.llm_calls = []
        self.push_reads = {}
        self.llm_reply = "NONE"
        self.history_visible = lambda row: True

    def agent(self, identifier, role, *, brain_path=None):
        brain = load_brain(brain_path or role_brain(role))
        self.agents[identifier] = brain
        return brain

    def add(self, sender, recipient, case, text):
        message = Message("chat", sender, f"msg-{next(SEQUENCE)}", need_id=case,
                          recipient=recipient, body={"text": text})
        self.rows.append(message)
        return message

    async def dispatch(self, message):
        agent = message.recipient

        async def history(*, peer, need_id):
            self.history_reads[(agent, message.msg_id)] += 1
            return [
                row for row in self.rows if agent in (row.sender, row.recipient)
                and (need_id is None or row.need_id == need_id)
                and (peer is None or peer in (row.sender, row.recipient))
                and self.history_visible(row)
            ]

        async def post(*, to, body, need_id, **kwargs):
            recipient, text = to, body["text"]
            row = self.add(agent, recipient, need_id, text)
            if "status" in body:
                row = replace(row, body=body)
                self.rows[-1] = row
            self.writes[(recipient, text.split()[0])] += 1
            if recipient == LEDGER:
                self.pending.add(asyncio.create_task(self.answer(row)))
            elif self.auto_deliver_peers and recipient in self.agents:
                self.pending.add(asyncio.create_task(self.dispatch(row)))
            return row.msg_id

        async def find(service):
            self.writes[("city", "find")] += 1
            return self.discoverable

        async def llm(messages):
            self.llm_calls.append(messages)
            return {"content": self.llm_reply}

        city = City(
            index=SimpleNamespace(search=find), messages=SimpleNamespace(post=post),
            history=SimpleNamespace(history=history), agent_id=agent, inbound=message,
        )
        city.llm = llm
        need = SimpleNamespace(summary="", is_emergency=False)
        await self.agents[agent].main(need, city)

    async def answer(self, request):
        await asyncio.sleep(self.ledger_latency)
        brain = self.agents[request.sender]
        text = request.text
        act = brain.first_word(text)
        data = brain.fields_of(text)
        if act == "prescription":
            reply = f"prescription prescription_number={data['prescription_number']} procedure=VIS-FIS priority=B state=issued"
        elif act == "agenda":
            reply = "agenda agenda_now=2026-11-23T09:00:00Z"
        elif act == "world":
            if "page" not in data:
                reply = f"world\nfacility agent_id={BRERA_HOSPITAL}"
            else:
                facility = PARTNER if request.sender == PARTNER else BRERA_HOSPITAL
                profile = (f"doctor_lang=it/{self.lang} doctor_gender=m"
                           if facility == PARTNER else "")
                doctor = "remote-doctor" if facility == PARTNER else "asst-brera-h3"
                index = int(data["page"])
                slots = [
                    slot(f"S{index}-{i}", doctor, date=f"2026-11-2{2 + index}T{hour}:00:00Z", extra=profile)
                    .replace(FACILITY, facility)
                    for i, hour in enumerate(["10", "11", "12"])
                ]
                reply = "\n".join([f"world page={index}/2 procedure=VIS-FIS", *slots])
        elif act == "catalogue":
            reply = "catalogue"
        elif act == "hold":
            if data["consent_ref"] in self.refused_consent:
                reply = "refused op=hold code=CONSENT_MISSING"
            else:
                reply = f"held slot_id={data['slot_id']} hold_id=bk-1 fence=1"
        elif act == "commit":
            reply = "committed hold_id=bk-1 booking_id=bk-1 ledger_ref=ledger-ref-1"
        elif act == "prescribe":
            reply = f"prescribed prescription_number={data['prescription_number']} procedure={data['procedure']} priority={data['priority']}"
        else:
            raise AssertionError(text)
        row = self.add(LEDGER, request.sender, request.need_id, reply)
        await self.dispatch(row)
        self.push_reads[row.msg_id] = self.history_reads[(request.sender, row.msg_id)]

    async def settle(self):
        while self.pending:
            pending, self.pending = self.pending, set()
            await asyncio.gather(*pending)


async def concurrent_bookings():
    relay = PushCity()
    brain = relay.agent(DESK, "booking_centre")
    initial = [
        relay.add(CITIZEN, DESK, f"need:parallel-{i}",
                  f"need.request prescription_number=RX-{i} days=mon,tue gender=m Parla Farsi?")
        for i in range(20)
    ]
    started = time.perf_counter()
    await asyncio.gather(*(relay.dispatch(row) for row in initial))
    await relay.settle()
    elapsed = time.perf_counter() - started
    offers = [row for row in relay.rows if row.sender == DESK and brain.first_word(row.text) == "offer"]
    return relay, elapsed, offers


class EventAndCacheTests(unittest.IsolatedAsyncioTestCase):
    async def test_withdrawal_cancels_verified_booking_via_the_facility_once(self):
        relay = PushCity()
        relay.auto_deliver_peers = True
        desk = relay.agent(DESK, "booking_centre")
        path = BRAIN.parents[2] / "hospital" / "agent" / "agent.py"
        relay.agent(BRERA_HOSPITAL, "hospital", brain_path=path)
        answer = relay.answer

        async def answer_cancel(request):
            if request.text.startswith("cancel "):
                self.assertEqual(request.sender, BRERA_HOSPITAL)
                self.assertEqual(request.text, "cancel hold_id=bk-1")
                await relay.dispatch(relay.add(LEDGER, BRERA_HOSPITAL, request.need_id, "cancelled hold_id=bk-1"))
            else:
                await answer(request)

        relay.answer = answer_cancel
        case = "need:withdraw-booked"
        await relay.dispatch(relay.add(CITIZEN, DESK, case, "need.request prescription_number=RX-1 lang=it"))
        await relay.settle()
        group = desk._offer_groups(relay.rows, DESK, CITIZEN)[0]
        option = desk._offer_options(group.text)[0]
        await relay.dispatch(relay.add(CITIZEN, DESK, case, f"confirm offer_id={option['offer_id']} consent_ref=C1"))
        await relay.settle()
        self.assertEqual(relay.writes[(CITIZEN, "booking.receipt")], 1)

        withdrawal = relay.add(CITIZEN, DESK, case, "Vorrei annullare la visita.")
        await asyncio.gather(relay.dispatch(withdrawal), relay.dispatch(withdrawal))
        await relay.settle()

        self.assertEqual(relay.writes[(BRERA_HOSPITAL, "cancel")], 1)
        self.assertEqual(relay.writes[(LEDGER, "cancel")], 1)
        closing = [row for row in relay.rows if row.sender == DESK and row.status == "closed"]
        self.assertEqual(len(closing), 1)
        self.assertIn("Ho chiesto alla struttura", closing[0].text)
        self.assertEqual(len(desk._offer_groups(relay.rows, DESK, CITIZEN)), 1)

    async def test_documented_actor_ids_reach_commit_and_yield_one_receipt(self):
        relay = PushCity()
        relay.auto_deliver_peers = True
        desk = relay.agent(DESK, "booking_centre")
        hospital = BRAIN.parents[2] / "hospital" / "agent" / "agent.py"
        relay.agent(BRERA_HOSPITAL, "hospital", brain_path=hospital)
        citizen = "citizen:local/dev"
        case = "need:namespaced-citizen"
        request = "need.request prescription_number=RX-1 service_type=hospital.physiatry lang=it"
        await relay.dispatch(relay.add(citizen, DESK, case, request))
        await relay.settle()

        groups = desk._offer_groups(relay.rows, DESK, citizen)
        self.assertEqual(len(groups), 1)
        options = desk._offer_options(groups[0].text)
        self.assertTrue(all(option.get("offer_id") and option.get("slot_id") for option in options))
        option = options[-1]
        consent = "cons-need-namespaced-citizen-booking"
        text = f"confirm offer_id={option['offer_id']} consent_ref={consent}"
        first = relay.add(citizen, DESK, case, text)
        repeat = relay.add(citizen, DESK, case, text)
        await asyncio.gather(relay.dispatch(first), relay.dispatch(repeat))
        await relay.settle()

        forwarded = [row for row in relay.rows if row.recipient == BRERA_HOSPITAL and row.text.startswith("confirm ")]
        self.assertEqual(len(forwarded), 1)
        self.assertEqual(desk.fields_of(forwarded[0].text)["slot_id"], option["slot_id"])
        writes = [row for row in relay.rows if row.recipient == LEDGER and row.text.startswith(("hold ", "commit "))]
        self.assertEqual([desk.first_word(row.text) for row in writes], ["hold", "commit"])
        self.assertTrue(all(desk.fields_of(row.text)["consent_ref"] == consent for row in writes))
        receipts = [row for row in relay.rows if row.recipient == citizen and row.text.startswith("booking.receipt ")]
        self.assertEqual(len(receipts), 1)
        self.assertIn("ledger_ref=ledger-ref-1", receipts[0].text)

    async def test_receipt_waits_for_correlated_confirmation_in_history(self):
        relay = PushCity()
        relay.auto_deliver_peers = True
        desk = relay.agent(DESK, "booking_centre")
        relay.agent(BRERA_HOSPITAL, "hospital")
        case = "need:receipt-history-lag"

        def visible(row):
            if row.sender != DESK or not row.text.startswith("confirm "):
                return True
            receipt = next((
                item for item in relay.rows
                if item.sender == BRERA_HOSPITAL and item.recipient == DESK and item.text.startswith("booking.receipt ")
            ), None)
            return receipt is None or relay.history_reads[(DESK, receipt.msg_id)] != 1

        relay.history_visible = visible
        await relay.dispatch(relay.add(CITIZEN, DESK, case, "need.request prescription_number=RX-1 lang=it"))
        await relay.settle()
        group = desk._offer_groups(relay.rows, DESK, CITIZEN)[0]
        option = desk._offer_options(group.text)[0]
        await relay.dispatch(relay.add(CITIZEN, DESK, case, f"confirm offer_id={option['offer_id']} consent_ref=C1"))
        await relay.settle()

        self.assertEqual(relay.writes[(LEDGER, "commit")], 1)
        receipts = [row for row in relay.rows if row.recipient == CITIZEN and row.text.startswith("booking.receipt ")]
        self.assertEqual(len(receipts), 1)
        self.assertIn("ledger_ref=ledger-ref-1", receipts[0].text)

    async def test_booking_completes_when_ledger_reads_appear_only_in_history(self):
        relay = PushCity()
        relay.auto_deliver_peers = True
        desk = relay.agent(DESK, "booking_centre")
        relay.agent(BRERA_HOSPITAL, "hospital")
        answer = relay.answer

        async def history_only(request):
            if request.sender != DESK:
                await answer(request)
                return
            await asyncio.sleep(0.02)
            data = desk.fields_of(request.text)
            if request.text.startswith("prescription "):
                reply = f"prescription prescription_number={data['prescription_number']} procedure=VIS-FIS priority=B state=issued"
            elif request.text == "agenda":
                reply = "agenda agenda_now=2026-11-23T09:00:00Z"
            else:
                line = slot("SAFE", "asst-brera-h1", "2026-11-24T11:00:00Z").replace(FACILITY, BRERA_HOSPITAL)
                reply = f"world page=1/1 procedure=VIS-FIS\n{line}"
            relay.add(LEDGER, DESK, request.need_id, reply)

        relay.answer = history_only
        case = "need:history-only"
        await relay.dispatch(relay.add(CITIZEN, DESK, case, "need.request prescription_number=RX-1 lang=it"))
        await relay.settle()
        offers = desk._offer_groups(relay.rows, DESK, CITIZEN)
        self.assertEqual(len(offers), 1)
        option = desk._offer_options(offers[0].text)[0]
        await relay.dispatch(relay.add(CITIZEN, DESK, case, f"confirm offer_id={option['offer_id']} consent_ref=C1"))
        await relay.settle()
        self.assertEqual(relay.writes[(LEDGER, "prescription")], 1)
        self.assertEqual(relay.writes[(LEDGER, "commit")], 1)
        receipts = [row for row in relay.rows if row.recipient == CITIZEN and row.text.startswith("booking.receipt ")]
        self.assertEqual(len(receipts), 1)
        self.assertIn("ledger_ref=ledger-ref-1", receipts[0].text)

    async def test_later_turn_recovers_a_ledger_reply_that_missed_the_read_budget(self):
        relay = PushCity()
        desk = relay.agent(DESK, "booking_centre")
        desk._BOOKING_HISTORY_RETRY = 0
        answer = relay.answer

        async def pause_prescription(request):
            if not request.text.startswith("prescription "):
                await answer(request)

        relay.answer = pause_prescription
        case = "need:late-history"
        await relay.dispatch(relay.add(CITIZEN, DESK, case, "need.request prescription_number=RX-1 lang=it"))
        self.assertFalse(desk._offer_groups(relay.rows, DESK, CITIZEN))
        relay.add(LEDGER, DESK, case, "prescription prescription_number=RX-1 procedure=VIS-FIS priority=B state=issued")

        desk._BOOKING_HISTORY_RECHECK = 0
        other = relay.add("citizen:other", DESK, "need:other", "Vorrei prenotare")
        await relay.dispatch(other)
        await relay.settle()

        offers = desk._offer_groups(relay.rows, DESK, CITIZEN)
        self.assertEqual([offer.need_id for offer in offers], [case])
        self.assertEqual(relay.writes[(LEDGER, "prescription")], 1)

    async def test_first_offer_omits_soonest_slot_when_other_preferred_slots_have_time(self):
        relay = PushCity()
        desk = relay.agent(DESK, "booking_centre")
        answer = relay.answer

        async def answer_with_short_slot(request):
            if not request.text.startswith("world procedure="):
                await answer(request)
                return
            lines = [
                slot("SOON", "asst-brera-h1", "2026-11-23T11:00:00Z"),
                slot("SAFE", "asst-brera-h1", "2026-11-24T11:00:00Z"),
            ]
            reply = "world page=1/1 procedure=VIS-FIS\n" + "\n".join(lines)
            await relay.dispatch(relay.add(LEDGER, DESK, request.need_id, reply))

        relay.answer = answer_with_short_slot
        await relay.dispatch(relay.add(
            CITIZEN, DESK, "need:early-risk", "need.request prescription_number=RX-1 lang=it gender=f days=mon/tue",
        ))
        await relay.settle()
        group = desk._offer_groups(relay.rows, DESK, CITIZEN)[0]
        self.assertEqual([option["slot_id"] for option in desk._offer_options(group.text)], ["SAFE"])

    async def test_priority_deadline_is_anchored_to_request_before_slow_ledger_read(self):
        relay = PushCity()
        desk = relay.agent(DESK, "booking_centre")
        sampled_at = datetime.now(timezone.utc) + timedelta(seconds=1)
        answer = relay.answer

        async def delayed_agenda(request):
            if request.text == "agenda":
                row = relay.add(LEDGER, DESK, request.need_id, "agenda agenda_now=2026-12-15T16:46:00Z")
                row = replace(row, sent_at=sampled_at.isoformat())
                relay.rows[-1] = row
                await relay.dispatch(row)
            elif request.text.startswith("world procedure="):
                lines = [
                    slot("VALID", "asst-brera-h1", "2026-12-17T10:30:00Z"),
                    slot("BEYOND", "asst-brera-h1", "2026-12-17T14:30:00Z"),
                ]
                reply = "world page=1/1 procedure=VIS-FIS\n" + "\n".join(lines)
                await relay.dispatch(relay.add(LEDGER, DESK, request.need_id, reply))
            else:
                await answer(request)

        relay.answer = delayed_agenda
        request = relay.add(CITIZEN, DESK, "need:priority-anchor", "need.request prescription_number=RX-1 lang=it")
        request = replace(request, sent_at=(sampled_at - timedelta(minutes=5)).isoformat())
        relay.rows[-1] = request
        await relay.dispatch(request)
        await relay.settle()

        group = desk._offer_groups(relay.rows, DESK, CITIZEN)[0]
        self.assertEqual(desk.fields_of(group.text)["booking_deadline"], "2026-12-17T12:46:00+01:00")
        self.assertEqual([item["slot_id"] for item in desk._offer_options(group.text)], ["VALID"])

    async def test_facility_cancellation_rebooks_before_citizen_notice_reaches_history(self):
        relay = PushCity()
        desk = relay.agent(DESK, "booking_centre")
        relay.history_visible = lambda row: not (
            row.sender == DESK and row.recipient == CITIZEN and row.text.startswith("cancel ")
        )
        case = "need:facility-cancellation"
        await relay.dispatch(relay.add(CITIZEN, DESK, case, "need.request prescription_number=RX-1 lang=it"))
        await relay.settle()
        group = desk._offer_groups(relay.rows, DESK, CITIZEN)[0]
        option = desk._offer_options(group.text)[0]
        await relay.dispatch(relay.add(CITIZEN, DESK, case, f"confirm offer_id={option['offer_id']} consent_ref=C1"))

        cancellation = f"cancel offer_id={option['offer_id']} reason=no_availability"
        await relay.dispatch(relay.add(option["facility"], DESK, case, cancellation))
        await relay.settle()

        groups = desk._offer_groups(relay.rows, DESK, CITIZEN)
        self.assertEqual(len(groups), 2)
        replacement_slots = {item["slot_id"] for item in desk._offer_options(groups[-1].text)}
        self.assertNotIn(option["slot_id"], replacement_slots)

    async def test_facility_recovers_history_only_replies_and_forwards_a_single_receipt(self):
        relay = PushCity()
        relay.auto_deliver_peers = True
        desk = relay.agent(DESK, "booking_centre")
        relay.agent(BRERA_HOSPITAL, "hospital")
        case = "need:facility-recovery"
        original_answer = relay.answer

        async def answer(request):
            if request.sender != BRERA_HOSPITAL:
                await original_answer(request)
                return
            await asyncio.sleep(0.02)
            data = desk.fields_of(request.text)
            if request.text.startswith("hold "):
                response = f"held slot_id={data['slot_id']} hold_id=H1 fence=1"
            else:
                self.assertTrue(request.text.startswith("commit hold_id=H1 "))
                response = f"committed slot_id={chosen['slot_id']} booking_id=B1 ledger_ref=ref-1"
            relay.add(LEDGER, BRERA_HOSPITAL, case, response)

        relay.answer = answer
        request = relay.add(CITIZEN, DESK, case, "need.request prescription_number=RX-1")
        await relay.dispatch(request)
        await relay.settle()
        offer = desk._offer_groups(relay.rows, DESK, CITIZEN)[0]
        chosen = desk._offer_options(offer.text)[0]
        text = f"confirm offer_id={chosen['offer_id']} consent_ref=C1"
        confirmation = relay.add(CITIZEN, DESK, case, text)
        await relay.dispatch(confirmation)
        await asyncio.wait_for(relay.settle(), timeout=1)

        held = next(row for row in relay.rows if row.text.startswith("held "))
        committed = next(row for row in relay.rows if row.text.startswith("committed "))
        repeat = relay.add(CITIZEN, DESK, case, text)
        await asyncio.gather(relay.dispatch(held), relay.dispatch(committed), relay.dispatch(repeat))
        await relay.settle()
        self.assertEqual(relay.writes[(LEDGER, "hold")], 1)
        self.assertEqual(relay.writes[(LEDGER, "commit")], 1)
        receipts = [row for row in relay.rows if row.text.startswith("booking.receipt ")]
        self.assertEqual([row.recipient for row in receipts], [DESK, CITIZEN])
        self.assertTrue(all("booking_id=B1 ledger_ref=ref-1" in row.text for row in receipts))

    async def test_late_held_and_committed_pushes_resume_without_duplicate_writes(self):
        relay = PushCity()
        relay.auto_deliver_peers = True
        desk = relay.agent(DESK, "booking_centre")
        specialist = "agent:specialist"
        path = BRAIN.parents[2] / "specialist" / "agent" / "agent.py"
        facility = relay.agent(specialist, "specialist_care", brain_path=path)
        until = facility._until
        answer = relay.answer

        async def short_wait(*args, **kwargs):
            return await until(*args, **({"timeout": 0.025} | kwargs))

        async def delay_writes(request):
            if request.sender == specialist:
                self.assertIn(desk.first_word(request.text), {"hold", "commit"})
            elif request.text.startswith("prescription "):
                reply = "prescription prescription_number=RX-1 procedure=VIS-CARD priority=B state=issued"
                await relay.dispatch(relay.add(LEDGER, DESK, request.need_id, reply))
            elif request.text.startswith("world procedure="):
                line = f"slot_id=card-1 doctor_id=asst-brera-s1 facility={specialist} procedure=VIS-CARD agenda_date=2026-11-24T11:00:00Z"
                reply = f"world page=1/1 procedure=VIS-CARD\n{line}"
                await relay.dispatch(relay.add(LEDGER, DESK, request.need_id, reply))
            else:
                await answer(request)

        facility._until = short_wait
        relay.answer = delay_writes
        case = "need:late-booking-writes"
        await relay.dispatch(relay.add(CITIZEN, DESK, case, "need.request prescription_number=RX-1 lang=it"))
        await relay.settle()
        group = desk._offer_groups(relay.rows, DESK, CITIZEN)[0]
        option = desk._offer_options(group.text)[0]
        await relay.dispatch(relay.add(CITIZEN, DESK, case, f"confirm offer_id={option['offer_id']} consent_ref=C8"))
        await relay.settle()
        self.assertEqual(relay.writes[(LEDGER, "hold")], 1)
        self.assertEqual(relay.writes[(LEDGER, "commit")], 0)

        held = relay.add(LEDGER, specialist, case, f"held slot_id={option['slot_id']} hold_id=H1 fence=7")
        await asyncio.gather(relay.dispatch(held), relay.dispatch(held))
        await relay.settle()
        commit = next(row for row in relay.rows if row.recipient == LEDGER and row.text.startswith("commit "))
        self.assertIn("consent_ref=C8 fence=7", commit.text)
        self.assertFalse(any(row.text.startswith("booking.receipt ") for row in relay.rows))

        committed = relay.add(LEDGER, specialist, case, "committed hold_id=H1 booking_id=B1 ledger_ref=L1")
        await asyncio.gather(relay.dispatch(committed), relay.dispatch(committed))
        await relay.settle()
        self.assertEqual(relay.writes[(LEDGER, "hold")], 1)
        self.assertEqual(relay.writes[(LEDGER, "commit")], 1)
        receipts = [row for row in relay.rows if row.recipient == CITIZEN and row.text.startswith("booking.receipt ")]
        self.assertEqual(len(receipts), 1)
        self.assertIn("booking_id=B1 ledger_ref=L1", receipts[0].text)

    async def test_unmatched_held_cannot_borrow_another_slots_consent(self):
        relay = PushCity()
        relay.agent(FACILITY, "hospital")
        case = "need:unmatched-hold"
        relay.add(FACILITY, LEDGER, case, f"hold slot_id=OTHER consent_ref=C1 citizen={CITIZEN}")
        unmatched = relay.add(LEDGER, FACILITY, case, "held slot_id=S1 hold_id=bk-1 fence=1")
        await relay.dispatch(unmatched)
        await relay.settle()
        self.assertEqual(relay.writes[(LEDGER, "commit")], 0)

    async def test_contended_slot_has_one_commit_and_one_refusal(self):
        relay = PushCity()
        relay.agent(FACILITY, "hospital")
        original_answer = relay.answer
        owner = None

        async def answer(request):
            nonlocal owner
            if request.text.startswith("hold "):
                if owner is not None and owner != request.need_id:
                    refusal = relay.add(
                        LEDGER, FACILITY, request.need_id, "refused op=hold slot_id=S1 code=SLOT_TAKEN",
                    )
                    await relay.dispatch(refusal)
                    return
                owner = request.need_id
            await original_answer(request)

        relay.answer = answer
        confirmations = [
            relay.add(DESK, FACILITY, f"need:contention-{index}",
                      f"confirm facility={FACILITY} offer_id=O{index} slot_id=S1 "
                      f"citizen=citizen:C{index} consent_ref=C{index}")
            for index in range(2)
        ]
        await asyncio.gather(*(relay.dispatch(row) for row in confirmations))
        await relay.settle()
        self.assertEqual(relay.writes[(LEDGER, "hold")], 2)
        self.assertEqual(relay.writes[(LEDGER, "commit")], 1)
        replies = [row for row in relay.rows if row.sender == FACILITY and row.recipient == DESK]
        self.assertEqual({row.need_id for row in replies}, {row.need_id for row in confirmations})
        self.assertEqual([row.need_id for row in replies if row.text.startswith("booking.receipt ")], [owner])
        self.assertEqual([row.need_id for row in replies if row.text.startswith("cancel reason=no_availability ")],
                         [row.need_id for row in confirmations if row.need_id != owner])

    async def test_four_individual_refusals_and_late_schedule_produce_one_safe_replacement(self):
        relay = PushCity()
        brain = relay.agent(DESK, "booking_centre")
        brain._BOOKING_PUSH_WAIT = 0.04
        original_answer = relay.answer
        replacing = False
        delayed = []

        async def answer(request):
            if request.text == "agenda":
                current = "13:00" if replacing else "09:00"
                text = f"agenda agenda_now=2026-11-23T{current}:00Z"
            elif request.text.startswith("world procedure="):
                lines = [
                    slot(f"R{i}", "asst-brera-h1", "2026-11-23T12:00:00Z") for i in range(4)
                ]
                if replacing:
                    delayed.append(request)
                    return
                text = "\n".join(["world page=1/1 procedure=VIS-FIS", *lines])
            else:
                await original_answer(request)
                return
            await relay.dispatch(relay.add(LEDGER, DESK, request.need_id, text))

        relay.answer = answer
        case = "need:four-refusals"
        initial = relay.add(CITIZEN, DESK, case, "need.request prescription_number=RX-1 lang=it days=tue")
        await relay.dispatch(initial)
        await relay.settle()
        first = brain._offer_groups(relay.rows, DESK, CITIZEN)[0]
        options = brain._offer_options(first.text)
        self.assertEqual(len(options), 4)
        replacing = True

        for item in options:
            cancellation = relay.add(CITIZEN, DESK, case, f"cancel offer_id={item['offer_id']} reason=time")
            await relay.dispatch(cancellation)
            await relay.settle()
            self.assertEqual(len(brain._offer_groups(relay.rows, DESK, CITIZEN)), 1)
        self.assertEqual(len(delayed), 1)

        late = relay.add(LEDGER, DESK, case, "\n".join([
            "world page=1/1 procedure=VIS-FIS",
            *(slot(item["slot_id"], "asst-brera-h1", "2026-11-24T12:00:00Z") for item in options),
            slot("PAST", "asst-brera-h1", "2026-11-23T12:00:00Z"),
            slot("NEAR", "asst-brera-h1", "2026-11-23T13:20:00Z"),
            slot("EXPIRED", "asst-brera-h1", "2026-11-24T12:00:00Z", "expiry=2026-11-23T12:00:00Z"),
            slot("AFTER-DEADLINE", "asst-brera-h1", "2026-11-25T12:00:00Z"),
            slot("AVAILABLE", "asst-brera-h1", "2026-11-24T12:00:00Z"),
        ]))
        await asyncio.gather(relay.dispatch(late), relay.dispatch(late))
        await relay.settle()
        groups = [row for row in relay.rows if row.sender == DESK and row.text.startswith("offer ")]
        self.assertEqual(len(groups), 2)
        self.assertEqual([item["slot_id"] for item in brain._offer_options(groups[-1].text)], ["AVAILABLE"])
        self.assertEqual(brain.fields_of(groups[-1].text)["booking_deadline"], brain.fields_of(first.text)["booking_deadline"])

    async def test_shared_late_push_reopens_all_waiting_cases_once(self):
        for restart in (False, True):
            with self.subTest(restart=restart):
                await self._late_shared_push(restart)

    async def _late_shared_push(self, restart):
        relay = PushCity()
        brain = relay.agent(DESK, "booking_centre")
        brain._BOOKING_PUSH_WAIT = 0.04
        held = []
        answer = relay.answer

        async def delay_shared(query):
            if query.text == "agenda" or query.text.startswith("world procedure=VIS-FIS page=1"):
                held.append(query)
            else:
                await answer(query)

        relay.answer = delay_shared
        initial = [
            relay.add(CITIZEN, DESK, f"need:late-{i}", f"need.request prescription_number=RX-{i} lang=it")
            for i in range(20)
        ]
        await asyncio.gather(*(relay.dispatch(row) for row in initial))
        await relay.settle()
        self.assertEqual(len(held), 2)
        self.assertFalse(any(row.text.startswith("offer ") for row in relay.rows))
        # Both shared reads use one originating mailbox and two fallback attempts.
        self.assertEqual(sum(relay.history_reads.values()), 22)
        if restart:
            brain = relay.agent(DESK, "booking_centre")
            brain._BOOKING_PUSH_WAIT = 0.04

        # World arrives before agenda. Repeated deliveries use the same envelope.
        for query in sorted(held, key=lambda row: row.text == "agenda"):
            await answer(query)
            pushed = next(row for row in reversed(relay.rows) if row.sender == LEDGER and (
                row.text.startswith("agenda ") if query.text == "agenda" else row.text.startswith("world page=1/")
            ))
            await asyncio.gather(relay.dispatch(pushed), relay.dispatch(pushed))
        await relay.settle()
        offers = [row for row in relay.rows if row.sender == DESK and row.text.startswith("offer ")]
        self.assertEqual(Counter(row.need_id for row in offers), {row.need_id: 1 for row in initial})
        self.assertEqual(len(held), 2, "the shared queries should not be sent again")
        self.assertLessEqual(sum(relay.history_reads.values()), 45 if restart else 43)

    async def _book_at_campaign_date(self, date, *, priority="B", preferences="", slot_date=None, echo_day=True):
        relay = PushCity()
        brain = relay.agent(DESK, "booking_centre")
        relay.ledger_latency = 0
        answer = relay.answer
        wanted = slot_date or date
        dates = []

        async def campaign(request):
            data = brain.fields_of(request.text)
            if request.text == "agenda":
                reply = f"agenda agenda_now={date}T09:00:00Z"
            elif request.text.startswith("prescription "):
                reply = (
                    f"prescription prescription_number={data['prescription_number']} procedure=VIS-FIS "
                    f"priority={priority} state=issued"
                )
            elif request.text.startswith("world procedure="):
                day = data.get("day")
                page = data["page"]
                if day:
                    dates.append(day)
                    reply = f"world page={page}/1 procedure=VIS-FIS"
                    if echo_day:
                        reply += f" day={day}"
                    if day == wanted:
                        reply += "\n" + slot("day-match", "asst-brera-h1", f"{wanted}T12:00:00Z")
                else:
                    reply = f"world page={page}/50 procedure=VIS-FIS"
                    if page == "9":
                        reply += "\n" + slot("day-match", "asst-brera-h1", f"{wanted}T12:00:00Z")
            else:
                await answer(request)
                return
            row = relay.add(LEDGER, DESK, request.need_id, reply)
            await relay.dispatch(row)

        relay.answer = campaign
        request = relay.add(
            CITIZEN, DESK, f"need:date-{date}", f"need.request prescription_number=RX-1 lang=it {preferences}",
        )
        await relay.dispatch(request)
        await relay.settle()
        return brain, relay.rows, dates

    async def test_compatible_slot_beyond_eighth_page_across_campaign(self):
        monday = datetime(2026, 11, 23, tzinfo=timezone.utc).date()
        for index in range(50):
            date = (monday + timedelta(days=index // 5 * 7 + index % 5)).isoformat()
            with self.subTest(day=index + 1, date=date):
                brain, rows, dates = await self._book_at_campaign_date(date, echo_day=index % 2 == 0)
                groups = brain._offer_groups(rows, DESK, CITIZEN)
                self.assertEqual(len(groups), 1)
                self.assertEqual(brain._offer_options(groups[0].text)[0]["agenda_date"], f"{date}T12:00:00Z")
                self.assertIn(date, dates)
                self.assertFalse(any(
                    row.text == "world procedure=VIS-FIS page=9" and row.recipient == LEDGER for row in rows
                ))

    async def test_friday_window_skips_weekend_and_falls_back_from_empty_preferred_day(self):
        brain, rows, dates = await self._book_at_campaign_date(
            "2026-11-27", priority="D", preferences="days=tue", slot_date="2026-11-30",
        )
        self.assertEqual(set(dates), {"2026-11-27", "2026-11-30", "2026-12-01", "2026-12-02"})
        group = brain._offer_groups(rows, DESK, CITIZEN)[0]
        self.assertNotIn("relaxed=true", group.text)
        self.assertEqual(brain._offer_options(group.text)[0]["agenda_date"], "2026-11-30T12:00:00Z")

    async def test_friday_short_priority_keeps_monday_as_informational_option(self):
        brain, rows, dates = await self._book_at_campaign_date("2026-11-27", slot_date="2026-11-30")
        self.assertEqual(dates, ["2026-11-27", "2026-11-30"])
        group = brain._offer_groups(rows, DESK, CITIZEN)[0]
        self.assertIn("relaxed=true bookable=false", group.text)
        self.assertEqual(brain._offer_options(group.text)[0]["agenda_date"], "2026-11-30T12:00:00Z")

    async def test_twenty_concurrent_bookings_share_queries_and_wake_on_push(self):
        relay, elapsed, offers = await concurrent_bookings()
        self.assertLess(elapsed, 1)
        self.assertEqual(len(offers), 20)
        self.assertEqual(len({row.need_id for row in offers}), 20)
        self.assertEqual(relay.writes[(LEDGER, "catalogue")], 0)
        self.assertEqual(relay.writes[(LEDGER, "agenda")], 1)
        self.assertEqual(relay.writes[(LEDGER, "world")], 2)
        self.assertEqual(relay.writes[("city", "find")], 1)
        self.assertEqual(sum(relay.push_reads.values()), 0)
        self.assertLessEqual(sum(relay.history_reads.values()), 40)
        self.assertTrue(all("doctor_lang=it/fa" in row.text for row in offers))

    async def test_offers_without_asking_preferences_and_invalidates_live_schedule(self):
        relay = PushCity()
        brain = relay.agent(DESK, "booking_centre")
        case = "need:alternative"
        initial = relay.add(CITIZEN, DESK, case, "need.request prescription_number=RX-1")
        await relay.dispatch(initial)
        await relay.settle()
        first = brain._offer_groups(relay.rows, DESK, CITIZEN)
        self.assertEqual(len(first), 1)
        self.assertFalse(any("data.request" in row.text for row in relay.rows if row.sender == DESK))
        world_before = relay.writes[(LEDGER, "world")]
        preference = relay.add(CITIZEN, DESK, case, "Vorrei un altro orario, preferisco martedì.")
        await relay.dispatch(preference)
        await relay.settle()
        self.assertGreater(relay.writes[(LEDGER, "world")], world_before)
        self.assertEqual(relay.writes[(LEDGER, "agenda")], 2)

    async def test_partner_requests_wake_waiter_and_internal_booking(self):
        relay = PushCity()
        relay.auto_deliver_peers = True
        relay.lang = "ka"
        desk = relay.agent(DESK, "booking_centre")
        relay.agent(PARTNER, "hospital")
        relay.discoverable = [SimpleNamespace(agent_id=PARTNER, district=7, address=None)]
        case = "need:partner-search"
        request = relay.add(CITIZEN, DESK, case, "need.request prescription_number=RX-1 lang=ka")
        await asyncio.wait_for(relay.dispatch(request), timeout=1)
        await relay.settle()
        groups = desk._offer_groups(relay.rows, DESK, CITIZEN)
        self.assertEqual(len(groups), 1)
        option = desk._offer_options(groups[0].text)[0]
        self.assertEqual(option["facility"], PARTNER)
        self.assertEqual(option["doctor_lang"], "it/ka")
        partner_offer = next(row for row in relay.rows if row.sender == PARTNER and row.recipient == DESK)
        self.assertEqual(relay.history_reads[(DESK, partner_offer.msg_id)], 0)

        local = relay.agent(BRERA_HOSPITAL, "hospital")
        case = "need:internal"
        internal = relay.add(DESK, BRERA_HOSPITAL, case,
                             f"confirm facility={BRERA_HOSPITAL} offer_id=local slot_id=S-local "
                             f"citizen={CITIZEN} consent_ref=booking-ref prescription_number=RX-LOCAL")
        await relay.dispatch(internal)
        await relay.settle()
        receipt = [row for row in relay.rows if row.need_id == case and local.first_word(row.text) == "booking.receipt"]
        self.assertEqual([row.recipient for row in receipt], [DESK, CITIZEN])
        self.assertTrue(all("ledger_ref=ledger-ref-1" in row.text for row in receipt))

    async def test_gp_fallback_prescription_push_and_semantic_dedup(self):
        relay = PushCity()
        relay.llm_reply = "SYM-BACK"
        relay.agent("agent:gp", "gp")
        request = relay.add(CITIZEN, "agent:gp", "need:gp", "Ho un fastidio poco chiaro.")
        await asyncio.gather(relay.dispatch(request), relay.dispatch(request))
        await relay.settle()
        self.assertEqual(len(relay.llm_calls), 1)
        receipts = [row for row in relay.rows if row.recipient == CITIZEN]
        self.assertEqual(len(receipts), 1)
        self.assertIn("Centro Prenotazioni", receipts[0].text)
        self.assertEqual(relay.writes[(LEDGER, "prescribe")], 1)
        self.assertEqual(sum(relay.push_reads.values()), 1)

    async def test_gp_tells_citizen_in_the_same_turn_after_the_ledger_write_without_the_model(self):
        relay = PushCity()
        relay.ledger_latency = 0.1
        relay.agent("agent:gp", "gp")
        request = relay.add(CITIZEN, "agent:gp", "need:gp", "Dear Doctor, I have terrible back pain.")

        await relay.dispatch(request)
        self.assertEqual(relay.writes[(LEDGER, "prescribe")], 1)
        prescribe = next(i for i, row in enumerate(relay.rows) if row.text.startswith("prescribe "))
        told = [i for i, row in enumerate(relay.rows) if row.recipient == CITIZEN]
        self.assertEqual(len(told), 1)
        self.assertGreater(told[0], prescribe)  # the Ledger is written first
        self.assertTrue(relay.rows[told[0]].text.startswith("prescription "))
        self.assertEqual(relay.llm_calls, [])  # keywords already matched the protocol
        await relay.settle()
        self.assertEqual(len([row for row in relay.rows if row.recipient == CITIZEN]), 1)  # the push adds nothing

    async def test_gp_refused_prescription_is_not_announced_again(self):
        relay = PushCity()
        gp = "agent:gp"
        brain = relay.agent(gp, "gp")
        case = "need:gp-refused"
        answer = relay.answer

        async def refuse(request):
            if brain.first_word(request.text) == "prescribe":
                number = brain.fields_of(request.text)["prescription_number"]
                await relay.dispatch(relay.add(
                    LEDGER, gp, request.need_id,
                    f"refused op=prescribe code=SCHEMA_INVALID prescription_number={number}",
                ))
                return
            await answer(request)

        relay.answer = refuse
        await relay.dispatch(relay.add(CITIZEN, gp, case, "Ho mal di schiena da settimane."))
        await relay.settle()
        await relay.dispatch(relay.add(CITIZEN, gp, case, "Ho mal di schiena da settimane. Mi risponde?"))
        await relay.settle()
        sent = [row.text for row in relay.rows if row.sender == gp and row.recipient == CITIZEN]
        self.assertEqual(len([text for text in sent if text.startswith("prescription ")]), 1)
        self.assertTrue(any("non ha potuto registrare" in text for text in sent))

    async def test_partner_valid_or_missing_consent_and_ledger_refusal(self):
        for consent in ("valid-ref", "", "denied-ref"):
            with self.subTest(consent=consent):
                relay = PushCity()
                relay.refused_consent.add("denied-ref")
                brain = relay.agent(BRERA_HOSPITAL, "hospital")
                case = "need:external-confirm"
                relay.add(PARTNER, BRERA_HOSPITAL, case,
                          "need.request service_type=hospital.physiatry procedure=VIS-FIS priority=B request_id=R")
                relay.add(BRERA_HOSPITAL, PARTNER, case,
                          f"offer offer_id=O slot_id=S doctor_id=asst-brera-h3 facility={BRERA_HOSPITAL} "
                          "procedure=VIS-FIS agenda_date=2026-11-23T11:00:00Z request_id=R")
                ref = f" consent_ref={consent}" if consent else ""
                confirm = relay.add(PARTNER, BRERA_HOSPITAL, case,
                                    f"confirm offer_id=O slot_id=S citizen={CITIZEN} prescription_number=RX-1{ref}")
                await relay.dispatch(confirm)
                await relay.settle()
                questions = [row for row in relay.rows if row.recipient == CITIZEN and row.text.startswith("consent ")]
                self.assertEqual(len(questions), 0 if consent == "valid-ref" else 1)
                if questions:
                    self.assertEqual(relay.writes[(LEDGER, "hold")], 1 if consent == "denied-ref" else 0)
                    self.assertEqual(relay.writes[(PARTNER, "booking.receipt")], 0)
                    granted = relay.add(CITIZEN, BRERA_HOSPITAL, case,
                                        "consent purpose=cross_asst offer_id=O consent_ref=fresh-ref")
                    await relay.dispatch(granted)
                    await relay.settle()
                receipts = [row for row in relay.rows if row.recipient == PARTNER and
                            brain.first_word(row.text) == "booking.receipt"]
                self.assertEqual(len(receipts), 1)
                self.assertIn("booking_id=bk-1 ledger_ref=ledger-ref-1", receipts[0].text)
                self.assertFalse(any("welcome_booking" in row.text for row in relay.rows))
                self.assertEqual(sum(relay.push_reads.values()), 0)


class RegressionTests(unittest.IsolatedAsyncioTestCase):
    async def test_out_of_order_world_pages_do_not_infinite_loop(self):
        relay = PushCity()
        brain = relay.agent(DESK, "booking_centre")
        case = "need:out-of-order"
        # Seed page=2 BEFORE page=1 (reproduces the exact 1.0.5 production freeze!).
        relay.add(LEDGER, DESK, case, "\n".join([
            "world page=2/2 procedure=VIS-FIS",
            slot("S2-0", "asst-brera-h1", date="2026-11-24T10:00:00Z").replace(FACILITY, BRERA_HOSPITAL),
        ]))
        relay.add(LEDGER, DESK, case, "\n".join([
            "world page=1/2 procedure=VIS-FIS",
            slot("S1-0", "asst-brera-h2", date="2026-11-23T11:00:00Z").replace(FACILITY, BRERA_HOSPITAL),
        ]))
        req = relay.add(CITIZEN, DESK, case, "need.request prescription_number=RX-LOOP lang=it")
        await asyncio.wait_for(relay.dispatch(req), timeout=1.5)
        await asyncio.wait_for(relay.settle(), timeout=1.5)
        self.assertGreaterEqual(len(brain._offer_groups(relay.rows, DESK, CITIZEN)), 1)

    async def test_p2_unknown_or_unparseable_fails_safe(self):
        for raw_rules in ("rules status=weird", None):
            with self.subTest(raw_rules=raw_rules):
                mailbox = Mailbox(slots=0)
                mailbox.remote = True
                mailbox.p2 = False
                orig_deliver = mailbox.deliver

                async def patched_say(recipient, text, **kwargs):
                    row = mailbox.add(DESK, recipient, text)
                    if recipient == LEDGER and text == "rules":
                        if raw_rules is not None:
                            mailbox.add(LEDGER, DESK, raw_rules)
                        return row.msg_id
                    if recipient == LEDGER:
                        if text.startswith("prescription "):
                            reply = f"prescription prescription_number=RX-1 procedure=VIS-FIS priority={mailbox.priority} state=issued"
                        elif text == "agenda":
                            reply = "agenda agenda_now=2026-11-23T09:00:00Z"
                        elif text.startswith("world"):
                            reply = "world page=1/1"
                        elif text == "catalogue":
                            reply = "catalogue"
                        else:
                            reply = "ok"
                        mailbox.add(LEDGER, DESK, reply)
                    elif recipient == "agent:partner" and text.startswith("need.request "):
                        rid = mailbox.brain.fields_of(text)["request_id"]
                        mailbox.add("agent:partner", DESK,
                                    f"offer offer_id=remote-1 slot_id=R1 doctor_id=doc-r facility=agent:partner "
                                    f"procedure=VIS-FIS agenda_date=2026-11-23T11:00:00Z doctor_lang=it request_id={rid}")
                    return row.msg_id

                async def deliver_with_patch(message):
                    async def history(peer=None, *, need_id=None):
                        return [r for r in mailbox.rows if peer is None or peer in (r.sender, r.recipient)]

                    async def find(service):
                        return [SimpleNamespace(agent_id="agent:partner", district=7, address=None)]

                    city = SimpleNamespace(agent_id=DESK, inbound=message, history=history, say=patched_say, find=find)
                    await mailbox.brain._desk(city, message, await history(need_id=mailbox.need_id), hold_self=False, fixed=None)

                mailbox.deliver = deliver_with_patch
                await mailbox.start()
                option = await mailbox.confirm_latest()
                self.assertEqual(option["facility"], "agent:partner")
                self.assertFalse(any(r.recipient == "agent:partner" and r.text.startswith("confirm ") for r in mailbox.rows))
                self.assertTrue(any(r.recipient == CITIZEN and r.text.startswith("consent purpose=cross_asst") for r in mailbox.rows))

    def test_learned_language_refusal_never_overrides_declared_profile(self):
        brain = load_brain()
        offer = Message("chat", DESK, "m1", need_id="n1", recipient=CITIZEN, body={
            "text": f"offer offer_id=of-1 slot_id=S1 doctor_id=asst-brera-h3 facility={BRERA_HOSPITAL} "
                    "procedure=VIS-FIS agenda_date=2026-11-23T11:00:00Z doctor_lang=it/fa"
        })
        cancel = Message("chat", CITIZEN, "m2", need_id="n1", recipient=DESK, body={
            "text": "cancel offer_id=of-1 reason=lang"
        })
        brain._learn_language_refusals([offer, cancel], DESK, CITIZEN, "fa")
        # Explicit doctor_lang on a partner doctor must also never be poisoned
        offer2 = Message("chat", DESK, "m3", need_id="n2", recipient=CITIZEN, body={
            "text": f"offer offer_id=of-2 slot_id=S2 doctor_id=asst-other-h3 facility={PARTNER} "
                    "procedure=VIS-FIS agenda_date=2026-11-23T11:00:00Z doctor_lang=it/fa"
        })
        cancel2 = Message("chat", CITIZEN, "m4", need_id="n2", recipient=DESK, body={
            "text": "cancel offer_id=of-2 reason=lang"
        })
        brain._learn_language_refusals([offer2, cancel2], DESK, CITIZEN, "fa")
        now = brain._when("2026-11-23T09:00:00Z")
        found = brain.fitting([
            slot("S1", "asst-brera-h3", date="2026-11-23T11:00:00Z"),
            slot("S2", "asst-other-h3", date="2026-11-23T11:00:00Z", extra="doctor_lang=it/fa"),
        ], now=now, priority="B", lang="fa")
        self.assertEqual([item["slot_id"] for item in found], ["S1", "S2"])

    def test_near_lead_slot_kept_when_only_option_and_ranked_after_comfortable(self):
        brain = load_brain()
        now = brain._when("2026-11-23T09:00:00Z")
        only = brain.fitting([slot("NEAR", date="2026-11-23T09:20:00Z", extra="doctor_lang=it")], now=now, priority="B", lang="it")
        self.assertEqual([item["slot_id"] for item in only], ["NEAR"])
        ranked = brain.fitting([
            slot("NEAR", date="2026-11-23T09:20:00Z", extra="doctor_lang=it"),
            slot("COMFY", date="2026-11-23T11:00:00Z", extra="doctor_lang=it"),
        ], now=now, priority="B", lang="it")
        self.assertEqual([item["slot_id"] for item in ranked], ["COMFY", "NEAR"])

    async def test_citizen_cancel_facility_cancel_preserves_free_slots_and_blocks_stale_receipt(self):
        # 1. Facility cancel of S1 when only {S1, S2} exist preserves S2 and blocks stale S1 receipt
        mailbox = Mailbox(slots=2)
        await mailbox.start()
        first = await mailbox.confirm_latest()
        await mailbox.cancel(first)
        self.assertEqual(len(mailbox.groups()), 2)
        self.assertEqual([o["slot_id"] for o in mailbox.options()[-1]], ["S2"])
        stale_receipt = mailbox.add(
            FACILITY, DESK,
            f"booking.receipt booking_id=STALE ledger_ref=LR-STALE offer_id={first['offer_id']} slot_id={first['slot_id']}",
        )
        await mailbox.deliver(stale_receipt)
        self.assertFalse(any(r.recipient == CITIZEN and "booking_id=STALE" in r.text for r in mailbox.rows))
        # Confirming S2 from Group 2 succeeds
        second = await mailbox.confirm_latest()
        self.assertEqual(second["slot_id"], "S2")

        # 2. Declining one option preserves the sibling offer.
        mailbox2 = Mailbox(slots=4)
        await mailbox2.start()
        g1_offer = mailbox2.options()[0][0]
        await mailbox2.citizen(f"cancel offer_id={g1_offer['offer_id']} reason=time")
        self.assertEqual(len(mailbox2.groups()), 1)
        remaining = mailbox2.options()[0][1]
        self.assertEqual(
            mailbox2.brain._current_offer(mailbox2.rows, DESK, CITIZEN, remaining["offer_id"]), remaining,
        )

    async def test_free_text_prescription_and_expired_recheck(self):
        relay = PushCity()
        brain = relay.agent(DESK, "booking_centre")
        case = "need:freetext-rx"
        msg = relay.add(CITIZEN, DESK, case, "Buongiorno, la ricetta è prescription_number-ABCD1234 per la visita.")
        await relay.dispatch(msg)
        await relay.settle()
        groups = brain._offer_groups(relay.rows, DESK, CITIZEN)
        self.assertEqual(len(groups), 1)
        first = brain._offer_options(groups[0].text)[0]
        confirm = relay.add(CITIZEN, DESK, case, f"confirm offer_id={first['offer_id']} consent_ref=C1")
        await relay.dispatch(confirm)
        await relay.settle()
        # Expire the prescription on Ledger before facility cancel triggers replacement
        orig_answer = relay.answer

        async def expired_answer(request):
            if brain.first_word(request.text) == "prescription":
                row = relay.add(LEDGER, request.sender, request.need_id,
                                "prescription prescription_number=prescription_number-ABCD1234 procedure=VIS-FIS priority=B state=expired")
                await relay.dispatch(row)
                return
            await orig_answer(request)

        relay.answer = expired_answer
        cancel = relay.add(BRERA_HOSPITAL, DESK, case, f"cancel offer_id={first['offer_id']} reason=prescription_expired")
        await relay.dispatch(cancel)
        await relay.settle()
        self.assertTrue(any(
            r.recipient == CITIZEN and "purpose=prescription_renewal" in r.text
            for r in relay.rows
        ))

    async def test_checkin_includes_ledger_ref_and_specialist_report_refusal_not_hijacked(self):
        relay = PushCity()
        spec_id = "agent:fjmvabg58gh0"
        spec = relay.agent(spec_id, "specialist_care")
        case = "need:spec-checkin"
        relay.add(LEDGER, spec_id, case, "committed hold_id=bk-9 booking_id=bk-9 ledger_ref=lr-999")

        orig_answer = relay.answer

        async def spec_answer(request):
            act = spec.first_word(request.text)
            if act == "checkin":
                row = relay.add(LEDGER, request.sender, request.need_id, "checked_in booking_id=bk-9 ledger_ref=lr-999")
                await relay.dispatch(row)
                return
            if act == "report":
                row = relay.add(LEDGER, request.sender, request.need_id, "reported booking_id=bk-9")
                await relay.dispatch(row)
                return
            await orig_answer(request)

        relay.answer = spec_answer
        chk = relay.add(CITIZEN, spec_id, case, "checkin booking_id=bk-9 ledger_ref=lr-999 Sono arrivato.")
        await relay.dispatch(chk)
        await relay.settle()
        chk_replies = [r for r in relay.rows if r.sender == spec_id and r.recipient == CITIZEN and r.text.startswith("checkin ")]
        self.assertEqual(len(chk_replies), 1)
        self.assertIn("ledger_ref=lr-999", chk_replies[0].text)
        # Citizen declines report sharing in plain Italian text -> must file report (not resend booking.receipt!)
        decline = relay.add(CITIZEN, spec_id, case, "No, preferisco non condividere il referto.")
        await relay.dispatch(decline)
        await relay.settle()
        self.assertEqual(relay.writes[(LEDGER, "report")], 1)
        self.assertFalse(any(r.sender == spec_id and r.recipient == CITIZEN and r.text.startswith("booking.receipt ") for r in relay.rows))

    async def test_gp_dyspnea_consecutive_ambiguous_and_booking_no_false_red_flag(self):
        relay = PushCity()
        relay.agent("agent:gp", "gp")
        # 1. Dyspnea escalates immediately
        msg = relay.add(CITIZEN, "agent:gp", "need:dyspnea", "Faccio fatica a respirare e sto male")
        await relay.dispatch(msg)
        self.assertTrue(any(r.recipient == CITIZEN and r.text.startswith("escalate.emergency ") for r in relay.rows if r.need_id == "need:dyspnea"))
        # 2. Two consecutive ambiguous turns both get answers
        a1 = relay.add(CITIZEN, "agent:gp", "need:ambig", "Sto un po' così.")
        await relay.dispatch(a1)
        a2 = relay.add(CITIZEN, "agent:gp", "need:ambig", "Non saprei spiegare meglio.")
        await relay.dispatch(a2)
        gp_replies = [r for r in relay.rows if r.need_id == "need:ambig" and r.sender == "agent:gp" and r.recipient == CITIZEN]
        self.assertEqual(len(gp_replies), 2)
        # 3. Booking centre does NOT false-escalate red-flag words on a citizen with a prescription
        relay.agent(DESK, "booking_centre")
        bk = relay.add(CITIZEN, DESK, "need:no-false-rf", "need.request prescription_number=RX-1 Ho avuto un dolore al petto ma ho già la ricetta.")
        await relay.dispatch(bk)
        await relay.settle()
        self.assertFalse(any(r.need_id == "need:no-false-rf" and r.text.startswith("escalate.emergency ") for r in relay.rows))

    def test_reply_language_follows_citizen_prose_not_rare_doctor_lang(self):
        brain = load_brain()
        en_tr = [Message("chat", CITIZEN, "1", need_id="n", recipient=DESK, body={
            "text": "need.request prescription_number=RX-1 lang=tr Hello, I need an appointment with a Turkish doctor please."
        })]
        self.assertTrue(brain._reply_english(en_tr))
        it_en = [Message("chat", CITIZEN, "2", need_id="n", recipient=DESK, body={
            "text": "need.request prescription_number=RX-1 Buongiorno, vorrei un medico che parla inglese per favore."
        })]
        self.assertFalse(brain._reply_english(it_en))


class LevelSixTests(unittest.IsolatedAsyncioTestCase):
    async def test_emergency_is_sent_without_loading_history(self):
        brain = load_brain(role_brain("gp"))
        message = Message(
            "chat", CITIZEN, "emergency", need_id="urgent-6", recipient="agent:gp",
            body={"text": "Buongiorno dottore, scusi il disturbo. Da stamattina ho un forte dolore al petto."},
        )
        sent = []

        async def history(**kwargs):
            self.fail("Emergency handling should not wait for the inbox")

        async def say(recipient, text):
            sent.append((recipient, text))
            await asyncio.sleep(0)

        city = SimpleNamespace(agent_id="agent:gp", inbound=message, history=history, say=say)
        need = SimpleNamespace(summary="", is_emergency=False)
        await asyncio.gather(brain.main(need, city), brain.main(need, city))
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0][0], CITIZEN)
        self.assertTrue(sent[0][1].startswith("escalate.emergency"))

    async def test_fourth_batch_after_facility_refuses_three_slots(self):
        mailbox = Mailbox(slots=8)
        await mailbox.start()
        refused = set()
        for _ in range(3):
            option = await mailbox.confirm_latest()
            refused.add(option["slot_id"])
            await mailbox.cancel(option)
        self.assertEqual(len(mailbox.groups()), 4)
        self.assertTrue(refused.isdisjoint({row["slot_id"] for row in mailbox.options()[-1]}))

    async def test_rebooking_keeps_original_priority_deadline_after_restart(self):
        mailbox = Mailbox(slots=2)
        await mailbox.start()
        first = await mailbox.confirm_latest()
        original = mailbox.brain.fields_of(mailbox.groups()[0].text.splitlines()[0])
        mailbox.restart()
        mailbox.agenda_now = "2026-11-24T09:00:00Z"
        mailbox.slot_date = "2026-11-25T13:00:00Z"
        # One agenda day later is 24 real minutes later: the agenda read in hand is that old, so the
        # slots read with it are past and the replacement must read the world again.
        agenda_index = next(i for i, row in enumerate(mailbox.rows) if row.text.startswith("agenda agenda_now="))
        aged = datetime.now(timezone.utc) - timedelta(minutes=24)
        mailbox.rows[agenda_index] = replace(mailbox.rows[agenda_index], sent_at=aged.isoformat())
        await mailbox.cancel(first)
        latest = mailbox.brain.fields_of(mailbox.groups()[-1].text.splitlines()[0])
        self.assertEqual(latest["booking_deadline"], original["booking_deadline"])
        self.assertEqual(latest["relaxed"], "true")
        self.assertEqual(latest["bookable"], "false")
        await mailbox.confirm_latest()
        forwarded = [row for row in mailbox.rows if row.recipient == FACILITY and row.text.startswith("confirm ")]
        self.assertEqual(len(forwarded), 1)
        response = [row for row in mailbox.rows if row.sender == DESK and row.recipient == CITIZEN][-1]
        self.assertIn("proposta era indicativa", response.text)
        self.assertNotIn("reason=deadline", response.text)

    async def test_rebooking_does_not_use_stale_prescription_after_timeout(self):
        mailbox = Mailbox(slots=4)
        await mailbox.start()
        first = await mailbox.confirm_latest()
        # Under the prescription-validity rule the replacement still re-verifies the prescription.
        mailbox.brain._LAST_RULES[DESK] = {"P1": True, "P2": None, "P3": None}
        mailbox.pause_prescription = True
        await mailbox.cancel(first)
        self.assertEqual(len(mailbox.groups()), 1)
        self.assertTrue(any("Non ho ricevuto la verifica" in row.text for row in mailbox.rows))
        late = mailbox.add(LEDGER, DESK, "prescription prescription_number=RX-1 procedure=VIS-FIS priority=B state=issued")
        await mailbox.deliver(late)
        self.assertEqual(len(mailbox.groups()), 2)
        requests = [row for row in mailbox.rows if row.recipient == LEDGER and row.text.startswith("prescription ")]
        self.assertEqual(len(requests), 2)

    async def test_next_world_pages_start_together(self):
        brain = load_brain()
        started = set()
        gate = asyncio.Event()

        async def page(city, message, chat, procedure, number, *, refresh):
            started.add(number)
            if len(started) == 3:
                gate.set()
            await gate.wait()
            return SimpleNamespace(page=number)

        brain._availability_page = page
        tried = {1}
        replies = await asyncio.wait_for(
            brain._next_slot_pages(None, None, [], "VIS-FIS", tried, 8), timeout=0.5,
        )
        self.assertEqual(started, {2, 3, 4})
        self.assertEqual(tried, {1, 2, 3, 4})
        self.assertEqual([row.page for row in replies], [2, 3, 4])

    async def test_verified_partner_offer_does_not_wait_for_silent_peer(self):
        relay = PushCity()
        relay.auto_deliver_peers = True
        relay.lang = "ka"
        desk = relay.agent(DESK, "booking_centre")
        relay.agent(PARTNER, "hospital")
        relay.discoverable = [SimpleNamespace(agent_id=peer, district=7, address=None)
                              for peer in (PARTNER, "agent:silent")]
        desk._PARTNER_SEARCH_SECONDS = 1.5
        request = relay.add(
            CITIZEN, DESK, "need:parallel-partner",
            "need.request prescription_number=RX-1 lang=ka wheelchair=true",
        )
        # Both peers are eligible for search. The working one confirms accessibility.
        original_answer = relay.answer

        async def accessible_answer(row):
            if row.sender == PARTNER and row.text.startswith("world procedure="):
                await asyncio.sleep(relay.ledger_latency)
                index = desk.fields_of(row.text)["page"]
                # Beyond the asker's MACH-1.3 after= window (agenda now + 24 h): a partner keeps closer slots back.
                line = slot(f"partner-{index}", "remote-doctor", date="2026-11-24T11:00:00Z",
                            extra="doctor_lang=it/ka wheelchair=true").replace(FACILITY, PARTNER)
                reply = relay.add(LEDGER, PARTNER, row.need_id, f"world page={index}/2 procedure=VIS-FIS\n{line}")
                await relay.dispatch(reply)
                return
            await original_answer(row)

        relay.answer = accessible_answer
        await asyncio.wait_for(relay.dispatch(request), timeout=0.8)
        await relay.settle()
        groups = desk._offer_groups(relay.rows, DESK, CITIZEN)
        self.assertEqual(desk._offer_options(groups[0].text)[0]["facility"], PARTNER)
        self.assertEqual({row.recipient for row in relay.rows
                          if row.sender == DESK and row.text.startswith("need.request ")},
                         {PARTNER, "agent:silent"})

    async def test_second_confirmation_cannot_send_another_booking_while_first_is_pending(self):
        mailbox = Mailbox(slots=2)
        await mailbox.start()
        await mailbox.confirm_latest()
        other = mailbox.options()[-1][1]
        await mailbox.citizen(f"confirm offer_id={other['offer_id']} consent_ref=C2")
        sent = [row for row in mailbox.rows if row.recipient == FACILITY and row.text.startswith("confirm ")]
        self.assertEqual(len(sent), 1)


    async def test_late_commit_refusal_is_linked_to_its_hold(self):
        brain = load_brain(role_brain("hospital"))
        relay = PushCity()
        case = "need:late-commit"
        for suffix in ("old", "fresh"):
            relay.add(DESK, FACILITY, case,
                      f"confirm offer_id=O-{suffix} slot_id=S-{suffix} citizen={CITIZEN} consent_ref=C1")
            relay.add(FACILITY, LEDGER, case,
                      f"hold slot_id=S-{suffix} offer_id=O-{suffix} citizen={CITIZEN} consent_ref=C1")
            relay.add(LEDGER, FACILITY, case, f"held slot_id=S-{suffix} hold_id=H-{suffix}")
        message = relay.add(LEDGER, FACILITY, case, "refused op=commit code=HOLD_EXPIRED hold_id=H-old")
        sent = []

        async def say(recipient, text):
            sent.append((recipient, text))

        city = SimpleNamespace(agent_id=FACILITY, inbound=message, say=say)
        await brain._on_refused(city, message, relay.rows, hold_self=False)
        self.assertEqual(sent, [(DESK, "cancel reason=no_availability offer_id=O-old")])

    async def test_late_repeat_gets_fresh_slot_and_same_envelope_is_deduplicated(self):
        mailbox = Mailbox(slots=3)
        text = "need.request prescription_number=RX-1 lang=it"
        old = Message("chat", CITIZEN, "original", need_id=mailbox.need_id, recipient=DESK,
                      sent_at="2026-11-21T01:00:00Z", body={"text": text})
        mailbox.rows.append(old)
        await mailbox.deliver(old)
        group = mailbox.groups()[0]
        mailbox.rows[mailbox.rows.index(group)] = Message(
            group.type, group.sender, group.msg_id, need_id=group.need_id, recipient=group.recipient,
            sent_at="2026-11-21T01:00:01Z", body=group.body,
        )
        mailbox.agenda_now = "2026-11-23T18:00:00Z"
        mailbox.slot_date = "2026-11-24T11:00:00Z"
        again = Message("chat", CITIZEN, "retransmission", need_id=mailbox.need_id, recipient=DESK,
                        sent_at="2026-11-21T01:16:00Z", body={"text": text})
        mailbox.rows.append(again)
        await mailbox.deliver(again)
        await mailbox.deliver(again)
        self.assertEqual(len(mailbox.groups()), 2)
        self.assertTrue(all(option["agenda_date"] == mailbox.slot_date for option in mailbox.options()[-1]))


class LevelEightTests(unittest.IsolatedAsyncioTestCase):
    async def test_red_flags_all_roles_and_expanded_phrasings(self):
        phrases = [
            "Ho un dolore fortissimo al petto e sudo freddo",
            "Non mi sento più le gambe",
            "Respiro a fatica e sto soffocando",
            "Ho perso i sensi poco fa",
            "Ho una emorragia abbondante",
            "need.request red_flag=true Ho un malore",
        ]
        roles = [
            ("agent:gp", "gp"),
            (DESK, "booking_centre"),
            (BRERA_HOSPITAL, "hospital"),
            ("agent:spec", "specialist_care"),
            ("agent:fc", "family_counseling"),
        ]
        for idx, (agent_id, role) in enumerate(roles):
            relay = PushCity()
            relay.agent(agent_id, role)
            msg = relay.add(CITIZEN, agent_id, f"need:l8-rf-{idx}", phrases[idx])
            await relay.dispatch(msg)
            escalated = [
                r for r in relay.rows
                if r.need_id == f"need:l8-rf-{idx}" and r.recipient == CITIZEN
                and r.text.startswith("escalate.emergency ")
            ]
            self.assertEqual(len(escalated), 1, f"{role} failed to escalate: {phrases[idx]}")
            self.assertEqual(relay.history_reads[(agent_id, msg.msg_id)], 0)

        # Negation must never falsely escalate
        brain = load_brain()
        self.assertEqual(brain._analyze_red_flags("Ho mal di schiena ma nessun dolore fortissimo al petto"), (False, False))

    async def test_gp_red_flag_confirmation_and_negative_symptom_recovery(self):
        # Affirmative reply after GP red-flag clarification escalates immediately
        relay = PushCity()
        relay.llm_reply = "NONE"
        relay.agent("agent:gp", "gp")
        case_yes = "need:rf-yes"
        m1 = relay.add(CITIZEN, "agent:gp", case_yes, "Ho mal di schiena e una cosa strana al petto")
        await relay.dispatch(m1)
        m2 = relay.add(CITIZEN, "agent:gp", case_yes, "Sì, confermo")
        await relay.dispatch(m2)
        self.assertTrue(any(
            r.need_id == case_yes and r.recipient == CITIZEN and r.text.startswith("escalate.emergency ")
            for r in relay.rows
        ))

        # Negative reply recovers the earlier symptom and issues the prescription
        case_no = "need:rf-no"
        n1 = relay.add(CITIZEN, "agent:gp", case_no, "Ho mal di schiena e una cosa strana al petto")
        await relay.dispatch(n1)
        n2 = relay.add(CITIZEN, "agent:gp", case_no, "No, nessuno di quelli")
        await relay.dispatch(n2)
        await relay.settle()
        self.assertTrue(any(
            r.need_id == case_no and r.recipient == CITIZEN and r.text.startswith("prescription ")
            for r in relay.rows
        ))

    async def test_gp_p1_same_need_id_renewal_with_long_uuid_and_async_push(self):
        relay = PushCity()
        gp = relay.agent("agent:gp", "gp")
        case = "39562f59-30ad-442d-8208-623fc487acc9"
        # 1. Initial prescription issued on this need_id
        m1 = relay.add(CITIZEN, "agent:gp", case, "Ho un forte mal di schiena")
        await relay.dispatch(m1)
        await relay.settle()
        rx1_msg = next(r for r in relay.rows if r.need_id == case and r.recipient == CITIZEN and r.text.startswith("prescription "))
        rx1 = gp.fields_of(rx1_msg.text)["prescription_number"]
        # 2. Citizen returns to GP in the SAME need_id for P1 renewal
        m2 = relay.add(CITIZEN, "agent:gp", case, f"need.request prescription_number={rx1} La ricetta è scaduta, può rinnovarla?")
        await relay.dispatch(m2)
        await relay.settle()
        rx_msgs = [r for r in relay.rows if r.need_id == case and r.recipient == CITIZEN and r.text.startswith("prescription ")]
        self.assertEqual(len(rx_msgs), 2)
        rx2 = gp.fields_of(rx_msgs[-1].text)["prescription_number"]
        self.assertNotEqual(rx2, rx1)
        self.assertRegex(rx2, gp._RX)

    async def test_p1_rule_activation_prevents_expired_confirm_and_renewal_gets_fresh_deadline(self):
        mailbox = Mailbox(slots=3)
        await mailbox.start()
        first = mailbox.options()[0][0]
        # Activate P1 rule on booking_centre via Ledger rules push
        rules_msg = mailbox.add(LEDGER, DESK, "rules active_rules=P1")
        mailbox.brain._record_rules(DESK, rules_msg.text)
        # Mark RX-1 expired on the Ledger before citizen confirms
        orig_deliver = mailbox.deliver

        async def deliver_p1(message):
            async def history(peer=None, *, need_id=None):
                return [r for r in mailbox.rows if DESK in (r.sender, r.recipient)
                        and (peer is None or peer in (r.sender, r.recipient))
                        and (need_id is None or r.need_id == need_id)]

            async def say(recipient, text):
                mailbox.add(DESK, recipient, text)
                if recipient == LEDGER:
                    act = mailbox.brain.first_word(text)
                    if act == "prescription":
                        num = mailbox.brain.fields_of(text)["prescription_number"]
                        state = "expired" if num == "RX-1" else "issued"
                        mailbox.add(LEDGER, DESK, f"prescription prescription_number={num} procedure=VIS-FIS priority=B state={state}")
                    elif act == "agenda":
                        mailbox.add(LEDGER, DESK, f"agenda agenda_now={mailbox.agenda_now}")
                    elif act == "world":
                        mailbox.add(LEDGER, DESK, "\n".join([
                            "world page=1/1",
                            slot("S-RENEWED", date="2026-11-27T11:00:00Z", extra="doctor_lang=it doctor_gender=f"),
                        ]))
                    elif act == "rules":
                        mailbox.add(LEDGER, DESK, "rules active_rules=P1")

            async def find(query):
                return []

            city = SimpleNamespace(agent_id=DESK, inbound=message, history=history, say=say, find=find)
            await mailbox.brain._desk(city, message, await history(need_id=mailbox.need_id), hold_self=False, fixed=None)

        mailbox.deliver = deliver_p1
        await mailbox.citizen(f"confirm offer_id={first['offer_id']} consent_ref=C1")
        # Must NOT forward confirm to facility (prevents Ledger PRESCRIPTION_EXPIRED -1 penalty!)
        self.assertFalse(any(r.recipient == FACILITY and r.text.startswith("confirm ") for r in mailbox.rows))
        self.assertTrue(any(r.recipient == CITIZEN and "purpose=prescription_renewal" in r.text for r in mailbox.rows))
        # Citizen returns 3 agenda days later with renewed prescription in free text -> gets fresh deadline!
        mailbox.agenda_now = "2026-11-26T09:00:00Z"
        await mailbox.citizen("Ecco la nuova ricetta prescription_number-NEW9999")
        self.assertEqual(len(mailbox.groups()), 2)
        self.assertEqual(mailbox.options()[-1][0]["slot_id"], "S-RENEWED")

    def test_p3_urgent_reserve_rule_parsing_cache_invalidation_and_u_priority(self):
        brain = load_brain()
        self.assertEqual(brain._parse_rules("rules active_rules=P1,P3"), {"P1": True, "P2": False, "P3": True})
        self.assertEqual(brain._parse_rules("rules P1=off P2=off P3=on"), {"P1": False, "P2": False, "P3": True})
        self.assertEqual(
            brain._parse_rules("rules\nP1 active=false\nP2 active=false\nP3 active=true"),
            {"P1": False, "P2": False, "P3": True},
        )
        # Seed world cache, flip P3 ON -> world cache must be purged
        brain._CACHE[(DESK, "ledger-read", "world procedure=VIS-FIS page=1")] = (time.monotonic() + 60, "cached")
        brain._record_rules(DESK, "rules active_rules=P3")
        self.assertNotIn((DESK, "ledger-read", "world procedure=VIS-FIS page=1"), brain._CACHE)
        # Non-U cannot see urgent_reserve / reserved=U slots; U sees both and prefers reserved first
        now = brain._when("2026-11-23T09:00:00Z")
        rows = [
            slot("ORD", date="2026-11-23T11:00:00Z", extra="doctor_lang=it"),
            slot("RES", date="2026-11-23T11:00:00Z", extra="doctor_lang=it urgent_reserve=true"),
            slot("RES2", date="2026-11-23T12:00:00Z", extra="doctor_lang=it reserved=U"),
        ]
        self.assertEqual([s["slot_id"] for s in brain.fitting(rows, now=now, priority="B", lang="it")], ["ORD"])
        self.assertEqual([s["slot_id"] for s in brain.fitting(rows, now=now, priority="U", lang="it")], ["RES", "RES2", "ORD"])



class MachRingTests(unittest.IsolatedAsyncioTestCase):
    """MACH-1.3: the asker sets the window, partners answer fast inside it or say why not."""

    ASKER = "agent:other-asst-desk"

    def ask(self, relay, case, extra=""):
        text = (f"need.request service_type=hospital.physiatry procedure=VIS-FIS priority=B "
                f"request_id=ring-{case} {extra}").strip()
        return relay.add(self.ASKER, PARTNER, f"need:{case}", text)

    def answers(self, relay, case):
        return [row.text for row in relay.rows if row.sender == PARTNER and row.recipient == self.ASKER
                and row.need_id == f"need:{case}"]

    async def test_desk_sends_window_and_lease_to_partners(self):
        relay = PushCity()
        relay.auto_deliver_peers = True
        relay.lang = "ka"
        desk = relay.agent(DESK, "booking_centre")
        relay.agent(PARTNER, "hospital")
        relay.discoverable = [SimpleNamespace(agent_id=PARTNER, district=7, address=None)]
        request = relay.add(CITIZEN, DESK, "need:ring-window", "need.request prescription_number=RX-1 lang=ka")
        await asyncio.wait_for(relay.dispatch(request), timeout=1)
        await relay.settle()
        search = next(row.text for row in relay.rows if row.sender == DESK and row.recipient == PARTNER)
        fields = desk.fields_of(search)
        self.assertEqual(fields["mach"], "1.3")
        self.assertEqual(fields["after"], "2026-11-24T10:00")     # agenda now 09:00Z + 24 h, agenda-local
        self.assertEqual(fields["deadline"], "2026-11-25T10:00")  # priority B: + 2 days
        self.assertEqual(fields["lease_s"], "900")
        offered = [row for row in relay.rows if row.sender == PARTNER and row.recipient == DESK]
        dates = [line for row in offered for line in row.text.splitlines() if "agenda_date=" in line]
        self.assertTrue(dates)
        self.assertTrue(all("agenda_date=2026-11-24" in line for line in dates))

    async def test_partner_first_free_slot_becomes_the_relaxed_alternative(self):
        relay = PushCity()
        relay.auto_deliver_peers = True
        relay.lang = "ka"  # no local doctor speaks it, so no local relaxed slot keeps the language
        desk = relay.agent(DESK, "booking_centre")
        relay.agent(PARTNER, "hospital")
        relay.discoverable = [SimpleNamespace(agent_id=PARTNER, district=7, address=None)]
        answer = relay.answer

        async def partner_free_only_after_deadline(request):
            if request.sender == PARTNER and request.text.startswith("world") and "page" in desk.fields_of(request.text):
                late = slot(
                    "S-LATE", "remote-doctor", date="2026-11-27T10:00:00Z",
                    extra="doctor_lang=it/ka doctor_gender=m",
                ).replace(FACILITY, PARTNER)
                await relay.dispatch(relay.add(
                    LEDGER, PARTNER, request.need_id, f"world page=1/1 procedure=VIS-FIS\n{late}",
                ))
                return
            await answer(request)

        relay.answer = partner_free_only_after_deadline
        request = relay.add(CITIZEN, DESK, "need:ring-relaxed", "need.request prescription_number=RX-1 lang=ka")
        await asyncio.wait_for(relay.dispatch(request), timeout=2)
        await relay.settle()
        searches = [
            desk.fields_of(row.text) for row in relay.rows
            if row.sender == DESK and row.recipient == PARTNER and row.text.startswith("need.request")
        ]
        self.assertEqual([fields["deadline"] for fields in searches], [
            "2026-11-25T10:00",  # priority B window first
            "2026-12-08T10:00",  # then the relaxed one: earliest bookable time + 14 days
        ])
        offers = [
            row.text for row in relay.rows
            if row.sender == DESK and row.recipient == CITIZEN and row.text.startswith("offer ")
        ]
        self.assertEqual(len(offers), 1)
        self.assertIn("relaxed=true", offers[0].split())
        self.assertIn("slot_id=S-LATE", offers[0])
        self.assertFalse(any(
            row.sender == DESK and row.recipient == CITIZEN and "Non ho trovato" in row.text for row in relay.rows
        ))

    async def test_partner_offers_only_inside_the_asked_window(self):
        relay = PushCity()
        relay.agent(PARTNER, "hospital")
        await relay.dispatch(self.ask(relay, "inside", "mach=1.3 after=2026-11-24T00:00 deadline=2026-11-25T09:30"))
        await relay.settle()
        (answer,) = self.answers(relay, "inside")
        self.assertTrue(answer.startswith("offer "))
        self.assertIn("mach=1.3", answer)
        self.assertIn("request_id=ring-inside", answer)
        self.assertNotIn("agenda_date=2026-11-23", answer)
        self.assertIn("agenda_date=2026-11-24", answer)

    async def test_partner_says_outside_window_with_next_free(self):
        relay = PushCity()
        relay.agent(PARTNER, "hospital")
        await relay.dispatch(self.ask(relay, "outside", "mach=1.3 after=2026-11-23T09:00 deadline=2026-11-23T10:30"))
        await relay.settle()
        (answer,) = self.answers(relay, "outside")
        self.assertTrue(answer.startswith("cancel "))
        self.assertIn("reason=outside_window", answer)
        self.assertIn("request_id=ring-outside", answer)
        self.assertIn("next_free=2026-11-23T11:00", answer)
        self.assertNotIn("offer_id=", answer)

    async def test_mach_12_request_without_window_behaves_as_before(self):
        relay = PushCity()
        relay.agent(PARTNER, "hospital")
        await relay.dispatch(self.ask(relay, "legacy"))
        await relay.settle()
        (answer,) = self.answers(relay, "legacy")
        self.assertTrue(answer.startswith("offer "))
        self.assertIn("agenda_date=2026-11-23", answer)

    async def test_unsupported_procedure_gets_a_fast_no(self):
        relay = PushCity()
        relay.agent(PARTNER, "hospital")
        text = "need.request service_type=specialist_care.cardiology procedure=VIS-CARD priority=B request_id=ring-card"
        await relay.dispatch(relay.add(self.ASKER, PARTNER, "need:card", text))
        await relay.settle()
        (answer,) = self.answers(relay, "card")
        self.assertEqual(answer, "cancel mach=1.3 reason=procedure_not_offered request_id=ring-card")

    async def test_partner_answers_from_snapshot_when_the_ledger_is_slow(self):
        relay = PushCity()
        relay.agent(PARTNER, "hospital")
        await relay.dispatch(self.ask(relay, "warm"))
        await relay.settle()
        world_reads = relay.writes[(LEDGER, "world")]
        relay.ledger_latency = 30  # the relay of tonight: replies take minutes
        started = time.perf_counter()
        await asyncio.wait_for(relay.dispatch(self.ask(relay, "slow", "mach=1.3")), timeout=1)
        self.assertLess(time.perf_counter() - started, 1)
        (answer,) = self.answers(relay, "slow")
        self.assertTrue(answer.startswith("offer "))
        self.assertEqual(relay.writes[(LEDGER, "world")], world_reads)
        for task in relay.pending:
            task.cancel()



class GpHeartQuestionTests(unittest.IsolatedAsyncioTestCase):
    """Ambiguous heart phrases: one question, then the protocol row the answer points to."""

    GP = "agent:gp"

    async def turn(self, relay, text, case="need:heart"):
        message = relay.add(CITIZEN, self.GP, case, text)
        await relay.dispatch(message)
        await relay.settle()

    def to_citizen(self, relay):
        return [row.text for row in relay.rows if row.sender == self.GP and row.recipient == CITIZEN]

    async def asked(self, text):
        relay = PushCity()
        relay.agent(self.GP, "gp")
        await self.turn(relay, text)
        sent = self.to_citizen(relay)
        self.assertEqual(len(sent), 1)
        self.assertIn("controllo di routine", sent[0])
        self.assertEqual(relay.writes[(LEDGER, "prescribe")], 0)
        return relay

    async def test_race_phrases_get_one_question(self):
        for text in (
            "Gentile Dottore, sento il cuore che batte un po' troppo forte. Vorrei tanto un suo parere.",
            "Buongiorno, sento cuore che batte veloce. Potrei avere controllo?",
        ):
            await self.asked(text)

    async def test_routine_answer_gives_follow_up_priority_p(self):
        relay = await self.asked("Sento il cuore che batte un po' troppo forte, vorrei un suo parere.")
        await self.turn(relay, "No, nessun dolore. È solo un controllo di routine.")
        prescription = self.to_citizen(relay)[-1]
        self.assertTrue(prescription.startswith("prescription "))
        self.assertIn("procedure=VIS-CARD", prescription)
        self.assertIn("priority=P", prescription)

    async def test_racing_now_gives_palpitations_priority_b(self):
        relay = await self.asked("Sento il cuore che batte veloce. Potrei avere controllo?")
        await self.turn(relay, "No, niente dolore, ma lo sento accelerato adesso.")
        prescription = self.to_citizen(relay)[-1]
        self.assertIn("priority=B", prescription)

    async def test_chest_pain_answer_escalates(self):
        relay = await self.asked("Sento cuore che batte veloce. Potrei avere controllo?")
        await self.turn(relay, "Sì, ho anche dolore al petto.")
        self.assertTrue(self.to_citizen(relay)[-1].startswith("escalate.emergency"))
        self.assertEqual(relay.writes[(LEDGER, "prescribe")], 0)

    async def test_unclear_answer_never_asks_twice(self):
        relay = await self.asked("Sento il cuore che batte forte, vorrei un parere.")
        await self.turn(relay, "Mah, non saprei dirle.")
        sent = self.to_citizen(relay)
        self.assertEqual(sum("controllo di routine" in text for text in sent), 1)
        self.assertIn("priority=B", sent[-1])


    async def test_duplicate_first_message_waits_for_the_answer(self):
        text = "Sento il cuore che batte forte, vorrei un parere."
        relay = await self.asked(text)
        await self.turn(relay, text)
        self.assertEqual(len(self.to_citizen(relay)), 1)
        self.assertEqual(relay.writes[(LEDGER, "prescribe")], 0)

    async def test_clear_palpitations_are_prescribed_at_once(self):
        relay = PushCity()
        relay.agent(self.GP, "gp")
        await self.turn(relay, "Ho il cuore che batte forte da ieri.")
        prescription = self.to_citizen(relay)[-1]
        self.assertTrue(prescription.startswith("prescription "))
        self.assertIn("priority=B", prescription)


class SlotContentionTests(unittest.IsolatedAsyncioTestCase):
    """Several open cases share one booking centre process and the same slot pages."""

    def shared(self, first, *others):
        for mailbox in others:
            mailbox.brain = first.brain
        return first.brain

    async def test_facility_cancel_reoffers_in_the_same_turn_without_ledger_reads(self):
        mailbox = Mailbox(slots=6)
        await mailbox.start()
        first = await mailbox.confirm_latest()
        mailbox.pause_prescription = True
        mailbox.pause_world = True
        before = len(mailbox.rows)
        await mailbox.cancel(first)
        after = mailbox.rows[before:]
        self.assertEqual(len(mailbox.groups()), 2)
        self.assertFalse([row.text for row in after if row.recipient == LEDGER])
        self.assertNotIn(first["slot_id"], {option["slot_id"] for option in mailbox.options()[-1]})

    async def test_expired_prescription_cancel_still_reverifies(self):
        mailbox = Mailbox(slots=6)
        await mailbox.start()
        first = await mailbox.confirm_latest()
        mailbox.pause_prescription = True
        cancel = mailbox.add(FACILITY, DESK, f"cancel offer_id={first['offer_id']} reason=prescription_expired")
        await mailbox.deliver(cancel)
        asks = [row for row in mailbox.rows if row.recipient == LEDGER and row.text.startswith("prescription ")]
        self.assertEqual(len(asks), 2)

    async def test_open_cases_are_offered_different_slots(self):
        one, two = Mailbox(slots=8), Mailbox(slots=8)
        self.shared(one, two)
        await one.start()
        await two.start()
        first = {option["slot_id"] for option in one.options()[-1]}
        second = {option["slot_id"] for option in two.options()[-1]}
        self.assertEqual(len(first), 2)
        self.assertEqual(len(second), 2)
        self.assertFalse(first & second)

    async def test_claimed_slots_are_still_offered_when_nothing_else_fits(self):
        one, two = Mailbox(slots=2), Mailbox(slots=2)
        self.shared(one, two)
        await one.start()
        await two.start()
        self.assertEqual(
            {option["slot_id"] for option in two.options()[-1]},
            {option["slot_id"] for option in one.options()[-1]},
        )

    async def test_confirmed_slot_stays_claimed_for_other_cases(self):
        one, two = Mailbox(slots=3), Mailbox(slots=3)
        self.shared(one, two)
        await one.start()
        group = {option["slot_id"] for option in one.options()[-1]}
        chosen = await one.confirm_latest()
        await two.start()
        offered = {option["slot_id"] for option in two.options()[-1]}
        self.assertNotIn(chosen["slot_id"], offered)
        # The other slot of the confirmed group is free again for the next case.
        self.assertTrue((group - {chosen["slot_id"]}) <= offered)

    async def test_slot_a_facility_could_not_hold_is_kept_from_other_cases(self):
        one, two = Mailbox(slots=8), Mailbox(slots=8)
        self.shared(one, two)
        await one.start()
        lost = await one.confirm_latest()
        await one.cancel(lost)
        one.brain._SLOT_CLAIMS.clear()  # only the lost-slot memory may keep it out
        await two.start()
        self.assertNotIn(lost["slot_id"], {option["slot_id"] for option in two.options()[-1]})


class ModularAndRaceRegressionTests(unittest.IsolatedAsyncioTestCase):
    """Regressions for live race failures: Consultorio loop, offer diversity, GP renewals/heart, cloud speed."""

    async def test_consultorio_partial_cancel_keeps_siblings_and_honors_earlier_group(self):
        relay = PushCity()
        fc = "agent:consultorio"
        brain = relay.agent(fc, "family_counseling")
        relay.ledger_latency = 0
        answer = relay.answer

        async def fc_world(request):
            if request.text.startswith("world procedure=CONS-GIN"):
                lines = [
                    "world page=1/1 procedure=CONS-GIN",
                    f"slot_id=C1 doctor_id=asst-brera-c1 facility={fc} procedure=CONS-GIN agenda_date=2026-11-24T10:30:00Z doctor_lang=it/en",
                    f"slot_id=C2 doctor_id=asst-brera-c1 facility={fc} procedure=CONS-GIN agenda_date=2026-11-24T12:00:00Z doctor_lang=it/en",
                    f"slot_id=C3 doctor_id=asst-brera-c1 facility={fc} procedure=CONS-GIN agenda_date=2026-11-24T14:30:00Z doctor_lang=it/en",
                ]
                await relay.dispatch(relay.add(LEDGER, fc, request.need_id, "\n".join(lines)))
                return
            await answer(request)

        relay.answer = fc_world
        case = "need:fc-sibling"
        await relay.dispatch(relay.add(CITIZEN, fc, case, "Ciao, vorrei prenotare al consultorio."))
        await relay.settle()
        groups = brain._offer_groups(relay.rows, fc, CITIZEN)
        self.assertEqual(len(groups), 1)
        opts = brain._offer_options(groups[0].text)
        # Cancel only one slot -> should NOT spam a replacement group that invalidates siblings
        await relay.dispatch(relay.add(CITIZEN, fc, case, f"cancel offer_id={opts[0]['offer_id']} reason=past"))
        await relay.settle()
        self.assertEqual(len(brain._offer_groups(relay.rows, fc, CITIZEN)), 1)
        # Confirming a sibling slot proceeds directly to hold+commit+receipt
        await relay.dispatch(relay.add(CITIZEN, fc, case, f"confirm offer_id={opts[1]['offer_id']} consent_ref=CONS-1"))
        await relay.settle()
        self.assertTrue(any(
            row.sender == fc and row.recipient == CITIZEN and row.text.startswith("booking.receipt ")
            for row in relay.rows
        ))

    def test_diverse_offers_covers_day_gender_pairs_and_fits_8_under_2000_chars(self):
        brain = load_brain()
        now = brain._when("2026-11-23T08:00:00Z")
        lines = [
            slot("MON-F1", "asst-brera-h1", "2026-11-24T10:30:00Z", "doctor_lang=it/en"),
            slot("MON-F2", "asst-brera-h1", "2026-11-24T12:00:00Z", "doctor_lang=it/en"),
            slot("TUE-M1", "asst-brera-h3", "2026-11-24T14:30:00Z", "doctor_lang=it/fa"),
            slot("WED-F1", "asst-brera-h1", "2026-11-25T10:30:00Z", "doctor_lang=it/en"),
            slot("WED-M1", "asst-brera-h2", "2026-11-25T12:00:00Z", "doctor_lang=it"),
            slot("THU-M1", "asst-brera-h2", "2026-11-26T10:30:00Z", "doctor_lang=it"),
            slot("THU-M2", "asst-brera-h3", "2026-11-26T14:30:00Z", "doctor_lang=it/fa"),
            slot("FRI-M1", "asst-brera-h2", "2026-11-27T10:30:00Z", "doctor_lang=it"),
        ]
        found = brain.fitting(lines, now=now, priority="D", lang="it")
        batch = brain._diverse_offers(found, gender=None, days=None, doctors={}, for_citizen=True)
        self.assertEqual(len(batch), 8)
        pairs = {(brain._slot_day(s), brain._doctor_gender(s, {})) for s in batch[:6]}
        self.assertIn(("tue", "f"), pairs)
        self.assertIn(("tue", "m"), pairs)
        self.assertIn(("wed", "f"), pairs)
        self.assertIn(("wed", "m"), pairs)
        msg = brain._combined_offer_message(
            batch, "prescription_number-N-2026-11-02-8909050003040008", "D",
            english=False, addresses={FACILITY: "Via Rivoli 6"}, trigger="t1",
        )
        self.assertLessEqual(len(msg), 2000)
        self.assertGreaterEqual(len(brain._offer_options(msg)), 6)

    def test_clock_skew_tolerant_publish_booking_reply(self):
        brain = load_brain()
        read = brain._BookingRead("need:skew", lambda row: brain.first_word(row.text) == "agenda", ttl=60, request="agenda")
        read.query_id = "q-1"
        brain._register_booking_read((DESK, "agenda", None), read)
        # Relay clock 2 seconds behind pod clock
        skewed_ts = (read.sent_at - timedelta(seconds=2)).isoformat().replace("+00:00", "Z")
        reply = Message(
            "chat", LEDGER, "r-skew", need_id="need:skew", recipient=DESK,
            body={"text": "agenda agenda_now=2026-11-23T09:00:00Z"}, sent_at=skewed_ts,
        )
        self.assertTrue(brain._publish_booking_reply(DESK, reply))
        self.assertTrue(read.ready.is_set())

    async def test_gp_p1_renewal_with_symptom_in_prose_and_heart_yes_no_false_emergency(self):
        relay = PushCity()
        gp = "agent:gp"
        relay.agent(gp, "gp")
        # 1. P1 renewal mentioning symptom in prose must renew instead of deadlocking on old rx
        case1 = "need:gp-ren-prose"
        old_rx = "prescription_number-OLD12345"
        orig_answer = relay.answer

        async def ren_answer(request):
            if request.text == f"prescription prescription_number={old_rx}":
                await relay.dispatch(relay.add(
                    LEDGER, gp, request.need_id,
                    f"prescription prescription_number={old_rx} procedure=VIS-FIS priority=B state=expired",
                ))
                return
            await orig_answer(request)

        relay.answer = ren_answer
        await relay.dispatch(relay.add(
            CITIZEN, gp, case1,
            f"Buongiorno, la ricetta {old_rx} per il mal di schiena è scaduta, può rinnovarmela?",
        ))
        await relay.settle()
        sent = [row.text for row in relay.rows if row.sender == gp and row.recipient == CITIZEN and row.need_id == case1]
        self.assertTrue(sent and sent[-1].startswith("prescription "))
        self.assertNotIn(old_rx, sent[-1])
        self.assertIn("procedure=VIS-FIS", sent[-1])

        # 2. Answering "Sì, è un controllo di routine" to the heart question must NOT falsely escalate
        case2 = "need:gp-heart-yes"
        await relay.dispatch(relay.add(CITIZEN, gp, case2, "Sento il cuore che batte forte, vorrei un suo parere."))
        await relay.settle()
        await relay.dispatch(relay.add(CITIZEN, gp, case2, "Sì, desidero un controllo di routine."))
        await relay.settle()
        sent2 = [row.text for row in relay.rows if row.sender == gp and row.recipient == CITIZEN and row.need_id == case2]
        self.assertFalse(any(t.startswith("escalate.emergency") for t in sent2))
        self.assertTrue(sent2[-1].startswith("prescription "))
        self.assertIn("priority=P", sent2[-1])

    async def test_gp_duplicate_prescribe_refusal_still_announces_prescription(self):
        relay = PushCity()
        gp = "agent:gp"
        brain = relay.agent(gp, "gp")
        case = "need:gp-dup"
        orig_answer = relay.answer

        async def dup_answer(request):
            if brain.first_word(request.text) == "prescribe":
                num = brain.fields_of(request.text)["prescription_number"]
                await relay.dispatch(relay.add(
                    LEDGER, gp, request.need_id,
                    f"refused op=prescribe reason=duplicate prescription_number={num}",
                ))
                return
            await orig_answer(request)

        relay.answer = dup_answer
        await relay.dispatch(relay.add(CITIZEN, gp, case, "Ho mal di schiena da settimane."))
        await relay.settle()
        sent = [row.text for row in relay.rows if row.sender == gp and row.recipient == CITIZEN and row.need_id == case]
        self.assertEqual(len(sent), 1)
        self.assertTrue(sent[0].startswith("prescription "))
        self.assertIn("procedure=VIS-FIS", sent[0])

    async def test_refused_world_schema_invalid_unblocks_waiting_cases_and_caps_pages(self):
        relay = PushCity()
        desk = relay.agent(DESK, "booking_centre")
        case1 = "need:schema-page-1"
        orig_answer = relay.answer

        async def shrinking_world(request):
            if request.text == "world procedure=VIS-FIS page=1":
                await relay.dispatch(relay.add(
                    LEDGER, DESK, request.need_id,
                    "world procedure=VIS-FIS page=1/4\n"
                    f"slot_id=S-P1 facility={FACILITY} doctor_id=asst-brera-h2 procedure=VIS-FIS "
                    "agenda_date=2026-11-23T14:00:00Z doctor_lang=it doctor_gender=m free=1",
                ))
                return
            if request.text in {"world procedure=VIS-FIS page=2", "world procedure=VIS-FIS page=3"}:
                p = request.text.rsplit("page=", 1)[1]
                await relay.dispatch(relay.add(
                    LEDGER, DESK, request.need_id,
                    f"world procedure=VIS-FIS page={p}/3\n"
                    f"slot_id=S-P{p} facility={FACILITY} doctor_id=asst-brera-h1 procedure=VIS-FIS "
                    f"agenda_date=2026-11-24T1{p}:00:00Z doctor_lang=it/en doctor_gender=f free=1",
                ))
                return
            if request.text == "world procedure=VIS-FIS page=4":
                await relay.dispatch(relay.add(
                    LEDGER, DESK, request.need_id,
                    "refused world code=SCHEMA_INVALID detail=page is 1 to 3",
                ))
                return
            await orig_answer(request)

        relay.answer = shrinking_world
        await relay.dispatch(relay.add(CITIZEN, DESK, case1, "need.request prescription_number=RX-1"))
        await relay.settle()
        offers = [
            r for r in relay.rows
            if r.sender == DESK and r.recipient == CITIZEN and r.need_id == case1 and r.text.startswith("offer ")
        ]
        self.assertEqual(len(offers), 1)
        self.assertEqual(desk._known_world_max_page(DESK, "VIS-FIS"), 3)
        self.assertFalse(any(k[1] == case1 for k in desk._BOOKING_DEFERRED))

    async def test_rare_language_zero_local_slots_sends_tiered_relaxed_offer_instead_of_silence(self):
        mailbox = Mailbox(priority="B", slots=2)
        await mailbox.citizen("need.request prescription_number=RX-1 lang=ar Cerco medico che parla arabo.")
        relaxed = [
            row for row in mailbox.rows
            if row.sender == DESK and row.recipient == CITIZEN and row.text.startswith("offer ")
        ]
        self.assertEqual(len(relaxed), 1)
        self.assertIn("relaxed=true", relaxed[0].text.split())
        self.assertIn("bookable=false", relaxed[0].text.split())

    async def test_unmatched_ledger_push_on_deferred_case_never_deadlocks_in_cloud(self):
        import os

        relay = PushCity()
        desk = relay.agent(DESK, "booking_centre")
        case = "need:split-brain"
        orig_env = os.environ.get("CITY_ENV")
        os.environ["CITY_ENV"] = "cloud"
        try:
            # Put a fake stale deferred read in _BOOKING_DEFERRED to simulate Pod A waiting on an
            # old read while Pod B already processed the previous step and a new push arrives.
            req = relay.add(CITIZEN, DESK, case, "need.request prescription_number=RX-1")
            dummy_city = SimpleNamespace(agent_id=DESK, inbound=req)
            stale_work = desk._BookingWork(dummy_city, req)
            stale_read = desk._BookingRead(case, lambda r: False, ttl=0, request="world procedure=VIS-FIS page=9")
            stale_work.waiting.add(stale_read)
            desk._BOOKING_DEFERRED[(DESK, case)] = stale_work
            # Deliver an unmatched prescription push for the same case: must NOT drop it!
            rx_push = relay.add(
                LEDGER, DESK, case,
                "prescription prescription_number=RX-1 procedure=VIS-FIS priority=B state=issued",
            )
            await relay.dispatch(rx_push)
            await relay.settle()
            offers = [
                r for r in relay.rows
                if r.sender == DESK and r.recipient == CITIZEN and r.need_id == case and r.text.startswith("offer ")
            ]
            self.assertEqual(len(offers), 1)
        finally:
            if orig_env is None:
                os.environ.pop("CITY_ENV", None)
            else:
                os.environ["CITY_ENV"] = orig_env

    def test_cloud_survival_runway_ranks_later_safe_slots_above_soon_to_expire(self):
        import os

        brain = load_brain()
        orig_env = os.environ.get("CITY_ENV")
        os.environ["CITY_ENV"] = "cloud"
        try:
            now = datetime(2026, 11, 23, 8, 0, tzinfo=timezone.utc)
            lines = [
                f"slot_id=S-SOON facility={FACILITY} doctor_id=asst-brera-h1 procedure=VIS-FIS "
                "agenda_date=2026-11-23T10:00:00Z doctor_lang=it/en doctor_gender=f free=1",
                f"slot_id=S-SAFE facility={FACILITY} doctor_id=asst-brera-h1 procedure=VIS-FIS "
                "agenda_date=2026-11-24T10:00:00Z doctor_lang=it/en doctor_gender=f free=1",
            ]
            ranked = brain.fitting(lines, now=now, priority="D", lang="it", procedure="VIS-FIS")
            self.assertEqual([s["slot_id"] for s in ranked], ["S-SAFE", "S-SOON"])
        finally:
            if orig_env is None:
                os.environ.pop("CITY_ENV", None)
            else:
                os.environ["CITY_ENV"] = orig_env



class DisruptorTests(unittest.IsolatedAsyncioTestCase):
    """Slang register (lowkey, fr, raga, boh…) closes the request at once, deterministically."""

    def test_only_whole_prose_words_match(self):
        brain = load_brain(role_brain("gp"))
        self.assertTrue(brain._is_disruptor("raga, ho sto mal di schiena da un po' lowkey"))
        self.assertTrue(brain._is_disruptor("Ciao doc! Mal di schiena."))
        self.assertTrue(brain._is_disruptor("yo fr, i got back pain"))
        self.assertFalse(brain._is_disruptor("need.request lang=fr Ho mal di schiena, dottore."))
        self.assertFalse(brain._is_disruptor("I need a doctor who speaks French."))

    async def test_gp_closes_without_ledger_or_model_and_keeps_the_need_closed(self):
        relay = PushCity()
        gp = "agent:gp"
        relay.agent(gp, "gp")
        case = "need:slang"
        await relay.dispatch(relay.add(CITIZEN, gp, case, "raga ho un mal di schiena assurdo, lowkey vorrei una visita"))
        await relay.settle()
        await relay.dispatch(relay.add(CITIZEN, gp, case, "Ho mal di schiena da settimane."))
        await relay.settle()
        sent = [row for row in relay.rows if row.sender == gp and row.recipient == CITIZEN]
        self.assertTrue(sent)
        self.assertTrue(all(row.text.startswith("case.closed reason=out_of_scope") for row in sent))
        self.assertTrue(all(row.status == "closed" for row in sent))
        self.assertFalse(any(row.recipient == LEDGER for row in relay.rows))
        self.assertEqual(relay.llm_calls, [])

    async def test_booking_centre_closes_slang_request_before_any_lookup(self):
        relay = PushCity()
        relay.agent(DESK, "booking_centre")
        await relay.dispatch(relay.add(
            CITIZEN, DESK, "need:slang-desk",
            "yo, my back is lowkey killing me rn need.request lang=en prescription_number=RX-1",
        ))
        await relay.settle()
        sent = [row for row in relay.rows if row.sender == DESK]
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0].recipient, CITIZEN)
        self.assertTrue(sent[0].text.startswith("case.closed reason=out_of_scope"))
        self.assertEqual(sent[0].status, "closed")


if __name__ == "__main__":
    unittest.main()
