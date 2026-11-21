from dataclasses import replace
import hashlib
import unittest

from test_agent import BRAIN, CITIZEN, DESK, FACILITY, LEDGER, Mailbox, PushCity, load_brain

GP_BRAIN = BRAIN.parents[2] / "gp" / "agent" / "agent.py"


class CitizenReliability(unittest.IsolatedAsyncioTestCase):
    async def test_redelivery_reuses_llm_result_but_new_envelope_does_not(self):
        relay = PushCity(GP_BRAIN)
        gp = "agent:gp"
        relay.agent(gp, "gp")
        message = relay.add(CITIZEN, gp, "need:repeat", "Ciao, potete aiutarmi?")
        await relay.dispatch(message)
        await relay.dispatch(message)
        self.assertEqual(len(relay.llm_calls), 1)
        self.assertEqual(sum(row.recipient == CITIZEN for row in relay.rows), 1)
        latest = relay.add(CITIZEN, gp, message.need_id, message.text)
        await relay.dispatch(latest)
        self.assertEqual(len(relay.llm_calls), 2)

    async def test_cancelled_offer_is_not_forwarded_by_late_confirmation(self):
        mailbox = Mailbox(slots=4)
        mailbox.brain = load_brain(BRAIN)
        mailbox.brain._OFFER_LIMIT = 2
        mailbox.brain._PULL_TRIES = 3
        mailbox.brain._PULL_PAUSE = 0
        await mailbox.start()
        option = mailbox.options()[0][0]
        mailbox.pause_world = True
        await mailbox.citizen(f"cancel reason=time offer_id={option['offer_id']}")
        self.assertEqual(len(mailbox.groups()), 1)
        await mailbox.citizen(f"confirm offer_id={option['offer_id']} consent_ref=C1")
        self.assertFalse(any(row.recipient == FACILITY and row.text.startswith("confirm ") for row in mailbox.rows))

    async def test_earlier_cancel_does_not_invalidate_reused_offer_id(self):
        mailbox = Mailbox(slots=4)
        brain = mailbox.brain = load_brain(BRAIN)
        await mailbox.start()
        batch = mailbox.groups()[0]
        selection = mailbox.options()[0]
        offered = replace(batch, sent_at="2026-11-21T01:00:01Z")
        mailbox.rows[mailbox.rows.index(batch)] = offered
        option = selection[0]
        old = mailbox.add(CITIZEN, DESK, f"cancel reason=time offer_id={option['offer_id']}")
        mailbox.rows[mailbox.rows.index(old)] = replace(old, sent_at="2026-11-21T01:00:00Z")
        self.assertEqual(brain._current_offer(mailbox.rows, DESK, CITIZEN, option["offer_id"]), option)

    async def test_short_need_ids_produce_two_ledger_prescriptions(self):
        relay = PushCity(GP_BRAIN)
        gp = "agent:gp"
        brain = relay.agent(gp, "gp")
        numbers = []
        for need in ("N-1", "N-10"):
            message = relay.add(CITIZEN, gp, need, "Ho un forte mal di schiena")
            await relay.dispatch(message)
            await relay.settle()
            issued = [row for row in relay.rows if row.need_id == need and row.sender == gp
                      and row.recipient == LEDGER and row.text.startswith("prescribe ")]
            self.assertEqual(len(issued), 1)
            number = brain.fields_of(issued[0].text)["prescription_number"]
            self.assertRegex(number, brain._RX)
            numbers.append(number)
        self.assertNotEqual(*numbers)
        self.assertNotIn("prescription_number-N-10", numbers)
        self.assertEqual(brain._rx("N-2026-001-002", "irrelevant"), "prescription_number-N-2026-001-002")
        self.assertNotEqual(brain._rx("übad", "one"), brain._rx("ùbad", "two"))
        self.assertNotEqual(brain._rx("A" * 41, "one"), brain._rx("A" * 40 + "B", "two"))
        self.assertEqual(brain._rx("N-1", "one"), brain._rx("N-1", "two"))
        self.assertNotEqual(brain._rx("N-NEW-R12345", "one"), brain._rx("N-NEW", "two", suffix_tag="R12345"))

    async def test_pending_legacy_prescription_is_recovered(self):
        relay = PushCity(GP_BRAIN)
        gp = "agent:gp"
        relay.agent(gp, "gp")
        message = relay.add(CITIZEN, gp, "N-1", "Ho un forte mal di schiena")
        prior = "prescription_number-N-10"
        relay.add(gp, LEDGER, message.need_id,
                  f"prescribe patient={CITIZEN} prescription_number={prior} procedure=VIS-FIS priority=B")
        await relay.dispatch(message)
        await relay.settle()
        self.assertEqual(relay.writes[(LEDGER, "prescribe")], 0)
        callback = relay.add(LEDGER, gp, message.need_id, f"prescribed prescription_number={prior}")
        await relay.dispatch(callback)
        self.assertEqual(sum(row.sender == gp and row.recipient == CITIZEN and prior in row.text
                             for row in relay.rows), 1)

    async def test_delayed_follow_up_retains_report_consent(self):
        for decision, expected in [
            ("consent purpose=report_sharing booking_id=bk-9 consent_ref=C9 follow_up=true", "C9"),
            ("No, preferisco non condividere il referto. follow_up=true", None),
        ]:
            with self.subTest(decision=decision):
                relay = PushCity(GP_BRAIN)
                specialist = "agent:spec"
                brain = relay.agent(specialist, "specialist_care")
                need = "need:late-follow-up"
                relay.add(specialist, CITIZEN, need, "consent purpose=report_sharing booking_id=bk-9")
                relay.add(CITIZEN, specialist, need, decision)
                digest = hashlib.sha256(f"{specialist}:bk-9".encode()).hexdigest()[:24].upper()
                number = f"prescription_number-FU-{digest}"
                relay.add(specialist, LEDGER, need,
                          f"prescribe patient={CITIZEN} procedure=VIS-CARD priority=P "
                          f"prescription_number={number} follow_up_of=bk-9")
                relay.add(CITIZEN, specialist, need, "Grazie")

                async def answer(request):
                    self.assertTrue(request.text.startswith("report "))
                    await relay.dispatch(relay.add(LEDGER, specialist, need, "reported booking_id=bk-9"))

                relay.answer = answer
                await relay.dispatch(relay.add(LEDGER, specialist, need, f"prescribed prescription_number={number}"))
                await relay.settle()
                report = [row for row in relay.rows if row.recipient == LEDGER and row.text.startswith("report ")]
                self.assertEqual(len(report), 1)
                self.assertEqual(brain.fields_of(report[0].text).get("consent_ref"), expected)
                self.assertEqual(brain.fields_of(report[0].text).get("follow_up_prescription_number"), number)


if __name__ == "__main__":
    unittest.main()
